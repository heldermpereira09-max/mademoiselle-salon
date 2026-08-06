"""Idempotent final notification for waiting-list entries that found no slot."""
from datetime import datetime

from flask import current_app

from .app import db
from .graph import send_waiting_list_expired_email
from .waiting_list_service import add_history
from .whatsapp_service import send_waiting_list_expired_whatsapp


def notify_expired_entry(entry):
    if entry.expiry_notification_attempted_at:
        return entry.expiry_notification_status
    entry.expiry_notification_attempted_at = datetime.utcnow()
    entry.expiry_notification_status = "pending"
    db.session.commit()  # Claims the one permitted attempt before external I/O.
    channel = None
    error = None
    try:
        allowed = set((entry.contact_channel or "").split(","))
        if entry.contact_channel == "both":
            allowed = {"whatsapp", "email"}
        sent = False
        if "whatsapp" in allowed and current_app.config.get("WAITING_LIST_NOTIFICATIONS_ENABLED", False):
            channel = "whatsapp"
            result = send_waiting_list_expired_whatsapp(entry)
            sent = bool(result.sent)
            error = result.error
        if not sent and "email" in allowed and entry.client_email and current_app.config.get("WAITING_LIST_EMAIL_FALLBACK", True):
            channel = "email"
            email_result = send_waiting_list_expired_email(recipient=entry.client_email,
                language=entry.language, client_name=entry.client_name)
            sent = bool(email_result)
            if getattr(email_result, "status", None) == "ignorado — endereço de teste":
                entry.expiry_notification_status = email_result.status
                error = email_result.error
        entry.expiry_notification_channel = channel
        if entry.expiry_notification_status != "ignorado — endereço de teste":
            entry.expiry_notification_status = "sent" if sent else "not_deliverable"
        entry.expiry_notification_error = None if sent else (error or "No authorised channel was deliverable.")[:500]
    except Exception as exc:  # Expiration remains committed even when delivery fails.
        entry.expiry_notification_status = "failed"
        entry.expiry_notification_error = str(exc)[:500]
    add_history(entry, "expiry_notified", details={"channel": channel,
        "status": entry.expiry_notification_status, "error": entry.expiry_notification_error})
    db.session.commit()
    return entry.expiry_notification_status
