from datetime import datetime, time, timedelta

from conftest import next_weekday

import pytest

from salon.app import db
from salon.models.models import (
    AdminAuditLog, Customer, Salon, Service, ServiceCategory, StaffMember,
    StaffSalonAssignment, StaffSchedulePeriod, StaffServiceAssignment,
    WaitingListEntry, WaitingListHistory, WaitingListOffer,
)
from salon.waiting_list_service import (
    accept_offer, create_entry, create_offer, expire_offers,
    notification_payload, ranked_entries,
)


def data():
    salon = Salon(name="Lagos", slug="lagos")
    category = ServiceCategory(salon=salon, name_pt="Facial", name_en="Facial")
    service = Service(category=category, name_pt="Limpeza", name_en="Clean", price=40, duration_minutes=60)
    staff = StaffMember(name="Ana")
    db.session.add_all([salon, category, service, staff]); db.session.flush()
    db.session.add_all([
        StaffSalonAssignment(staff_member=staff, salon=salon),
        StaffServiceAssignment(staff_member=staff, service=service),
        StaffSchedulePeriod(staff_member=staff, salon=salon, weekday=2, start_time=time(9), end_time=time(18)),
    ])
    db.session.commit()
    return salon, service, staff


def entry(salon, service, name="Cliente", phone="912345678", priority=0):
    return create_entry(salon=salon, service=service, name=name, phone=phone,
        contact_consent=True, priority=priority,
        preferences=[{"weekday": 2, "start_time": time(9), "end_time": time(18)}])


def future_wednesday(hour=10):
    return datetime.combine(next_weekday(2), time(hour))


def test_entry_snapshots_customer_preferences_and_history(app):
    with app.app_context():
        salon, service, _ = data()
        result = entry(salon, service)
        assert result.customer_id and result.client_name == "Cliente"
        assert result.category_id == service.category_id
        assert result.preferences[0].weekday == 2
        assert [item.event for item in result.history] == ["created"]


def test_contact_consent_is_required(app):
    with app.app_context():
        salon, service, _ = data()
        with pytest.raises(ValueError):
            create_entry(salon=salon, service=service, name="C", phone="912345678")


def test_ranking_is_priority_then_entry_date_then_recurring(app):
    with app.app_context():
        salon, service, _ = data()
        low = entry(salon, service, "Low", "911111111")
        high = entry(salon, service, "High", "922222222", 10)
        start = future_wednesday(15)
        assert [item[0].id for item in ranked_entries(salon=salon, service=service, start=start)] == [high.id, low.id]


def test_offer_uses_hashed_single_use_token_and_notification_is_not_sent(app):
    with app.app_context():
        salon, service, staff = data()
        result = entry(salon, service)
        offer, token = create_offer(result, salon=salon, staff=staff, start=future_wednesday())
        assert token not in offer.token_hash and len(offer.token_hash) == 64
        payload = notification_payload(offer, "whatsapp")
        assert payload["template"] == "waiting_list_slot_available"
        assert payload["automatic_send"] is False
        duplicate, _ = create_offer(result, salon=salon, staff=staff, start=future_wednesday())
        assert duplicate is None


def test_expiration_returns_entry_to_waiting(app):
    with app.app_context():
        salon, service, staff = data()
        result = entry(salon, service)
        offer, _ = create_offer(result, salon=salon, staff=staff, start=future_wednesday())
        offer.expires_at = datetime.utcnow() - timedelta(seconds=1); db.session.commit()
        assert expire_offers() == 1
        assert offer.status == "expired" and result.status == "waiting"


def test_acceptance_creates_booking_updates_crm_and_token_cannot_be_reused(app, monkeypatch):
    monkeypatch.setattr("salon.booking_workflow.create_calendar_event", lambda **kwargs: "event")
    monkeypatch.setattr("salon.booking_workflow.send_whatsapp_with_email_fallback", lambda *args, **kwargs: None)
    with app.app_context():
        salon, service, staff = data()
        result = entry(salon, service)
        offer, token = create_offer(result, salon=salon, staff=staff, start=future_wednesday())
        booking = accept_offer(token)
        assert booking.customer_id == result.customer_id
        assert result.status == "completed" and offer.status == "accepted"
        assert result.customer.total_bookings == 1
        with pytest.raises(ValueError):
            accept_offer(token)


def test_public_website_join_prefills_entry(app, client):
    with app.app_context():
        salon, service, _ = data()
        service_id = service.id
    with client.session_transaction() as session:
        session["salon_slug"] = "lagos"
    response = client.post("/waiting-list", data={
        "service_id": service_id, "client_name": "Web", "client_phone": "933333333",
        "client_email": "web@example.com", "preferred_date": next_weekday(2).isoformat(),
            "start_time": "09:00", "end_time": "12:00", "time_preference":"custom",
            "contact_consent": "yes", "operational_acknowledgement":"yes", "contact_channel":"whatsapp",
    })
    assert response.status_code == 200
    with app.app_context():
        assert WaitingListEntry.query.one().client_email == "web@example.com"


def test_admin_permission_and_audit_for_cancel(app, client):
    from salon.models.models import AdminUser
    with app.app_context():
        salon, service, _ = data()
        result = entry(salon, service)
        administrator = AdminUser(name="Admin", email="admin@example.com", role="superadmin")
        administrator.set_password("password123")
        db.session.add(administrator); db.session.commit()
        admin_id, entry_id = administrator.id, result.id
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    response = client.post(f"/admin/waiting-list/{entry_id}/cancel", data={"confirmed":"yes","reason":"Pedido do cliente"})
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(WaitingListEntry, entry_id).status == "cancelled"
        assert AdminAuditLog.query.filter_by(action="waiting_list_cancel").count() == 1
        assert WaitingListHistory.query.filter_by(entry_id=entry_id, event="cancelled").count() == 1
