from datetime import datetime, time, timedelta
import logging
from unittest.mock import patch
from zoneinfo import ZoneInfo

from werkzeug.datastructures import MultiDict

from salon.app import db
from salon.models.models import (
    AdminUser,
    Booking,
    Salon,
    SalonSchedulePeriod,
    Service,
    ServiceCategory,
)
from salon.opening_hours_service import parse_periods


def _authenticate(client):
    admin = AdminUser(
        name="Admin Horários",
        email="hours-admin@example.com",
        is_active=True,
    )
    admin.set_password("correct-password")
    db.session.add(admin)
    db.session.commit()
    with client.session_transaction() as session:
        session["admin_user_id"] = admin.id


def _catalog():
    lagos = Salon(name="Lagos", slug="lagos")
    luz = Salon(name="Praia da Luz", slug="praia-da-luz")
    category = ServiceCategory(
        salon=lagos, name_pt="Manicure", name_en="Manicure"
    )
    service = Service(
        category=category,
        name_pt="Manicure",
        name_en="Manicure",
        duration_minutes=30,
        price=25,
        active=True,
    )
    db.session.add_all([lagos, luz, category, service])
    db.session.commit()
    return lagos, luz, service


def _schedule_form():
    data = MultiDict()
    for period in SalonSchedulePeriod.query.order_by(SalonSchedulePeriod.id):
        key = f"{period.schedule_type}__{period.salon_id}__{period.weekday}"
        if f"active__{key}" not in data:
            data.add(f"active__{key}", "yes")
        data.add(f"start__{key}", period.start_time.strftime("%H:%M"))
        data.add(f"end__{key}", period.end_time.strftime("%H:%M"))
    return data


def _replace_cell(data, schedule_type, salon_id, weekday, periods, active=True):
    key = f"{schedule_type}__{salon_id}__{weekday}"
    for prefix in ("active", "start", "end"):
        data.poplist(f"{prefix}__{key}")
    if active:
        data.add(f"active__{key}", "yes")
        for start, end in periods:
            data.add(f"start__{key}", start)
            data.add(f"end__{key}", end)


def _next_tuesday():
    today = datetime.now(ZoneInfo("Europe/Lisbon")).date()
    offset = (1 - today.weekday()) % 7
    return today + timedelta(days=offset or 7)


def test_opening_hours_requires_admin(client):
    response = client.get("/admin/opening-hours")
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]


def test_opening_hours_shows_initial_database_configuration(app, client):
    with app.app_context():
        _authenticate(client)
        _catalog()

    content = client.get("/admin/opening-hours").get_data(as_text=True)
    assert "Horários dos salões" in content
    assert "Horário de funcionamento" in content
    assert "Horário de marcações online" in content
    assert "Lagos" in content and "Praia da Luz" in content
    assert 'value="10:00"' in content
    assert 'value="18:00"' in content


def test_admin_edits_both_schedule_types_multiple_periods_and_closed_day(
    app, client, caplog
):
    caplog.set_level(logging.INFO)
    with app.app_context():
        _authenticate(client)
        lagos, luz, _ = _catalog()
        lagos_id, luz_id = lagos.id, luz.id
        data = _schedule_form()
        _replace_cell(
            data, "opening", lagos_id, 0,
            (("09:00", "13:00"), ("14:00", "19:00")),
        )
        _replace_cell(
            data, "online_booking", luz_id, 0, (("11:00", "12:30"),)
        )
        _replace_cell(data, "opening", luz_id, 4, (), active=False)

    response = client.post("/admin/opening-hours", data=data)
    assert response.status_code == 302
    with app.app_context():
        periods = SalonSchedulePeriod.query.filter_by(
            salon_id=lagos_id, weekday=0, schedule_type="opening"
        ).order_by(SalonSchedulePeriod.start_time).all()
        assert [(p.start_time, p.end_time) for p in periods] == [
            (time(9), time(13)), (time(14), time(19))
        ]
        assert SalonSchedulePeriod.query.filter_by(
            salon_id=luz_id, weekday=4, schedule_type="opening"
        ).count() == 0
        online = SalonSchedulePeriod.query.filter_by(
            salon_id=luz_id, weekday=0, schedule_type="online_booking"
        ).one()
        assert (online.start_time, online.end_time) == (time(11), time(12, 30))
    assert "admin_id=" in caplog.text and "previous=" in caplog.text


def test_schedule_validation_rejects_overlap_invalid_step_and_preserves_values(
    app, client
):
    with app.app_context():
        _authenticate(client)
        lagos, _, _ = _catalog()
        lagos_id = lagos.id
        data = _schedule_form()
        _replace_cell(
            data, "opening", lagos_id, 0,
            (("09:10", "13:00"), ("12:45", "14:00"), ("25:00", "26:00")),
        )
        original_count = SalonSchedulePeriod.query.count()

    response = client.post("/admin/opening-hours", data=data)
    content = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "intervalos de 15 minutos" in content
    assert "não podem sobrepor-se" in content
    assert "horas válidas" in content
    assert 'value="09:10"' in content
    with app.app_context():
        assert SalonSchedulePeriod.query.count() == original_count


def test_period_validation_rejects_duplicates_and_active_day_without_periods():
    _, duplicate_errors = parse_periods(
        ["09:00", "09:00"], ["10:00", "10:00"], True
    )
    _, empty_errors = parse_periods([], [], True)
    assert "Não são permitidos períodos duplicados." in duplicate_errors
    assert "Quando ativo, deve existir pelo menos um período." in empty_errors


def test_public_api_immediately_uses_updated_online_schedule(app, client):
    appointment_date = _next_tuesday()
    with app.app_context():
        lagos, _, service = _catalog()
        SalonSchedulePeriod.query.filter_by(
            salon_id=lagos.id,
            weekday=appointment_date.weekday(),
            schedule_type="online_booking",
        ).delete()
        db.session.add(
            SalonSchedulePeriod(
                salon=lagos,
                weekday=appointment_date.weekday(),
                start_time=time(16),
                end_time=time(17),
                schedule_type="online_booking",
            )
        )
        db.session.commit()
        service_id = service.id
    with client.session_transaction() as session:
        session["salon_slug"] = "lagos"
    with patch("salon.routes.get_calendar_events", return_value=[]):
        response = client.get(
            "/api/available-times",
            query_string={"date": appointment_date, "service_id": service_id},
        )
    assert response.get_json() == ["16:00", "16:15", "16:30"]


def test_public_contact_immediately_uses_updated_opening_hours(app, client):
    with app.app_context():
        lagos, _, _ = _catalog()
        SalonSchedulePeriod.query.filter_by(
            salon_id=lagos.id, weekday=0, schedule_type="opening"
        ).delete()
        db.session.add(
            SalonSchedulePeriod(
                salon=lagos,
                weekday=0,
                start_time=time(12),
                end_time=time(16),
                schedule_type="opening",
            )
        )
        db.session.commit()
    with client.session_transaction() as session:
        session["salon_slug"] = "lagos"
        session["lang"] = "pt"
    content = client.get("/contact").get_data(as_text=True)
    assert "Segunda-feira: 12:00–16:00" in content


def test_admin_warning_distinguishes_online_from_opening_hours(app, client):
    appointment_date = _next_tuesday() + timedelta(days=1)  # Wednesday
    with app.app_context():
        _authenticate(client)
        lagos, _, _ = _catalog()
        salon_id = lagos.id
    content = client.get(
        "/admin/bookings/new",
        query_string={
            "salon_id": salon_id,
            "date": appointment_date.isoformat(),
            "time": "10:00",
        },
    ).get_data(as_text=True)
    assert "não está disponível para marcações online" in content
    assert "fora do horário de funcionamento" not in content


def test_schedule_change_does_not_modify_existing_booking(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, _, service = _catalog()
        booking = Booking(
            salon=lagos,
            service=service,
            service_price=25,
            service_duration_minutes=30,
            client_name="Cliente Existente",
            client_phone="912345678",
            appointment_date=_next_tuesday(),
            appointment_time=time(10),
            status="confirmed",
            outlook_event_id="keep-event",
        )
        db.session.add(booking)
        db.session.commit()
        booking_id = booking.id
        data = _schedule_form()
        _replace_cell(data, "opening", lagos.id, 1, (("14:00", "18:00"),))

    response = client.post("/admin/opening-hours", data=data)
    assert response.status_code == 302
    with app.app_context():
        unchanged = db.session.get(Booking, booking_id)
        assert unchanged.appointment_time == time(10)
        assert unchanged.status == "confirmed"
        assert unchanged.outlook_event_id == "keep-event"


def test_hours_warning_scroll_focus_and_mobile_layout(app, client):
    with app.app_context():
        _authenticate(client)
        lagos, _, service = _catalog()
        sunday = _next_tuesday() + timedelta(days=5)
        data = {
            "salon_id": lagos.id,
            "service_id": service.id,
            "client_name": "Cliente Aviso",
            "client_phone": "912345678",
            "appointment_date": sunday.isoformat(),
            "appointment_time": "10:00",
        }
    content = client.post("/admin/bookings/new", data=data).get_data(as_text=True)
    javascript = client.get("/static/js/admin.js").get_data(as_text=True)
    css = client.get("/static/css/admin.css").get_data(as_text=True)
    assert 'id="booking-hours-warning"' in content
    assert 'tabindex="-1"' in content and 'aria-live="assertive"' in content
    assert "prefers-reduced-motion: reduce" in javascript
    assert "scrollIntoView" in javascript and "data-validation-priority" in content
    assert "@media (max-width: 700px)" in css
    assert ".admin-schedule-table" in css and "overflow-x: hidden" in css
