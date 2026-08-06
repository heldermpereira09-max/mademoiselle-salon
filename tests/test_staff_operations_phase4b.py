from datetime import datetime, time
from salon.app import db
from salon.models.models import AdminAuditLog, AdminUser, Salon, Service, ServiceCategory, StaffBlock, StaffMember, StaffSalonAssignment, StaffSchedulePeriod, StaffServiceAssignment

def _login(client):
    user=AdminUser(name="Admin",email="phase4b@example.com",role="superadmin",is_active=True); user.set_password("correct-password"); db.session.add(user); db.session.commit()
    with client.session_transaction() as session: session["admin_user_id"]=user.id

def _staff():
    salon=Salon(name="Lagos",slug="phase4b-lagos"); category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial"); service=Service(category=category,name_pt="Limpeza",name_en="Clean",description_pt="PT",description_en="EN",price=30,duration_minutes=60); staff=StaffMember(name="Ana"); db.session.add_all([salon,category,service,staff]); db.session.flush(); db.session.add_all([StaffSalonAssignment(staff_member=staff,salon=salon),StaffServiceAssignment(staff_member=staff,service=service)]); db.session.commit(); return salon,service,staff

def test_operational_profile_has_all_tabs(app,client):
    with app.app_context(): _login(client); _,_,staff=_staff(); staff_id=staff.id
    html=client.get(f"/admin/staff/{staff_id}/operations").get_data(as_text=True)
    for label in ("Informação","Horário","Bloqueios","Férias","Serviços","Comissões","Duração personalizada","Calendários","Recursos autorizados","Histórico"): assert label in html

def test_schedule_editor_validates_overlap_and_break(app,client):
    with app.app_context(): _login(client); _,_,staff=_staff(); staff_id=staff.id
    data={"weekday":"0","start_time":"09:00","end_time":"18:00","break_start":"13:00","break_end":"14:00"}
    assert client.post(f"/admin/staff/{staff_id}/schedule",data=data).status_code==302
    response=client.post(f"/admin/staff/{staff_id}/schedule",data={"weekday":"0","start_time":"10:00","end_time":"12:00"},follow_redirects=True)
    assert "sobrepõe" in response.get_data(as_text=True)
    with app.app_context(): assert StaffSchedulePeriod.query.count()==1

def test_vacation_block_conflict_and_history(app,client):
    with app.app_context(): _login(client); _,_,staff=_staff(); staff_id=staff.id
    data={"block_type":"vacation","starts_at":"2026-08-01T09:00","ends_at":"2026-08-05T18:00","reason":"Férias"}
    client.post(f"/admin/staff/{staff_id}/blocks",data=data)
    response=client.post(f"/admin/staff/{staff_id}/blocks",data={**data,"block_type":"meeting"},follow_redirects=True)
    assert "sobrepõe" in response.get_data(as_text=True)
    with app.app_context(): assert StaffBlock.query.count()==1

def test_calendar_and_buffer_settings_are_audited(app,client):
    with app.app_context(): _login(client); _,_,staff=_staff(); staff_id=staff.id
    response=client.post(f"/admin/staff/{staff_id}/calendar-settings",data={"calendar_provider":"google","calendar_name":"Ana","calendar_color":"#123456","calendar_id":"cal-1","booking_buffer_minutes":"20","calendar_active":"yes"})
    assert response.status_code==302
    with app.app_context():
        staff=db.session.get(StaffMember,staff_id); assert staff.calendar_provider=="google" and staff.booking_buffer_minutes==20
        assert AdminAuditLog.query.filter_by(action="update_staff_calendar").count()==1

def test_public_staff_modes_preserve_disabled_and_show_manual(app,client):
    with app.app_context():
        salon,_,_=_staff(); salon.staff_selection_mode="disabled"; db.session.commit(); slug=salon.slug
    with client.session_transaction() as session: session["salon_slug"]=slug; session["lang"]="pt"
    assert 'name="staff_member_id"' not in client.get("/book").get_data(as_text=True)
    with app.app_context(): Salon.query.filter_by(slug=slug).one().staff_selection_mode="manual"; db.session.commit()
    assert 'name="staff_member_id"' in client.get("/book").get_data(as_text=True)

def test_calendar_exposes_staff_view_and_filter(app,client):
    with app.app_context(): _login(client); _staff()
    html=client.get("/admin/calendar?view=day&group=staff").get_data(as_text=True)
    assert "Por funcionária" in html and 'name="staff_id"' in html
