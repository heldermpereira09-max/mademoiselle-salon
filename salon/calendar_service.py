import calendar as month_calendar
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from babel.dates import format_date

from sqlalchemy.orm import joinedload

from .models.models import Booking, Salon, Service, StaffBlock
from .opening_hours_service import OPENING, ONLINE_BOOKING, fits_schedule


LISBON_TZ = ZoneInfo("Europe/Lisbon")
CALENDAR_START = time(9, 0)
CALENDAR_END = time(19, 0)
SLOT_MINUTES = 15
@dataclass(frozen=True)
class CalendarEvent:
    booking: Booking
    start_minutes: int
    duration_minutes: int
    state: str
    color: str
    outside_habitual_hours: bool
    outside_opening_hours: bool


@dataclass
class CalendarLane:
    salon: Salon
    events: list[CalendarEvent] = field(default_factory=list)
    blocks: list[StaffBlock] = field(default_factory=list)
    occupied_slots: set[int] = field(default_factory=set)


@dataclass
class CalendarDateGroup:
    date: date
    events: list[CalendarEvent] = field(default_factory=list)
    blocks: list[StaffBlock] = field(default_factory=list)
    is_today: bool = False
    is_selected: bool = False
    is_weekend: bool = False
    in_selected_month: bool = True

    @property
    def weekday_name(self):
        return localized_weekday_name(self.date)


def localized_weekday_name(value: date) -> str:
    return format_date(value, "EEEE", locale="pt_PT").capitalize()


def localized_calendar_day_label(value: date) -> str:
    return f'{format_date(value, "dd/MM/yyyy", locale="pt_PT")} · {localized_weekday_name(value)}'


@dataclass(frozen=True)
class CalendarRange:
    selected_date: date
    start_date: date
    end_date: date
    days: list[CalendarDateGroup]
    conflicts: list[Booking]
    outside_hours: list[Booking]


@dataclass(frozen=True)
class CalendarDay:
    selected_date: date
    lanes: list[CalendarLane]
    slots: list[time]
    conflicts: list[Booking]
    outside_hours: list[Booking]
    current_minute: int | None


def normalize_category(value):
    text = unicodedata.normalize("NFKD", (value or "").strip().lower())
    return "".join(char for char in text if not unicodedata.combining(char))


def _event_color(booking):
    colors = {
        "pedicure": "blue", "massagem": "green", "pestanas": "purple",
        "faciais": "pink", "facial": "pink", "manicure": "peach",
        "depilacao": "sand", "sobrancelhas": "lavender",
    }
    category = normalize_category(booking.service.category.name_pt)
    return colors.get(category, "neutral")


def _event_state(booking, now):
    start = datetime.combine(
        booking.appointment_date, booking.appointment_time, tzinfo=LISBON_TZ
    )
    end = start + timedelta(minutes=booking.service_duration_minutes)
    if now >= end:
        return "past"
    if now >= start:
        return "current"
    return "future"


def week_bounds(selected_date):
    start = selected_date - timedelta(days=selected_date.weekday())
    return start, start + timedelta(days=6)


def month_visible_bounds(selected_date):
    first = selected_date.replace(day=1)
    last_day = month_calendar.monthrange(selected_date.year, selected_date.month)[1]
    last = selected_date.replace(day=last_day)
    start = first - timedelta(days=first.weekday())
    end = last + timedelta(days=6 - last.weekday())
    return start, end


def shift_month(selected_date, amount):
    month_index = selected_date.year * 12 + selected_date.month - 1 + amount
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    day = min(selected_date.day, month_calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _load_range(selected_date, start_date, end_date, now, selected_month=None):
    bookings = (
        Booking.query
        .options(
            joinedload(Booking.salon),
            joinedload(Booking.service).joinedload(Service.category),
        )
        .filter(
            Booking.appointment_date.between(start_date, end_date),
            Booking.status.notin_(["cancelled", "rejected"]),
        )
        .order_by(
            Booking.appointment_date, Booking.salon_id,
            Booking.appointment_time, Booking.id,
        )
        .all()
    )
    days = {}
    cursor = start_date
    while cursor <= end_date:
        days[cursor] = CalendarDateGroup(
            date=cursor,
            is_today=cursor == now.date(),
            is_selected=cursor == selected_date,
            is_weekend=cursor.weekday() >= 5,
            in_selected_month=(
                selected_month is None or cursor.month == selected_month
            ),
        )
        cursor += timedelta(days=1)

    range_start = datetime.combine(start_date, time.min)
    range_end = datetime.combine(end_date + timedelta(days=1), time.min)
    blocks = StaffBlock.query.filter(
        StaffBlock.is_active.is_(True),
        StaffBlock.starts_at < range_end,
        StaffBlock.ends_at > range_start,
    ).order_by(StaffBlock.starts_at, StaffBlock.id).all()
    for block in blocks:
        cursor = max(start_date, block.starts_at.date())
        last = min(end_date, (block.ends_at - timedelta(microseconds=1)).date())
        while cursor <= last:
            days[cursor].blocks.append(block)
            cursor += timedelta(days=1)

    conflicts = []
    outside_hours = []
    lane_end = {}
    day_start = CALENDAR_START.hour * 60 + CALENDAR_START.minute
    day_end = CALENDAR_END.hour * 60 + CALENDAR_END.minute
    for booking in bookings:
        start_absolute = booking.appointment_time.hour * 60 + booking.appointment_time.minute
        end_absolute = start_absolute + booking.service_duration_minutes
        key = (booking.appointment_date, booking.salon_id)
        if start_absolute < day_start or end_absolute > day_end:
            outside_hours.append(booking)
            continue
        if start_absolute < lane_end.get(key, day_start):
            conflicts.append(booking)
            continue
        lane_end[key] = end_absolute
        days[booking.appointment_date].events.append(
            CalendarEvent(
                booking=booking,
                start_minutes=start_absolute - day_start,
                duration_minutes=booking.service_duration_minutes,
                state=_event_state(booking, now),
                color=_event_color(booking),
                outside_habitual_hours=not fits_schedule(
                    booking.salon,
                    booking.appointment_date,
                    booking.appointment_time,
                    booking.service_duration_minutes,
                    ONLINE_BOOKING,
                ),
                outside_opening_hours=not fits_schedule(
                    booking.salon,
                    booking.appointment_date,
                    booking.appointment_time,
                    booking.service_duration_minutes,
                    OPENING,
                ),
            )
        )

    return CalendarRange(
        selected_date=selected_date,
        start_date=start_date,
        end_date=end_date,
        days=list(days.values()),
        conflicts=conflicts,
        outside_hours=outside_hours,
    )


def build_calendar_week(selected_date, now=None):
    now = (now or datetime.now(LISBON_TZ)).astimezone(LISBON_TZ)
    start, end = week_bounds(selected_date)
    return _load_range(selected_date, start, end, now)


def build_calendar_month(selected_date, now=None):
    now = (now or datetime.now(LISBON_TZ)).astimezone(LISBON_TZ)
    start, end = month_visible_bounds(selected_date)
    return _load_range(
        selected_date, start, end, now, selected_month=selected_date.month
    )


def build_calendar_day(selected_date, now=None):
    now = (now or datetime.now(LISBON_TZ)).astimezone(LISBON_TZ)
    calendar_range = _load_range(
        selected_date, selected_date, selected_date, now
    )
    salons = Salon.query.order_by(Salon.name, Salon.id).all()
    lanes = {salon.id: CalendarLane(salon=salon) for salon in salons}
    for event in calendar_range.days[0].events:
        lane = lanes[event.booking.salon_id]
        lane.events.append(event)
        first_slot = event.start_minutes // SLOT_MINUTES
        slots_used = (event.duration_minutes + SLOT_MINUTES - 1) // SLOT_MINUTES
        lane.occupied_slots.update(range(first_slot, first_slot + slots_used))
    for block in calendar_range.days[0].blocks:
        if block.salon_id in lanes:
            lanes[block.salon_id].blocks.append(block)

    slots = [
        (datetime.combine(selected_date, CALENDAR_START) + timedelta(minutes=i)).time()
        for i in range(0, 10 * 60, SLOT_MINUTES)
    ]
    current_minute = None
    if selected_date == now.date():
        minute = now.hour * 60 + now.minute - 9 * 60
        if 0 <= minute <= 600:
            current_minute = minute
    return CalendarDay(
        selected_date=selected_date,
        lanes=list(lanes.values()),
        slots=slots,
        conflicts=calendar_range.conflicts,
        outside_hours=calendar_range.outside_hours,
        current_minute=current_minute,
    )
