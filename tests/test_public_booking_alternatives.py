from datetime import datetime, time, timedelta

from conftest import future_date, next_weekday

from salon.app import db
from salon.availability_service import find_nearest_available_slots
from salon.models.models import Salon, SalonSchedulePeriod, Service, ServiceCategory, StaffBlock


def make_catalog(client, slug="alternatives"):
    salon = Salon(name="Lagos", slug=slug, staff_selection_mode="disabled")
    category = ServiceCategory(salon=salon, name_pt="Massagem", name_en="Massage")
    service = Service(category=category, name_pt="Relaxante", name_en="Relax", price=50, duration_minutes=60)
    db.session.add_all([salon, category, service]); db.session.flush()
    for weekday in range(7):
        db.session.add(SalonSchedulePeriod(salon=salon, weekday=weekday, start_time=time(9), end_time=time(12), schedule_type="online_booking"))
    db.session.commit()
    with client.session_transaction() as session: session["salon_slug"] = salon.slug
    return salon, service


def test_nearest_search_is_chronological_limited_and_diverse(app, client, monkeypatch):
    with app.app_context():
        salon, service = make_catalog(client)
        anchor = future_date()
        monkeypatch.setattr("salon.availability_service.available_slots_for_date", lambda _salon, _service, day, **kwargs: ["09:00", "09:15", "09:30"] if day >= anchor + timedelta(days=1) else [])
        found = find_nearest_available_slots(salon, service, [anchor], max_days=14, max_results=4)
        assert found == [
            {"date": (anchor + timedelta(days=offset)).isoformat(), "time": "09:00"}
            for offset in range(1, 5)
        ]


def test_alternatives_prefer_two_hour_gap_and_different_day_parts(app, client, monkeypatch):
    with app.app_context():
        salon, service = make_catalog(client, "diverse-gaps")
        anchor = future_date()
        values = {
            anchor + timedelta(days=1): ["09:00", "09:15", "11:00", "14:00"],
            anchor + timedelta(days=2): ["10:00", "10:15", "17:00"],
        }
        monkeypatch.setattr("salon.availability_service.available_slots_for_date",
            lambda _salon, _service, day, **kwargs: values.get(day, []))
        found = find_nearest_available_slots(salon, service, [anchor], max_days=3,
            max_results=4, min_gap_minutes=120)
        assert found == [
            {"date":(anchor + timedelta(days=1)).isoformat(),"time":"09:00"},
            {"date":(anchor + timedelta(days=1)).isoformat(),"time":"14:00"},
            {"date":(anchor + timedelta(days=2)).isoformat(),"time":"10:00"},
            {"date":(anchor + timedelta(days=2)).isoformat(),"time":"17:00"},
        ]


def test_full_day_block_search_starts_after_exclusive_end_and_constrains_waitlist(app, client, monkeypatch):
    with app.app_context():
        salon, service = make_catalog(client, "blocked-alternatives")
        block_start = next_weekday(0)
        block_end = block_start + timedelta(days=3)
        block = StaffBlock(salon=salon, block_type="salon_full_day", starts_at=datetime.combine(block_start, time()), ends_at=datetime.combine(block_end, time()), is_active=True)
        db.session.add(block); db.session.commit()
        monkeypatch.setattr("salon.routes.get_calendar_events", lambda _day: [])
        monkeypatch.setattr("salon.availability_service.available_slots_for_date", lambda _salon, _service, day, **kwargs: ["09:00"] if day == block_end else [])
        response = client.get("/api/nearest-available-times", query_string={"date": (block_start + timedelta(days=1)).isoformat(), "service_id": service.id})
        assert response.status_code == 200
        payload = response.get_json()
        assert payload["blocked"] is True
        assert payload["blocked_until"] == (block_end - timedelta(days=1)).isoformat()
        assert payload["waitlist_min_date"] == block_end.isoformat()
        assert payload["nearby"] is True
        assert payload["alternatives"][0] == {"date": block_end.isoformat(), "time": "09:00"}


def test_alternative_endpoint_ignores_outlook_failure(app, client, monkeypatch):
    from salon.graph import GraphError
    with app.app_context():
        _, service = make_catalog(client, "alternative-error")
        monkeypatch.setattr("salon.routes.get_calendar_events", lambda _day: (_ for _ in ()).throw(GraphError("offline")))
        response = client.get("/api/nearest-available-times", query_string={"date": future_date().isoformat(), "service_id": service.id})
        assert response.status_code == 200
        assert "alternatives" in response.get_json()
