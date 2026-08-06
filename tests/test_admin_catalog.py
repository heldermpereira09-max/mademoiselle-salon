import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from salon.app import db
from salon.admin.catalog_service import copy_services
from salon.models.models import (
    AdminUser,
    Booking,
    Salon,
    SalonSchedulePeriod,
    Service,
    ServiceCategory,
    StaffMember,
    StaffSalonAssignment,
    StaffServiceAssignment,
)


def _authenticate(client):
    admin = AdminUser(name="Admin Catálogo", email="catalog@example.com", is_active=True)
    admin.set_password("correct-password")
    db.session.add(admin)
    db.session.commit()
    with client.session_transaction() as session:
        session["admin_user_id"] = admin.id


def _catalog():
    lagos = Salon(name="Lagos", slug="lagos")
    luz = Salon(name="Praia da Luz", slug="praia-da-luz")
    lagos_category = ServiceCategory(salon=lagos, name_pt="Manicure", name_en="Manicure")
    luz_category = ServiceCategory(salon=luz, name_pt="Pedicure", name_en="Pedicure")
    lagos_service = Service(category=lagos_category, name_pt="Gel", name_en="Gel", duration_minutes=30, price=20, active=True)
    luz_service = Service(category=luz_category, name_pt="SPA", name_en="SPA", duration_minutes=45, price=30, active=True)
    db.session.add_all([lagos, luz, lagos_service, luz_service])
    db.session.commit()
    return lagos, luz, lagos_service, luz_service


def _salon_data(**overrides):
    data = {
        "name": "Novo Salão", "public_name": "Novo Salão", "slug": "novo-salao",
        "address": "Rua Nova", "postal_code": "8600-000", "city": "Lagos",
        "phone": "912345678", "email": "novo@example.com",
        "timezone": "Europe/Lisbon", "outlook_calendar_id": "",
        "is_active": "yes", "online_booking_enabled": "yes",
        "copy_schedule_mode": "closed",
    }
    data.update(overrides)
    return data


def _staff_data(salon_ids=(), service_ids=(), **overrides):
    data = {
        "name": "Daniela Teste", "email": "", "phone": "912345678",
        "display_order": "1", "notes": "Especialista", "is_active": "yes",
        "salon_ids": [str(item) for item in salon_ids],
        "service_ids": [str(item) for item in service_ids],
    }
    data.update(overrides)
    return data


@pytest.mark.parametrize("path", ["/admin/salons", "/admin/salons/new", "/admin/staff", "/admin/staff/new"])
def test_catalog_routes_require_authentication(client, path):
    response = client.get(path)
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]


def test_copy_hours_requires_confirmation_and_copies_day_to_multiple_days(app, client, caplog):
    caplog.set_level(logging.INFO)
    with app.app_context():
        _authenticate(client)
        lagos, luz, _, _ = _catalog()
        lagos_id, luz_id = lagos.id, luz.id
    data = {
        "source_salon_id": lagos_id, "destination_salon_id": luz_id,
        "source_weekday": 1, "destination_weekdays": [0, 1, 2, 3, 4],
        "schedule_type": "online",
    }
    preview = client.post("/admin/opening-hours/copy", data=data)
    assert preview.status_code == 200
    assert "Períodos que serão substituídos" in preview.get_data(as_text=True)
    data["confirmed"] = "yes"
    response = client.post("/admin/opening-hours/copy", data=data)
    assert response.status_code == 302
    with app.app_context():
        for weekday in range(5):
            period = SalonSchedulePeriod.query.filter_by(
                salon_id=luz_id, weekday=weekday, schedule_type="online_booking"
            ).one()
            assert (period.start_time, period.end_time) == (time(9), time(13))
        # Opening hours were not mixed or replaced.
        assert SalonSchedulePeriod.query.filter_by(
            salon_id=luz_id, weekday=0, schedule_type="opening"
        ).one().start_time == time(10)
    assert "copy_hours" in caplog.text


def test_copy_both_types_between_salons_and_invalid_copy_is_atomic(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, luz, _, _ = _catalog()
        lagos_id, luz_id = lagos.id, luz.id
        original_count = SalonSchedulePeriod.query.count()
    invalid = client.post("/admin/opening-hours/copy", data={
        "source_salon_id": 99999, "destination_salon_id": luz_id,
        "source_weekday": 0, "destination_weekdays": [6],
        "schedule_type": "both", "confirmed": "yes",
    })
    assert invalid.status_code == 302
    with app.app_context():
        assert SalonSchedulePeriod.query.count() == original_count
    valid = client.post("/admin/opening-hours/copy", data={
        "source_salon_id": luz_id, "destination_salon_id": lagos_id,
        "source_weekday": 0, "destination_weekdays": [6],
        "schedule_type": "both", "confirmed": "yes",
    })
    assert valid.status_code == 302
    with app.app_context():
        assert SalonSchedulePeriod.query.filter_by(
            salon_id=lagos_id, weekday=6, schedule_type="opening"
        ).one().start_time == time(10)
        assert SalonSchedulePeriod.query.filter_by(
            salon_id=lagos_id, weekday=6, schedule_type="online_booking"
        ).one().start_time == time(9)


def test_copy_only_opening_does_not_replace_online_and_rejects_invalid_destination(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, luz, _, _ = _catalog()
        lagos_id, luz_id = lagos.id, luz.id
        original_online = SalonSchedulePeriod.query.filter_by(
            salon_id=luz_id, weekday=1, schedule_type="online_booking"
        ).one().start_time
    response = client.post("/admin/opening-hours/copy", data={
        "source_salon_id": lagos_id, "destination_salon_id": luz_id,
        "source_weekday": 0, "destination_weekdays": [1],
        "schedule_type": "opening", "confirmed": "yes",
    })
    assert response.status_code == 302
    invalid = client.post("/admin/opening-hours/copy", data={
        "source_salon_id": lagos_id, "destination_salon_id": 99999,
        "source_weekday": 0, "destination_weekdays": [1],
        "schedule_type": "opening", "confirmed": "yes",
    })
    assert invalid.status_code == 302
    with app.app_context():
        assert SalonSchedulePeriod.query.filter_by(
            salon_id=luz_id, weekday=1, schedule_type="opening"
        ).one().start_time == time(10)
        assert SalonSchedulePeriod.query.filter_by(
            salon_id=luz_id, weekday=1, schedule_type="online_booking"
        ).one().start_time == original_online


def test_salons_list_create_closed_edit_and_validation(app, client):
    with app.app_context():
        _authenticate(client)
        _catalog()
    assert client.get("/admin/salons").status_code == 200
    invalid = client.post("/admin/salons/new", data=_salon_data(slug="Letras Inválidas", email="bad", timezone="Mars/Olympus"))
    content = invalid.get_data(as_text=True)
    assert "slug" in content and "email válido" in content and "timezone IANA" in content
    response = client.post("/admin/salons/new", data=_salon_data())
    assert response.status_code == 302
    with app.app_context():
        salon = Salon.query.filter_by(slug="novo-salao").one()
        salon_id = salon.id
        assert SalonSchedulePeriod.query.filter_by(salon_id=salon.id).count() == 0
        assert salon.outlook_calendar_id is None
    edited = client.post(f"/admin/salons/{salon_id}/edit", data=_salon_data(name="Nome Editado", city="Portimão"))
    assert edited.status_code == 302
    with app.app_context():
        assert db.session.get(Salon, salon_id).name == "Nome Editado"
    duplicate = client.post("/admin/salons/new", data=_salon_data(name="Duplicado"))
    assert "slug já está" in duplicate.get_data(as_text=True)


def test_new_salon_copies_selected_hours_and_services_without_duplicates(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, _, service, _ = _catalog()
        source_id = lagos.id
        source_service_name = service.name_pt
    data = _salon_data(
        slug="copia-lagos", name="Cópia Lagos", copy_source_id=str(source_id),
        copy_schedule_mode="both", copy_services="yes",
        confirm_copy_services="yes",
    )
    response = client.post("/admin/salons/new", data=data)
    assert response.status_code == 302
    with app.app_context():
        copied = Salon.query.filter_by(slug="copia-lagos").one()
        assert SalonSchedulePeriod.query.filter_by(salon_id=copied.id).count() == 9
        copied_services = Service.query.join(ServiceCategory).filter(
            ServiceCategory.salon_id == copied.id, Service.name_pt == source_service_name
        ).all()
        assert len(copied_services) == 1
        assert SalonSchedulePeriod.query.filter_by(salon_id=source_id).count() == 9


def test_service_copy_is_idempotent(app):
    with app.app_context():
        source, destination, _, _ = _catalog()
        first = copy_services(source, destination)
        db.session.flush()
        second = copy_services(source, destination)
        db.session.commit()
        copied = Service.query.join(ServiceCategory).filter(
            ServiceCategory.salon_id == destination.id,
            Service.name_pt == "Gel",
        ).count()
        assert first == ["Gel"]
        assert second == []
        assert copied == 1


def test_salon_deactivation_requires_future_confirmation_and_hides_publicly(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, _, service, _ = _catalog()
        future = datetime.now(ZoneInfo("Europe/Lisbon")).date() + timedelta(days=10)
        booking = Booking(
            salon=lagos, service=service, service_price=20,
            service_duration_minutes=30, client_name="Futura",
            client_phone="912345678", appointment_date=future,
            appointment_time=time(10), status="confirmed",
        )
        db.session.add(booking)
        db.session.commit()
        salon_id, booking_id = lagos.id, booking.id
    blocked = client.post(f"/admin/salons/{salon_id}/toggle")
    assert "marcações futuras" in client.get(blocked.headers["Location"]).get_data(as_text=True)
    response = client.post(f"/admin/salons/{salon_id}/toggle", data={"confirm_future": "yes"})
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(Salon, salon_id).is_active is False
        assert db.session.get(Booking, booking_id) is not None
    welcome = client.get("/welcome").get_data(as_text=True)
    assert "Praia da Luz" in welcome and "Lagos" not in welcome


def test_staff_create_edit_search_assign_and_toggle_preserves_relations(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, luz, lagos_service, luz_service = _catalog()
        lagos_id, luz_id = lagos.id, luz.id
        lagos_service_id, luz_service_id = lagos_service.id, luz_service.id
    response = client.post("/admin/staff/new", data=_staff_data(
        (lagos_id, luz_id), (lagos_service_id, luz_service_id)
    ))
    assert response.status_code == 302
    with app.app_context():
        member = StaffMember.query.one()
        staff_id = member.id
        assert StaffSalonAssignment.query.count() == 2
        assert StaffServiceAssignment.query.count() == 2
    listing = client.get("/admin/staff?q=Daniela").get_data(as_text=True)
    assert "Daniela Teste" in listing
    edited = client.post(f"/admin/staff/{staff_id}/edit", data=_staff_data(
        (lagos_id,), (lagos_service_id,), name="Daniela Editada", display_order="3"
    ))
    assert edited.status_code == 302
    client.post(f"/admin/staff/{staff_id}/toggle")
    with app.app_context():
        member = db.session.get(StaffMember, staff_id)
        assert member.name == "Daniela Editada" and member.is_active is False
        assert StaffSalonAssignment.query.count() == 1
        assert StaffServiceAssignment.query.count() == 1


def test_staff_rejects_service_from_unassigned_salon_and_relationships_are_unique(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, _, lagos_service, luz_service = _catalog()
        lagos_id, lagos_service_id, luz_service_id = lagos.id, lagos_service.id, luz_service.id
    response = client.post("/admin/staff/new", data=_staff_data((lagos_id,), (luz_service_id,)))
    assert response.status_code == 200
    assert "serviços dos salões associados" in response.get_data(as_text=True)
    valid = client.post("/admin/staff/new", data=_staff_data(
        (lagos_id, lagos_id), (lagos_service_id, lagos_service_id)
    ))
    assert valid.status_code == 302
    with app.app_context():
        assert StaffSalonAssignment.query.count() == 1
        assert StaffServiceAssignment.query.count() == 1


def test_catalog_mobile_and_accessibility(app, client):
    with app.app_context():
        _authenticate(client)
        _catalog()
    salons = client.get("/admin/salons").get_data(as_text=True)
    staff = client.get("/admin/staff/new").get_data(as_text=True)
    css = client.get("/static/css/admin.css").get_data(as_text=True)
    assert "admin-entity-grid" in salons and 'data-staff-form' in staff
    assert "admin-inline-check" in staff and "@media (max-width: 700px)" in css
    assert "overflow-x: hidden" in css and "min-height: 44px" in css
