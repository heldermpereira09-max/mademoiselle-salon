from datetime import datetime
from .app import db
from .models.models import CustomerConsent

CONSENT_TYPES = ("whatsapp", "email", "marketing_whatsapp", "marketing_email", "review", "sms", "marketing")


def current_consents(customer):
    result = {key: None for key in CONSENT_TYPES}
    for item in customer.consent_history:
        result[item.consent_type] = item
    return result


def consent_authorized(customer, consent_type, *, legacy_default=True):
    if not customer:
        return legacy_default
    item=current_consents(customer).get(consent_type)
    if consent_type.startswith("marketing"):
        legacy_default = False
    return bool(item.granted and item.status not in ("denied", "withdrawn")) if item is not None else legacy_default


def record_consent(customer, consent_type, granted, source, text_version, administrator=None,
                   *, status=None, ip_address=None, user_agent=None, reason=None):
    if consent_type not in CONSENT_TYPES:
        raise ValueError("Unsupported consent type")
    previous = current_consents(customer).get(consent_type)
    if previous and previous.granted and not granted and previous.withdrawn_at is None:
        previous.withdrawn_at = datetime.utcnow()
    if status is None:
        status = "granted" if granted else ("withdrawn" if previous and previous.granted else "denied")
    entry = CustomerConsent(customer=customer, consent_type=consent_type, granted=bool(granted), source=source, text_version=text_version, recorded_by_admin_id=administrator.id if administrator else None,
                            status=status, ip_address=(ip_address or "")[:45] or None,
                            user_agent=(user_agent or "")[:255] or None, reason=(reason or "")[:255] or None)
    db.session.add(entry)
    if consent_type == "marketing":
        customer.marketing_consent = bool(granted)
    return entry
