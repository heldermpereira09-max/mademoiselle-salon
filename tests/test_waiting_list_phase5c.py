from datetime import datetime, time, timedelta

from salon.app import db
from salon.models.models import (
    AdminAuditLog, AdminUser, Salon, SalonSchedulePeriod, Service,
    ServiceCategory, StaffMember, StaffSalonAssignment, StaffSchedulePeriod,
    StaffServiceAssignment, WaitingListOffer,
)
from salon.waiting_list_notifications import notify_waiting_list_offer
from salon.waiting_list_service import create_entry, create_offer
from salon.whatsapp_service import WhatsAppResult


def data(app):
    salon = Salon(name="Notificações", slug="notificacoes")
    category = ServiceCategory(salon=salon, name_pt="Facial", name_en="Facial")
    service = Service(category=category, name_pt="Limpeza", name_en="Clean", price=40, duration_minutes=60)
    staff = StaffMember(name="Ana")
    db.session.add_all([salon, category, service, staff]); db.session.flush()
    for weekday in range(7):
        db.session.add(SalonSchedulePeriod(salon=salon, weekday=weekday, start_time=time(9), end_time=time(18), schedule_type="online_booking"))
        db.session.add(StaffSchedulePeriod(staff_member=staff, salon=salon, weekday=weekday, start_time=time(9), end_time=time(18)))
    db.session.add_all([StaffSalonAssignment(staff_member=staff, salon=salon), StaffServiceAssignment(staff_member=staff, service=service)])
    db.session.commit()
    return salon, service, staff


def offer(app, *, language="pt", email="cliente@example.com"):
    salon, service, staff = data(app)
    entry = create_entry(salon=salon, service=service, name="Cliente", phone="912345678",
        email=email, language=language, contact_consent=True)
    start = (datetime.now() + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
    return create_offer(entry, salon=salon, staff=staff, start=start)


def enable(app):
    app.config.update(WAITING_LIST_NOTIFICATIONS_ENABLED=True,
        WAITING_LIST_WHATSAPP_ENABLED=True, WAITING_LIST_EMAIL_FALLBACK=True,
        WAITING_LIST_NOTIFICATION_RETRY_LIMIT=3)


def test_whatsapp_success_is_persisted_and_prevents_email(app, monkeypatch):
    enable(app)
    with app.app_context():
        item, token = offer(app)
        monkeypatch.setattr("salon.waiting_list_notifications.send_waiting_list_offer_whatsapp",
            lambda *a: WhatsAppResult.success(200, "message"))
        email = []
        monkeypatch.setattr("salon.waiting_list_notifications.send_waiting_list_offer_email",
            lambda **k: email.append(k) or True)
        result = notify_waiting_list_offer(item, token)
        assert result.whatsapp_sent and not result.email_sent and not email
        assert item.whatsapp_sent_at and item.notification_attempts == 1


def test_email_is_only_fallback_and_language_is_preserved(app, monkeypatch):
    enable(app)
    with app.app_context():
        item, token = offer(app, language="en")
        monkeypatch.setattr("salon.waiting_list_notifications.send_waiting_list_offer_whatsapp",
            lambda *a: WhatsAppResult.failure("offline"))
        payloads = []
        monkeypatch.setattr("salon.waiting_list_notifications.send_waiting_list_offer_email",
            lambda **kwargs: payloads.append(kwargs) or True)
        result = notify_waiting_list_offer(item, token)
        assert result.email_sent and item.notification_status == "email_fallback_sent"
        assert payloads[0]["language"] == "en"


def test_no_consent_skips_all_channels_and_audits(app, monkeypatch):
    enable(app)
    with app.app_context():
        item, token = offer(app)
        item.entry.contact_consent = False; db.session.commit()
        result = notify_waiting_list_offer(item, token)
        assert result.status == "no_consent" and result.ignored
        assert AdminAuditLog.query.filter_by(action="waiting_list_notification_no_consent").count() == 1


def test_notification_is_idempotent(app, monkeypatch):
    enable(app)
    with app.app_context():
        item, token = offer(app)
        calls = []
        monkeypatch.setattr("salon.waiting_list_notifications.send_waiting_list_offer_whatsapp",
            lambda *a: calls.append(1) or WhatsAppResult.success(200))
        notify_waiting_list_offer(item, token)
        second = notify_waiting_list_offer(item, token)
        assert len(calls) == 1 and second.ignored and item.notification_attempts == 1


def test_failure_is_recorded_without_cancelling_offer(app, monkeypatch):
    enable(app)
    with app.app_context():
        item, token = offer(app, email="")
        monkeypatch.setattr("salon.waiting_list_notifications.send_waiting_list_offer_whatsapp",
            lambda *a: WhatsAppResult.failure("falhou"))
        result = notify_waiting_list_offer(item, token)
        assert result.failed and item.status == "pending"
        assert item.last_notification_error and item.notification_status == "failed"


def test_safe_configuration_defaults(app):
    assert app.config["WAITING_LIST_NOTIFICATIONS_ENABLED"] is False
    assert app.config["WAITING_LIST_WHATSAPP_ENABLED"] is False
    assert app.config["WAITING_LIST_EMAIL_FALLBACK"] is True
    assert app.config["WAITING_LIST_NOTIFICATION_RETRY_LIMIT"] == 3


def test_admin_and_calendar_show_notification_status(app, client, monkeypatch):
    enable(app)
    with app.app_context():
        item, token = offer(app)
        monkeypatch.setattr("salon.waiting_list_notifications.send_waiting_list_offer_whatsapp",
            lambda *a: WhatsAppResult.success(200))
        notify_waiting_list_offer(item, token)
        admin = AdminUser(name="Admin", email="admin@x.pt", role="superadmin", password_hash="x")
        db.session.add(admin); db.session.commit()
        admin_id, selected = admin.id, item.starts_at.date()
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    assert "WhatsApp enviado" in client.get("/admin/waiting-list").get_data(as_text=True)
    calendar = client.get(f"/admin/calendar?view=day&date={selected.isoformat()}").get_data(as_text=True)
    assert "Oferta enviada" in calendar and "A aguardar resposta" in calendar


def test_notification_columns_are_available(app):
    with app.app_context():
        columns = {column.name for column in WaitingListOffer.__table__.columns}
        assert {"whatsapp_sent_at", "email_sent_at", "notification_attempts",
                "last_notification_error", "notification_status"} <= columns
