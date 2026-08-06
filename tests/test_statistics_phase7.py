from datetime import date, datetime, time, timedelta
from decimal import Decimal

from werkzeug.datastructures import MultiDict
from sqlalchemy import event

from salon.app import db
from salon.models.models import (
    AdminAuditLog, AdminUser, Booking, Customer, CustomerSalonReviewState,
    Salon, Service, ServiceCategory, StaffBlock, StaffMember,
    WaitingListEntry, WaitingListOffer,
)
from salon.statistics_service import build_statistics, format_eur


def _admin(client, *, superadmin=True, salon=None, permissions=()):
    user = AdminUser(name="Admin", email=f"stats-{superadmin}-{len(permissions)}@example.com", role="superadmin" if superadmin else "staff", primary_salon_id=salon.id if salon else None)
    user.set_password("password"); user.set_permissions(permissions); db.session.add(user); db.session.commit()
    with client.session_transaction() as session: session["admin_user_id"] = user.id
    return user


def _data(today):
    lagos = Salon(name="Lagos", slug="lagos")
    luz = Salon(name="Praia da Luz", slug="praia-da-luz")
    lagos_category = ServiceCategory(salon=lagos, name_pt="Manicure", name_en="Manicure")
    luz_category = ServiceCategory(salon=luz, name_pt="Massagem", name_en="Massage")
    manicure = Service(category=lagos_category, name_pt="Manicure histórica", name_en="Historic manicure", duration_minutes=99, price=999, active=True)
    massage = Service(category=luz_category, name_pt="Massagem", name_en="Massage", duration_minutes=60, price=60, active=True)
    staff = StaffMember(name="Daniela")
    customer = Customer(name="Cliente", phone="912345600", phone_normalized="+351912345600", created_at=datetime.combine(today, time(8)))
    db.session.add_all([lagos, luz, lagos_category, luz_category, manicure, massage, staff, customer]); db.session.flush()
    rows = [
        Booking(customer=customer, salon=lagos, service=manicure, staff_member=staff, client_name="Cliente", client_phone=customer.phone, service_price=Decimal("25.50"), service_duration_minutes=30, appointment_date=today, appointment_time=time(10), status="completed"),
        Booking(customer=customer, salon=lagos, service=manicure, client_name="Cliente", client_phone=customer.phone, service_price=Decimal("30.00"), service_duration_minutes=45, appointment_date=today + timedelta(days=1), appointment_time=time(11), status="confirmed"),
        Booking(customer=customer, salon=lagos, service=manicure, client_name="Cliente", client_phone=customer.phone, service_price=Decimal("40.00"), service_duration_minutes=30, appointment_date=today, appointment_time=time(12), status="cancelled", cancelled_by="client"),
        Booking(customer=customer, salon=luz, service=massage, staff_member=staff, client_name="Cliente", client_phone=customer.phone, service_price=Decimal("60.00"), service_duration_minutes=60, appointment_date=today, appointment_time=time(14), status="completed"),
        Booking(customer=customer, salon=lagos, service=manicure, client_name="Cliente", client_phone=customer.phone, service_price=Decimal("20.00"), service_duration_minutes=30, appointment_date=today - timedelta(days=2), appointment_time=time(10), status="completed"),
    ]
    db.session.add_all(rows); db.session.flush()
    entry = WaitingListEntry(customer_id=customer.id, client_name=customer.name, client_phone=customer.phone, language="pt", contact_consent=True, salon_id=lagos.id, any_salon=False, service_id=manicure.id, category_id=lagos_category.id, status="offered", created_at=datetime.combine(today, time(9)))
    db.session.add(entry); db.session.flush()
    db.session.add(WaitingListOffer(entry_id=entry.id, salon_id=lagos.id, staff_member_id=staff.id, starts_at=datetime.combine(today + timedelta(days=1), time(10)), expires_at=datetime.combine(today + timedelta(days=1), time(11)), status="accepted", token_hash="a" * 64, booking_id=rows[1].id, created_at=datetime.combine(today, time(9, 5))))
    db.session.add(CustomerSalonReviewState(customer_id=customer.id, salon_id=lagos.id, requests_sent=3, limit_reached_at=datetime.combine(today, time(9))))
    db.session.commit()
    return lagos, luz, manicure, staff, customer


def test_statistics_financial_snapshots_filters_and_previous_period(app, client):
    today = date.today()
    with app.app_context():
        lagos, luz, service, staff, customer = _data(today); admin = _admin(client); admin_id = admin.id
        args = MultiDict([("start", (today - timedelta(days=1)).isoformat()), ("end", (today + timedelta(days=1)).isoformat())])
        report = build_statistics(args, admin, today=today)
        assert report["metrics"]["realized"] == Decimal("85.50")
        assert report["metrics"]["predicted"] == Decimal("30.00")
        assert report["metrics"]["lost"] == Decimal("40.00")
        assert report["metrics"]["average_ticket"] == Decimal("42.75")
        assert report["previous"]["realized"] == Decimal("20.00")
        assert report["comparison"]["realized"]["percent"] is not None
        assert format_eur(Decimal("1245.50")) == "1 245,50 €"
    response = client.get("/admin/statistics", query_string={"start": today.isoformat(), "end": (today + timedelta(days=1)).isoformat(), "salon_id": lagos.id})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "25,50 €" in html and "999" not in html
    assert "Sem funcionária atribuída" in html


def test_statistics_permissions_and_salon_restriction_hide_financial(app, client):
    today = date.today()
    with app.app_context():
        lagos, luz, *_ = _data(today)
        limited = _admin(client, superadmin=False, salon=lagos, permissions=("statistics_view", "statistics_staff"))
        limited_id, lagos_id, luz_id = limited.id, lagos.id, luz.id
    response = client.get("/admin/statistics", query_string={"start": today.isoformat(), "end": (today + timedelta(days=1)).isoformat(), "salon_id": luz_id})
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and "Praia da Luz" not in html
    assert "Valor dos serviços concluídos" not in html
    with app.app_context():
        user = db.session.get(AdminUser, limited_id); user.set_permissions(()); db.session.commit()
    assert client.get("/admin/statistics").status_code == 403
    assert client.get("/admin/statistics/export.csv").status_code == 403


def test_occupancy_excludes_closed_time_and_general_blocks_and_zero_is_safe(app, client):
    today = date.today()
    with app.app_context():
        lagos, *_ = _data(today); admin = _admin(client)
        before = build_statistics(MultiDict([("start", today.isoformat()), ("end", today.isoformat()), ("salon_id", str(lagos.id))]), admin, today=today)
        db.session.add(StaffBlock(salon_id=lagos.id, staff_member_id=None, block_type="closure", starts_at=datetime.combine(today, time(10)), ends_at=datetime.combine(today, time(12)), is_active=True)); db.session.commit()
        after = build_statistics(MultiDict([("start", today.isoformat()), ("end", today.isoformat()), ("salon_id", str(lagos.id))]), admin, today=today)
        assert after["metrics"]["available_minutes"] <= before["metrics"]["available_minutes"]
        closed_day = today + timedelta(days=(6 - today.weekday()) % 7 or 7)
        zero = build_statistics(MultiDict([("start", closed_day.isoformat()), ("end", closed_day.isoformat()), ("salon_id", str(lagos.id))]), admin, today=today)
        assert zero["metrics"]["occupancy"] is None


def test_waitlist_reviews_services_customers_and_dashboard(app, client):
    today = date.today()
    with app.app_context():
        lagos, *_ = _data(today); _admin(client)
    response = client.get("/admin/statistics", query_string={"start": today.isoformat(), "end": (today + timedelta(days=1)).isoformat()})
    html = response.get_data(as_text=True)
    for text in ("Lista de Espera", "Ofertas aceites", "Pedidos de avaliação", "Limite atingido", "Manicure histórica", "Clientes", "Daniela"):
        assert text in html
    dashboard = client.get("/admin/").get_data(as_text=True)
    assert "Valor previsto hoje" in dashboard and "Ver estatísticas" in dashboard


def test_csv_export_permission_audit_and_injection_protection(app, client):
    today = date.today()
    with app.app_context():
        lagos, luz, service, *_ = _data(today); service.name_pt = "=HYPERLINK('bad')"; admin = _admin(client); db.session.commit()
    response = client.get("/admin/statistics/export.csv", query_string={"export":"services", "start":today.isoformat(), "end":(today + timedelta(days=1)).isoformat()})
    assert response.status_code == 200
    assert response.data.startswith(b"\xef\xbb\xbf")
    assert "'=HYPERLINK" in response.get_data(as_text=True)
    with app.app_context(): assert AdminAuditLog.query.filter_by(action="statistics_export").count() == 1


def test_statistics_query_count_does_not_grow_per_booking(app, client):
    today = date.today()
    with app.app_context():
        _data(today); admin = _admin(client)
        executed = []
        def count_query(*args): executed.append(args[0])
        event.listen(db.engine, "before_cursor_execute", count_query)
        try:
            build_statistics(MultiDict([("start", today.isoformat()), ("end", (today + timedelta(days=1)).isoformat())]), admin, today=today)
        finally:
            event.remove(db.engine, "before_cursor_execute", count_query)
        assert len(executed) < 35
