from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib

from flask import current_app

from .app import db
from .customer_service import normalize_phone, record_customer_booking, resolve_customer
from .graph import GraphError, create_calendar_event, send_confirmation_email
from .models.models import Booking, BookingResource, ServiceResource
from .consent_policy import apply_booking_consents
from .staff_availability import select_resources, staff_service_duration
from .whatsapp_service import (
    NotificationResult,
    send_booking_confirmation_whatsapp,
    send_whatsapp_with_email_fallback,
)


@dataclass(frozen=True)
class BookingCreationResult:
    booking: Booking
    outlook_synced: bool
    notification: NotificationResult | None = None
    cancellation_token: str | None = None


def create_booking(
    *,
    salon,
    service,
    client_name,
    client_phone,
    client_email,
    language,
    appointment_date,
    appointment_time,
    notes="",
    customer=None,
    staff_member=None,
    resource_ids=None,
    ignore_salon_blocks=False,
    consent_choices=None,
    consent_source="website",
    consent_administrator=None,
    operational_channels=None,
    phone_country="PT",
    submission_token=None,
    booking_source="website",
):
    client_phone = normalize_phone(client_phone, phone_country)
    if customer is None:
        customer = resolve_customer(
            name=client_name,
            email=client_email,
            phone=client_phone,
            language=language,
        )
    db.session.add(customer)
    if consent_choices is not None:
        apply_booking_consents(customer, consent_choices, source=consent_source, administrator=consent_administrator)

    booking = Booking(
        salon=salon,
        customer=customer,
        client_name=client_name,
        client_email=client_email or None,
        client_phone=client_phone,
        submission_token_hash=hashlib.sha256(submission_token.encode()).hexdigest() if submission_token else None,
        booking_source=booking_source,
        service=service,
        service_price=service.price,
        service_duration_minutes=staff_service_duration(staff_member, service) if staff_member else service.duration_minutes,
        staff_member=staff_member,
        appointment_date=appointment_date,
        appointment_time=appointment_time,
        notes=notes,
        status="pending",
        outlook_sync_status="pending_sync",
        admin_notification_status="pending" if booking_source == "website" else "skipped",
        admin_notification_error=None if booking_source == "website" else "Não aplicável à criação administrativa.",
    )
    record_customer_booking(customer, booking)
    db.session.add(booking)
    if staff_member:
        selected_resources, _ = select_resources(staff_member, salon, service, datetime.combine(appointment_date, appointment_time), booking.service_duration_minutes, resource_ids, ignore_salon_blocks=ignore_salon_blocks)
        for resource in selected_resources: booking.resources.append(BookingResource(resource_id=resource.id))
    else:
        for requirement in ServiceResource.query.filter_by(service_id=service.id).all(): booking.resources.append(BookingResource(resource_id=requirement.resource_id))
    db.session.commit()
    from .booking_cancellation import cancellation_url, create_cancellation_token
    from .communication_preferences import create_preference_token, preference_url
    cancellation_token = create_cancellation_token(booking, raw_token=submission_token)
    if current_app.config.get("BOOKING_CANCEL_ENABLED", False):
        booking.public_cancellation_url = cancellation_url(cancellation_token)
    preference_token = create_preference_token(booking.customer)
    booking.public_communication_preferences_url = preference_url(preference_token)

    start_datetime = datetime.combine(appointment_date, appointment_time)
    end_datetime = start_datetime + timedelta(
        minutes=booking.service_duration_minutes
    )
    outlook_synced=False
    try:
        booking.outlook_sync_attempted_at = datetime.utcnow()
        booking.outlook_event_id = create_calendar_event(
            salon_name=salon.name,
            salon_address=salon.address,
            service_name=service.name_pt,
            client_name=client_name,
            client_phone=client_phone,
            client_email=client_email,
            notes=notes,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
        )
        booking.status = "confirmed"
        booking.outlook_sync_status = "synced"
        booking.outlook_sync_error = None
        db.session.commit()
        outlook_synced=True
    except GraphError as error:
        current_app.logger.exception(
            "Marcação %s guardada, mas a criação do evento Outlook falhou",
            booking.id,
        )
        booking.status = "confirmed"
        booking.outlook_sync_status = "failed_sync"
        booking.outlook_sync_error = str(error)[:500]
        db.session.commit()

    channels = operational_channels or {"whatsapp": True, "email": bool(client_email)}
    email_sender = None
    if client_email and channels.get("email"):
        email_sender = lambda: send_confirmation_email(
            recipient=client_email,
            language=language,
            client_name=client_name,
            salon_name=salon.name,
            salon_address=salon.address or "",
            salon_phone=salon.phone or "",
            service_name=service.name(language),
            appointment_date=appointment_date,
            appointment_time=appointment_time,
            duration_minutes=booking.service_duration_minutes,
            price=float(booking.service_price),
            cancellation_url=getattr(booking, "public_cancellation_url", None),
            communication_preferences_url=getattr(booking, "public_communication_preferences_url", None),
        )

    notification = send_whatsapp_with_email_fallback(
        (lambda: send_booking_confirmation_whatsapp(booking)) if channels.get("whatsapp") else None,
        email_sender,
        context=f"confirmação da marcação {booking.id}",
    )
    return BookingCreationResult(
        booking,
        outlook_synced=outlook_synced,
        notification=notification,
        cancellation_token=cancellation_token,
    )
