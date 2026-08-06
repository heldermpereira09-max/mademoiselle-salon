from datetime import date, datetime, time
from salon.app import db
from salon.models.models import Booking, BookingResource, Customer, Resource, Salon, Service, ServiceCategory, ServiceResource, StaffBlock, StaffMember, StaffSalonAssignment, StaffSchedulePeriod, StaffServiceAssignment
from salon.staff_availability import choose_staff, staff_service_duration, validate_staff_assignment

def _data():
    salon=Salon(name="Lagos",slug="phase4-lagos"); category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial"); service=Service(category=category,name_pt="Limpeza",name_en="Clean",description_pt="PT",description_en="EN",price=50,duration_minutes=60); staff=StaffMember(name="Ana",booking_buffer_minutes=15); db.session.add_all([salon,category,service,staff]); db.session.flush(); db.session.add_all([StaffSalonAssignment(staff_member=staff,salon=salon),StaffServiceAssignment(staff_member=staff,service=service),StaffSchedulePeriod(staff_member=staff,weekday=2,start_time=time(9),end_time=time(18),break_start=time(13),break_end=time(14))]); db.session.commit(); return salon,service,staff

def test_booking_staff_is_nullable_and_assignable(app):
    with app.app_context():
        salon,service,staff=_data(); customer=Customer(name="C",search_name="c",phone="1",phone_normalized="1"); booking=Booking(customer=customer,client_name="C",client_phone="1",salon=salon,service=service,service_price=50,service_duration_minutes=60,appointment_date=date(2026,8,5),appointment_time=time(10)); db.session.add(booking); db.session.commit(); assert booking.staff_member is None; booking.staff_member=staff; db.session.commit(); assert booking.staff_member_id==staff.id

def test_staff_schedule_break_and_blocks(app):
    with app.app_context():
        salon,service,staff=_data(); assert not validate_staff_assignment(staff,salon,service,datetime(2026,8,5,10)); assert "horário" in validate_staff_assignment(staff,salon,service,datetime(2026,8,5,13))[0]; db.session.add(StaffBlock(staff_member=staff,block_type="férias",starts_at=datetime(2026,8,5,9),ends_at=datetime(2026,8,5,12),reason="Férias")); db.session.commit(); assert "bloqueio" in validate_staff_assignment(staff,salon,service,datetime(2026,8,5,10))[0]

def test_custom_duration_and_commission_structure(app):
    with app.app_context():
        _,service,staff=_data(); assignment=StaffServiceAssignment.query.one(); assignment.duration_minutes=75; assignment.commission_type="percentage"; assignment.commission_value=20; db.session.commit(); assert staff_service_duration(staff,service)==75 and float(assignment.commission_value)==20

def test_buffer_prevents_adjacent_booking(app):
    with app.app_context():
        salon,service,staff=_data(); customer=Customer(name="C",search_name="c",phone="2",phone_normalized="2"); db.session.add(Booking(customer=customer,client_name="C",client_phone="2",salon=salon,service=service,staff_member=staff,service_price=50,service_duration_minutes=60,appointment_date=date(2026,8,5),appointment_time=time(10),status="confirmed")); db.session.commit(); assert validate_staff_assignment(staff,salon,service,datetime(2026,8,5,11,5))

def test_resource_conflicts_are_rejected(app):
    with app.app_context():
        salon,service,staff=_data(); resource=Resource(salon=salon,name="Sala 1"); db.session.add(resource); db.session.flush(); db.session.add(ServiceResource(service=service,resource=resource)); customer=Customer(name="C",search_name="c",phone="3",phone_normalized="3"); booking=Booking(customer=customer,client_name="C",client_phone="3",salon=salon,service=service,service_price=50,service_duration_minutes=60,appointment_date=date(2026,8,5),appointment_time=time(10),status="confirmed"); booking.resources.append(BookingResource(resource=resource)); db.session.add(booking); db.session.commit(); other=StaffMember(name="B"); db.session.add(other); db.session.flush(); db.session.add_all([StaffSalonAssignment(staff_member=other,salon=salon),StaffServiceAssignment(staff_member=other,service=service)]); db.session.commit(); assert any("recurso" in e for e in validate_staff_assignment(other,salon,service,datetime(2026,8,5,10,30)))

def test_automatic_assignment_uses_lowest_load_predictably(app):
    with app.app_context(): salon,service,staff=_data(); assert choose_staff(salon,service,datetime(2026,8,5,10)).id==staff.id

def test_calendar_abstraction_fields(app):
    with app.app_context(): _,_,staff=_data(); assert staff.calendar_provider=="outlook"; staff.calendar_provider="google"; staff.calendar_name="Ana"; staff.calendar_color="#123456"; db.session.commit(); assert staff.calendar_provider=="google"
