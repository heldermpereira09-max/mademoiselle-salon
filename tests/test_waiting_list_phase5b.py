from datetime import datetime, time, timedelta

from salon.app import db
from salon.models.models import (
    AdminAuditLog, AdminUser, Booking, Customer, Salon, SalonSchedulePeriod,
    Service, ServiceCategory, StaffMember, StaffSalonAssignment,
    StaffSchedulePeriod, StaffServiceAssignment, WaitingListOffer,
)
from salon.waiting_list_operations import (
    ReleasedSlot, calendar_opportunities, process_expired_and_advance,
    process_released_slot, safe_process_released_slot, scan_waiting_list,
)
from salon.waiting_list_service import create_entry


def setup_data():
    salon = Salon(name="Operacional", slug="operacional")
    category = ServiceCategory(salon=salon, name_pt="Facial", name_en="Facial")
    service = Service(category=category, name_pt="Limpeza", name_en="Clean", price=40, duration_minutes=60)
    staff = StaffMember(name="Ana")
    db.session.add_all([salon, category, service, staff]); db.session.flush()
    for weekday in range(7):
        db.session.add(SalonSchedulePeriod(salon=salon, weekday=weekday, start_time=time(9), end_time=time(18), schedule_type="online_booking"))
        db.session.add(StaffSchedulePeriod(staff_member=staff, salon=salon, weekday=weekday, start_time=time(9), end_time=time(18)))
    db.session.add_all([StaffSalonAssignment(staff_member=staff, salon=salon), StaffServiceAssignment(staff_member=staff, service=service)])
    db.session.commit()
    return salon, service, staff


def add_entry(salon, service, name, phone, priority=0):
    return create_entry(salon=salon, service=service, name=name, phone=phone,
                        contact_consent=True, priority=priority)


def future_slot(salon, service, staff, origin="test"):
    day = datetime.now() + timedelta(days=2)
    start = day.replace(hour=10, minute=0, second=0, microsecond=0)
    return ReleasedSlot(salon, start, start + timedelta(hours=2), service, staff,
                        origin=origin, event_reference=f"{origin}:1")


def test_released_slot_selects_priority_and_is_idempotent(app):
    with app.app_context():
        salon, service, staff = setup_data()
        add_entry(salon, service, "Primeiro", "911111111")
        selected = add_entry(salon, service, "Prioritário", "922222222", 10)
        slot = future_slot(salon, service, staff)
        first = process_released_slot(slot)
        second = process_released_slot(slot)
        assert first["offer"].entry_id == selected.id
        assert second["offer"] is None
        assert WaitingListOffer.query.filter_by(status="pending").count() == 1


def test_expiration_invalidates_token_and_advances_to_next(app):
    with app.app_context():
        salon, service, staff = setup_data()
        first = add_entry(salon, service, "Primeiro", "911111111", 10)
        second = add_entry(salon, service, "Segundo", "922222222")
        result = process_released_slot(future_slot(salon, service, staff))
        old_hash = result["offer"].token_hash
        result["offer"].expires_at = datetime.utcnow() - timedelta(seconds=1); db.session.commit()
        summary = process_expired_and_advance()
        assert summary["expired"] == 1 and summary["advanced"] == 1
        assert db.session.get(WaitingListOffer, result["offer"].id).token_hash != old_hash
        assert WaitingListOffer.query.filter_by(status="pending", entry_id=second.id).count() == 1


def test_scan_command_is_idempotent_and_sends_nothing(app):
    with app.app_context():
        salon, service, _ = setup_data()
        add_entry(salon, service, "Cliente", "933333333")
        first = scan_waiting_list(days=4)
        second = scan_waiting_list(days=4)
        assert first["offers"] == 1 and second["offers"] == 0
        assert WaitingListOffer.query.filter_by(status="pending").count() == 1


def test_cli_commands_report_summary(app):
    runner = app.test_cli_runner()
    with app.app_context():
        salon, service, _ = setup_data()
        add_entry(salon, service, "Cliente", "944444444")
    assert runner.invoke(args=["waiting-list-scan"]).exit_code == 0
    assert "ofertas criadas" in runner.invoke(args=["waiting-list-scan"]).output
    assert runner.invoke(args=["waiting-list-process-expired"]).exit_code == 0


def test_calendar_indicator_and_mobile_bottom_sheet(app, client):
    with app.app_context():
        salon, service, _ = setup_data()
        add_entry(salon, service, "Cliente", "955555555")
        admin = AdminUser(name="Admin", email="admin@x.pt", role="superadmin", password_hash="x")
        db.session.add(admin); db.session.commit()
        admin_id = admin.id
        selected = (datetime.now() + timedelta(days=2)).date()
        assert calendar_opportunities(selected)
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    response = client.get(f"/admin/calendar?view=day&date={selected.isoformat()}")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Lista de espera:" in html and "data-waitlist-sheet" in html and "data-waitlist-indicator" in html


def test_booking_cancellation_creates_offer_and_audit(app, client):
    with app.app_context():
        salon, service, staff = setup_data()
        waiting = add_entry(salon, service, "Espera", "966666666")
        customer = Customer(name="Marcado", search_name="marcado", phone="977777777", phone_normalized="977777777")
        start = future_slot(salon, service, staff).starts_at
        booking = Booking(customer=customer, client_name=customer.name, client_phone=customer.phone,
            salon=salon, service=service, staff_member=staff, service_price=40,
            service_duration_minutes=60, appointment_date=start.date(), appointment_time=start.time(), status="confirmed")
        admin = AdminUser(name="Admin", email="admin@x.pt", role="superadmin", password_hash="x")
        db.session.add_all([booking, admin]); db.session.commit()
        booking_id, admin_id, waiting_id = booking.id, admin.id, waiting.id
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    response = client.post(f"/admin/bookings/{booking_id}/cancel")
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(Booking, booking_id).status == "cancelled"
        assert WaitingListOffer.query.filter_by(entry_id=waiting_id, status="pending").count() == 1
        assert AdminAuditLog.query.filter_by(action="waiting_list_opportunity_detected").count() == 1


def test_waiting_list_failure_does_not_undo_primary_operation(app, monkeypatch):
    with app.app_context():
        salon, service, staff = setup_data()
        slot = future_slot(salon, service, staff, "resilience")
        monkeypatch.setattr("salon.waiting_list_operations.process_released_slot", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        result = safe_process_released_slot(slot)
        assert result["error"] is True
        assert AdminAuditLog.query.filter_by(action="waiting_list_processing_error").count() == 1
