import json
from dataclasses import dataclass
from datetime import datetime

from flask import current_app

from .app import db
from .consent_service import current_consents
from .graph import send_waiting_list_offer_email
from .models.models import AdminAuditLog
from .whatsapp_service import (
    WhatsAppResult, normalize_whatsapp_number,
    send_waiting_list_offer_whatsapp, send_whatsapp_with_email_fallback,
)


@dataclass(frozen=True)
class WaitingListNotificationResult:
    status: str
    whatsapp_sent: bool = False
    email_sent: bool = False
    ignored: bool = False
    failed: bool = False


def _audit(offer, action, result="success", details=None):
    db.session.add(AdminAuditLog(
        action=action, result=result, object_type="waiting_list_offer",
        object_id=str(offer.id),
        new_values_json=json.dumps(details, default=str, ensure_ascii=False) if details else None,
    ))


def _channel_allowed(entry, channel):
    if not entry.contact_consent:
        return False
    consent = current_consents(entry.customer).get(channel) if entry.customer else None
    return consent is None or bool(consent.granted)


def _accept_url(token):
    base = current_app.config.get("WAITING_LIST_PUBLIC_BASE_URL", "").rstrip("/")
    return f"{base}/waiting-list/accept/{token}" if base else f"/waiting-list/accept/{token}"


def notify_waiting_list_offer(offer, token):
    if offer.status != "pending":
        return WaitingListNotificationResult("inactive", ignored=True)
    if offer.whatsapp_sent_at or offer.email_sent_at:
        return WaitingListNotificationResult(
            offer.notification_status,
            whatsapp_sent=bool(offer.whatsapp_sent_at),
            email_sent=bool(offer.email_sent_at),
            ignored=True,
        )
    if not current_app.config.get("WAITING_LIST_NOTIFICATIONS_ENABLED", False):
        offer.notification_status = "notifications_disabled"
        db.session.commit()
        return WaitingListNotificationResult("notifications_disabled", ignored=True)
    retry_limit = max(1, int(current_app.config.get("WAITING_LIST_NOTIFICATION_RETRY_LIMIT", 3)))
    if offer.notification_attempts >= retry_limit:
        return WaitingListNotificationResult("retry_limit", ignored=True, failed=True)

    offer.notification_attempts += 1
    offer.last_notification_attempt_at = datetime.utcnow()
    offer.last_notification_error = None
    entry = offer.entry
    if not entry.contact_consent:
        offer.notification_status = "no_consent"
        _audit(offer, "waiting_list_notification_no_consent", "ignored")
        db.session.commit()
        return WaitingListNotificationResult("no_consent", ignored=True)

    language = entry.language if entry.language in ("pt", "en") else "pt"
    accept_url = _accept_url(token)
    preference = (entry.customer.preferred_contact or "").upper() if entry.customer else ""
    whatsapp_allowed = (
        preference != "EMAIL"
        and _channel_allowed(entry, "whatsapp")
        and normalize_whatsapp_number(entry.client_phone) is not None
        and current_app.config.get("WAITING_LIST_WHATSAPP_ENABLED", False)
    )
    email_allowed = (
        preference != "WHATSAPP"
        and _channel_allowed(entry, "email")
        and bool(entry.client_email)
        and current_app.config.get("WAITING_LIST_EMAIL_FALLBACK", True)
    )

    def whatsapp_sender():
        _audit(offer, "waiting_list_whatsapp_attempt")
        if not whatsapp_allowed:
            return WhatsAppResult.disabled()
        result = send_waiting_list_offer_whatsapp(offer, accept_url)
        _audit(offer, "waiting_list_whatsapp_success" if result.sent else "waiting_list_whatsapp_failure",
               "success" if result.sent else "failed", {"status": result.status, "error": result.error})
        return result

    def email_sender():
        _audit(offer, "waiting_list_email_fallback")
        sent = send_waiting_list_offer_email(
            recipient=entry.client_email, language=language,
            client_name=entry.client_name, salon_name=offer.salon.name,
            service_name=entry.service.name(language), starts_at=offer.starts_at,
            expires_at=offer.expires_at, accept_url=accept_url,
        )
        _audit(offer, "waiting_list_email_success" if sent else "waiting_list_email_failure",
               "success" if sent else "failed")
        return sent

    try:
        result = send_whatsapp_with_email_fallback(
            whatsapp_sender, email_sender if email_allowed else None,
            context=f"oferta da lista de espera {offer.id}",
        )
        if result.whatsapp.sent:
            offer.whatsapp_sent_at = datetime.utcnow()
            offer.notification_status = "whatsapp_sent"
        elif result.email_sent:
            offer.email_sent_at = datetime.utcnow()
            offer.notification_status = "email_fallback_sent"
        else:
            if result.email_status == "ignorado — endereço de teste":
                offer.notification_status = result.email_status
            errors = [result.whatsapp.error] if result.whatsapp.error else []
            if result.email_error:
                errors.append(result.email_error)
            offer.last_notification_error = "; ".join(errors)[:500] or "Nenhum canal disponível."
            if result.email_status != "ignorado — endereço de teste":
                offer.notification_status = "failed" if not result.whatsapp.skipped else "not_deliverable"
        db.session.commit()
    except Exception as error:
        db.session.rollback()
        offer = db.session.get(type(offer), offer.id)
        offer.notification_attempts += 1
        offer.last_notification_attempt_at = datetime.utcnow()
        offer.last_notification_error = str(error)[:500]
        offer.notification_status = "failed"
        _audit(offer, "waiting_list_notification_error", "failed", {"error": str(error)[:200]})
        db.session.commit()
        return WaitingListNotificationResult("failed", failed=True)

    return WaitingListNotificationResult(
        offer.notification_status,
        whatsapp_sent=bool(offer.whatsapp_sent_at),
        email_sent=bool(offer.email_sent_at),
        failed=offer.notification_status in ("failed", "not_deliverable"),
    )
