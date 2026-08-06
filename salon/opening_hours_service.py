from datetime import datetime, timedelta

from .app import db
from .models.models import SalonSchedulePeriod


OPENING = "opening"
ONLINE_BOOKING = "online_booking"
SCHEDULE_TYPES = (OPENING, ONLINE_BOOKING)
WEEKDAYS_PT = (
    "Segunda-feira",
    "Terça-feira",
    "Quarta-feira",
    "Quinta-feira",
    "Sexta-feira",
    "Sábado",
    "Domingo",
)
WEEKDAYS_EN = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"
)


def get_schedule_periods(salon, appointment_date, schedule_type):
    return (
        SalonSchedulePeriod.query
        .filter_by(
            salon_id=salon.id,
            weekday=appointment_date.weekday(),
            schedule_type=schedule_type,
            is_active=True,
        )
        .order_by(SalonSchedulePeriod.start_time, SalonSchedulePeriod.id)
        .all()
    )


def get_schedule_windows(salon, appointment_date, schedule_type):
    return [
        (
            datetime.combine(appointment_date, period.start_time),
            datetime.combine(appointment_date, period.end_time),
        )
        for period in get_schedule_periods(salon, appointment_date, schedule_type)
    ]


def fits_schedule(
    salon,
    appointment_date,
    appointment_time,
    duration_minutes,
    schedule_type,
):
    slot_start = datetime.combine(appointment_date, appointment_time)
    slot_end = slot_start + timedelta(minutes=duration_minutes)
    return any(
        slot_start >= window_start and slot_end <= window_end
        for window_start, window_end in get_schedule_windows(
            salon, appointment_date, schedule_type
        )
    )


def schedules_for_admin(salons):
    result = {
        schedule_type: {
            salon.id: {weekday: [] for weekday in range(7)}
            for salon in salons
        }
        for schedule_type in SCHEDULE_TYPES
    }
    periods = (
        SalonSchedulePeriod.query
        .filter(SalonSchedulePeriod.salon_id.in_([salon.id for salon in salons]))
        .order_by(
            SalonSchedulePeriod.schedule_type,
            SalonSchedulePeriod.salon_id,
            SalonSchedulePeriod.weekday,
            SalonSchedulePeriod.start_time,
        )
        .all()
    ) if salons else []
    for period in periods:
        if period.schedule_type in result and period.is_active:
            result[period.schedule_type][period.salon_id][period.weekday].append(
                (period.start_time.strftime("%H:%M"), period.end_time.strftime("%H:%M"))
            )
    return result


def formatted_schedule(salon, schedule_type=OPENING, language="pt"):
    names = WEEKDAYS_PT if language == "pt" else WEEKDAYS_EN
    closed = "Fechado" if language == "pt" else "Closed"
    rows = []
    periods = (
        SalonSchedulePeriod.query
        .filter_by(salon_id=salon.id, schedule_type=schedule_type, is_active=True)
        .order_by(SalonSchedulePeriod.weekday, SalonSchedulePeriod.start_time)
        .all()
    )
    grouped = {weekday: [] for weekday in range(7)}
    for period in periods:
        grouped[period.weekday].append(
            f"{period.start_time.strftime('%H:%M')}–{period.end_time.strftime('%H:%M')}"
        )
    for weekday, name in enumerate(names):
        rows.append((name, ", ".join(grouped[weekday]) or closed))
    return rows


def parse_periods(starts, ends, active):
    if not active:
        return [], []
    errors = []
    periods = []
    if len(starts) != len(ends) or not starts:
        return [], ["Quando ativo, deve existir pelo menos um período."]
    for start_text, end_text in zip(starts, ends):
        try:
            start = datetime.strptime(start_text, "%H:%M").time()
            end = datetime.strptime(end_text, "%H:%M").time()
        except ValueError:
            errors.append("Introduza horas válidas.")
            continue
        if start.minute % 15 or end.minute % 15:
            errors.append("As horas devem respeitar intervalos de 15 minutos.")
        if start >= end:
            errors.append("A hora inicial deve ser inferior à hora final.")
        periods.append((start, end))
    ordered = sorted(periods)
    if len(set(ordered)) != len(ordered):
        errors.append("Não são permitidos períodos duplicados.")
    for previous, current in zip(ordered, ordered[1:]):
        if current[0] < previous[1]:
            errors.append("Os períodos não podem sobrepor-se.")
            break
    return ordered, errors


def replace_schedules(configuration):
    SalonSchedulePeriod.query.delete(synchronize_session=False)
    for schedule_type, salons in configuration.items():
        for salon_id, weekdays in salons.items():
            for weekday, periods in weekdays.items():
                for start, end in periods:
                    db.session.add(
                        SalonSchedulePeriod(
                            salon_id=salon_id,
                            weekday=weekday,
                            start_time=start,
                            end_time=end,
                            schedule_type=schedule_type,
                            is_active=True,
                        )
                    )


def copy_schedule_days(
    source_salon,
    destination_salon,
    source_weekday,
    destination_weekdays,
    schedule_types,
):
    if not schedule_types or any(item not in SCHEDULE_TYPES for item in schedule_types):
        raise ValueError("Tipo de horário inválido.")
    if source_weekday not in range(7) or any(day not in range(7) for day in destination_weekdays):
        raise ValueError("Dia da semana inválido.")
    source = (
        SalonSchedulePeriod.query
        .filter(
            SalonSchedulePeriod.salon_id == source_salon.id,
            SalonSchedulePeriod.weekday == source_weekday,
            SalonSchedulePeriod.schedule_type.in_(schedule_types),
            SalonSchedulePeriod.is_active.is_(True),
        )
        .order_by(SalonSchedulePeriod.start_time)
        .all()
    )
    by_type = {schedule_type: [] for schedule_type in schedule_types}
    for period in source:
        by_type[period.schedule_type].append((period.start_time, period.end_time))
    for schedule_type in schedule_types:
        for weekday in destination_weekdays:
            SalonSchedulePeriod.query.filter_by(
                salon_id=destination_salon.id,
                weekday=weekday,
                schedule_type=schedule_type,
            ).delete(synchronize_session=False)
            for start, end in by_type[schedule_type]:
                db.session.add(
                    SalonSchedulePeriod(
                        salon=destination_salon,
                        weekday=weekday,
                        start_time=start,
                        end_time=end,
                        schedule_type=schedule_type,
                        is_active=True,
                    )
                )
    return by_type
