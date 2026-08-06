from datetime import timedelta

from .models.models import Booking


def booking_conflicts_for_block(*, salon_id, starts_at, ends_at, staff_member_id=None):
    """Use local booking snapshots to find overlaps with a half-open block."""
    query = Booking.query.filter(
        Booking.salon_id == salon_id,
        Booking.status != "cancelled",
        Booking.appointment_date.between(
            starts_at.date() - timedelta(days=1), ends_at.date()
        ),
    )
    if staff_member_id is not None:
        query = query.filter(Booking.staff_member_id == staff_member_id)
    conflicts = []
    for booking in query.order_by(Booking.appointment_date, Booking.appointment_time, Booking.id):
        booking_start = booking.appointment_datetime
        booking_end = booking_start + timedelta(
            minutes=booking.service_duration_minutes or booking.service.duration_minutes
        )
        if booking_start < ends_at and booking_end > starts_at:
            conflicts.append(booking)
    return conflicts
