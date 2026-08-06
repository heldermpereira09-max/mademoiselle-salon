from datetime import date, datetime, time, timedelta

import pytest

from salon.app import db
from salon.booking_cancellation import (
    cancel_booking_by_token, create_cancellation_token, find_booking_by_token,
    token_state,
)
from salon.models.models import (
    AdminAuditLog, AdminUser, Booking, Customer, CustomerConsent, Salon, Service,
    ServiceCategory, StaffMember, StaffSalonAssignment, StaffSchedulePeriod, SalonSchedulePeriod,
    StaffServiceAssignment, WaitingListEntry, WaitingListOffer,
)
from salon.waiting_list_service import create_entry
from salon.whatsapp_service import WhatsAppResult


def data(app, with_waiting=False):
    salon = Salon(name="Lagos", slug="fase-6")
    category = ServiceCategory(salon=salon, name_pt="Facial", name_en="Facial")
    service = Service(category=category, name_pt="Limpeza", name_en="Clean", price=40, duration_minutes=60)
    staff = StaffMember(name="Ana")
    customer = Customer(name="Cliente", search_name="cliente", email="c@example.com",
                        phone="+351912345678", phone_normalized="+351912345678", preferred_language="pt")
    day = date.today() + timedelta(days=2)
    booking = Booking(customer=customer, client_name=customer.name, client_email=customer.email,
        client_phone=customer.phone, salon=salon, service=service, staff_member=staff,
        service_price=40, service_duration_minutes=60, appointment_date=day,
        appointment_time=time(10), status="confirmed", outlook_event_id="event-1")
    db.session.add_all([salon, category, service, staff, customer, booking]); db.session.flush()
    db.session.add_all([
        SalonSchedulePeriod(salon=salon, weekday=day.weekday(), start_time=time(9), end_time=time(18), schedule_type="online_booking"),
        StaffSalonAssignment(staff_member=staff, salon=salon),
        StaffServiceAssignment(staff_member=staff, service=service),
        StaffSchedulePeriod(staff_member=staff, salon=salon, weekday=day.weekday(), start_time=time(9), end_time=time(18)),
    ])
    db.session.commit()
    if with_waiting:
        create_entry(salon=salon, service=service, name="Espera", phone="923456789",
                     contact_consent=True, preferred_staff=staff,
                     preferences=[{"preferred_date": day, "start_time": time(9), "end_time": time(12)}])
    return booking


def enable(app):
    app.config.update(BOOKING_CANCEL_ENABLED=True, BOOKING_CANCEL_TOKEN_TTL_HOURS=24,
                      BOOKING_CANCEL_RATE_LIMIT="10/minute")


def patch_integrations(monkeypatch, *, whatsapp=True, email=True):
    outlook = []
    monkeypatch.setattr("salon.booking_cancellation.delete_calendar_event", lambda event: outlook.append(event) or True)
    monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_whatsapp",
        lambda booking: WhatsAppResult.success(200) if whatsapp else WhatsAppResult.failure("offline"))
    monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_email", lambda **kwargs: email)
    return outlook


def test_token_is_long_random_and_only_hash_is_persisted(app):
    enable(app)
    with app.app_context():
        booking = data(app)
        token = create_cancellation_token(booking)
        assert len(token) >= 40 and token not in booking.cancellation_token_hash
        assert find_booking_by_token(token).id == booking.id
        assert token_state(booking) == "valid"


def test_expired_invalid_and_past_tokens_are_rejected(app):
    enable(app)
    with app.app_context():
        booking = data(app)
        token = create_cancellation_token(booking)
        booking.cancellation_token_expires_at = datetime.utcnow() - timedelta(seconds=1); db.session.commit()
        assert token_state(booking) == "expired"
        assert find_booking_by_token("x" * 48) is None
        booking.cancellation_token_expires_at = datetime.utcnow() + timedelta(hours=1)
        booking.appointment_date = date.today() - timedelta(days=1); db.session.commit()
        assert token_state(booking) == "inactive"


def test_public_get_confirms_without_cancelling(app, client):
    enable(app)
    with app.app_context():
        booking = data(app); token = create_cancellation_token(booking); booking_id = booking.id
    response = client.get(f"/booking/cancel/{token}")
    assert response.status_code == 200
    assert all(text in response.get_data(as_text=True) for text in ("Lagos", "Limpeza", "Cliente", "Cancelar marcação"))
    with app.app_context():
        assert db.session.get(Booking, booking_id).status == "confirmed"


def test_confirmation_cancels_outlook_updates_crm_waitlist_and_notifies(app, client, monkeypatch):
    enable(app); outlook = patch_integrations(monkeypatch)
    with app.app_context():
        booking = data(app, with_waiting=True); token = create_cancellation_token(booking)
        booking_id, customer_id = booking.id, booking.customer_id
    response = client.post(f"/booking/cancel/{token}", environ_base={"REMOTE_ADDR": "203.0.113.8", "HTTP_USER_AGENT": "iPhone"})
    assert response.status_code == 200 and "cancelada com sucesso" in response.get_data(as_text=True)
    with app.app_context():
        booking = db.session.get(Booking, booking_id)
        customer = db.session.get(Customer, customer_id)
        assert booking.status == "cancelled" and booking.cancelled_by == "client"
        assert booking.cancellation_ip == "203.0.113.8" and booking.cancellation_user_agent == "iPhone"
        assert customer.cancellation_count == 1 and customer.last_cancellation_at
        assert WaitingListOffer.query.filter_by(status="pending").count() == 1
        assert booking.cancellation_notification_status == "whatsapp_sent"
        assert outlook == ["event-1"]


def test_email_is_fallback_and_never_sent_with_whatsapp_success(app, monkeypatch):
    enable(app)
    with app.app_context():
        booking = data(app); token = create_cancellation_token(booking)
        emails = []
        monkeypatch.setattr("salon.booking_cancellation.delete_calendar_event", lambda event: True)
        monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_whatsapp", lambda b: WhatsAppResult.failure("offline"))
        monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_email", lambda **kwargs: emails.append(kwargs) or True)
        result = cancel_booking_by_token(token)
        assert result.notification_status == "email_fallback_sent" and len(emails) == 1
        assert booking.cancellation_notification_channel == "email"
        assert booking.cancellation_notification_attempted_at
        assert booking.cancellation_notification_fallback is True
        assert AdminAuditLog.query.filter_by(
            action="booking_cancellation_notification_attempted"
        ).count() == 1
        assert AdminAuditLog.query.filter_by(
            action="booking_cancellation_email_sent", result="success"
        ).count() == 1


def test_disabled_whatsapp_uses_existing_email_infrastructure(app, monkeypatch):
    enable(app)
    with app.app_context():
        booking = data(app); token = create_cancellation_token(booking)
        calls = []
        monkeypatch.setattr("salon.booking_cancellation.delete_calendar_event", lambda event: True)
        monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_whatsapp",
                            lambda booking: WhatsAppResult.disabled())
        monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_email",
                            lambda **kwargs: calls.append(kwargs) or True)
        result = cancel_booking_by_token(token)
        assert result.notification_status == "email_fallback_sent"
        assert len(calls) == 1
        assert calls[0]["language"] == "pt"
        assert {"client_name", "salon_name", "service_name", "appointment"} <= calls[0].keys()


def test_no_duplicate_notification_after_whatsapp_success(app, monkeypatch):
    enable(app)
    with app.app_context():
        booking = data(app); token = create_cancellation_token(booking); emails = []
        monkeypatch.setattr("salon.booking_cancellation.delete_calendar_event", lambda event: True)
        monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_whatsapp",
                            lambda booking: WhatsAppResult.success(200))
        monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_email",
                            lambda **kwargs: emails.append(kwargs) or True)
        cancel_booking_by_token(token)
        assert emails == []
        assert booking.cancellation_notification_channel == "whatsapp"


def test_missing_email_and_explicitly_denied_consents_are_recorded(app, monkeypatch):
    enable(app)
    with app.app_context():
        booking = data(app); booking.client_email = None; booking.customer.email = None
        db.session.add_all([
            CustomerConsent(customer=booking.customer, consent_type="whatsapp",
                            granted=False, source="admin", text_version="1"),
            CustomerConsent(customer=booking.customer, consent_type="email",
                            granted=False, source="admin", text_version="1"),
        ])
        db.session.commit(); token = create_cancellation_token(booking)
        monkeypatch.setattr("salon.booking_cancellation.delete_calendar_event", lambda event: True)
        whatsapp = []
        monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_whatsapp",
                            lambda booking: whatsapp.append(booking) or WhatsAppResult.success(200))
        result = cancel_booking_by_token(token)
        assert result.notification_status == "no_consent"
        assert whatsapp == []
        assert booking.cancellation_notification_channel is None


def test_token_cannot_be_reused_and_is_audited(app, monkeypatch):
    enable(app); patch_integrations(monkeypatch)
    with app.app_context():
        booking = data(app); token = create_cancellation_token(booking)
        cancel_booking_by_token(token)
        with pytest.raises(ValueError, match="used"):
            cancel_booking_by_token(token)
        assert AdminAuditLog.query.filter_by(action="booking_cancellation_attempt", result="denied").count() == 1


def test_outlook_failure_does_not_block_local_cancellation(app, monkeypatch):
    enable(app)
    with app.app_context():
        booking = data(app); token = create_cancellation_token(booking); booking_id = booking.id
        monkeypatch.setattr("salon.booking_cancellation.delete_calendar_event", lambda event: (_ for _ in ()).throw(__import__("salon.graph", fromlist=["GraphError"]).GraphError("offline")))
        cancel_booking_by_token(token)
        persisted=db.session.get(Booking, booking_id)
        assert persisted.status == "cancelled"
        assert persisted.cancellation_outlook_status == "failed" and persisted.cancellation_outlook_error


def test_rate_limiting_blocks_brute_force(app, client):
    enable(app); app.config["BOOKING_CANCEL_RATE_LIMIT"] = "2/minute"
    assert client.get("/booking/cancel/" + "x" * 48, environ_base={"REMOTE_ADDR": "198.51.100.4"}).status_code == 200
    assert client.get("/booking/cancel/" + "y" * 48, environ_base={"REMOTE_ADDR": "198.51.100.4"}).status_code == 200
    assert client.get("/booking/cancel/" + "z" * 48, environ_base={"REMOTE_ADDR": "198.51.100.4"}).status_code == 429


def test_admin_detail_shows_security_metadata(app, client, monkeypatch):
    enable(app); patch_integrations(monkeypatch)
    with app.app_context():
        booking = data(app); token = create_cancellation_token(booking)
        cancel_booking_by_token(token, ip="203.0.113.9", user_agent="Mobile Safari")
        admin = AdminUser(name="Admin", email="a@example.com", role="superadmin", password_hash="x")
        db.session.add(admin); db.session.commit(); booking_id, admin_id = booking.id, admin.id
    with client.session_transaction() as session:
        session["admin_user_id"] = admin_id
    html = client.get(f"/admin/bookings/{booking_id}").get_data(as_text=True)
    assert "Cancelada pelo cliente" in html and "203.0.113.9" in html and "Mobile Safari" in html and "Utilizado" in html


def test_configuration_defaults_are_safe(app):
    assert app.config["BOOKING_CANCEL_ENABLED"] is False
    assert app.config["BOOKING_CANCEL_TOKEN_TTL_HOURS"] >= 1
    assert app.config["BOOKING_CANCEL_RATE_LIMIT"]


def test_admin_and_bottom_sheet_use_central_cancellation(app,client,monkeypatch):
    enable(app);outlook=patch_integrations(monkeypatch,whatsapp=False,email=True)
    with app.app_context():
        booking=data(app);booking_id=booking.id
        admin=AdminUser(name="Admin",email="central-cancel@example.com",role="superadmin",password_hash="x")
        db.session.add(admin);db.session.commit();admin_id=admin.id
    with client.session_transaction() as session:session["admin_user_id"]=admin_id
    calendar=client.get(f"/admin/calendar?date={date.today()+timedelta(days=2)}").get_data(as_text=True)
    assert "data-booking-cancel-form" in calendar and f"/admin/bookings/{booking_id}/cancel" in calendar
    response=client.post(f"/admin/bookings/{booking_id}/cancel",data={"reason":"Pedido telefónico"})
    assert response.status_code==302 and outlook==["event-1"]
    with app.app_context():
        booking=db.session.get(Booking,booking_id)
        assert booking.status=="cancelled" and booking.cancelled_by=="admin"
        assert booking.cancellation_outlook_status=="removed"
        assert booking.cancellation_notification_status=="email_fallback_sent"


def test_manual_notification_resend_is_audited_and_idempotent(app,client,monkeypatch):
    enable(app);patch_integrations(monkeypatch,whatsapp=False,email=False)
    with app.app_context():
        booking=data(app);token=create_cancellation_token(booking);cancel_booking_by_token(token)
        booking_id=booking.id
        admin=AdminUser(name="Admin",email="resend@example.com",role="superadmin",password_hash="x")
        db.session.add(admin);db.session.commit();admin_id=admin.id
        sent=[];monkeypatch.setattr("salon.booking_cancellation.send_booking_cancellation_email",lambda **kwargs:sent.append(kwargs) or True)
    with client.session_transaction() as session:session["admin_user_id"]=admin_id
    assert client.post(f"/admin/bookings/{booking_id}/resend-cancellation").status_code==302
    assert len(sent)==1
    assert client.post(f"/admin/bookings/{booking_id}/resend-cancellation").status_code==302
    assert len(sent)==1
    with app.app_context():assert AdminAuditLog.query.filter_by(action="resend_booking_cancellation_notification").count()==2
