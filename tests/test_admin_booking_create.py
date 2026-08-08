from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from salon.app import db
from salon.graph import GraphError
from salon.models.models import (
    AdminUser,
    Booking,
    Customer,
    Salon,
    Service,
    ServiceCategory,
)
from salon.whatsapp_service import WhatsAppResult
from salon.consent_service import current_consents, record_consent


def _authenticate(client):
    admin = AdminUser(
        name="Daniela",
        email="daniela-admin@example.com",
        is_active=True,
    )
    admin.set_password("correct-password")
    db.session.add(admin)
    db.session.commit()
    with client.session_transaction() as flask_session:
        flask_session["admin_user_id"] = admin.id


def _catalog():
    salon = Salon(name="Lagos", slug="lagos")
    category = ServiceCategory(
        salon=salon, name_pt="Manicure", name_en="Manicure"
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


def _next_tuesday():
    today = datetime.now(ZoneInfo("Europe/Lisbon")).date()
    offset = (1 - today.weekday()) % 7
    return today + timedelta(days=offset or 7)


def _valid_data(salon_id, service_id, **overrides):
    data = {
        "salon_id": str(salon_id),
        "customer_id": "",
        "client_name": "Ana Administrativa",
        "client_phone": "912 345 690",
        "client_email": "ana.admin@example.com",
        "language": "pt",
        "service_id": str(service_id),
        "appointment_date": _next_tuesday().isoformat(),
        "appointment_time": "10:00",
        "notes": "Criada no painel",
    }
    data.update(overrides)
    return data


def test_new_booking_requires_admin(client):
    response = client.get("/admin/bookings/new")
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]


def test_new_booking_form_is_mobile_ready(app, client):
    with app.app_context():
        _authenticate(client)
        _catalog()

    response = client.get("/admin/bookings/new")
    content = response.get_data(as_text=True)
    css = client.get("/static/css/admin.css").get_data(as_text=True)

    assert response.status_code == 200
    assert 'type="tel"' in content
    assert 'type="email"' in content
    assert 'type="date"' in content
    assert 'name="appointment_time"' in content
    assert 'value="09:00"' in content and '>09:00</option>' in content
    assert 'value="09:15"' in content and '>09:15</option>' in content
    assert '<option value="09:01">' not in content
    assert 'id="customerSearch"' in content
    assert 'data-search-url="/admin/customers/search"' in content
    assert "Guardar marcação" in content
    assert "font-size: 16px" in css
    assert "min-height: 44px" in css
    assert "overflow-x: hidden" in css
    assert "@media (max-width: 700px)" in css
    assert "max-width: 900px" in css


def test_dashboard_and_list_show_new_booking_action(app, client):
    with app.app_context():
        _authenticate(client)
        _catalog()

    dashboard = client.get("/admin/").get_data(as_text=True)
    listing = client.get("/admin/bookings").get_data(as_text=True)
    assert "/admin/bookings/new" in dashboard
    assert "/admin/bookings/new" in listing
    assert 'data-testid="mobile-booking-cards"' not in listing


def test_booking_detail_existing_returns_200_and_missing_returns_404(
    app, client
):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        booking = Booking(
            salon=salon,
            service=service,
            service_price=25,
            service_duration_minutes=30,
            client_name="Cliente Detalhe",
            client_phone="912345697",
            appointment_date=_next_tuesday(),
            appointment_time=datetime.strptime("10:00", "%H:%M").time(),
            status="confirmed",
        )
        db.session.add(booking)
        db.session.commit()
        booking_id = booking.id

    existing = client.get(f"/admin/bookings/{booking_id}")
    missing = client.get("/admin/bookings/999999")
    assert existing.status_code == 200
    assert "Cliente Detalhe" in existing.get_data(as_text=True)
    assert f"/admin/bookings/{booking_id}/edit" in existing.get_data(
        as_text=True
    )
    assert missing.status_code == 404


def test_admin_creates_new_customer_booking_crm_and_snapshots(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        data = _valid_data(salon.id, service.id)

    order = []
    with (
        patch("salon.booking_validation.get_calendar_events", return_value=[]),
        patch(
            "salon.booking_workflow.create_calendar_event",
            side_effect=lambda **kwargs: order.append("outlook") or "admin-event",
        ),
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp",
            side_effect=lambda booking: (
                order.append("whatsapp")
                or WhatsAppResult.failure("Meta indisponível")
            ),
        ),
        patch(
            "salon.booking_workflow.send_confirmation_email",
            side_effect=lambda **kwargs: order.append("email") or True,
        ),
    ):
        response = client.post("/admin/bookings/new", data=data)

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/bookings/1")
    assert order == ["outlook", "whatsapp", "email"]

    detail = client.get(response.headers["Location"])
    assert detail.status_code == 200
    assert "Marcação criada com sucesso." in detail.get_data(as_text=True)
    refreshed = client.get(response.headers["Location"])
    assert "Marcação criada com sucesso." not in refreshed.get_data(
        as_text=True
    )
    with app.app_context():
        booking = Booking.query.one()
        customer = Customer.query.one()
        assert booking.customer_id == customer.id
        assert booking.status == "confirmed"
        assert booking.outlook_event_id == "admin-event"
        assert booking.service_price == Decimal("25.00")
        assert booking.service_duration_minutes == 30
        assert booking.client_phone == "+351912345690"
        assert customer.phone == "+351912345690"
        assert customer.total_bookings == 1
        assert customer.total_spent == Decimal("25.00")
        assert Booking.query.count() == 1


def test_admin_reuses_existing_customer(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        customer = Customer(
            name="Cliente Existente",
            email="existente@example.com",
            phone="912 345 691",
            phone_normalized="+351912345691",
            preferred_language="en",
        )
        db.session.add(customer)
        db.session.commit()
        customer_id = customer.id
        data = _valid_data(
            salon.id,
            service.id,
            customer_id=str(customer_id),
            client_name="",
            client_phone="",
            client_email="",
            language="en",
        )

    with (
        patch("salon.booking_validation.get_calendar_events", return_value=[]),
        patch(
            "salon.booking_workflow.create_calendar_event",
            return_value="existing-event",
        ),
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp",
            return_value=WhatsAppResult.success(200),
        ),
    ):
        response = client.post("/admin/bookings/new", data=data)

    assert response.status_code == 302
    with app.app_context():
        booking = Booking.query.one()
        assert booking.customer_id == customer_id
        assert Customer.query.count() == 1
        assert booking.client_name == "Cliente Existente"
        assert booking.customer.total_bookings == 1


def test_admin_rejects_invalid_contact_and_service(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        data = _valid_data(
            salon.id,
            service.id,
            client_phone="123",
            client_email="email-invalido",
        )
        data["service_id"] = "99999"

    response = client.post("/admin/bookings/new", data=data)
    content = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "não é válido para o país selecionado" in content
    assert "email válido" in content
    assert "serviço válido" in content
    assert "Marcação criada com sucesso." not in content
    with app.app_context():
        assert Booking.query.count() == 0


def test_admin_stores_selected_uk_country_in_e164(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        data = _valid_data(
            salon.id, service.id, client_phone="7700900123",
            phone_country="GB", client_email="",
        )
    with (
        patch("salon.booking_validation.get_calendar_events", return_value=[]),
        patch("salon.booking_workflow.create_calendar_event", return_value="uk-event"),
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp",
            return_value=WhatsAppResult.failure("disabled"),
        ),
    ):
        response = client.post("/admin/bookings/new", data=data)
    assert response.status_code == 302
    with app.app_context():
        assert Booking.query.one().client_phone == "+447700900123"
        assert Customer.query.one().phone_normalized == "+447700900123"


def test_admin_ignores_legacy_communication_fields_for_new_customer(app, client):
    with app.app_context():
        _authenticate(client);salon,service=_catalog()
        data=_valid_data(salon.id,service.id,booking_consent_form_present="yes")
        for key in ("whatsapp","email","marketing_whatsapp","marketing_email","review"):
            data[f"consent_{key}"]="unchanged"
    with patch("salon.booking_workflow.create_calendar_event", return_value="event"), patch("salon.booking_workflow.send_booking_confirmation_whatsapp", return_value=WhatsAppResult.success(200)):
        response=client.post("/admin/bookings/new",data=data)
    assert response.status_code==302
    with app.app_context():
        assert Booking.query.count()==1
        assert Customer.query.one().consent_history == []


def test_existing_customer_rerender_never_shows_communication_fields(app,client):
    with app.app_context():
        _authenticate(client);salon,service=_catalog()
        customer=Customer(name="Existente",phone="+351912345692",phone_normalized="+351912345692",email="existing@example.com")
        db.session.add(customer);db.session.commit()
        data=_valid_data(salon.id,service.id,customer_id=str(customer.id),
            booking_consent_form_present="yes")
        data["service_id"]=""
        for key in ("whatsapp","email","marketing_whatsapp","marketing_email","review"):
            data[f"consent_{key}"]="unchanged"
    html=client.post("/admin/bookings/new",data=data).get_data(as_text=True)
    assert 'data-admin-consents' not in html
    assert 'name="consent_whatsapp"' not in html
    assert 'name="consent_review"' not in html


def test_admin_rejects_internal_conflict(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        existing = Booking(
            salon=salon,
            service=service,
            service_price=25,
            service_duration_minutes=30,
            client_name="Conflito",
            client_phone="912345699",
            appointment_date=_next_tuesday(),
            appointment_time=datetime.strptime("10:00", "%H:%M").time(),
            status="confirmed",
        )
        db.session.add(existing)
        db.session.commit()
        data = _valid_data(salon.id, service.id)

    response = client.post("/admin/bookings/new", data=data)
    assert response.status_code == 200
    assert "ocupado por outra marcação" in response.get_data(as_text=True)
    with app.app_context():
        assert Booking.query.count() == 1


def test_admin_outside_salon_hours_requires_server_confirmation(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        next_sunday = _next_tuesday() + timedelta(days=5)
        data = _valid_data(
            salon.id,
            service.id,
            appointment_date=next_sunday.isoformat(),
        )

    with patch("salon.booking_workflow.create_calendar_event") as event_mock:
        response = client.post("/admin/bookings/new", data=data)
    assert response.status_code == 200
    content = response.get_data(as_text=True)
    assert "fora do horário de funcionamento" in content
    assert "não está disponível para marcações online" in content
    assert "Confirme a marcação fora do horário habitual." in content
    assert 'name="confirm_outside_habitual"' in content
    event_mock.assert_not_called()
    with app.app_context():
        assert Booking.query.count() == 0


def test_admin_can_create_outside_hours_after_confirmation(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        next_sunday = _next_tuesday() + timedelta(days=5)
        data = _valid_data(
            salon.id,
            service.id,
            appointment_date=next_sunday.isoformat(),
            confirm_outside_habitual="yes",
        )

    with (
        patch("salon.booking_validation.get_calendar_events", return_value=[]),
        patch(
            "salon.booking_workflow.create_calendar_event",
            return_value="outside-event-id",
        ) as event_mock,
        patch(
            "salon.booking_workflow.send_booking_confirmation_whatsapp",
            return_value=WhatsAppResult.success(200),
        ),
    ):
        response = client.post("/admin/bookings/new", data=data)

    assert response.status_code == 302
    event_mock.assert_called_once()
    detail = client.get(response.headers["Location"]).get_data(as_text=True)
    assert "Fora do horário de funcionamento" in detail
    assert "Fora do horário de marcações online" in detail
    calendar = client.get(
        "/admin/calendar", query_string={"date": next_sunday.isoformat()}
    ).get_data(as_text=True)
    assert "Ana Administrativa" in calendar
    assert "Fora do funcionamento" in calendar


def test_admin_outlook_conflict_does_not_block_local_availability(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        next_sunday = _next_tuesday() + timedelta(days=5)
        data = _valid_data(
            salon.id,
            service.id,
            appointment_date=next_sunday.isoformat(),
            confirm_outside_habitual="yes",
        )
        busy_start = datetime.combine(next_sunday, time(10, 0))

    with (
        patch(
            "salon.booking_validation.get_calendar_events",
            return_value=[(busy_start, busy_start + timedelta(minutes=30))],
        ),
        patch("salon.booking_workflow.create_calendar_event",return_value="event-local") as event_mock,
    ):
        response = client.post("/admin/bookings/new", data=data)

    assert response.status_code == 302
    event_mock.assert_called_once()


def test_public_booking_and_available_times_still_reject_outside_hours(app, client):
    with app.app_context():
        salon, service = _catalog()
        next_sunday = _next_tuesday() + timedelta(days=5)
        salon_slug = salon.slug
        service_id = service.id
    with client.session_transaction() as session:
        session["salon_slug"] = salon_slug
        session["lang"] = "pt"

    with patch("salon.routes.get_calendar_events", return_value=[]):
        response = client.post(
            "/book",
            data={
                "client_name": "Cliente Pública",
                "client_phone": "912345690",
                "client_email": "publica@example.com",
                "service_id": str(service_id),
                "appointment_date": next_sunday.isoformat(),
                "appointment_time": "10:00",
                "confirm_outside_habitual": "yes",
            },
        )

    assert response.status_code == 200
    assert "não existem marcações online" in response.get_data(as_text=True).lower()
    available = client.get(
        "/api/available-times",
        query_string={"date": next_sunday.isoformat(), "service_id": service_id},
    )
    assert available.status_code == 200
    assert available.get_json() == []
    with app.app_context():
        assert Booking.query.count() == 0


def test_admin_outlook_creation_failure_keeps_booking_valid_and_records_failed_sync(
    app, client
):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        data = _valid_data(salon.id, service.id)

    with (
        patch("salon.booking_validation.get_calendar_events", return_value=[]),
        patch(
            "salon.booking_workflow.create_calendar_event",
            side_effect=GraphError("Graph indisponível"),
        ),
        patch("salon.booking_workflow.send_booking_confirmation_whatsapp",
              return_value=WhatsAppResult.success(200)) as whatsapp_mock,
        patch("salon.booking_workflow.send_confirmation_email",return_value=True) as email_mock,
    ):
        response = client.post("/admin/bookings/new", data=data)

    assert response.status_code == 302
    whatsapp_mock.assert_called_once()
    with app.app_context():
        booking = Booking.query.one()
        assert booking.status == "confirmed"
        assert booking.outlook_sync_status == "failed_sync"
        assert booking.outlook_event_id is None
    detail = client.get(response.headers["Location"])
    assert (
        "A marcação foi guardada, mas está pendente de sincronização com o "
        "Outlook."
    ) in detail.get_data(as_text=True)


def test_mobile_booking_cards_are_rendered(app, client):
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        booking = Booking(
            salon=salon,
            service=service,
            service_price=25,
            service_duration_minutes=30,
            client_name="Cliente Mobile",
            client_phone="912345698",
            appointment_date=_next_tuesday(),
            appointment_time=datetime.strptime("10:00", "%H:%M").time(),
            status="confirmed",
        )
        db.session.add(booking)
        db.session.commit()
        booking_id = booking.id

    content = client.get("/admin/bookings?period=all").get_data(as_text=True)
    assert 'data-testid="mobile-booking-cards"' in content
    assert "Cliente Mobile" in content
    assert "Ver" in content
    assert "Editar" in content
    assert content.count(f'/admin/bookings/{booking_id}') >= 2


def test_flash_categories_have_accessible_styles(app, client):
    with app.app_context():
        _authenticate(client)
    css = client.get("/static/css/admin.css").get_data(as_text=True)
    for category in ("success", "warning", "error", "info"):
        assert f".admin-alert-{category}" in css


def test_admin_booking_ignores_manipulated_marketing_and_preserves_existing(app, client):
    with app.app_context():
        _authenticate(client); salon, service = _catalog()
        customer = Customer(name="Marketing", email="marketing@example.com", phone="912345699", phone_normalized="+351912345699")
        db.session.add(customer); db.session.flush()
        original = record_consent(customer, "marketing_email", True, "public_confirmation_link", "public-v1")
        db.session.commit(); customer_id, original_id = customer.id, original.id
        data = _valid_data(salon.id, service.id, customer_id=str(customer_id), booking_consent_form_present="yes",
                           consent_whatsapp="granted", consent_email="granted", consent_review="denied",
                           consent_marketing_email="denied", consent_marketing_whatsapp="granted")
    with patch("salon.booking_workflow.create_calendar_event", return_value="event"), patch("salon.booking_workflow.send_booking_confirmation_whatsapp", return_value=WhatsAppResult.success(200)):
        response = client.post("/admin/bookings/new", data=data)
    assert response.status_code == 302
    with app.app_context():
        customer = db.session.get(Customer, customer_id)
        assert current_consents(customer)["marketing_email"].id == original_id
        assert current_consents(customer)["marketing_whatsapp"] is None
