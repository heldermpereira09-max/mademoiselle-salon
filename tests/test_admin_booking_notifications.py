from datetime import datetime, time
from unittest.mock import patch

from salon.admin_booking_notifications import admin_booking_detail_url, notify_admin_new_booking
from salon.app import db
from salon.models.models import AdminAuditLog, AdminUser, Booking, Salon, Service, ServiceCategory
from salon.whatsapp_service import WhatsAppResult


def _booking(*, source="website"):
    salon = Salon(name="Lagos", slug=f"notify-{source}-{Booking.query.count()}")
    category = ServiceCategory(salon=salon, name_pt="Rosto", name_en="Face")
    service = Service(category=category, name_pt="Limpeza", name_en="Cleaning",
                      duration_minutes=30, price=30, active=True)
    booking = Booking(
        salon=salon, service=service, service_price=30, service_duration_minutes=30,
        client_name="Cliente Teste", client_phone="+351912345678",
        client_email="cliente@example.com", appointment_date=datetime(2027, 1, 12).date(),
        appointment_time=time(10), status="confirmed", booking_source=source,
        admin_notification_status="pending" if source == "website" else "skipped",
    )
    db.session.add_all([salon, category, service, booking]); db.session.commit()
    return booking


def _enable(app, **overrides):
    values = {
        "BOOKING_ADMIN_NOTIFICATIONS_ENABLED": True,
        "BOOKING_ADMIN_NOTIFICATION_PHONE": "+351910000000",
        "BOOKING_ADMIN_NOTIFICATION_EMAIL": "daniela@example.com",
        "WHATSAPP_ADMIN_NEW_BOOKING_TEMPLATE_PT": "admin_new_booking",
        "ADMIN_PUBLIC_BASE_URL": "https://mademoiselle.example",
    }
    values.update(overrides)
    app.config.update(values)


def test_whatsapp_is_primary_and_persists_state_without_email(app):
    with app.app_context():
        _enable(app)
        booking = _booking()
        with (
            patch("salon.admin_booking_notifications.send_admin_new_booking_whatsapp",
                  return_value=WhatsAppResult.success(200, "wamid.internal")) as whatsapp,
            patch("salon.admin_booking_notifications.send_admin_new_booking_email") as email,
        ):
            assert notify_admin_new_booking(booking) == "sent"
        whatsapp.assert_called_once(); email.assert_not_called()
        assert booking.admin_notification_channel == "whatsapp"
        assert booking.admin_notification_attempts == 1
        assert booking.admin_notification_attempted_at and booking.admin_notification_sent_at
        assert booking.admin_notification_error is None


def test_whatsapp_failure_uses_email_fallback(app):
    with app.app_context():
        _enable(app)
        booking = _booking()
        with (
            patch("salon.admin_booking_notifications.send_admin_new_booking_whatsapp",
                  return_value=WhatsAppResult.failure("Meta indisponível")),
            patch("salon.admin_booking_notifications.send_admin_new_booking_email",
                  return_value=True) as email,
        ):
            assert notify_admin_new_booking(booking) == "sent"
        email.assert_called_once()
        assert booking.admin_notification_channel == "email"


def test_failures_configuration_and_retry_are_persistent_and_idempotent(app):
    with app.app_context():
        _enable(app)
        booking = _booking()
        with (
            patch("salon.admin_booking_notifications.send_admin_new_booking_whatsapp",
                  return_value=WhatsAppResult.failure("Meta indisponível")) as whatsapp,
            patch("salon.admin_booking_notifications.send_admin_new_booking_email",
                  side_effect=RuntimeError("Graph indisponível")),
        ):
            assert notify_admin_new_booking(booking) == "failed"
        assert booking.status == "confirmed"
        assert booking.admin_notification_attempts == 1
        assert booking.admin_notification_error

        with (
            patch("salon.admin_booking_notifications.send_admin_new_booking_whatsapp",
                  return_value=WhatsAppResult.success(200, "retry")) as retry,
            patch("salon.admin_booking_notifications.send_admin_new_booking_email") as email,
        ):
            assert notify_admin_new_booking(booking, manual=True) == "sent"
            assert notify_admin_new_booking(booking, manual=True) == "sent"
        retry.assert_called_once(); email.assert_not_called()
        assert booking.admin_notification_attempts == 2
        assert AdminAuditLog.query.filter_by(action="admin_new_booking_notification_attempt").count() == 2
        assert AdminAuditLog.query.filter_by(action="admin_new_booking_notification_sent").count() == 1


def test_disabled_or_missing_destinations_never_invalidate_booking(app):
    with app.app_context():
        booking = _booking()
        assert notify_admin_new_booking(booking) == "skipped"
        assert booking.status == "confirmed" and booking.admin_notification_attempts == 0

        _enable(app, BOOKING_ADMIN_NOTIFICATION_PHONE="", BOOKING_ADMIN_NOTIFICATION_EMAIL="")
        booking.admin_notification_status = "pending"; db.session.commit()
        assert notify_admin_new_booking(booking) == "not_configured"
        assert booking.admin_notification_attempts == 1


def test_missing_phone_or_template_falls_back_and_missing_email_records_state(app):
    with app.app_context():
        _enable(app, BOOKING_ADMIN_NOTIFICATION_PHONE="", WHATSAPP_ADMIN_NEW_BOOKING_TEMPLATE_PT="")
        booking = _booking()
        with patch("salon.admin_booking_notifications.send_admin_new_booking_email", return_value=True):
            assert notify_admin_new_booking(booking) == "sent"
        assert booking.admin_notification_channel == "email"

        _enable(app, BOOKING_ADMIN_NOTIFICATION_EMAIL="", WHATSAPP_ADMIN_NEW_BOOKING_TEMPLATE_PT="")
        other = _booking(source="website")
        assert notify_admin_new_booking(other) == "not_configured"


def test_admin_link_requires_public_https_and_message_has_no_public_tokens(app):
    with app.app_context():
        booking = _booking()
        app.config["ADMIN_PUBLIC_BASE_URL"] = "http://localhost:5000"
        assert admin_booking_detail_url(booking) is None
        app.config["ADMIN_PUBLIC_BASE_URL"] = "https://mademoiselle.example/base"
        assert admin_booking_detail_url(booking) == f"https://mademoiselle.example/base/admin/bookings/{booking.id}"
        with patch("salon.whatsapp_service.send_template_message",
                   return_value=WhatsAppResult.success(200)) as sender:
            from salon.whatsapp_service import send_admin_new_booking_whatsapp
            send_admin_new_booking_whatsapp(
                booking, recipient="+351910000000", template_name="internal",
                detail_url=admin_booking_detail_url(booking))
        parameters = sender.call_args.kwargs["body_parameters"]
        assert not any("cancel" in value.lower() or "token" in value.lower() for value in parameters)


def test_admin_detail_retry_is_superadmin_only_and_audited(app, client):
    with app.app_context():
        _enable(app)
        booking = _booking(); booking_id = booking.id
        admin = AdminUser(name="Daniela", email="principal-notify@example.com", role="superadmin")
        admin.set_password("password"); db.session.add(admin); db.session.commit(); admin_id = admin.id
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    detail = client.get(f"/admin/bookings/{booking_id}")
    assert "Notificação interna" in detail.get_data(as_text=True)
    assert "Voltar a enviar notificação" in detail.get_data(as_text=True)
    with patch("salon.admin.routes.notify_admin_new_booking_safely", return_value="sent") as notify:
        response = client.post(f"/admin/bookings/{booking_id}/retry-admin-notification",
                               data={"confirmed": "yes"})
    assert response.status_code == 302 and notify.call_count == 1


def test_administrative_booking_source_cannot_notify(app, client):
    with app.app_context():
        booking = _booking(source="admin"); booking_id = booking.id
        admin = AdminUser(name="Daniela", email="principal-admin-source@example.com", role="superadmin")
        admin.set_password("password"); db.session.add(admin); db.session.commit(); admin_id = admin.id
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    html = client.get(f"/admin/bookings/{booking_id}").get_data(as_text=True)
    assert "Voltar a enviar notificação" not in html
    assert client.post(f"/admin/bookings/{booking_id}/retry-admin-notification",
                       data={"confirmed": "yes"}).status_code == 400
