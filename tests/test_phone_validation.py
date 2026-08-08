from datetime import date, time, timedelta
import secrets
from unittest.mock import patch

import pytest

from salon.app import db
from salon.booking_workflow import create_booking
from salon.models.models import AdminUser, Salon, Service, ServiceCategory, WaitingListEntry
from salon.phone_numbers import (
    POPULAR_PHONE_REGIONS,
    SUPPORTED_PHONE_REGIONS,
    country_for_phone,
    normalize_phone,
    phone_country_choices,
    phone_matches_other_country,
)
from salon.waiting_list_service import create_entry
from salon.whatsapp_service import WhatsAppResult, normalize_whatsapp_number


@pytest.mark.parametrize(
    ("country", "value", "expected"),
    [
        ("PT", "912345678", "+351912345678"),
        ("PT", "912 345 678", "+351912345678"),
        ("PT", "912-345-678", "+351912345678"),
        ("GB", "7700900123", "+447700900123"),
        ("IE", "085 123 4567", "+353851234567"),
        ("ES", "612 345 678", "+34612345678"),
        ("FR", "06 12 34 56 78", "+33612345678"),
        ("DE", "0151 23456789", "+4915123456789"),
        ("NL", "06-12345678", "+31612345678"),
        ("BR", "11 96123-4567", "+5511961234567"),
        ("US", "202-555-0123", "+12025550123"),
        ("CA", "416 555 0123", "+14165550123"),
        ("JP", "090-1234-5678", "+819012345678"),
        ("PT", "+447700900123", "+447700900123"),
        ("PT", "(+351) 912 345 678", "+351912345678"),
    ],
)
def test_supported_countries_are_normalized_to_e164(country, value, expected):
    assert normalize_phone(value, country) == expected


@pytest.mark.parametrize("value", ["", "123", "91234567800000", "not a phone"])
def test_impossible_or_invalid_numbers_are_rejected(value):
    assert normalize_phone(value, "PT") == ""


def test_country_selection_is_used_but_explicit_prefix_takes_precedence():
    assert normalize_phone("7700900123", "PT") == ""
    assert phone_matches_other_country("7700900123", "PT")
    assert normalize_phone("+447700900123", "PT") == "+447700900123"
    assert country_for_phone("+33612345678") == "FR"


def test_local_number_is_strictly_mobile_for_selected_region():
    assert normalize_phone("912345678", "FR") == ""
    assert normalize_phone("0612345678", "FR") == "+33612345678"
    assert normalize_phone("912345678", "PT") == "+351912345678"
    assert normalize_phone("+351912345678", "FR") == "+351912345678"
    assert normalize_phone("+33612345678", "PT") == "+33612345678"


def test_country_options_cover_library_without_duplicates_and_are_localized():
    choices_pt = phone_country_choices("pt")
    pt = {item["code"]: item for item in choices_pt}
    en = {item["code"]: item for item in phone_country_choices("en")}
    assert set(pt) == SUPPORTED_PHONE_REGIONS
    assert len(pt) == len(choices_pt)
    assert tuple(item["code"] for item in choices_pt[:7]) == POPULAR_PHONE_REGIONS
    assert pt["GB"]["name"] == "Reino Unido" and pt["GB"]["calling_code"] == "+44"
    assert en["GB"]["name"] == "United Kingdom"
    remaining = [item["name"] for item in choices_pt if not item["popular"]]
    assert remaining == sorted(remaining, key=str.casefold)


def test_shared_calling_code_keeps_region_resolution_in_phonenumbers():
    assert normalize_phone("2025550123", "US") == "+12025550123"
    assert normalize_phone("4165550123", "CA") == "+14165550123"
    assert country_for_phone("+12025550123") == "US"
    assert country_for_phone("+14165550123") == "CA"


def test_whatsapp_uses_validated_international_number():
    assert normalize_whatsapp_number("+33612345678") == "33612345678"
    assert normalize_whatsapp_number("123") is None


def _catalog(slug):
    salon = Salon(name="Lagos", slug=slug, staff_selection_mode="disabled")
    category = ServiceCategory(salon=salon, name_pt="Unhas", name_en="Nails")
    service = Service(category=category, name_pt="Gel", name_en="Gel", price=20, duration_minutes=30)
    db.session.add_all([salon, category, service]); db.session.commit()
    return salon, service


def test_public_booking_renders_searchable_complete_country_selector(app, client):
    with app.app_context():
        _, service = _catalog("phone-public"); service_id = service.id
    with client.session_transaction() as session:
        session["salon_slug"] = "phone-public"
    html = client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    assert 'id="phone_country"' in html and 'value="PT" selected' in html
    assert "Portugal +351" in html and "Brasil +55" in html and "Irlanda +353" in html
    assert 'data-phone-country-search' in html
    assert "Mais utilizados" in html and "Todos os países e regiões" in html
    assert 'id="waitingPhoneCountry"' in html


def test_waiting_list_stores_selected_foreign_country_in_e164(app):
    with app.app_context():
        salon, service = _catalog("phone-waiting")
        entry = create_entry(
            salon=salon, service=service, name="Test Client", phone="11 96123-4567",
            phone_country="BR", contact_consent=True,
            preferences=[{"preferred_date": None, "weekday": 1, "start_time": time(9), "end_time": time(10), "any_time": False}],
        )
        assert db.session.get(WaitingListEntry, entry.id).client_phone == "+5511961234567"


def test_admin_booking_form_has_complete_searchable_country_selector(app, client):
    with app.app_context():
        admin = AdminUser(name="Daniela", email="phone-admin@example.com", is_active=True)
        admin.set_password("secret"); db.session.add(admin); db.session.commit(); admin_id = admin.id
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    html = client.get("/admin/bookings/new").get_data(as_text=True)
    assert 'id="phone_country"' in html and 'data-phone-country-search' in html
    assert "Reino Unido +44" in html and "Brasil +55" in html
    assert 'class="admin-phone-input-group"' in html


def test_public_invalid_phone_has_one_public_error_and_preserves_booking_state(app, client):
    with app.app_context():
        _, service = _catalog("phone-regression"); service_id = service.id
    with client.session_transaction() as session:
        session["salon_slug"] = "phone-regression"
    chosen_date = (date.today() + timedelta(days=10)).isoformat()
    response = client.post("/book", data={
        "service_id": service_id, "appointment_date": chosen_date,
        "appointment_time": "10:30", "client_name": "Test Client",
        "client_phone": "123", "phone_country": "PT",
        "client_email": "test@example.com", "notes": "Keep this note",
        "booking_consent_form_present": "yes",
    })
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert html.count("O número não é válido para o país selecionado.") == 1
    assert "O WhatsApp operacional exige um telefone válido." not in html
    assert f'value="{chosen_date}"' in html
    assert 'value="10:30" selected' in html and 'data-preserved-value="10:30"' in html
    assert 'value="123"' in html and "Keep this note" in html
    assert "if (dateInput?.value && getSelectedServiceId()) loadTimes();" in html


def test_public_phone_validation_endpoint_uses_same_backend_normalizer(app, client):
    invalid = client.post("/api/validate-phone", data={"country": "FR", "phone": "912345678"}).json
    assert invalid["valid"] is False and invalid["normalized"] is None
    assert invalid["message"] == "O número não é válido para o país selecionado."
    valid = client.post("/api/validate-phone", data={"country": "BR", "phone": "11 96123-4567"}).json
    assert valid["valid"] is True and valid["normalized"] == "+5511961234567"
    detected = client.post("/api/validate-phone", data={"country": "FR", "phone": "+351912345678"}).json
    assert detected["valid"] is True and detected["region"] == "PT"


def test_whatsapp_failure_never_invalidates_a_valid_booking(app):
    with app.app_context():
        salon, service = _catalog("phone-whatsapp-optional")
        with (
            patch("salon.booking_workflow.create_calendar_event", return_value="event-phone"),
            patch(
                "salon.booking_workflow.send_booking_confirmation_whatsapp",
                return_value=WhatsAppResult.failure("simulated unavailable"),
            ),
        ):
            result = create_booking(
                salon=salon, service=service, client_name="Test Client",
                client_phone="912345678", client_email="", language="pt",
                appointment_date=date.today() + timedelta(days=10),
                appointment_time=time(10),
            )
        assert result.booking.status == "confirmed"
        assert result.booking.client_phone == "+351912345678"
        assert result.notification.whatsapp.sent is False


def test_public_submission_token_is_idempotent(app, client):
    with app.app_context():
        salon, service = _catalog("lagos"); service_id = service.id
    with client.session_transaction() as session:
        session["salon_slug"] = "lagos"
    target = date.today() + timedelta(days=7)
    target += timedelta(days=(1 - target.weekday()) % 7)
    token = secrets.token_urlsafe(32)
    payload = {
        "submission_token": token, "service_id": service_id,
        "appointment_date": target.isoformat(), "appointment_time": "10:00",
        "client_name": "Idempotent Test", "client_phone": "912345678",
        "phone_country": "PT", "client_email": "", "notes": "",
    }
    calls = {"outlook": 0, "whatsapp": 0}
    with (
        patch("salon.booking_workflow.create_calendar_event", side_effect=lambda **kwargs: calls.__setitem__("outlook", calls["outlook"] + 1) or "one-event"),
        patch("salon.booking_workflow.send_booking_confirmation_whatsapp", side_effect=lambda booking: calls.__setitem__("whatsapp", calls["whatsapp"] + 1) or WhatsAppResult.failure("simulated")),
    ):
        first = client.post("/book", data=payload)
        second = client.post("/book", data=payload)
    assert first.status_code == second.status_code == 302
    assert first.headers["Location"] == second.headers["Location"]
    with app.app_context():
        from salon.models.models import Booking, Customer
        assert Booking.query.count() == 1
        assert Customer.query.one().total_bookings == 1
    assert calls == {"outlook": 1, "whatsapp": 1}


def test_country_search_and_submit_loading_are_accessible_and_non_submitting(app, client):
    with app.app_context():
        _, service = _catalog("phone-search-js"); service_id = service.id
    with client.session_transaction() as session:
        session["salon_slug"] = "phone-search-js"
    html = client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    for text in ("event.key === 'Enter'", "event.preventDefault()", "event.key === 'Escape'", "event.key === 'ArrowDown'", "Nenhum país encontrado."):
        assert text in html
    with client.session_transaction() as session:
        session["lang"] = "en"
    assert "No country found." in client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    assert "search.addEventListener('input', render)" in html
    assert "button.type = 'button'" in html
    assert "bookingSubmitting" in html and "button.disabled = true" in html
    assert "A confirmar marcação…" in html and "Confirming booking…" in html
    assert 'aria-busy="false"' in html and "data-submit-spinner" in html
