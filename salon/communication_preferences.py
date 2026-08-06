import hashlib
import os
import secrets
from datetime import datetime, timedelta

from flask import current_app, url_for

from .app import db
from .consent_service import current_consents, record_consent
from .customer_service import normalize_phone
from .models.models import CommunicationPreferenceToken


PREFERENCE_TEXT_VERSION = "marketing-preferences-2026-08-v1"
DEFAULT_TOKEN_DAYS = 30
DEFAULT_RATE_LIMIT = 10


def _token_days():
    try:
        return max(1, int(os.environ.get("COMMUNICATION_PREFERENCES_TOKEN_DAYS", DEFAULT_TOKEN_DAYS)))
    except ValueError:
        return DEFAULT_TOKEN_DAYS


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_preference_token(customer):
    raw = secrets.token_urlsafe(32)
    token = CommunicationPreferenceToken(
        customer=customer,
        token_hash=_token_hash(raw),
        expires_at=datetime.utcnow() + timedelta(days=_token_days()),
    )
    db.session.add(token)
    db.session.commit()
    return raw


def preference_url(raw_token, *, external=True):
    base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if base:
        if not current_app.testing and not base.startswith("https://"):
            raise RuntimeError("PUBLIC_BASE_URL must use HTTPS in production.")
        return f"{base}{url_for('main.communication_preferences', token=raw_token)}"
    try:
        return url_for(
            "main.communication_preferences", token=raw_token,
            _external=external,
            _scheme="https" if external and not current_app.testing else None,
        )
    except RuntimeError:
        if current_app.testing:
            return f"/communication-preferences/{raw_token}"
        raise RuntimeError("PUBLIC_BASE_URL or SERVER_NAME is required to build secure preference links.")


def find_preference_token(raw_token):
    if not raw_token or len(raw_token) < 32:
        return None, "invalid"
    token = CommunicationPreferenceToken.query.filter_by(token_hash=_token_hash(raw_token)).first()
    if token is None:
        return None, "invalid"
    if token.expires_at <= datetime.utcnow():
        return token, "expired"
    return token, "valid"


def consume_rate_limit(token):
    now = datetime.utcnow()
    window = timedelta(hours=1)
    if token.rate_window_started_at is None or token.rate_window_started_at <= now - window:
        token.rate_window_started_at = now
        token.rate_request_count = 0
    token.rate_request_count += 1
    try:
        limit = max(1, int(os.environ.get("COMMUNICATION_PREFERENCES_RATE_LIMIT", DEFAULT_RATE_LIMIT)))
    except ValueError:
        limit = DEFAULT_RATE_LIMIT
    db.session.commit()
    return token.rate_request_count <= limit


def available_channels(customer):
    return {
        "whatsapp": bool(normalize_phone(customer.phone)),
        "email": bool(customer.email and "@" in customer.email and "." in customer.email.rsplit("@", 1)[-1]),
    }


def preference_states(customer):
    existing = current_consents(customer)
    result = {}
    for channel, consent_type in (("whatsapp", "marketing_whatsapp"), ("email", "marketing_email")):
        item = existing.get(consent_type)
        result[channel] = item.status if item and item.status else ("granted" if item and item.granted else "denied" if item else "undecided")
    return result


def save_preferences(token, choices, *, ip_address=None, user_agent=None):
    customer = token.customer
    channels = available_channels(customer)
    before = preference_states(customer)
    for channel, consent_type in (("whatsapp", "marketing_whatsapp"), ("email", "marketing_email")):
        if not channels[channel]:
            continue
        granted = bool(choices.get(channel))
        status = "granted" if granted else ("withdrawn" if before[channel] == "granted" else "denied")
        record_consent(
            customer, consent_type, granted, "public_confirmation_link",
            PREFERENCE_TEXT_VERSION, status=status, ip_address=ip_address,
            user_agent=user_agent,
        )
    token.last_used_at = datetime.utcnow()
    customer.marketing_consent = any(preference_states(customer)[key] == "granted" for key in ("whatsapp", "email"))
    db.session.commit()
    return preference_states(customer)
