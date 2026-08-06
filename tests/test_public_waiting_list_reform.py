from conftest import future_range, next_weekday

from salon.app import db
from salon.models.models import Salon, SalonSchedulePeriod, Service, ServiceCategory, WaitingListEntry
from datetime import time, timedelta


def catalog(client):
    salon=Salon(name="Lagos",slug="public-wait",staff_selection_mode="disabled")
    category=ServiceCategory(salon=salon,name_pt="Massagem",name_en="Massage")
    service=Service(category=category,name_pt="Relaxante",name_en="Relax",price=50,duration_minutes=60)
    db.session.add_all([salon,category,service]);db.session.commit()
    with client.session_transaction() as session:session["salon_slug"]=salon.slug
    return salon,service


def payload(service_id,**extra):
    preferred_date = next_weekday(0)
    data={"service_id":service_id,"client_name":"Maria","client_phone":"912345678",
        "client_email":"maria@example.com","preferred_date":preferred_date.isoformat(),
        "date_preference":"single_date","time_preference":"any","contact_consent":"yes",
        "operational_acknowledgement":"yes","contact_channel":"whatsapp"}
    data.update(extra);return data


def test_waiting_list_is_immediately_after_date_time_and_has_accessible_progressive_states(app,client):
    with app.app_context():_,service=catalog(client);service_id=service.id
    html=client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    assert html.index('id="appointment_time"') < html.index('id="waitingListPanel"') < html.index('id="client_name"')
    assert 'role="status"' in html and 'tabindex="-1"' in html
    assert "prefers-reduced-motion" in html and "bookingI18n.availabilityError" in html
    assert 'data-waiting-form hidden' in html and "min-height: 44px" in client.get("/static/css/style.css").get_data(as_text=True)


def test_english_waiting_list_and_javascript_do_not_render_portuguese_copy(app,client):
    with app.app_context():_,service=catalog(client);service_id=service.id
    with client.session_transaction() as session:session["lang"]="en"
    html=client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    waiting=html[html.index('id="waitingListPanel"'):html.index('id="client_name"')]
    assert "Waiting List preferences" in waiting and "Confirm waiting list entry" in waiting
    for portuguese in ("Datas aceites","Qualquer horário","Funcionária","Não foi possível consultar"):
        assert portuguese not in html


def test_public_preferences_single_range_weekdays_and_time_modes(app,client):
    with app.app_context():_,service=catalog(client);service_id=service.id
    preferred_date, preferred_end_date = future_range(weekday=0, length=14)
    cases=[
        payload(service_id, preferred_date=preferred_date.isoformat()),
        payload(service_id,client_phone="912345679",preferred_date=preferred_date.isoformat(),date_preference="date_range",preferred_end_date=(preferred_date + timedelta(days=2)).isoformat(),time_preference="morning"),
        payload(service_id,client_phone="912345680",preferred_date=preferred_date.isoformat(),date_preference="weekdays",preferred_end_date=preferred_end_date.isoformat(),weekdays=["0","2"],time_preference="afternoon"),
        payload(service_id,client_phone="912345681",preferred_date=preferred_date.isoformat(),time_preference="custom",start_time="09:15",end_time="12:45"),
    ]
    for data in cases:assert client.post("/waiting-list",data=data).status_code==200
    with app.app_context():
        entries=WaitingListEntry.query.order_by(WaitingListEntry.id).all();assert len(entries)==4
        assert len(entries[0].preferences)==1 and entries[0].preferences[0].any_time
        assert len(entries[1].preferences)==3 and entries[1].preferences[0].start_time.hour==9
        assert {item.weekday for item in entries[2].preferences}=={0,2}
        assert entries[3].preferences[0].start_time.minute==15


def test_operational_consent_is_required_but_marketing_is_not_and_duplicates_are_idempotent(app,client):
    with app.app_context():_,service=catalog(client);service_id=service.id
    invalid=payload(service_id);invalid.pop("operational_acknowledgement")
    assert client.post("/waiting-list",data=invalid).status_code==302
    first=client.post("/waiting-list",data=payload(service_id));assert first.status_code==200 and "Foi adicionada" in first.get_data(as_text=True)
    duplicate=client.post("/waiting-list",data=payload(service_id));assert duplicate.status_code==409 and "Já existe" in duplicate.get_data(as_text=True)
    with app.app_context():assert WaitingListEntry.query.count()==1
    updated=client.post("/waiting-list",data=payload(service_id,duplicate_action="update",time_preference="morning"))
    assert updated.status_code==200
    with app.app_context():
        entry=WaitingListEntry.query.one();assert entry.preferences[0].start_time.hour==9 and entry.operational_consent_at is not None


def test_server_rejects_closed_weekday_and_accepts_both_operational_channels(app,client):
    with app.app_context():
        salon,service=catalog(client);service_id=service.id
        db.session.add(SalonSchedulePeriod(salon=salon,weekday=0,start_time=time(9),end_time=time(18),schedule_type="online_booking"));db.session.commit()
    preferred_date, preferred_end_date = future_range(weekday=0, length=14)
    rejected=payload(service_id,preferred_date=preferred_date.isoformat(),date_preference="weekdays",preferred_end_date=preferred_end_date.isoformat(),weekdays=["5"])
    assert client.post("/waiting-list",data=rejected).status_code==302
    accepted=payload(service_id,client_phone="912345690",preferred_date=preferred_date.isoformat(),date_preference="weekdays",preferred_end_date=preferred_end_date.isoformat(),weekdays=["0"])
    accepted.pop("contact_channel");accepted["contact_channels"]=["whatsapp","email"]
    assert client.post("/waiting-list",data=accepted).status_code==200
    with app.app_context():assert WaitingListEntry.query.one().contact_channel=="both"
