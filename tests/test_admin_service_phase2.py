from salon.app import db
from salon.models.models import (
    AdminUser, Booking, Customer, Salon, Service, ServiceCategory,
    StaffMember, StaffServiceAssignment,
)


def _login(client, *, superadmin=True, permissions=()):
    user = AdminUser(
        name="Principal" if superadmin else "Funcionária",
        email=("principal" if superadmin else "staff") + "@example.com",
        role="superadmin" if superadmin else "staff",
        is_active=True,
    )
    user.set_password("password-long-enough")
    user.set_permissions(permissions)
    db.session.add(user)
    db.session.commit()
    with client.session_transaction() as session:
        session["admin_user_id"] = user.id
    return user


def _salons():
    first = Salon(name="Lagos", slug="phase2-lagos")
    second = Salon(name="Praia da Luz", slug="phase2-luz")
    db.session.add_all([first, second])
    db.session.commit()
    return first, second


def _service(salon, *, name="Massagem"):
    category = ServiceCategory(salon=salon, name_pt="Massagens", name_en="Massages", icon="massage")
    service = Service(
        category=category, name_pt=name, name_en=name, description_pt="Descrição PT",
        description_en="Description EN", price=40, duration_minutes=60, active=True,
    )
    db.session.add_all([category, service])
    db.session.commit()
    return category, service


def test_category_creation_for_multiple_salons_skips_duplicates(app, client):
    with app.app_context():
        _login(client)
        first, second = _salons()
        db.session.add(ServiceCategory(salon=first, name_pt="Facial", name_en="Facial", icon="facial"))
        db.session.commit()
        ids = first.id, second.id
    response = client.post("/admin/service-categories/new", data={
        "salon_ids": [str(ids[0]), str(ids[1])], "name_pt": "Facial",
        "name_en": "Facial", "icon": "facial", "display_order": "2", "is_active": "yes",
    })
    assert response.status_code == 302
    with app.app_context():
        categories = ServiceCategory.query.filter_by(name_pt="Facial").all()
        assert {item.salon_id for item in categories} == set(ids)
        assert len(categories) == 2


def test_icon_library_includes_none_and_supported_visual_choices(app, client):
    with app.app_context():
        _login(client)
        _salons()
    html = client.get("/admin/service-categories/new").get_data(as_text=True)
    assert 'value="none"' in html
    assert 'value="massage"' in html
    assert 'value="lashes"' in html
    assert 'class="admin-icon-option"' in html


def test_service_requires_bilingual_descriptions(app, client):
    with app.app_context():
        _login(client)
        salon, _ = _salons()
        category = ServiceCategory(salon=salon, name_pt="Unhas", name_en="Nails")
        db.session.add(category); db.session.commit()
        ids = salon.id, category.id
    response = client.post("/admin/services/new", data={
        "salon_id": ids[0], "category_id": ids[1], "name_pt": "Gel", "name_en": "Gel",
        "price": "20", "duration_minutes": "30",
    })
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "descrição em português" in html and "descrição em inglês" in html


def test_only_superadmin_can_manage_users_and_delete(app, client):
    with app.app_context():
        _login(client, superadmin=False, permissions={"users", "services", "categories"})
        salon, _ = _salons()
        category, service = _service(salon)
        ids = category.id, service.id
    assert client.get("/admin/users").status_code == 403
    assert client.post(f"/admin/services/{ids[1]}/delete", data={"confirmed": "yes"}).status_code == 403
    assert client.post(f"/admin/service-categories/{ids[0]}/delete", data={"confirmed": "yes"}).status_code == 403


def test_superadmin_creates_user_with_permissions_and_associations(app, client):
    with app.app_context():
        _login(client)
        salon, _ = _salons()
        member = StaffMember(name="Ana", email="ana@example.com")
        db.session.add(member); db.session.commit()
        ids = salon.id, member.id
    response = client.post("/admin/users/new", data={
        "name": "Ana", "email": "ana.user@example.com", "password": "a-secure-password",
        "language": "en", "staff_member_id": ids[1], "primary_salon_id": ids[0],
        "permissions": ["calendar", "booking_edit"], "is_active": "yes",
    })
    assert response.status_code == 302
    with app.app_context():
        user = AdminUser.query.filter_by(email="ana.user@example.com").one()
        assert not user.is_superadmin and user.permissions == {"calendar", "booking_edit"}
        assert user.staff_member_id == ids[1] and user.primary_salon_id == ids[0]


def test_permissions_are_enforced_server_side(app, client):
    with app.app_context():
        _login(client, superadmin=False, permissions={"calendar"})
    assert client.get("/admin/bookings").status_code == 200
    assert client.get("/admin/services").status_code == 403
    assert client.get("/admin/staff").status_code == 403
    assert client.get("/admin/opening-hours").status_code == 403


def test_physical_delete_only_when_service_never_used(app, client):
    with app.app_context():
        _login(client)
        salon, _ = _salons()
        _, unused = _service(salon, name="Nunca usado")
        unused_id = unused.id
    assert client.post(f"/admin/services/{unused_id}/delete", data={"confirmed": "yes"}).status_code == 302
    with app.app_context():
        assert db.session.get(Service, unused_id) is None


def test_delete_used_or_associated_service_is_blocked(app, client):
    with app.app_context():
        _login(client)
        salon, _ = _salons()
        _, service = _service(salon)
        member = StaffMember(name="Beatriz")
        db.session.add(member); db.session.flush()
        db.session.add(StaffServiceAssignment(staff_member=member, service=service))
        db.session.commit(); service_id = service.id
    response = client.post(f"/admin/services/{service_id}/delete", data={"confirmed": "yes"}, follow_redirects=True)
    assert "não pode ser eliminado" in response.get_data(as_text=True)
    with app.app_context(): assert db.session.get(Service, service_id) is not None


def test_independent_prices_when_copying_category(app, client):
    with app.app_context():
        _login(client)
        source, destination = _salons()
        category, first = _service(source, name="Relaxamento")
        second = Service(category=category, name_pt="Pedras", name_en="Stones", description_pt="PT", description_en="EN", price=55, duration_minutes=60)
        db.session.add(second); db.session.commit()
        ids = category.id, destination.id, first.id, second.id
    response = client.post("/admin/services/copy", data={
        "mode": "category", "source_id": ids[0], "destination_salon_id": ids[1],
        "confirmed": "yes", f"price_{ids[2]}": "42.50", f"price_{ids[3]}": "61.00",
    })
    assert response.status_code == 302
    with app.app_context():
        copied = Service.query.join(ServiceCategory).filter(ServiceCategory.salon_id == ids[1]).order_by(Service.name_pt).all()
        assert {item.name_pt: item.price for item in copied} == {"Pedras": 61.0, "Relaxamento": 42.5}


def test_forms_have_back_breadcrumb_confirmation_and_dirty_guard(app, client):
    with app.app_context():
        _login(client)
        salon, _ = _salons()
        _, service = _service(salon)
        service_id = service.id
    html = client.get(f"/admin/services/{service_id}/edit").get_data(as_text=True)
    assert "← Voltar" in html and "admin-breadcrumbs" in html
    assert "data-dirty-form" in html and "Guardar alterações?" in html
    script = client.get("/static/js/admin.js").get_data(as_text=True)
    assert "beforeunload" in script and "alterações não guardadas" in script
