import hashlib
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from salon.app import db
from salon.communication_preferences import (
    PREFERENCE_TEXT_VERSION, create_preference_token, preference_url,
)
from salon.consent_service import consent_authorized, current_consents, record_consent
from salon.graph import send_confirmation_email
from salon.models.models import (
    AdminAuditLog, AdminUser, CommunicationPreferenceToken, Customer,
    CustomerConsent, Salon,
)
from salon.whatsapp_service import send_booking_confirmation_whatsapp


def _customer(*, email="cliente@example.com", language="pt"):
    salon = Salon(name="Lagos", slug="lagos")
    customer = Customer(
        name="Cliente Preferências", phone="912345678",
        phone_normalized="+351912345678", email=email,
        preferred_language=language,
    )
    db.session.add_all([salon, customer]); db.session.commit()
    return salon, customer


def test_token_is_random_hashed_has_no_ids_and_is_reusable(app):
    with app.test_request_context("/", base_url="https://example.test"):
        salon, customer = _customer()
        raw = create_preference_token(customer)
        stored = CommunicationPreferenceToken.query.one()
        assert "customer_id" not in raw and "booking_id" not in raw
        assert raw not in (str(customer.id), str(salon.id))
        assert stored.token_hash == hashlib.sha256(raw.encode()).hexdigest()
        assert raw not in stored.token_hash
        assert 29 <= (stored.expires_at - datetime.utcnow()).days <= 30
        url = preference_url(raw)
        assert url.startswith("https://") and raw in url


def test_preferences_page_pt_en_and_channels_follow_customer_data(app, client):
    with app.test_request_context("/"):
        _, customer = _customer(language="pt")
        token = create_preference_token(customer)
    html = client.get(f"/communication-preferences/{token}").get_data(as_text=True)
    assert "Novidades e promoções" in html and "Aceito receber por WhatsApp" in html
    assert "Aceito receber por email" in html
    with app.app_context():
        customer = Customer.query.one(); customer.preferred_language = "en"; customer.email = None; db.session.commit()
    html = client.get(f"/communication-preferences/{token}").get_data(as_text=True)
    assert "News and promotions" in html and "Save preferences" in html
    assert "by email" not in html and "by WhatsApp" in html


def test_accept_both_refuse_and_withdraw_preserve_full_history(app, client):
    with app.test_request_context("/"):
        _, customer = _customer()
        token = create_preference_token(customer); customer_id = customer.id
    endpoint = f"/communication-preferences/{token}"
    assert client.post(endpoint, data={"marketing_whatsapp":"yes", "marketing_email":"yes"}).status_code == 200
    assert client.post(endpoint, data={}).status_code == 200
    with app.app_context():
        customer = db.session.get(Customer, customer_id)
        whatsapp = [x for x in customer.consent_history if x.consent_type == "marketing_whatsapp"]
        email = [x for x in customer.consent_history if x.consent_type == "marketing_email"]
        assert [x.status for x in whatsapp] == ["granted", "withdrawn"]
        assert [x.status for x in email] == ["granted", "withdrawn"]
        assert all(x.source == "public_confirmation_link" for x in whatsapp + email)
        assert all(x.text_version == PREFERENCE_TEXT_VERSION for x in whatsapp + email)
        assert all(x.ip_address and x.user_agent for x in whatsapp + email)
        assert CommunicationPreferenceToken.query.one().last_used_at is not None


def test_accept_each_channel_independently(app, client):
    with app.test_request_context("/"):
        _, customer = _customer(); token = create_preference_token(customer); customer_id = customer.id
    client.post(f"/communication-preferences/{token}", data={"marketing_email":"yes"})
    with app.app_context():
        consents = current_consents(db.session.get(Customer, customer_id))
        assert consents["marketing_email"].status == "granted"
        assert consents["marketing_whatsapp"].status == "denied"


def test_expiry_and_rate_limiting(app, client, monkeypatch):
    with app.test_request_context("/"):
        _, customer = _customer(); token = create_preference_token(customer)
        stored = CommunicationPreferenceToken.query.one(); stored.expires_at = datetime.utcnow() - timedelta(seconds=1); db.session.commit()
    assert client.get(f"/communication-preferences/{token}").status_code == 410
    with app.test_request_context("/"):
        stored = CommunicationPreferenceToken.query.one(); stored.expires_at = datetime.utcnow() + timedelta(days=1); stored.rate_request_count = 0; stored.rate_window_started_at = None; db.session.commit()
    monkeypatch.setenv("COMMUNICATION_PREFERENCES_RATE_LIMIT", "1")
    assert client.get(f"/communication-preferences/{token}").status_code == 200
    assert client.get(f"/communication-preferences/{token}").status_code == 429


def test_confirmation_email_contains_optional_secure_link(app):
    with app.app_context(), patch("salon.graph._send_html_email", return_value=True) as sender:
        send_confirmation_email(
            recipient="cliente@example.com", language="pt", client_name="Cliente",
            salon_name="Lagos", salon_address="Rua", salon_phone="123",
            service_name="Serviço", appointment_date=datetime(2026, 8, 5).date(),
            appointment_time=datetime(2026, 8, 5, 10).time(), duration_minutes=30,
            price=20, communication_preferences_url="https://example.test/communication-preferences/random-token-without-ids",
        )
    body = sender.call_args.args[2]
    assert "Pretende receber novidades e promoções?" in body
    assert "Escolher preferências" in body


def test_whatsapp_supported_template_receives_preferences_url(app, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_BOOKING_CONFIRMATION_WITH_PREFERENCES_TEMPLATE_PT", "confirmation_preferences_pt")
    booking = SimpleNamespace(
        customer=SimpleNamespace(preferred_language="pt"),
        salon=SimpleNamespace(name="Lagos"),
        service=SimpleNamespace(name=lambda language: "Serviço"),
        client_name="Cliente", client_phone="912345678",
        appointment_date=datetime(2026, 8, 5).date(),
        appointment_time=datetime(2026, 8, 5, 10).time(),
        public_communication_preferences_url="https://example.test/communication-preferences/random",
    )
    with app.app_context(), patch("salon.whatsapp_service.send_template_message") as sender:
        send_booking_confirmation_whatsapp(booking)
    assert sender.call_args.kwargs["body_parameters"][-1] == booking.public_communication_preferences_url


def test_marketing_defaults_undecided_and_is_blocked_while_operational_remains(app):
    with app.app_context():
        _, customer = _customer()
        assert current_consents(customer)["marketing_whatsapp"] is None
        assert consent_authorized(customer, "marketing_whatsapp") is False
        assert consent_authorized(customer, "marketing_email") is False
        assert consent_authorized(customer, "whatsapp") is True


def test_admin_cannot_grant_marketing_but_can_withdraw_with_audit(app, client):
    with app.app_context():
        _, customer = _customer()
        record_consent(customer, "marketing_email", True, "public_confirmation_link", PREFERENCE_TEXT_VERSION)
        admin = AdminUser(name="Daniela", email="daniela@example.com", role="superadmin"); admin.set_password("password")
        db.session.add(admin); db.session.commit(); customer_id, admin_id = customer.id, admin.id
    with client.session_transaction() as session: session["admin_user_id"] = admin_id
    url = f"/admin/customers/{customer_id}/consents"
    assert client.post(url, data={"consent_type":"marketing_whatsapp", "granted":"yes"}).status_code == 403
    assert client.post(url, data={"consent_type":"marketing_email", "granted":"no", "reason":"Pedido documentado"}).status_code == 302
    with app.app_context():
        latest = current_consents(db.session.get(Customer, customer_id))["marketing_email"]
        assert latest.status == "withdrawn" and latest.reason == "Pedido documentado"
        assert AdminAuditLog.query.filter_by(action="customer_consent_changed").count() == 1
