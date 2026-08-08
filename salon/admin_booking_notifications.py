import json
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from flask import current_app, has_request_context, request

from .app import db
from .graph import send_admin_new_booking_email
from .models.models import AdminAuditLog
from .whatsapp_service import send_admin_new_booking_whatsapp, send_whatsapp_with_email_fallback


def admin_booking_detail_url(booking):
    base = current_app.config.get("ADMIN_PUBLIC_BASE_URL", "").strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return urljoin(base + "/", f"admin/bookings/{booking.id}")


def _audit(action, result, booking, *, administrator=None, details=None):
    db.session.add(AdminAuditLog(
        admin_user_id=administrator.id if administrator else None,
        role_key=administrator.role if administrator else None,
        ip_address=request.remote_addr if has_request_context() else None,
        user_agent=(request.user_agent.string or "")[:255] if has_request_context() else None,
        action=action, result=result, object_type="booking", object_id=str(booking.id),
        new_values_json=json.dumps(details) if details else None,
    ))


def notify_admin_new_booking(booking, *, administrator=None, manual=False):
    """Notify the configured principal administrator without affecting the booking."""
    if booking.admin_notification_status == "sent":
        return "sent"
    if not current_app.config.get("BOOKING_ADMIN_NOTIFICATIONS_ENABLED", False):
        booking.admin_notification_status = "skipped"
        booking.admin_notification_error = "Notificações internas desativadas."
        _audit("admin_new_booking_notification_skipped", "skipped", booking)
        db.session.commit()
        return "skipped"

    booking.admin_notification_attempts = (booking.admin_notification_attempts or 0) + 1
    booking.admin_notification_attempted_at = datetime.utcnow()
    booking.admin_notification_channel = None
    booking.admin_notification_sent_at = None
    booking.admin_notification_error = None
    if manual:
        _audit("admin_new_booking_notification_manual_retry", "attempted", booking,
               administrator=administrator, details={"attempt": booking.admin_notification_attempts})
    _audit("admin_new_booking_notification_attempt", "attempted", booking,
           administrator=administrator if manual else None,
           details={"attempt": booking.admin_notification_attempts})

    phone = current_app.config.get("BOOKING_ADMIN_NOTIFICATION_PHONE", "").strip()
    email = current_app.config.get("BOOKING_ADMIN_NOTIFICATION_EMAIL", "").strip()
    template = current_app.config.get("WHATSAPP_ADMIN_NEW_BOOKING_TEMPLATE_PT", "").strip()
    detail_url = admin_booking_detail_url(booking)
    if not phone and not email:
        booking.admin_notification_status = "not_configured"
        booking.admin_notification_error = "Destinatários internos não configurados."
    else:
        delivery = send_whatsapp_with_email_fallback(
            lambda: send_admin_new_booking_whatsapp(
                booking, recipient=phone, template_name=template, detail_url=detail_url),
            (lambda: send_admin_new_booking_email(
                recipient=email, booking=booking, detail_url=detail_url)) if email else None,
            context=f"notificação interna da marcação {booking.id}",
        )
        if delivery.whatsapp.sent:
            booking.admin_notification_status = "sent"
            booking.admin_notification_channel = "whatsapp"
        elif delivery.email_sent:
            booking.admin_notification_status = "sent"
            booking.admin_notification_channel = "email"
        else:
            missing = not phone or not template or (not email and delivery.whatsapp.skipped)
            booking.admin_notification_status = "not_configured" if missing else "failed"
            booking.admin_notification_error = (
                delivery.email_error or delivery.whatsapp.error or
                "Não foi possível enviar a notificação interna.")[:500]

    if booking.admin_notification_status == "sent":
        booking.admin_notification_sent_at = datetime.utcnow()
        booking.admin_notification_error = None
        _audit("admin_new_booking_notification_sent", "success", booking,
               administrator=administrator if manual else None,
               details={"channel": booking.admin_notification_channel})
    else:
        _audit("admin_new_booking_notification_failed", booking.admin_notification_status, booking,
               administrator=administrator if manual else None,
               details={"status": booking.admin_notification_status})
    db.session.commit()
    return booking.admin_notification_status


def notify_admin_new_booking_safely(booking, *, administrator=None, manual=False):
    try:
        return notify_admin_new_booking(booking, administrator=administrator, manual=manual)
    except Exception as error:
        current_app.logger.exception("Falha inesperada na notificação interna da marcação %s", booking.id)
        db.session.rollback()
        persisted = db.session.get(type(booking), booking.id)
        if persisted and persisted.admin_notification_status != "sent":
            persisted.admin_notification_attempts = (persisted.admin_notification_attempts or 0) + 1
            persisted.admin_notification_attempted_at = datetime.utcnow()
            persisted.admin_notification_status = "failed"
            persisted.admin_notification_error = str(error)[:500]
            _audit("admin_new_booking_notification_failed", "failed", persisted,
                   administrator=administrator)
            db.session.commit()
        return "failed"
