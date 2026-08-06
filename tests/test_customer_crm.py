from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from salon.app import db
from salon.models.models import AdminAuditLog, AdminUser, Booking, Customer, CustomerSalonReviewState, Salon, Service, ServiceCategory
from salon.whatsapp_service import WhatsAppResult


def _next_weekday():
    days_until_tuesday = (1 - date.today().weekday()) % 7
    return date.today() + timedelta(days=days_until_tuesday or 7)


def _create_catalog():
    salon = Salon(name="Test Salon", slug="lagos")
    category = ServiceCategory(
        salon=salon,
        name_pt="Teste",
        name_en="Test",
    )
    service = Service(
        category=category,
        name_pt="Serviço",
        name_en="Service",
        duration_minutes=30,
        price=25.50,
        active=True,
    )
    db.session.add_all([salon, category, service])
    db.session.commit()
    return salon, service


def test_superadmin_can_confirm_and_audit_review_counter_reset(app, client):
    with app.app_context():
        salon, _ = _create_catalog()
        customer = Customer(name="Reset", phone="912000999", phone_normalized="+351912000999")
        admin = AdminUser(name="Principal", email="principal@example.com", role="superadmin")
        admin.set_password("password")
        db.session.add_all([customer, admin]); db.session.flush()
        state = CustomerSalonReviewState(customer_id=customer.id, salon_id=salon.id, requests_sent=3, limit_reached_at=datetime.utcnow())
        db.session.add(state); db.session.commit()
        customer_id, salon_id, admin_id = customer.id, salon.id, admin.id
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    assert client.post(f"/admin/customers/{customer_id}/reviews/{salon_id}/reset").status_code == 400
    response = client.post(f"/admin/customers/{customer_id}/reviews/{salon_id}/reset", data={"confirmed":"yes"})
    assert response.status_code == 302
    with app.app_context():
        state = CustomerSalonReviewState.query.one()
        assert state.requests_sent == 0 and state.limit_reached_at is None and state.reset_count == 1
        assert AdminAuditLog.query.filter_by(action="customer_salon_review_counter_reset", result="success").count() == 1


def test_new_booking_stores_historical_price_and_updates_customer_total(app, client):
    with app.app_context():
        salon, service = _create_catalog()
        salon_slug = salon.slug
        service_id = service.id

    with client.session_transaction() as session:
        session["salon_slug"] = salon_slug
        session["lang"] = "pt"

    with (
        patch("salon.routes.get_calendar_events", return_value=[]),
        patch(
            "salon.booking_workflow.create_calendar_event",
            return_value="test-event-id",
        ),
        patch(
            "salon.booking_workflow.send_confirmation_email", return_value=True
        ) as email_mock,
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp",
            return_value=WhatsAppResult.failure("Meta indisponível"),
        ) as whatsapp_mock,
    ):
        response = client.post(
            "/book",
            data={
                "client_name": "Ana Silva",
                "client_email": "ana@example.com",
                "client_phone": "912 345 678",
                "service_id": str(service_id),
                "appointment_date": _next_weekday().isoformat(),
                "appointment_time": "10:00",
                "notes": "",
            },
        )

    assert response.status_code == 302
    email_mock.assert_called_once()
    whatsapp_mock.assert_called_once()

    with app.app_context():
        booking = Booking.query.one()
        customer = Customer.query.one()
        assert booking.service_price == Decimal("25.50")
        assert booking.service_duration_minutes == 30
        assert customer.total_spent == booking.service_price
        assert customer.total_bookings == 1


def test_service_price_change_does_not_change_historical_total(app, client):
    test_new_booking_stores_historical_price_and_updates_customer_total(app, client)

    with app.app_context():
        booking = Booking.query.one()
        original_booking_price = booking.service_price
        original_total = booking.customer.total_spent

        booking.service.price = 999.00
        booking.service.duration_minutes = 120
        db.session.commit()
        db.session.expire_all()

        booking = Booking.query.one()
        customer = Customer.query.one()
        assert booking.service_price == original_booking_price
        assert customer.total_spent == original_total
        assert customer.total_spent == booking.service_price
        assert booking.service_duration_minutes == 30


def test_graph_failure_keeps_booking_notifications_operational(app, client):
    from salon.graph import GraphError

    with app.app_context():
        salon, service = _create_catalog()
        salon_slug = salon.slug
        service_id = service.id

    with client.session_transaction() as session:
        session["salon_slug"] = salon_slug
        session["lang"] = "pt"

    with (
        patch("salon.routes.get_calendar_events", return_value=[]),
        patch(
            "salon.booking_workflow.create_calendar_event",
            side_effect=GraphError("Graph indisponível"),
        ),
        patch("salon.booking_workflow.send_confirmation_email") as email_mock,
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp"
        ) as whatsapp_mock,
    ):
        response = client.post(
            "/book",
            data={
                "client_name": "Ana Graph",
                "client_email": "ana.graph@example.com",
                "client_phone": "912 345 680",
                "service_id": str(service_id),
                "appointment_date": _next_weekday().isoformat(),
                "appointment_time": "10:00",
                "notes": "",
            },
        )

    assert response.status_code == 302
    email_mock.assert_not_called()
    whatsapp_mock.assert_called_once()
    with app.app_context():
        booking = Booking.query.one()
        assert booking.status == "confirmed"
        assert booking.outlook_sync_status == "failed_sync"
        assert booking.outlook_sync_error
        assert booking.outlook_event_id is None


def test_whatsapp_success_prevents_confirmation_email(app, client):
    with app.app_context():
        salon, service = _create_catalog()
        salon_slug = salon.slug
        service_id = service.id

    with client.session_transaction() as session:
        session["salon_slug"] = salon_slug
        session["lang"] = "pt"

    with (
        patch("salon.routes.get_calendar_events", return_value=[]),
        patch("salon.booking_workflow.create_calendar_event", return_value="event-wa"),
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp",
            return_value=WhatsAppResult.success(200, "wamid.confirm"),
        ) as whatsapp_mock,
        patch("salon.booking_workflow.send_confirmation_email") as email_mock,
    ):
        response = client.post(
            "/book",
            data={
                "client_name": "Ana WhatsApp",
                "client_email": "ana.wa@example.com",
                "client_phone": "912 345 681",
                "service_id": str(service_id),
                "appointment_date": _next_weekday().isoformat(),
                "appointment_time": "10:00",
                "notes": "",
            },
        )

    assert response.status_code == 302
    whatsapp_mock.assert_called_once()
    email_mock.assert_not_called()


def test_whatsapp_and_email_failure_do_not_undo_booking(app, client):
    from salon.graph import GraphError

    with app.app_context():
        salon, service = _create_catalog()
        salon_slug = salon.slug
        service_id = service.id

    with client.session_transaction() as session:
        session["salon_slug"] = salon_slug
        session["lang"] = "pt"

    with (
        patch("salon.routes.get_calendar_events", return_value=[]),
        patch(
            "salon.booking_workflow.create_calendar_event",
            return_value="event-notifications-failed",
        ),
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp",
            return_value=WhatsAppResult.failure("Meta indisponível"),
        ),
        patch(
            "salon.booking_workflow.send_confirmation_email",
            side_effect=GraphError("Email indisponível"),
        ),
    ):
        response = client.post(
            "/book",
            data={
                "client_name": "Ana Sem Notificação",
                "client_email": "ana.fail@example.com",
                "client_phone": "912 345 682",
                "service_id": str(service_id),
                "appointment_date": _next_weekday().isoformat(),
                "appointment_time": "10:00",
                "notes": "",
            },
        )

    assert response.status_code == 302
    with app.app_context():
        booking = Booking.query.one()
        assert booking.status == "confirmed"
        assert booking.outlook_event_id == "event-notifications-failed"
