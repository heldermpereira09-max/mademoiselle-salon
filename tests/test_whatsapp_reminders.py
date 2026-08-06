from datetime import datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from salon.app import db
from salon.models.models import Booking, Customer, Salon, Service, ServiceCategory
from salon.whatsapp_service import (
    WhatsAppResult,
    send_booking_reminder_whatsapp,
    send_whatsapp_reminders,
)


LISBON_TZ = ZoneInfo("Europe/Lisbon")


def _catalog():
    salon = Salon(name="Lagos", slug="lagos")
    category = ServiceCategory(
        salon=salon,
        name_pt="Manicure",
        name_en="Manicure",
    )
    service = Service(
        category=category,
        name_pt="Manicure Completa",
        name_en="Complete Manicure",
        duration_minutes=30,
        price=25,
        active=True,
    )
    db.session.add_all([salon, category, service])
    db.session.commit()
    return salon, service


def _booking(
    salon,
    service,
    appointment_date,
    *,
    suffix,
    language="pt",
    status="confirmed",
    reminder_sent_at=None,
):
    customer = Customer(
        name=f"Cliente {suffix}",
        phone=f"912345{suffix:03d}",
        phone_normalized=f"+351912345{suffix:03d}",
        preferred_language=language,
    )
    booking = Booking(
        customer=customer,
        salon=salon,
        service=service,
        service_price=25,
        service_duration_minutes=service.duration_minutes,
        client_name=customer.name,
        client_phone=customer.phone,
        appointment_date=appointment_date,
        appointment_time=time(10, 30),
        status=status,
        whatsapp_reminder_sent_at=reminder_sent_at,
    )
    db.session.add_all([customer, booking])
    db.session.commit()
    return booking


@pytest.mark.parametrize(
    ("language", "env_name", "template", "language_code", "service_name"),
    [
        (
            "pt",
            "WHATSAPP_BOOKING_REMINDER_TEMPLATE_PT",
            "reminder_pt",
            "pt_PT",
            "Manicure Completa",
        ),
        (
            "en",
            "WHATSAPP_BOOKING_REMINDER_TEMPLATE_EN",
            "reminder_en",
            "en_US",
            "Complete Manicure",
        ),
    ],
)
def test_reminder_selects_language_template_and_parameter_order(
    app,
    monkeypatch,
    language,
    env_name,
    template,
    language_code,
    service_name,
):
    monkeypatch.setenv("WHATSAPP_ENABLED", "true")
    monkeypatch.setenv(env_name, template)
    with app.app_context():
        salon, service = _catalog()
        booking = _booking(
            salon,
            service,
            datetime(2026, 8, 5).date(),
            suffix=1,
            language=language,
        )
        with patch(
            "salon.whatsapp_service.send_template_message"
        ) as send_mock:
            send_booking_reminder_whatsapp(booking)

    send_mock.assert_called_once_with(
        recipient="912345001",
        template_name=template,
        language_code=language_code,
        body_parameters=[
            "Cliente 1",
            "Lagos",
            service_name,
            "05/08/2026",
            "10:30",
        ],
    )


def test_process_finds_only_tomorrow_and_does_not_duplicate(app):
    now = datetime(2026, 8, 4, 12, 0, tzinfo=LISBON_TZ)
    tomorrow = now.date() + timedelta(days=1)
    with app.app_context():
        salon, service = _catalog()
        eligible = _booking(salon, service, tomorrow, suffix=1)
        service.duration_minutes = 120
        db.session.commit()
        assert eligible.service_duration_minutes == 30
        _booking(
            salon,
            service,
            tomorrow,
            suffix=2,
            status="cancelled",
        )
        _booking(
            salon,
            service,
            tomorrow,
            suffix=3,
            reminder_sent_at=datetime(2026, 8, 4, 9, 0),
        )
        _booking(
            salon,
            service,
            tomorrow + timedelta(days=1),
            suffix=4,
        )

        with patch(
            "salon.whatsapp_service.send_booking_reminder_whatsapp",
            return_value=WhatsAppResult.success(200, "wamid.reminder"),
        ) as send_mock:
            first = send_whatsapp_reminders(now=now)
            second = send_whatsapp_reminders(now=now)

        db.session.refresh(eligible)
        assert eligible.whatsapp_reminder_sent_at is not None

    assert first.found == 3
    assert first.sent == 1
    assert first.ignored == 2
    assert first.failed == 0
    assert second.found == 3
    assert second.sent == 0
    assert second.ignored == 3
    send_mock.assert_called_once()


def test_failed_reminder_does_not_mark_booking(app):
    now = datetime(2026, 8, 4, 12, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        salon, service = _catalog()
        booking = _booking(
            salon,
            service,
            now.date() + timedelta(days=1),
            suffix=1,
        )
        with patch(
            "salon.whatsapp_service.send_booking_reminder_whatsapp",
            return_value=WhatsAppResult.failure("Meta indisponível"),
        ):
            stats = send_whatsapp_reminders(now=now)

        db.session.refresh(booking)
        assert booking.whatsapp_reminder_sent_at is None
        assert Booking.query.count() == 1

    assert stats.failed == 1
    assert stats.sent == 0


def test_disabled_reminders_do_not_call_http_or_mark_booking(
    app, monkeypatch
):
    monkeypatch.setenv("WHATSAPP_ENABLED", "false")
    now = datetime(2026, 8, 4, 12, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        salon, service = _catalog()
        booking = _booking(
            salon,
            service,
            now.date() + timedelta(days=1),
            suffix=1,
        )
        with patch("salon.whatsapp_service.requests.post") as post_mock:
            stats = send_whatsapp_reminders(now=now)

        db.session.refresh(booking)
        assert booking.whatsapp_reminder_sent_at is None

    post_mock.assert_not_called()
    assert stats.found == 1
    assert stats.ignored == 1
    assert stats.sent == 0


def test_reminder_cli_prints_summary(app):
    runner = app.test_cli_runner()
    with patch(
        "salon.whatsapp_service.send_whatsapp_reminders"
    ) as process_mock:
        process_mock.return_value.found = 4
        process_mock.return_value.sent = 1
        process_mock.return_value.ignored = 2
        process_mock.return_value.failed = 1
        result = runner.invoke(args=["whatsapp-send-reminders"])

    assert result.exit_code == 0
    assert "Encontradas: 4" in result.output
    assert "Enviadas: 1" in result.output
    assert "Ignoradas: 2" in result.output
    assert "Falhadas: 1" in result.output
