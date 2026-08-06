from datetime import datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from salon.app import db
from salon.models.models import Booking, Customer, CustomerConsent, CustomerSalonReviewState, Salon, Service, ServiceCategory
from salon.review_service import mark_customer_salon_reviewed
from salon.whatsapp_service import (
    WhatsAppResult,
    send_booking_review_request_whatsapp,
    send_whatsapp_review_requests,
)


LISBON_TZ = ZoneInfo("Europe/Lisbon")


def _catalog(salon_slug="lagos"):
    salon = Salon(name="Lagos" if salon_slug == "lagos" else "Praia da Luz", slug=salon_slug)
    category = ServiceCategory(
        salon=salon, name_pt="Manicure", name_en="Manicure"
    )
    service = Service(
        category=category,
        name_pt="Manicure Completa",
        name_en="Complete Manicure",
        duration_minutes=60,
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
    appointment_time,
    *,
    suffix,
    language="pt",
    status="completed",
    sent_at=None,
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
        appointment_time=appointment_time,
        status=status,
        whatsapp_review_request_sent_at=sent_at,
    )
    db.session.add_all([customer, booking])
    for consent_type in ("whatsapp", "email", "review"):
        db.session.add(CustomerConsent(customer=customer, consent_type=consent_type, granted=True, source="website", text_version="test-v1"))
    db.session.commit()
    return booking


@pytest.mark.parametrize(
    ("slug", "language", "env_name", "template", "language_code"),
    [
        (
            "lagos", "pt", "WHATSAPP_REVIEW_REQUEST_LAGOS_TEMPLATE_PT",
            "review_lagos_pt", "pt_PT",
        ),
        (
            "lagos", "en", "WHATSAPP_REVIEW_REQUEST_LAGOS_TEMPLATE_EN",
            "review_lagos_en", "en_US",
        ),
        (
            "praia-da-luz", "pt", "WHATSAPP_REVIEW_REQUEST_LUZ_TEMPLATE_PT",
            "review_luz_pt", "pt_PT",
        ),
        (
            "praia-da-luz", "en", "WHATSAPP_REVIEW_REQUEST_LUZ_TEMPLATE_EN",
            "review_luz_en", "en_US",
        ),
        (
            "lagos", None, "WHATSAPP_REVIEW_REQUEST_LAGOS_TEMPLATE_PT",
            "review_fallback_pt", "pt_PT",
        ),
    ],
)
def test_review_template_selection(
    app, monkeypatch, slug, language, env_name, template, language_code
):
    monkeypatch.setenv("WHATSAPP_ENABLED", "true")
    monkeypatch.setenv(env_name, template)
    with app.app_context():
        salon, service = _catalog(slug)
        booking = _booking(
            salon,
            service,
            datetime(2026, 8, 4).date(),
            time(10, 0),
            suffix=1,
            language=language,
        )
        with patch(
            "salon.whatsapp_service.send_template_message"
        ) as send_mock:
            send_booking_review_request_whatsapp(booking)

    send_mock.assert_called_once_with(
        recipient="912345001",
        template_name=template,
        language_code=language_code,
        body_parameters=["Cliente 1"],
    )


def test_review_process_eligibility_and_no_sequential_duplicates(app):
    now = datetime(2026, 8, 4, 12, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        salon, service = _catalog()
        eligible = _booking(
            salon, service, now.date(), time(10, 30), suffix=1
        )
        service.duration_minutes = 240
        db.session.commit()
        assert eligible.service_duration_minutes == 60
        service.duration_minutes = 60
        db.session.commit()
        _booking(salon, service, now.date(), time(10, 31), suffix=2)
        _booking(salon, service, now.date(), time(11, 30), suffix=3)
        _booking(
            salon,
            service,
            now.date() + timedelta(days=1),
            time(9, 0),
            suffix=4,
        )
        _booking(
            salon, service, now.date(), time(9, 0), suffix=5,
            status="cancelled",
        )
        _booking(
            salon, service, now.date(), time(9, 0), suffix=6,
            sent_at=datetime(2026, 8, 4, 11, 0),
        )

        with patch(
            "salon.whatsapp_service.send_booking_review_request_whatsapp",
            return_value=WhatsAppResult.success(200, "wamid.review"),
        ) as send_mock:
            first = send_whatsapp_review_requests(now=now)
            second = send_whatsapp_review_requests(now=now)

        db.session.refresh(eligible)
        assert eligible.whatsapp_review_request_sent_at is not None

    assert first.found == 3
    assert first.sent == 1
    assert first.ignored == 2
    assert first.failed == 0
    assert second.sent == 0
    assert second.ignored == 3
    send_mock.assert_called_once()


def test_failed_review_does_not_mark_as_sent(app):
    now = datetime(2026, 8, 4, 12, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        salon, service = _catalog()
        booking = _booking(
            salon, service, now.date(), time(9, 0), suffix=1
        )
        with patch(
            "salon.whatsapp_service.send_booking_review_request_whatsapp",
            return_value=WhatsAppResult.failure("Meta indisponível"),
        ):
            stats = send_whatsapp_review_requests(now=now)

        db.session.refresh(booking)
        assert booking.whatsapp_review_request_sent_at is None
        assert Booking.query.count() == 1

    assert stats.failed == 1


def test_disabled_review_does_not_call_http_or_mark_as_sent(
    app, monkeypatch
):
    monkeypatch.setenv("WHATSAPP_ENABLED", "false")
    now = datetime(2026, 8, 4, 12, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        salon, service = _catalog()
        booking = _booking(
            salon, service, now.date(), time(9, 0), suffix=1
        )
        with patch("salon.whatsapp_service.requests.post") as post_mock:
            stats = send_whatsapp_review_requests(now=now)

        db.session.refresh(booking)
        assert booking.whatsapp_review_request_sent_at is None

    post_mock.assert_not_called()
    assert stats.ignored == 1


def test_missing_review_template_does_not_mark_as_sent(app, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENABLED", "true")
    monkeypatch.delenv(
        "WHATSAPP_REVIEW_REQUEST_LAGOS_TEMPLATE_PT", raising=False
    )
    now = datetime(2026, 8, 4, 12, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        salon, service = _catalog()
        booking = _booking(
            salon, service, now.date(), time(9, 0), suffix=1
        )
        with patch("salon.whatsapp_service.requests.post") as post_mock:
            stats = send_whatsapp_review_requests(now=now)

        db.session.refresh(booking)
        assert booking.whatsapp_review_request_sent_at is None

    post_mock.assert_not_called()
    assert stats.ignored == 1


def test_review_cli_prints_summary(app):
    runner = app.test_cli_runner()
    with patch(
        "salon.whatsapp_service.send_whatsapp_review_requests"
    ) as process_mock:
        process_mock.return_value.found = 5
        process_mock.return_value.sent = 2
        process_mock.return_value.ignored = 2
        process_mock.return_value.failed = 1
        result = runner.invoke(args=["whatsapp-send-review-requests"])

    assert result.exit_code == 0
    assert "Encontradas: 5" in result.output
    assert "Enviadas: 2" in result.output
    assert "Ignoradas: 2" in result.output
    assert "Falhadas: 1" in result.output


def _completed_booking_for_customer(customer, salon, service, day, hour):
    booking = Booking(
        customer=customer, salon=salon, service=service,
        service_price=25, service_duration_minutes=60,
        client_name=customer.name, client_phone=customer.phone,
        client_email=customer.email, appointment_date=day,
        appointment_time=time(hour, 0), status="completed",
    )
    db.session.add(booking)
    db.session.commit()
    return booking


def test_review_limit_is_per_customer_and_salon_and_booking_is_idempotent(app, monkeypatch):
    monkeypatch.setenv("REVIEW_REQUEST_MAX_PER_CUSTOMER_SALON", "3")
    now = datetime(2026, 8, 4, 20, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        lagos, service = _catalog("lagos")
        luz, luz_service = _catalog("praia-da-luz")
        first = _booking(lagos, service, now.date(), time(9), suffix=70)
        customer = first.customer
        customer.email = "cliente@example.com"
        lagos_bookings = [first] + [
            _completed_booking_for_customer(customer, lagos, service, now.date(), hour)
            for hour in (11, 13, 15)
        ]
        luz_booking = _completed_booking_for_customer(customer, luz, luz_service, now.date(), 10)
        other = _booking(lagos, service, now.date(), time(16), suffix=71)

        with patch("salon.whatsapp_service.send_booking_review_request_whatsapp", return_value=WhatsAppResult.success(200)) as send_mock:
            stats = send_whatsapp_review_requests(now=now)
            repeated = send_whatsapp_review_requests(now=now)

        lagos_state = CustomerSalonReviewState.query.filter_by(customer_id=customer.id, salon_id=lagos.id).one()
        luz_state = CustomerSalonReviewState.query.filter_by(customer_id=customer.id, salon_id=luz.id).one()
        other_state = CustomerSalonReviewState.query.filter_by(customer_id=other.customer_id, salon_id=lagos.id).one()
        assert lagos_state.requests_sent == 3 and lagos_state.limit_reached_at is not None
        assert sum(item.whatsapp_review_request_sent_at is not None for item in lagos_bookings) == 3
        assert luz_state.requests_sent == 1
        assert other_state.requests_sent == 1
        assert repeated.sent == 0
        assert send_mock.call_count == 5
        assert stats.sent == 5


@pytest.mark.parametrize("requests_before_review", [1, 3])
def test_review_permanently_stops_only_the_reviewed_salon(app, requests_before_review):
    now = datetime(2026, 8, 4, 20, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        lagos, service = _catalog("lagos")
        luz, luz_service = _catalog("praia-da-luz")
        first = _booking(lagos, service, now.date(), time(9), suffix=80)
        customer = first.customer
        for hour in range(10, 9 + requests_before_review):
            _completed_booking_for_customer(customer, lagos, service, now.date(), hour)
        with patch("salon.whatsapp_service.send_booking_review_request_whatsapp", return_value=WhatsAppResult.success(200)):
            send_whatsapp_review_requests(now=now)
        mark_customer_salon_reviewed(customer.id, lagos.id)
        db.session.commit()
        future_lagos = _completed_booking_for_customer(customer, lagos, service, now.date(), 12)
        future_luz = _completed_booking_for_customer(customer, luz, luz_service, now.date(), 13)
        with patch("salon.whatsapp_service.send_booking_review_request_whatsapp", return_value=WhatsAppResult.success(200)) as send_mock:
            send_whatsapp_review_requests(now=now)
        state = CustomerSalonReviewState.query.filter_by(customer_id=customer.id, salon_id=lagos.id).one()
        assert state.requests_sent == requests_before_review
        assert state.reviewed_at is not None
        assert future_lagos.whatsapp_review_request_sent_at is None
        assert future_luz.whatsapp_review_request_sent_at is not None
        send_mock.assert_called_once_with(future_luz)


def test_review_limit_is_configurable_and_email_falls_back_without_marketing(app, monkeypatch):
    monkeypatch.setenv("REVIEW_REQUEST_MAX_PER_CUSTOMER_SALON", "1")
    now = datetime(2026, 8, 4, 20, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        salon, service = _catalog()
        booking = _booking(salon, service, now.date(), time(9), suffix=90)
        booking.client_email = "fallback@example.com"
        with patch("salon.whatsapp_service.send_booking_review_request_whatsapp", return_value=WhatsAppResult.failure("offline")), patch("salon.graph.send_booking_review_request_email", return_value=True) as email_mock:
            first = send_whatsapp_review_requests(now=now)
        state = CustomerSalonReviewState.query.one()
        assert first.sent == 1 and state.requests_sent == 1 and state.limit_reached_at
        email_mock.assert_called_once()
