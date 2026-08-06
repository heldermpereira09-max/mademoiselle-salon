from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .models.models import Booking, StaffServiceAssignment
from .opening_hours_service import ONLINE_BOOKING, get_schedule_windows
from .staff_availability import choose_staff, salon_block_conflict, staff_service_duration, validate_staff_assignment


LISBON = ZoneInfo("Europe/Lisbon")


def available_slots_for_date(salon, service, selected_date, *, staff_member=None,
                             now=None):
    """Central daily availability used by the API and nearest-slot search."""
    windows=get_schedule_windows(salon,selected_date,ONLINE_BOOKING)
    if not windows:return []
    existing=Booking.query.filter(Booking.salon_id==salon.id,
        Booking.appointment_date==selected_date,
        Booking.status.notin_(("cancelled","rejected"))).all()
    booking_limit=(now or datetime.now(LISBON).replace(tzinfo=None))+timedelta(hours=2)
    has_staff_model=StaffServiceAssignment.query.filter_by(service_id=service.id,is_active=True).first() is not None
    slots=[]
    for window_start,window_end in windows:
        cursor=window_start
        while cursor+timedelta(minutes=service.duration_minutes)<=window_end:
            candidate=staff_member
            if has_staff_model and candidate is None:
                candidate=choose_staff(salon,service,cursor)
            duration=timedelta(minutes=staff_service_duration(candidate,service) if candidate else service.duration_minutes)
            end=cursor+duration
            if end<=window_end and cursor>=booking_limit and not salon_block_conflict(salon,cursor,end):
                overlaps=any(cursor < item.appointment_datetime+timedelta(minutes=item.service_duration_minutes) and end > item.appointment_datetime for item in existing)
                if not overlaps and (has_staff_model or staff_member is not None):
                    overlaps=candidate is None or bool(validate_staff_assignment(candidate,salon,service,cursor))
                if not overlaps:slots.append(cursor.strftime("%H:%M"))
            cursor+=timedelta(minutes=15)
    return slots


def full_day_block_covering(salon, selected_date):
    start=datetime.combine(selected_date,datetime.min.time());end=start+timedelta(days=1)
    block=salon_block_conflict(salon,start,end)
    return block if block and block.block_type=="salon_full_day" else None


def _diverse_slots(candidates, max_results, min_gap_minutes):
    """Prefer different days/day-parts before filling with nearby slots."""
    if not candidates or max_results <= 0:
        return []
    chosen = [candidates[0]]

    def minutes(item):
        value = datetime.strptime(item["time"], "%H:%M")
        return value.hour * 60 + value.minute

    def day_part(item):
        return "morning" if minutes(item) < 13 * 60 else "afternoon"

    def acceptable(item, gap):
        same_day = [value for value in chosen if value["date"] == item["date"]]
        if len(same_day) >= 2:
            return False
        return all(abs(minutes(item) - minutes(value)) >= gap for value in same_day)

    # First seek a different period on the first day, then new days/periods.
    passes = (
        lambda item: item["date"] == chosen[0]["date"] and day_part(item) != day_part(chosen[0]),
        lambda item: item["date"] not in {value["date"] for value in chosen},
        lambda item: day_part(item) not in {day_part(value) for value in chosen},
        lambda item: True,
    )
    for predicate in passes:
        for item in candidates:
            if len(chosen) >= max_results:
                break
            if item not in chosen and predicate(item) and acceptable(item, min_gap_minutes):
                chosen.append(item)
    # Only relax the configured gap when diversity cannot fill the result set.
    for item in candidates:
        if len(chosen) >= max_results:
            break
        if item not in chosen and acceptable(item, 0):
            chosen.append(item)
    return sorted(chosen, key=lambda item: (item["date"], item["time"]))


def find_nearest_available_slots(salon,service,preferred_dates,*,staff_member=None,
                                 start_after=None,max_days=14,max_results=4,
                                 min_gap_minutes=120,now=None):
    dates=sorted(set(preferred_dates));anchor=max(dates)
    cursor=max(anchor+timedelta(days=1),start_after) if start_after else anchor+timedelta(days=1)
    candidates=[]
    for offset in range(max_days):
        day=cursor+timedelta(days=offset)
        slots=available_slots_for_date(salon,service,day,staff_member=staff_member,
            now=now)
        candidates.extend({"date":day.isoformat(),"time":value} for value in slots)
    return _diverse_slots(candidates, max_results, min_gap_minutes)
