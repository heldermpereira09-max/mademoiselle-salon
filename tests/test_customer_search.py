from datetime import date, time

import pytest

from salon.app import db
from salon.customer_service import (
    normalize_phone,
    normalize_search_text,
    resolve_customer,
)
from salon.models.models import (
    AdminUser,
    Booking,
    Customer,
    Salon,
    Service,
    ServiceCategory,
)


def _authenticate(client):
    admin = AdminUser(
        name="Admin Pesquisa",
        email="search-admin@example.com",
        is_active=True,
    )
    admin.set_password("correct-password")
    db.session.add(admin)
    db.session.commit()
    with client.session_transaction() as session:
        session["admin_user_id"] = admin.id


def _customer(name, phone, email=None, language="pt"):
    customer = Customer(
        name=name,
        search_name=normalize_search_text(name),
        phone=normalize_phone(phone),
        phone_normalized=normalize_phone(phone),
        email=email,
        preferred_language=language,
    )
    db.session.add(customer)
    db.session.commit()
    return customer


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("912345678", "+351912345678"),
        ("00351912345678", "+351912345678"),
        ("+351912345678", "+351912345678"),
        ("+447700900123", "+447700900123"),
        ("+34600111222", "+34600111222"),
    ],
)
def test_phone_normalization_is_e164(value, expected):
    assert normalize_phone(value) == expected


def test_resolve_customer_prevents_formatting_duplicates(app):
    with app.app_context():
        first = resolve_customer(
            "Ana", None, "00351912345678", language="pt"
        )
        db.session.add(first)
        db.session.commit()
        second = resolve_customer(
            "Ana Silva", "ana@example.com", "+351 912 345 678", language="en"
        )
        db.session.commit()

        assert first.id == second.id
        assert Customer.query.count() == 1
        assert second.phone == "+351912345678"
        assert second.phone_normalized == "+351912345678"
        assert second.search_name == "ana silva"


def test_customer_search_requires_admin(client):
    response = client.get("/admin/customers/search?q=Ana")
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]


@pytest.mark.parametrize(
    ("query", "expected_name"),
    [
        ("joao", "João Silva"),
        ("JOÃO", "João Silva"),
        ("912", "João Silva"),
        ("345", "João Silva"),
        ("+351", "João Silva"),
        ("35191", "João Silva"),
        ("cliente@example.com", "João Silva"),
    ],
)
def test_customer_search_by_name_phone_email_and_accents(
    app, client, query, expected_name
):
    with app.app_context():
        _authenticate(client)
        _customer(
            "João Silva",
            "+351 912 345 678",
            "cliente@example.com",
        )
        _customer("Maria Costa", "+351 969 000 111", "maria@example.com")

    response = client.get("/admin/customers/search", query_string={"q": query})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["results"][0]["name"] == expected_name
    assert len(payload["results"]) <= 10


def test_customer_search_summary_contains_history(app, client):
    with app.app_context():
        _authenticate(client)
        customer = _customer(
            "Ana Histórico", "912345679", "ana.history@example.com"
        )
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
        booking = Booking(
            customer=customer,
            salon=salon,
            service=service,
            service_price=25,
            service_duration_minutes=30,
            client_name=customer.name,
            client_phone=customer.phone,
            appointment_date=date(2026, 7, 12),
            appointment_time=time(10, 0),
            status="confirmed",
        )
        customer.last_visit = date(2026, 7, 12)
        customer.total_bookings = 3
        customer.total_spent = 75
        db.session.add_all([salon, category, service, booking])
        db.session.commit()

    result = client.get("/admin/customers/search?q=Historico").get_json()[
        "results"
    ][0]
    assert result["last_visit"] == "12/07/2026"
    assert result["total_bookings"] == 3
    assert result["important_notes"] is None
    assert "consents" not in result


def test_customer_search_is_limited_and_relevance_prefers_exact(app, client):
    with app.app_context():
        _authenticate(client)
        _customer("Ana", "912345600", "exact@example.com")
        for index in range(12):
            _customer(
                f"Ana Cliente {index:02d}",
                f"91345{index:04d}",
                f"ana{index}@example.com",
            )

    results = client.get("/admin/customers/search?q=ana").get_json()["results"]
    assert len(results) == 10
    assert results[0]["name"] == "Ana"


def test_customer_autocomplete_is_mobile_and_accessible(app, client):
    with app.app_context():
        _authenticate(client)
    html = client.get("/admin/bookings/new").get_data(as_text=True)
    css = client.get("/static/css/admin.css").get_data(as_text=True)
    javascript = client.get("/static/js/admin.js").get_data(as_text=True)

    assert 'role="combobox"' in html
    assert 'role="listbox"' in html
    assert 'name="customer_id" type="hidden"' in html
    assert "<select id=\"customer_id\"" not in html
    assert "min-height: 64px" in css
    assert 'event.key === "ArrowDown"' in javascript
    assert 'event.key === "Enter"' in javascript
    assert 'event.key === "Escape"' in javascript
    assert 'textContent = "Novo cliente"' in javascript
