import logging
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from salon.app import db
from salon.models.models import (
    AdminUser, Booking, Salon, Service, ServiceCategory, StaffMember,
    StaffSalonAssignment, StaffServiceAssignment,
)


def _authenticate(client):
    admin = AdminUser(name="Admin Serviços", email="services-admin@example.com", is_active=True)
    admin.set_password("correct-password")
    db.session.add(admin)
    db.session.commit()
    with client.session_transaction() as session:
        session["admin_user_id"] = admin.id


def _catalog():
    lagos = Salon(name="Lagos", slug="lagos")
    luz = Salon(name="Praia da Luz", slug="praia-da-luz")
    manicure = ServiceCategory(salon=lagos, name_pt="Manicure", name_en="Manicure", icon="hand", display_order=2)
    pedicure = ServiceCategory(salon=luz, name_pt="Pedicure", name_en="Pedicure", icon="sparkles", display_order=1)
    gel = Service(category=manicure, name_pt="Gel", name_en="Gel", description_pt="PT", description_en="EN", duration_minutes=30, price=20, active=True, display_order=2)
    spa = Service(category=pedicure, name_pt="SPA", name_en="SPA", duration_minutes=45, price=30, active=True, display_order=1)
    db.session.add_all([lagos, luz, gel, spa])
    db.session.commit()
    return lagos, luz, manicure, pedicure, gel, spa


def _category_data(salon_id, **overrides):
    data = {"salon_id": str(salon_id), "name_pt": "Faciais", "name_en": "Facials", "icon": "flower", "display_order": "3", "is_active": "yes"}
    data.update(overrides)
    return data


def _service_data(salon_id, category_id, **overrides):
    data = {"salon_id": str(salon_id), "category_id": str(category_id), "name_pt": "Tratamento", "name_en": "Treatment", "description_pt": "Descrição", "description_en": "Description", "price": "35.50", "duration_minutes": "45", "display_order": "4", "active": "yes"}
    data.update(overrides)
    return data


@pytest.mark.parametrize("path", ["/admin/services", "/admin/services/new", "/admin/service-categories", "/admin/service-categories/new"])
def test_service_catalog_requires_authentication(client, path):
    response = client.get(path)
    assert response.status_code == 302 and "/admin/login" in response.headers["Location"]


def test_category_list_create_edit_duplicate_order_and_toggle_confirmation(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, _, _, _, _, _ = _catalog()
        lagos_id = lagos.id
    assert client.get("/admin/service-categories").status_code == 200
    created = client.post("/admin/service-categories/new", data=_category_data(lagos_id))
    assert created.status_code == 302
    with app.app_context():
        category = ServiceCategory.query.filter_by(name_pt="Faciais").one()
        category_id = category.id
        assert category.display_order == 3 and category.is_active
    duplicate = client.post("/admin/service-categories/new", data=_category_data(lagos_id))
    assert "Já existe" in duplicate.get_data(as_text=True)
    edited = client.post(f"/admin/service-categories/{category_id}/edit", data=_category_data(lagos_id, name_pt="Rosto", name_en="Face", display_order="1"))
    assert edited.status_code == 302
    with app.app_context():
        category = db.session.get(ServiceCategory, category_id)
        service = Service(category=category, name_pt="Ativo", name_en="Active", duration_minutes=30, price=10, active=True)
        db.session.add(service); db.session.commit()
    blocked = client.post(f"/admin/service-categories/{category_id}/toggle")
    assert blocked.status_code == 302
    with app.app_context(): assert db.session.get(ServiceCategory, category_id).is_active
    client.post(f"/admin/service-categories/{category_id}/toggle", data={"confirm_active_services": "yes"})
    with app.app_context():
        assert not db.session.get(ServiceCategory, category_id).is_active
        assert Service.query.filter_by(category_id=category_id).count() == 1


def test_service_listing_filters_search_create_edit_and_validation(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, luz, manicure, pedicure, gel, _ = _catalog()
        ids = lagos.id, luz.id, manicure.id, pedicure.id, gel.id
    lagos_id, luz_id, manicure_id, pedicure_id, gel_id = ids
    listing = client.get("/admin/services", query_string={"salon_id": lagos_id, "q": "Gel", "state": "active"}).get_data(as_text=True)
    assert "Gel" in listing and "SPA" not in listing and "funcionária(s)" in listing
    invalid = client.post("/admin/services/new", data=_service_data(lagos_id, pedicure_id, price="-1", duration_minutes="20"))
    content = invalid.get_data(as_text=True)
    assert "categoria válida deste salão" in content and "preço válido" in content and "múltipla de 15" in content
    created = client.post("/admin/services/new", data=_service_data(lagos_id, manicure_id))
    assert created.status_code == 302
    duplicate = client.post("/admin/services/new", data=_service_data(lagos_id, manicure_id))
    assert "Já existe" in duplicate.get_data(as_text=True)
    with app.app_context(): new_id = Service.query.filter_by(name_pt="Tratamento").one().id
    edited = client.post(f"/admin/services/{new_id}/edit", data=_service_data(lagos_id, manicure_id, price="42.00", duration_minutes="60", display_order="1"))
    assert edited.status_code == 302
    with app.app_context():
        service = db.session.get(Service, new_id)
        assert service.price == 42 and service.duration_minutes == 60 and service.display_order == 1


def test_service_staff_assignment_validates_salon(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, luz, manicure, _, _, _ = _catalog()
        member = StaffMember(name="Daniela", is_active=True)
        db.session.add(member); db.session.flush()
        db.session.add(StaffSalonAssignment(staff_member=member, salon=lagos, is_active=True)); db.session.commit()
        lagos_id, category_id, member_id = lagos.id, manicure.id, member.id
        other = StaffMember(name="Outra", is_active=True)
        db.session.add(other); db.session.flush()
        db.session.add(StaffSalonAssignment(staff_member=other, salon=luz, is_active=True)); db.session.commit()
        other_id = other.id
    invalid = client.post("/admin/services/new", data=_service_data(lagos_id, category_id, staff_ids=[str(other_id)]))
    assert "trabalham neste salão" in invalid.get_data(as_text=True)
    valid = client.post("/admin/services/new", data=_service_data(lagos_id, category_id, staff_ids=[str(member_id)]))
    assert valid.status_code == 302
    with app.app_context(): assert StaffServiceAssignment.query.one().staff_member_id == member_id


def test_service_deactivation_with_future_booking_preserves_snapshots_and_history(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, _, _, _, gel, _ = _catalog()
        future = datetime.now(ZoneInfo("Europe/Lisbon")).date() + timedelta(days=10)
        booking = Booking(salon=lagos, service=gel, service_price=Decimal("20.00"), service_duration_minutes=30, client_name="Histórica", client_phone="912345678", appointment_date=future, appointment_time=time(10), status="confirmed")
        db.session.add(booking); db.session.commit()
        service_id, booking_id = gel.id, booking.id
    blocked = client.post(f"/admin/services/{service_id}/toggle")
    assert blocked.status_code == 302
    client.post(f"/admin/services/{service_id}/toggle", data={"confirm_future": "yes"})
    with app.app_context():
        service = db.session.get(Service, service_id); booking = db.session.get(Booking, booking_id)
        assert not service.active and booking.service_price == Decimal("20.00") and booking.service_duration_minutes == 30
        service.price, service.duration_minutes = 999, 120; db.session.commit()
        assert booking.service_price == Decimal("20.00") and booking.service_duration_minutes == 30
    detail = client.get(f"/admin/bookings/{booking_id}").get_data(as_text=True)
    assert "atualmente inativo" in detail and "Gel" in detail


def test_public_only_shows_active_categories_services_and_stable_order(app, client):
    with app.app_context():
        lagos, _, manicure, _, gel, _ = _catalog()
        first = Service(category=manicure, name_pt="Primeiro", name_en="First", duration_minutes=15, price=5, active=True, display_order=1)
        hidden = Service(category=manicure, name_pt="Oculto", name_en="Hidden", duration_minutes=15, price=5, active=False, display_order=0)
        db.session.add_all([first, hidden]); db.session.commit()
        manicure_id = manicure.id
        gel_id = gel.id
    with client.session_transaction() as session: session["salon_slug"] = "lagos"; session["lang"] = "pt"
    payload = client.get("/api/services").get_json()
    names = [item["name"] for item in payload[0]["services"]]
    assert names == ["Primeiro", "Gel"] and "Oculto" not in names
    with app.app_context():
        db.session.get(ServiceCategory, manicure_id).is_active = False
        db.session.commit()
    assert client.get("/api/services").get_json() == []
    response = client.post("/book", data={"service_id": gel_id, "client_name": "X", "client_phone": "912345678", "appointment_date": "2026-12-01", "appointment_time": "10:00"})
    assert response.status_code == 200
    with app.app_context(): assert Booking.query.count() == 0


@pytest.mark.parametrize("mode", ["service", "category", "salon"])
def test_copy_service_category_or_salon_requires_confirmation_and_copies_without_staff(app, client, mode):
    with app.app_context():
        _authenticate(client)
        lagos, luz, manicure, _, gel, _ = _catalog()
        member = StaffMember(name="Associada"); db.session.add(member); db.session.flush()
        db.session.add_all([StaffSalonAssignment(staff_member=member, salon=lagos), StaffServiceAssignment(staff_member=member, service=gel)]); db.session.commit()
        source_id = {"service": gel.id, "category": manicure.id, "salon": lagos.id}[mode]
        destination_id = luz.id
    preview = client.post("/admin/services/copy", data={"mode": mode, "source_id": source_id, "destination_salon_id": destination_id})
    assert preview.status_code == 200 and "Confirmar cópia" in preview.get_data(as_text=True)
    result = client.post("/admin/services/copy", data={"mode": mode, "source_id": source_id, "destination_salon_id": destination_id, "confirmed": "yes", "price_override": "25.00"})
    assert result.status_code == 302
    with app.app_context():
        copied = Service.query.join(ServiceCategory).filter(ServiceCategory.salon_id == destination_id, Service.name_pt == "Gel").one()
        assert copied.price == 25 and copied.duration_minutes == 30
        assert StaffServiceAssignment.query.filter_by(service_id=copied.id).count() == 0
        assert Booking.query.count() == 0


def test_copy_existing_is_ignored_unless_explicit_update(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, luz, _, _, gel, _ = _catalog()
        equivalent_category = ServiceCategory(
            salon=luz,
            name_pt=gel.category.name_pt,
            name_en=gel.category.name_en,
            icon=gel.category.icon,
        )
        existing = Service(category=equivalent_category, name_pt="Gel", name_en="Gel", duration_minutes=15, price=5, active=True)
        db.session.add_all([equivalent_category, existing]); db.session.commit()
        source_id, destination_id, existing_id = gel.id, luz.id, existing.id
    base = {"mode": "service", "source_id": source_id, "destination_salon_id": destination_id, "confirmed": "yes"}
    client.post("/admin/services/copy", data=base)
    with app.app_context(): assert db.session.get(Service, existing_id).price == 5
    base["update_existing"] = "yes"; client.post("/admin/services/copy", data=base)
    with app.app_context():
        assert db.session.get(Service, existing_id).price == 20
        assert Service.query.join(ServiceCategory).filter(ServiceCategory.salon_id == destination_id, Service.name_pt == "Gel").count() == 1


def test_service_admin_mobile_accessibility_and_audit(app, client, caplog):
    caplog.set_level(logging.INFO)
    with app.app_context(): _authenticate(client); lagos, _, manicure, _, _, _ = _catalog(); lagos_id, category_id = lagos.id, manicure.id
    response = client.post("/admin/services/new", data=_service_data(lagos_id, category_id))
    assert response.status_code == 302 and "create_service" in caplog.text
    page = client.get("/admin/services").get_data(as_text=True); css = client.get("/static/css/admin.css").get_data(as_text=True)
    assert "admin-entity-grid" in page and "@media (max-width: 700px)" in css and "overflow-x: hidden" in css
