from datetime import datetime, time, timedelta
from unittest.mock import patch

import pytest

from conftest import next_weekday

from salon.app import db
from salon.models.models import (
    AdminAuditLog, AdminUser, Booking, Salon, Service, ServiceCategory,
    StaffBlock, StaffMember, StaffSalonAssignment,
)


BLOCK_DATE = next_weekday(2)
BLOCK_DATE_TEXT = BLOCK_DATE.isoformat()


def setup_catalog(client, second=False):
    admin=AdminUser(name="Daniela",email="conflicts@example.com",role="superadmin",is_active=True);admin.set_password("password")
    salon=Salon(name="Lagos",slug="conflict-lagos")
    category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial")
    service=Service(category=category,name_pt="Limpeza",name_en="Clean",price=40,duration_minutes=60)
    staff=StaffMember(name="Ana")
    db.session.add_all([admin,salon,category,service,staff]);db.session.flush()
    db.session.add(StaffSalonAssignment(staff_member=staff,salon=salon));db.session.commit()
    with client.session_transaction() as session:session["admin_user_id"]=admin.id
    return salon,service,staff


def booking(salon,service,at=time(10),status="confirmed",staff=None,name="Cliente conflito"):
    item=Booking(salon=salon,service=service,staff_member=staff,service_price=40,
        service_duration_minutes=60,client_name=name,client_phone="912345678",
        appointment_date=BLOCK_DATE,appointment_time=at,status=status)
    db.session.add(item);db.session.commit();return item


@pytest.mark.parametrize("duration,data",[
    ("full_day",{"start_date":BLOCK_DATE_TEXT,"end_date":BLOCK_DATE_TEXT}),
    ("partial",{"start_date":BLOCK_DATE_TEXT,"end_date":BLOCK_DATE_TEXT,"start_time":"09:30","end_time":"10:30"}),
])
def test_superadmin_cannot_create_block_over_booking_and_outlook_is_not_called(app,client,duration,data):
    with app.app_context():
        salon,service,_=setup_catalog(client);item=booking(salon,service);salon_id=salon.id;booking_id=item.id
    payload={"salon_ids":str(salon_id),"duration_type":duration,"reason":"Preservar-me",**data}
    with patch("salon.admin.staff_operations.sync_block") as outlook:
        response=client.post("/admin/calendar/blocks/new",data=payload)
    html=response.get_data(as_text=True)
    assert response.status_code==422 and "Não é possível" in html
    assert "Cliente conflito" in html and "Limpeza" in html and "Lagos" in html
    assert f"/admin/bookings/{booking_id}" in html and "Preservar-me" in html
    outlook.assert_not_called()
    with app.app_context():
        assert StaffBlock.query.count()==0
        assert AdminAuditLog.query.filter_by(action="calendar_block_rejected_booking_conflict").count()==1


def test_multi_salon_and_repetition_are_atomic_when_one_occurrence_conflicts(app,client):
    with app.app_context():
        first,service,_=setup_catalog(client)
        second=Salon(name="Luz",slug="conflict-luz");db.session.add(second);db.session.commit()
        booking(first,service);ids=first.id,second.id
    with patch("salon.admin.staff_operations.sync_block") as outlook:
        repetition_start = (BLOCK_DATE - timedelta(days=7)).isoformat()
        response=client.post("/admin/calendar/blocks/new",data={
            "salon_ids":[str(ids[0]),str(ids[1])],"duration_type":"partial",
            "start_date":repetition_start,"end_date":repetition_start,
            "start_time":"10:00","end_time":"11:00","repeat":"weekly","occurrences":"2",
        })
    assert response.status_code==422;outlook.assert_not_called()
    with app.app_context():assert StaffBlock.query.count()==0


def test_cancelled_booking_does_not_prevent_block_but_pending_and_unassigned_do(app,client):
    with app.app_context():
        salon,service,_=setup_catalog(client);salon_id=salon.id
        booking(salon,service,status="cancelled")
    with patch("salon.admin.staff_operations.sync_block",return_value=True):
        response=client.post("/admin/calendar/blocks/new",data={"salon_ids":str(salon_id),"duration_type":"partial","start_date":BLOCK_DATE_TEXT,"end_date":BLOCK_DATE_TEXT,"start_time":"10:00","end_time":"11:00"})
    assert response.status_code==302
    with app.app_context():assert StaffBlock.query.count()==1


def test_edit_existing_block_is_unchanged_when_booking_conflicts(app,client):
    with app.app_context():
        salon,service,_=setup_catalog(client);item=booking(salon,service)
        original_start = datetime.combine(BLOCK_DATE, time(8))
        original_end = datetime.combine(BLOCK_DATE, time(9))
        block=StaffBlock(salon=salon,block_type="salon_partial",starts_at=original_start,ends_at=original_end);db.session.add(block);db.session.commit();block_id=block.id;salon_id=salon.id
    with patch("salon.admin.staff_operations.sync_block") as outlook:
        response=client.post(f"/admin/calendar/blocks/{block_id}/edit",data={"salon_ids":str(salon_id),"duration_type":"partial","start_date":BLOCK_DATE_TEXT,"end_date":BLOCK_DATE_TEXT,"start_time":"09:30","end_time":"10:30"})
    assert response.status_code==422;outlook.assert_not_called()
    with app.app_context():
        block=db.session.get(StaffBlock,block_id);assert block.starts_at==original_start and block.ends_at==original_end


def test_pending_unassigned_booking_and_interval_boundaries(app,client):
    with app.app_context():
        salon,service,_=setup_catalog(client);salon_id=salon.id
        booking(salon,service,status="pending",staff=None)
    with patch("salon.admin.staff_operations.sync_block",return_value=True):
        at_start=client.post("/admin/calendar/blocks/new",data={"salon_ids":str(salon_id),"duration_type":"partial","start_date":BLOCK_DATE_TEXT,"end_date":BLOCK_DATE_TEXT,"start_time":"10:00","end_time":"11:00"})
        at_exclusive_end=client.post("/admin/calendar/blocks/new",data={"salon_ids":str(salon_id),"duration_type":"partial","start_date":BLOCK_DATE_TEXT,"end_date":BLOCK_DATE_TEXT,"start_time":"09:00","end_time":"10:00"})
    assert at_start.status_code==422
    assert at_exclusive_end.status_code==302


def test_individual_staff_block_is_rejected_for_that_staff_booking(app,client):
    with app.app_context():
        salon,service,staff=setup_catalog(client);booking(salon,service,staff=staff);staff_id=staff.id
    response=client.post(f"/admin/staff/{staff_id}/blocks",data={"block_type":"meeting","starts_at":f"{BLOCK_DATE_TEXT}T09:30","ends_at":f"{BLOCK_DATE_TEXT}T10:30","reason":"Conflito"})
    assert response.status_code==302
    with app.app_context():
        assert StaffBlock.query.count()==0
        assert AdminAuditLog.query.filter_by(action="calendar_block_rejected_booking_conflict").count()==1
