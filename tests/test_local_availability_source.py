from datetime import date, datetime, time, timedelta

from salon.app import db
from salon.availability_service import find_nearest_available_slots
from salon.booking_validation import validate_booking_slot
from salon.models.models import Booking, Customer, Salon, Service, ServiceCategory, StaffBlock


def _catalog(client,slug="local-source"):
    salon=Salon(name="Lagos",slug=slug,staff_selection_mode="disabled")
    category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial")
    service=Service(category=category,name_pt="Limpeza",name_en="Clean",price=40,duration_minutes=60)
    db.session.add_all([salon,category,service]);db.session.commit()
    with client.session_transaction() as session:session["salon_slug"]=slug
    return salon,service


def test_public_availability_and_alternatives_never_call_graph(app,client,monkeypatch):
    with app.app_context():
        _,service=_catalog(client);service_id=service.id
    def forbidden(*args,**kwargs):raise AssertionError("Graph must not be queried for availability")
    monkeypatch.setattr("salon.routes.get_calendar_events",forbidden)
    day=(date.today()+timedelta(days=7)).isoformat()
    assert client.get("/api/available-times",query_string={"date":day,"service_id":service_id}).status_code==200
    assert client.get("/api/nearest-available-times",query_string={"date":day,"service_id":service_id}).status_code==200


def test_local_booking_and_block_are_the_conflict_source(app,client,monkeypatch):
    with app.app_context():
        salon,service=_catalog(client,"local-conflicts")
        target=date.today()+timedelta(days=7)
        customer=Customer(name="C",phone="+351912345678",phone_normalized="+351912345678")
        booking=Booking(customer=customer,salon=salon,service=service,client_name="C",client_phone=customer.phone,
            service_price=40,service_duration_minutes=60,appointment_date=target,appointment_time=time(10),status="confirmed")
        db.session.add_all([customer,booking]);db.session.commit()
        monkeypatch.setattr("salon.booking_validation.get_calendar_events",lambda *a,**k: (_ for _ in ()).throw(AssertionError("Graph called")))
        errors=validate_booking_slot(salon,service,target,time(10),enforce_notice=False,enforce_habitual_hours=False)
        assert any("ocupado" in error for error in errors)
        db.session.add(StaffBlock(salon=salon,block_type="salon_partial",starts_at=datetime.combine(target,time(12)),ends_at=datetime.combine(target,time(14))))
        db.session.commit()
        errors=validate_booking_slot(salon,service,target,time(12),enforce_notice=False,enforce_habitual_hours=False)
        assert any("bloqueio" in error for error in errors)


def test_privacy_page_is_complete_in_portuguese_and_english(app,client):
    with app.app_context():_catalog(client,"privacy")
    pt=client.get("/privacidade").get_data(as_text=True)
    assert all(text in pt for text in ("Privacidade","Dados recolhidos","Lista de Espera","Os seus direitos","Novidades e promoções"))
    with client.session_transaction() as session:session["lang"]="en"
    en=client.get("/privacidade").get_data(as_text=True)
    assert all(text in en for text in ("Privacy","Data we collect","Waiting List","Your rights","News and promotions"))
    assert "Dados recolhidos" not in en
