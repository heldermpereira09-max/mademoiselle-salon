from datetime import date, datetime, time
from salon.app import db
from salon.models.models import AdminAuditLog, AdminUser, Booking, Customer, Resource, Salon, Service, ServiceCategory, ServiceResource, StaffMember, StaffResourceAssignment, StaffSalonAssignment, StaffSchedulePeriod, StaffServiceAssignment
from salon.staff_availability import validate_staff_assignment

def setup(client):
    admin=AdminUser(name="Admin",email="phase4c@example.com",role="superadmin",is_active=True); admin.set_password("correct-password"); salon=Salon(name="Lagos",slug="phase4c-lagos"); cat=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial"); service=Service(category=cat,name_pt="Limpeza",name_en="Clean",description_pt="PT",description_en="EN",price=30,duration_minutes=60); a=StaffMember(name="Ana",calendar_color="#123456"); b=StaffMember(name="Bia"); db.session.add_all([admin,salon,cat,service,a,b]); db.session.flush(); db.session.add_all([StaffSalonAssignment(staff_member=a,salon=salon),StaffSalonAssignment(staff_member=b,salon=salon),StaffServiceAssignment(staff_member=a,service=service),StaffServiceAssignment(staff_member=b,service=service)]); db.session.commit()
    with client.session_transaction() as s:s["admin_user_id"]=admin.id
    return salon,service,a,b

def test_direct_schedule_edit_and_overlap_audit(app,client):
    with app.app_context():
        _,_,staff,_=setup(client); p1=StaffSchedulePeriod(staff_member=staff,weekday=0,start_time=time(9),end_time=time(12)); p2=StaffSchedulePeriod(staff_member=staff,weekday=0,start_time=time(14),end_time=time(18)); db.session.add_all([p1,p2]); db.session.commit(); ids=staff.id,p1.id
    ok=client.post(f"/admin/staff/{ids[0]}/schedule/{ids[1]}/edit",data={"weekday":"1","start_time":"10:00","end_time":"13:00","is_active":"yes"}); assert ok.status_code==302
    conflict=client.post(f"/admin/staff/{ids[0]}/schedule/{ids[1]}/edit",data={"weekday":"0","start_time":"15:00","end_time":"17:00"}); assert conflict.status_code==409
    with app.app_context(): assert AdminAuditLog.query.filter_by(action="edit_staff_schedule").count()==1

def test_duplicate_period_and_copy_week_preview_replace(app,client):
    with app.app_context():
        _,_,a,b=setup(client); p=StaffSchedulePeriod(staff_member=a,weekday=0,start_time=time(9),end_time=time(12)); db.session.add(p); db.session.commit(); ids=a.id,b.id,p.id
    assert client.post(f"/admin/staff/{ids[0]}/schedule/{ids[2]}/duplicate",data={"weekday":"2"}).status_code==302
    preview=client.post(f"/admin/staff/{ids[0]}/schedule/copy-week",data={"target_staff_id":ids[1],"days":["0","2"]}); assert preview.status_code==200 and "Pré-visualizar" in preview.get_data(as_text=True)
    client.post(f"/admin/staff/{ids[0]}/schedule/copy-week",data={"target_staff_id":ids[1],"days":["0","2"],"mode":"replace","confirmed":"yes"})
    with app.app_context(): assert StaffSchedulePeriod.query.filter_by(staff_member_id=ids[1]).count()==2

def test_staff_resource_authorization_is_enforced(app,client):
    with app.app_context():
        salon,service,a,_=setup(client); allowed=Resource(salon=salon,name="Sala 1"); denied=Resource(salon=salon,name="Laser"); db.session.add_all([allowed,denied]); db.session.flush(); db.session.add_all([ServiceResource(service=service,resource=denied),StaffResourceAssignment(staff_member=a,resource=allowed)]); db.session.commit(); result=validate_staff_assignment(a,salon,service,datetime(2026,8,5,10)); assert any("não autorizado" in e for e in result)

def test_staff_resource_assignment_route_and_audit(app,client):
    with app.app_context(): salon,_,a,_=setup(client); r=Resource(salon=salon,name="Sala"); db.session.add(r); db.session.commit(); ids=a.id,r.id
    assert client.post(f"/admin/staff/{ids[0]}/resources",data={"resource_ids":str(ids[1])}).status_code==302
    with app.app_context(): assert StaffResourceAssignment.query.filter_by(staff_member_id=ids[0],resource_id=ids[1]).count()==1; assert AdminAuditLog.query.filter_by(action="update_staff_resources").count()==1

def test_staff_calendar_renders_real_columns_bookings_and_unassigned_filter(app,client):
    with app.app_context():
        salon,service,a,_=setup(client); customer=Customer(name="C",search_name="c",phone="9",phone_normalized="9"); assigned=Booking(customer=customer,client_name="C",client_phone="9",salon=salon,service=service,staff_member=a,service_price=30,service_duration_minutes=60,appointment_date=date(2026,8,5),appointment_time=time(10),status="confirmed"); unassigned=Booking(customer=customer,client_name="Sem Staff",client_phone="9",salon=salon,service=service,service_price=30,service_duration_minutes=60,appointment_date=date(2026,8,5),appointment_time=time(12),status="confirmed"); db.session.add_all([assigned,unassigned]); db.session.commit()
    html=client.get("/admin/calendar?view=day&group=staff&date=2026-08-05").get_data(as_text=True); assert "admin-staff-calendar-column" in html and "Ana" in html and "10:00" in html
    listing=client.get("/admin/bookings?period=all&unassigned=yes").get_data(as_text=True); assert "Sem Staff" in listing and ">C<" not in listing
