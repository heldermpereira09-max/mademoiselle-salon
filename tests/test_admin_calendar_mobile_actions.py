from datetime import date, time
from salon.app import db
from salon.models.models import AdminAuditLog, AdminUser, Booking, Customer, Salon, Service, ServiceCategory, StaffBlock, StaffMember, StaffSalonAssignment

def setup(client):
    admin=AdminUser(name="Admin",email="calendar-mobile@example.com",role="superadmin",is_active=True);admin.set_password("correct-password");salon=Salon(name="Lagos",slug="calendar-mobile");category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial");service=Service(category=category,name_pt="Limpeza",name_en="Clean",description_pt="PT",description_en="EN",price=20,duration_minutes=60);staff=StaffMember(name="Ana");db.session.add_all([admin,salon,category,service,staff]);db.session.flush();db.session.add(StaffSalonAssignment(staff_member=staff,salon=salon));db.session.commit()
    with client.session_transaction() as session:session["admin_user_id"]=admin.id
    return salon,service,staff

def test_empty_slot_opens_action_sheet_markup(app,client):
    with app.app_context():setup(client)
    html=client.get("/admin/calendar?date=2026-08-05").get_data(as_text=True)
    assert "data-calendar-empty" in html and "data-quick-sheet" in html
    assert "➕ Nova marcação" in html and "🚫 Novo bloqueio" in html

def test_calendar_block_form_prefills_touched_slot(app,client):
    with app.app_context():salon,_,staff=setup(client);ids=salon.id,staff.id
    html=client.get(f"/admin/calendar/blocks/new?salon_id={ids[0]}&staff_id={ids[1]}&date=2026-08-05&start_time=14:00&end_time=18:00").get_data(as_text=True)
    assert 'value="2026-08-05"' in html and 'value="14:00"' in html and 'value="18:00"' in html

def test_salon_wide_block_color_repetition_and_audit(app,client):
    with app.app_context():salon,_,_=setup(client);salon_id=salon.id
    response=client.post("/admin/calendar/blocks/new",data={"salon_id":salon_id,"block_type":"holiday","date":"2026-08-05","start_time":"09:00","end_time":"18:00","repeat":"weekly","occurrences":"2","reason":"Feriado"})
    assert response.status_code==302
    with app.app_context():
        blocks=StaffBlock.query.order_by(StaffBlock.starts_at).all();assert len(blocks)==2 and all(b.staff_member_id is None for b in blocks);assert all(b.color=="#7b1fa2" for b in blocks);assert AdminAuditLog.query.filter_by(action="create_calendar_block").count()==1

def test_booking_and_block_sheets_legend_and_accessible_alerts(app,client):
    with app.app_context():
        salon,service,staff=setup(client);customer=Customer(name="C",search_name="c",phone="1",phone_normalized="1");booking=Booking(customer=customer,client_name="C",client_phone="1",salon=salon,service=service,staff_member=staff,service_price=20,service_duration_minutes=60,appointment_date=date(2026,8,5),appointment_time=time(10),status="pending");db.session.add(booking);db.session.commit();bid=booking.id
    html=client.get("/admin/calendar?date=2026-08-05").get_data(as_text=True);assert "data-booking-sheet" in html and "Ações da marcação" in html and "Legenda" in html and "Sincronização" in html
    detail=client.get(f"/admin/bookings/{bid}").get_data(as_text=True);assert "Sincronização Outlook" in detail and 'role="alert"' in detail

def test_mobile_css_and_javascript_have_no_hover_dependency(client):
    css=client.get("/static/css/admin.css").get_data(as_text=True);js=client.get("/static/js/admin.js").get_data(as_text=True)
    assert "admin-bottom-sheet" in css and "safe-area-inset-bottom" in css and "min-height:52px" in css
    assert "data-calendar-empty" in js and "data-calendar-booking" in js and "Escape" in js

def test_week_and_month_use_the_shared_action_sheet(app,client):
    with app.app_context():setup(client)
    for view in ("week","month"):
        html=client.get(f"/admin/calendar?view={view}&date=2026-08-05").get_data(as_text=True)
        assert "data-quick-sheet" in html
        assert "data-calendar-empty" in html
        assert 'data-date="2026-08-05"' in html

def test_multi_day_block_in_multiple_salons_and_group_audit(app,client):
    with app.app_context():
        first,_,_=setup(client)
        second=Salon(name="Luz",slug="calendar-mobile-luz");db.session.add(second);db.session.commit()
        salon_ids=[first.id,second.id]
    response=client.post("/admin/calendar/blocks/new",data={
        "salon_ids":[str(value) for value in salon_ids],"block_type":"maintenance",
        "start_date":"2026-08-05","start_time":"09:00",
        "end_date":"2026-08-07","end_time":"18:00",
    })
    assert response.status_code==302
    with app.app_context():
        blocks=StaffBlock.query.order_by(StaffBlock.salon_id).all()
        assert len(blocks)==2 and len({block.recurrence_group for block in blocks})==1
        assert all(block.ends_at.date()==date(2026,8,7) for block in blocks)
        assert AdminAuditLog.query.filter_by(action="create_calendar_block_group").count()==1
    week=client.get("/admin/calendar?view=week&date=2026-08-05").get_data(as_text=True)
    month=client.get("/admin/calendar?view=month&date=2026-08-05").get_data(as_text=True)
    assert week.count("admin-calendar-block") >= 6
    assert "admin-month-block-indicator" in month

def test_invalid_interval_is_rejected(app,client):
    with app.app_context():salon,_,_=setup(client);salon_id=salon.id
    response=client.post("/admin/calendar/blocks/new",data={
        "salon_ids":str(salon_id),"block_type":"meeting",
        "start_date":"2026-08-06","start_time":"10:00",
        "end_date":"2026-08-05","end_time":"10:00",
    })
    assert response.status_code==400
    with app.app_context():assert StaffBlock.query.count()==0

def test_group_edit_and_individual_then_group_delete(app,client):
    with app.app_context():
        first,_,_=setup(client);second=Salon(name="Luz",slug="edit-group-luz")
        db.session.add(second);db.session.flush()
        group="group-test"
        db.session.add_all([
            StaffBlock(salon_id=first.id,block_type="meeting",starts_at=__import__("datetime").datetime(2026,8,5,9),ends_at=__import__("datetime").datetime(2026,8,5,10),recurrence_group=group),
            StaffBlock(salon_id=second.id,block_type="meeting",starts_at=__import__("datetime").datetime(2026,8,5,9),ends_at=__import__("datetime").datetime(2026,8,5,10),recurrence_group=group),
        ]);db.session.commit();block_id=StaffBlock.query.filter_by(salon_id=first.id).first().id
        salon_ids=[first.id,second.id]
    edited=client.post(f"/admin/calendar/blocks/{block_id}/edit",data={
        "salon_ids":[str(value) for value in salon_ids],"block_type":"training",
        "start_date":"2026-08-05","start_time":"11:00",
        "end_date":"2026-08-06","end_time":"12:00",
    })
    assert edited.status_code==302
    with app.app_context():
        blocks=StaffBlock.query.all();assert len(blocks)==2 and all(block.block_type=="training" for block in blocks)
        one_id=blocks[0].id
    assert client.post(f"/admin/calendar/blocks/{one_id}/delete").status_code==302
    with app.app_context():
        remaining=StaffBlock.query.one();remaining_id=remaining.id
    assert client.post(f"/admin/calendar/blocks/{remaining_id}/delete",data={"scope":"group"}).status_code==302
    with app.app_context():assert StaffBlock.query.count()==0
