import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from flask import current_app

from .app import db
from .customer_service import refresh_customer_booking_metrics
from .graph import GraphError, delete_calendar_event, send_booking_cancellation_email
from .models.models import AdminAuditLog, Booking
from .waiting_list_operations import safe_process_released_slot, slot_from_booking
from .whatsapp_service import (
    WhatsAppResult,
    send_booking_cancellation_whatsapp,
    send_whatsapp_with_email_fallback,
)
from .time_utils import utc_now


@dataclass(frozen=True)
class CancellationResult:
    booking: Booking
    waiting_list_result: dict
    notification_status: str


def audit(action, result="success", booking=None, ip=None, details=None):
    db.session.add(AdminAuditLog(
        action=action, result=result, object_type="booking_cancellation",
        object_id=str(booking.id) if booking else None, ip_address=ip,
        new_values_json=json.dumps(details, default=str, ensure_ascii=False) if details else None,
    ))


def create_cancellation_token(booking, *, renew=False, raw_token=None):
    if booking.cancellation_token_hash and not renew and booking.cancellation_token_used_at is None:
        return None
    raw = raw_token or secrets.token_urlsafe(48)
    booking.cancellation_token_hash = hashlib.sha256(raw.encode()).hexdigest()
    booking.cancellation_token_expires_at = datetime.utcnow() + timedelta(
        hours=current_app.config.get("BOOKING_CANCEL_TOKEN_TTL_HOURS", 168))
    booking.cancellation_token_used_at = None
    audit("booking_cancellation_token_created", booking=booking)
    db.session.commit()
    return raw


def cancellation_url(token):
    base = current_app.config.get("BOOKING_CANCEL_PUBLIC_BASE_URL", "").rstrip("/")
    return f"{base}/booking/cancel/{token}" if base else f"/booking/cancel/{token}"


def find_booking_by_token(token):
    if not token or len(token) < 40:
        return None
    return Booking.query.filter_by(
        cancellation_token_hash=hashlib.sha256(token.encode()).hexdigest()).first()


def token_state(booking, now=None):
    now = now or datetime.utcnow()
    if booking is None:
        return "invalid"
    if booking.cancellation_token_used_at or booking.status == "cancelled":
        return "used"
    if not booking.cancellation_token_expires_at or booking.cancellation_token_expires_at <= now:
        return "expired"
    if booking.appointment_datetime <= now or booking.status in ("rejected", "completed"):
        return "inactive"
    return "valid"


def rate_limit_parts(value):
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(minute|hour)\s*", str(value or ""))
    return (int(match.group(1)), timedelta(minutes=1) if match and match.group(2) == "minute" else timedelta(hours=1)) if match else (10, timedelta(minutes=1))


def rate_limited(ip):
    limit, window = rate_limit_parts(current_app.config.get("BOOKING_CANCEL_RATE_LIMIT"))
    if not ip:
        return False
    return AdminAuditLog.query.filter(
        AdminAuditLog.object_type == "booking_cancellation",
        AdminAuditLog.ip_address == ip,
        AdminAuditLog.created_at >= datetime.utcnow() - window,
        AdminAuditLog.action.in_(("booking_cancellation_viewed", "booking_cancellation_attempt", "booking_cancellation_invalid")),
    ).count() >= limit


def notify_booking_cancellation(booking, *, manual=False):
    if manual and booking.cancellation_notification_status in ("whatsapp_sent", "email_fallback_sent"):
        return booking.cancellation_notification_status
    language = booking.customer.preferred_language if booking.customer and booking.customer.preferred_language in ("pt", "en") else "pt"
    consents = {item.consent_type: item.granted for item in (booking.customer.consent_history if booking.customer else [])}
    whatsapp_allowed = consents.get("whatsapp") is not False
    email_allowed = consents.get("email") is not False
    email_sender = None
    if booking.client_email and email_allowed:
        email_sender = lambda: send_booking_cancellation_email(
            recipient=booking.client_email, language=language, client_name=booking.client_name,
            salon_name=booking.salon.name, service_name=booking.service.name(language),
            appointment=booking.appointment_datetime)
    booking.cancellation_notification_attempted_at = utc_now()
    audit("booking_cancellation_notification_resent" if manual else "booking_cancellation_notification_attempted",
          booking=booking, details={"whatsapp_allowed": whatsapp_allowed, "email_available": bool(email_sender)})
    notification = send_whatsapp_with_email_fallback(
        (lambda: send_booking_cancellation_whatsapp(booking)) if whatsapp_allowed
        else (lambda: WhatsAppResult.ignored("Sem consentimento WhatsApp")),
        email_sender, context="cancelamento de marcação")
    if notification.email_attempted:
        audit("booking_cancellation_email_attempted", booking=booking, details={"fallback": True})
        audit("booking_cancellation_email_sent" if notification.email_sent else "booking_cancellation_email_failed",
              result="success" if notification.email_sent else "failed", booking=booking,
              details={"fallback": True})
    if notification.whatsapp.sent:
        booking.cancellation_notification_status = "whatsapp_sent"
        booking.cancellation_notification_channel = "whatsapp"
        booking.cancellation_notification_fallback = False
    elif notification.email_sent:
        booking.cancellation_notification_status = "email_fallback_sent"
        booking.cancellation_notification_channel = "email"
        booking.cancellation_notification_fallback = True
    else:
        booking.cancellation_notification_status = (
            notification.email_status if notification.email_status == "ignorado — endereço de teste"
            else "no_consent" if not whatsapp_allowed and not email_allowed
            else "missing_email" if not booking.client_email else "failed")
        booking.cancellation_notification_channel = None
        booking.cancellation_notification_fallback = bool(notification.email_attempted)
    errors = ([notification.whatsapp.error] if notification.whatsapp.error else [])
    if notification.email_attempted and not notification.email_sent:
        errors.append(notification.email_error or "Falha no email de fallback.")
    booking.cancellation_notification_error = "; ".join(errors)[:255] or None
    audit("booking_cancellation_notification", result="success" if booking.cancellation_notification_channel else "failed",
          booking=booking, details={"status": booking.cancellation_notification_status,
                                   "channel": booking.cancellation_notification_channel,
                                   "fallback": booking.cancellation_notification_fallback,
                                   "error": booking.cancellation_notification_error})
    db.session.commit()
    return booking.cancellation_notification_status


def cancel_booking(booking, *, origin, reason=None, administrator=None, ip=None, user_agent=None):
    if booking.status in ("cancelled", "rejected"):
        return CancellationResult(booking, {}, booking.cancellation_notification_status or "not_attempted")
    audit("booking_cancellation_started", booking=booking, ip=ip,
          details={"origin": origin, "administrator_id": administrator.id if administrator else None})
    db.session.commit()
    slot = slot_from_booking(booking, origin=f"{origin}_cancellation",
                             reference=f"booking:{booking.id}:{origin}")
    booking.cancellation_outlook_attempted_at = utc_now()
    try:
        if booking.outlook_event_id:
            delete_calendar_event(booking.outlook_event_id)
            booking.cancellation_outlook_status = "removed"
        else:
            booking.cancellation_outlook_status = "no_event"
        booking.cancellation_outlook_error = None
        audit("booking_cancellation_outlook_succeeded", booking=booking,
              details={"status": booking.cancellation_outlook_status})
        db.session.commit()
    except GraphError as error:
        db.session.rollback()
        booking = db.session.get(Booking, booking.id)
        booking.cancellation_outlook_attempted_at = utc_now()
        booking.cancellation_outlook_status = "failed"
        booking.cancellation_outlook_error = str(error)[:255]
        audit("booking_cancellation_outlook_failed", result="failed", booking=booking,
              details={"error": booking.cancellation_outlook_error})
        db.session.commit()
    now = utc_now()
    booking.status = "cancelled"
    booking.cancelled_at = now
    booking.cancellation_reason = (reason or ("Cancelado pelo cliente" if origin == "client" else "Cancelado administrativamente"))[:150]
    booking.cancelled_by = origin
    booking.cancellation_ip = ip
    booking.cancellation_user_agent = (user_agent or "")[:255] or None
    if origin == "client":
        booking.cancellation_token_used_at = now
    refresh_customer_booking_metrics(booking.customer)
    audit("booking_cancelled", booking=booking, ip=ip, details={"origin": origin})
    db.session.commit()
    waitlist = safe_process_released_slot(slot, administrator=administrator)
    audit("booking_cancellation_waiting_list", booking=booking, ip=ip,
          details={"compatible": waitlist.get("compatible_count", 0), "offer": bool(waitlist.get("offer"))})
    db.session.commit()
    status = notify_booking_cancellation(booking)
    return CancellationResult(booking, waitlist, status)


def cancel_booking_by_token(token, *, ip=None, user_agent=None):
    booking = find_booking_by_token(token)
    state = token_state(booking)
    audit("booking_cancellation_attempt", "success" if state == "valid" else "denied", booking, ip, {"state": state})
    db.session.commit()
    if state != "valid":
        raise ValueError(state)
    return cancel_booking(booking, origin="client", ip=ip, user_agent=user_agent)
