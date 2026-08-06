import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .app import db
from .graph import get_calendar_events  # Compatibility seam; availability never calls it.
from .models.models import Booking, Salon
from .opening_hours_service import ONLINE_BOOKING, fits_schedule
from .staff_availability import salon_block_conflict


EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def valid_phone(value):
    return len(re.sub(r"\D", "", value or "")) >= 9


def valid_email(value):
    return not value or EMAIL_PATTERN.fullmatch(value) is not None


def is_outside_habitual_hours(
    salon,
    appointment_date,
    appointment_time,
    duration_minutes,
):
    return not fits_schedule(
        salon,
        appointment_date,
        appointment_time,
        duration_minutes,
        ONLINE_BOOKING,
    )


def validate_booking_slot(
    salon,
    service,
    appointment_date,
    appointment_time,
    *,
    exclude_booking_id=None,
    enforce_notice=False,
    enforce_habitual_hours=True,
    ignore_salon_blocks=False,
):
    errors = []
    slot_start = datetime.combine(appointment_date, appointment_time)
    slot_end = slot_start + timedelta(minutes=service.duration_minutes)
    if not ignore_salon_blocks and salon_block_conflict(salon, slot_start, slot_end):
        errors.append("O salão possui um bloqueio neste período.")
    if enforce_habitual_hours and is_outside_habitual_hours(
        salon,
        appointment_date,
        appointment_time,
        service.duration_minutes,
    ):
        errors.append("A marcação não cabe no horário disponível do salão.")

    if appointment_time.minute % 15 != 0 or appointment_time.second:
        errors.append("Escolha uma hora em intervalos de 15 minutos.")

    now = datetime.now(ZoneInfo("Europe/Lisbon")).replace(tzinfo=None)
    minimum = now + timedelta(hours=2) if enforce_notice else now
    if slot_start < minimum:
        errors.append("Escolha uma data e hora futuras.")

    Salon.query.filter_by(id=salon.id).with_for_update().one()
    query = Booking.query.filter(
        Booking.salon_id == salon.id,
        Booking.appointment_date == appointment_date,
        Booking.status.notin_(["cancelled", "rejected"]),
    )
    if exclude_booking_id is not None:
        query = query.filter(Booking.id != exclude_booking_id)
    for existing in query.all():
        existing_start = datetime.combine(
            appointment_date, existing.appointment_time
        )
        existing_end = existing_start + timedelta(
            minutes=existing.service_duration_minutes
        )
        if slot_start < existing_end and slot_end > existing_start:
            errors.append("Este horário já está ocupado por outra marcação.")
            break

    return errors
