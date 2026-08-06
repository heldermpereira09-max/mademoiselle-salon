import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from salon.app import db
from salon.calendar_service import (
    build_calendar_week,
    month_visible_bounds,
    shift_month,
    week_bounds,
)
from salon.models.models import (
    AdminUser,
    Booking,
    Salon,
    Service,
    ServiceCategory,
)


LISBON_TZ = ZoneInfo("Europe/Lisbon")


def _authenticate(client):
    admin = AdminUser(
        name="Admin Calendário",
        email="calendar-admin@example.com",
        is_active=True,
    )
    admin.set_password("correct-password")
    db.session.add(admin)
    db.session.commit()
    with client.session_transaction() as session:
        session["admin_user_id"] = admin.id


def _catalog():
    salon = Salon(name="Lagos", slug="lagos")
    category = ServiceCategory(
        salon=salon,
        name_pt="Pedicure",
        name_en="Pedicure",
    )
    service = Service(
        category=category,
        name_pt="Pedicure Completa",
        name_en="Complete Pedicure",
        duration_minutes=30,
        price=25,
        active=True,
    )
    db.session.add_all([salon, category, service])
    db.session.commit()
    return salon, service


def _booking(salon, service, selected_date, start, name="Cliente Agenda", duration=60):
    booking = Booking(
        salon=salon,
        service=service,
        service_price=25,
        service_duration_minutes=duration,
        client_name=name,
        client_phone="+351912345600",
        appointment_date=selected_date,
        appointment_time=start,
        status="confirmed",
    )
    db.session.add(booking)
    db.session.commit()
    return booking


def _selected_salon_id(content):
    salon_select = content.split('<select id="salon_id"', 1)[1].split("</select>", 1)[0]
    match = re.search(r'<option value="(\d+)"\s+selected', salon_select)
    return int(match.group(1)) if match else None


def test_calendar_requires_admin(client):
    response = client.get("/admin/calendar")
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]


def test_calendar_defaults_to_today_and_renders_current_line(app, client):
    today = datetime.now(LISBON_TZ).date()
    with app.app_context():
        _authenticate(client)
        _catalog()

    response = client.get("/admin/calendar")
    content = response.get_data(as_text=True)
    assert response.status_code == 200
    assert f'data-calendar-date="{today.isoformat()}"' in content
    assert "09:00" in content
    assert "19:00" in content
    now = datetime.now(LISBON_TZ).time()
    if time(9, 0) <= now <= time(19, 0):
        assert "data-current-time-line" in content


def test_calendar_previous_next_and_direct_date(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        _catalog()

    content = client.get(
        "/admin/calendar", query_string={"date": selected.isoformat()}
    ).get_data(as_text=True)
    assert 'data-calendar-nav="previous"' in content
    assert "date=2026-08-11" in content
    assert 'data-calendar-nav="next"' in content
    assert "date=2026-08-13" in content
    assert f'value="{selected.isoformat()}"' in content


def test_calendar_loads_only_selected_day_and_positions_booking(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        booking = _booking(
            salon, service, selected, time(9, 30), duration=60
        )
        booking_id = booking.id
        _booking(
            salon,
            service,
            selected + timedelta(days=1),
            time(10, 0),
            name="Outro Dia",
        )

    content = client.get(f"/admin/calendar?date={selected.isoformat()}").get_data(
        as_text=True
    )
    assert "Cliente Agenda" in content
    assert "Outro Dia" not in content
    assert "--start-minute: 30" in content
    assert "--duration-minute: 60" in content
    assert f'href="/admin/bookings/{booking_id}"' in content
    assert "admin-calendar-event-blue" in content


def test_empty_slot_prefills_new_booking_date_and_time(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        salon, _ = _catalog()
        salon_id = salon.id

    calendar = client.get(f"/admin/calendar?date={selected.isoformat()}")
    content = calendar.get_data(as_text=True)
    assert (
        "/admin/bookings/new?date=2026-08-12&amp;time=09:00"
        f"&amp;salon_id={salon_id}" in content
    )

    form = client.get(
        "/admin/bookings/new",
        query_string={
            "date": "2026-08-12",
            "time": "09:15",
            "salon_id": salon_id,
        },
    )
    form_content = form.get_data(as_text=True)
    assert _selected_salon_id(form_content) == salon_id
    assert 'name="appointment_date" type="date"' in form_content
    assert 'value="2026-08-12"' in form_content
    assert 'name="appointment_time"' in form_content
    assert 'value="09:15" selected' in form_content
    assert 'value="09:15"' in form_content


def test_daily_empty_slots_include_each_lane_salon(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        lagos, _ = _catalog()
        praia = Salon(name="Praia da Luz", slug="praia-da-luz")
        db.session.add(praia)
        db.session.commit()
        lagos_id = lagos.id
        praia_id = praia.id

    content = client.get(f"/admin/calendar?date={selected.isoformat()}").get_data(
        as_text=True
    )
    base = "/admin/bookings/new?date=2026-08-12&amp;time=10:30&amp;salon_id="
    assert f"{base}{lagos_id}" in content
    assert f"{base}{praia_id}" in content

    lagos_form = client.get(
        "/admin/bookings/new",
        query_string={"date": selected, "time": "10:30", "salon_id": lagos_id},
    ).get_data(as_text=True)
    praia_form = client.get(
        "/admin/bookings/new",
        query_string={"date": selected, "time": "10:30", "salon_id": praia_id},
    ).get_data(as_text=True)
    assert _selected_salon_id(lagos_form) == lagos_id
    assert _selected_salon_id(praia_form) == praia_id


def test_new_booking_ignores_missing_unknown_and_invalid_salon_id(app, client):
    with app.app_context():
        _authenticate(client)
        salon, _ = _catalog()
        unknown_id = salon.id + 9999

    for query_string in (
        {},
        {"salon_id": unknown_id},
        {"salon_id": "not-an-id"},
    ):
        content = client.get(
            "/admin/bookings/new", query_string=query_string
        ).get_data(as_text=True)
        assert _selected_salon_id(content) is None


def test_calendar_conflicts_are_warned_and_not_overlaid(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        _booking(salon, service, selected, time(10, 0), name="Primeira")
        _booking(salon, service, selected, time(10, 15), name="Conflito")

    content = client.get(f"/admin/calendar?date={selected.isoformat()}").get_data(
        as_text=True
    )
    assert "Inconsistências encontradas" in content
    assert "Conflito" in content
    assert content.count("admin-calendar-event admin-calendar-event-") == 1


def test_calendar_mobile_styles_and_live_time_update(app, client):
    with app.app_context():
        _authenticate(client)
    css = client.get("/static/css/admin.css").get_data(as_text=True)
    javascript = client.get("/static/js/admin.js").get_data(as_text=True)
    assert "overflow: hidden" in css
    assert "--calendar-minute-height" in css
    assert "@media (max-width: 700px)" in css
    assert 'timeZone: "Europe/Lisbon"' in javascript
    assert "setInterval(updateCurrentTimeLines, 60000)" in javascript


def test_calendar_view_switcher_defaults_invalid_view_to_day(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        _catalog()

    content = client.get(
        "/admin/calendar", query_string={"view": "invalid", "date": selected}
    ).get_data(as_text=True)
    assert 'data-calendar-view="day"' in content
    assert 'href="/admin/calendar?view=week&amp;date=2026-08-12"' in content
    assert 'href="/admin/calendar?view=month&amp;date=2026-08-12"' in content
    assert 'aria-current="page">Dia</a>' in content


def test_week_view_starts_monday_groups_events_and_navigates_seven_days(app, client):
    selected = datetime(2026, 8, 12).date()  # Wednesday
    monday, sunday = week_bounds(selected)
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        _booking(salon, service, monday, time(9, 0), name="Cliente Segunda")
        _booking(salon, service, sunday, time(10, 0), name="Cliente Domingo")
        _booking(
            salon, service, sunday + timedelta(days=1), time(11, 0),
            name="Fora da Semana",
        )

    content = client.get(
        "/admin/calendar", query_string={"view": "week", "date": selected}
    ).get_data(as_text=True)
    assert monday.weekday() == 0
    assert sunday.weekday() == 6
    assert 'data-calendar-view="week"' in content
    assert "Cliente Segunda" in content
    assert "Cliente Domingo" in content
    assert "Fora da Semana" not in content
    assert "date=2026-08-05" in content
    assert "date=2026-08-19" in content
    assert content.index("Segunda-feira") < content.index("Domingo")


def test_week_view_booking_links_and_prefilled_new_booking(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        booking = _booking(salon, service, selected, time(14, 30))
        booking_id = booking.id

    content = client.get(
        "/admin/calendar", query_string={"view": "week", "date": selected}
    ).get_data(as_text=True)
    assert f'href="/admin/bookings/{booking_id}"' in content
    assert "/admin/bookings/new?date=2026-08-12" in content
    assert 'class="admin-week-day is-selected' in content


def test_month_bounds_cover_complete_monday_first_grid():
    selected = datetime(2027, 1, 15).date()
    start, end = month_visible_bounds(selected)
    assert start.weekday() == 0
    assert end.weekday() == 6
    assert start <= selected.replace(day=1) <= end
    assert (end - start).days + 1 in (35, 42)


def test_range_service_marks_today_in_lisbon(app):
    selected = datetime(2026, 8, 12).date()
    lisbon_now = datetime(2026, 8, 12, 12, 0, tzinfo=LISBON_TZ)
    with app.app_context():
        _catalog()
        calendar = build_calendar_week(selected, now=lisbon_now)
    today = next(day for day in calendar.days if day.date == selected)
    assert today.is_today is True
    assert today.is_selected is True


def test_month_navigation_crosses_year_and_preserves_view(app, client):
    selected = datetime(2027, 1, 15).date()
    assert shift_month(selected, -1).isoformat() == "2026-12-15"
    assert shift_month(selected, 1).isoformat() == "2027-02-15"
    with app.app_context():
        _authenticate(client)
        _catalog()

    content = client.get(
        "/admin/calendar", query_string={"view": "month", "date": selected}
    ).get_data(as_text=True)
    assert 'data-calendar-view="month"' in content
    assert "view=month&amp;date=2026-12-15" in content
    assert "view=month&amp;date=2027-02-15" in content
    assert 'aria-current="page">Mês</a>' in content


def test_month_view_limits_range_groups_and_summarizes_events(app, client):
    selected = datetime(2026, 8, 12).date()
    start, end = month_visible_bounds(selected)
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        bookings = [
            _booking(
                salon, service, selected, time(9 + index, 0),
                name=f"Cliente Mês {index}", duration=30,
            )
            for index in range(3)
        ]
        _booking(
            salon, service, end + timedelta(days=1), time(9, 0),
            name="Fora do Mês",
        )
        first_id = bookings[0].id

    content = client.get(
        "/admin/calendar", query_string={"view": "month", "date": selected}
    ).get_data(as_text=True)
    assert start.weekday() == 0 and end.weekday() == 6
    assert "Cliente Mês 0" in content
    assert "Fora do Mês" not in content
    assert "+1 marcações" in content
    assert f'href="/admin/bookings/{first_id}"' in content
    assert "view=day&amp;date=2026-08-12" in content
    assert "/admin/bookings/new?date=2026-08-12" in content


def test_week_and_month_preserve_conflict_warnings(app, client):
    selected = datetime(2026, 8, 12).date()
    with app.app_context():
        _authenticate(client)
        salon, service = _catalog()
        _booking(salon, service, selected, time(10, 0), name="Primeira Range")
        _booking(salon, service, selected, time(10, 15), name="Conflito Range")

    for view in ("week", "month"):
        content = client.get(
            "/admin/calendar", query_string={"view": view, "date": selected}
        ).get_data(as_text=True)
        assert "Inconsistências encontradas" in content
        assert "Conflito Range" in content


def test_calendar_range_views_have_mobile_safe_layout_and_accessibility(app, client):
    with app.app_context():
        _authenticate(client)
        _catalog()

    week = client.get("/admin/calendar?view=week&date=2026-08-12").get_data(
        as_text=True
    )
    month = client.get("/admin/calendar?view=month&date=2026-08-12").get_data(
        as_text=True
    )
    css = client.get("/static/css/admin.css").get_data(as_text=True)
    assert 'aria-label="Vista do calendário"' in week
    assert 'aria-label="Semana de 10/08/2026"' in week
    assert 'aria-label="Mês 08/2026"' in month
    assert "grid-template-columns: 1fr" in css
    assert ".admin-month-events { display: none; }" in css
    assert "overflow-x: hidden" in css
    assert "min-height: 44px" in css
