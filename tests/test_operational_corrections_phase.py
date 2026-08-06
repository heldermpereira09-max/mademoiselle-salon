from datetime import date, datetime, time, timedelta

from salon.app import db
from salon.block_sync import calendar_configuration, sync_block
from salon.block_intervals import format_block_interval, full_day_interval, full_day_last_inclusive_date
from salon.calendar_service import localized_calendar_day_label
from salon.booking_validation import validate_booking_slot
from salon.graph import GraphError
from salon.models.models import (
    AdminUser, Booking, Salon, SalonSchedulePeriod, Service, ServiceCategory,
    StaffBlock,
)


def _admin(client, *, primary_salon=None):
    user=AdminUser(name="Daniela",email="operations@example.com",role="superadmin",is_active=True,primary_salon=primary_salon)
    user.set_password("correct-password");db.session.add(user);db.session.commit()
    with client.session_transaction() as session: session["admin_user_id"]=user.id
    return user


def _catalog(slug="operations", calendar_id=None):
    salon=Salon(name=slug.title(),slug=slug,outlook_calendar_id=calendar_id)
    category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial")
    service=Service(category=category,name_pt="Limpeza",name_en="Clean",price=40,duration_minutes=60)
    db.session.add_all([salon,category,service]);db.session.commit();return salon,service


def test_general_block_form_is_simplified_but_staff_types_remain(app,client):
    with app.app_context():
        _admin(client);salon,_=_catalog();salon_id=salon.id
        for weekday in range(7):db.session.add(SalonSchedulePeriod(salon=salon,weekday=weekday,start_time=time(9),end_time=time(18),schedule_type="opening"))
        db.session.commit()
    general=client.get("/admin/calendar/blocks/new").get_data(as_text=True)
    assert "Bloquear o dia inteiro" in general and "Bloquear parcialmente" in general
    assert "vacation" not in general and "training" not in general
    response=client.post("/admin/calendar/blocks/new",data={"salon_ids":str(salon_id),"duration_type":"full_day","start_date":"2026-08-03","end_date":"2026-08-04","reason":"Encerrado"})
    assert response.status_code==302
    with app.app_context():
        block=StaffBlock.query.one();assert block.block_type=="salon_full_day"
        assert block.starts_at==datetime(2026,8,3) and block.ends_at==datetime(2026,8,5)
    with app.app_context():
        from salon.models.models import StaffMember
        staff=StaffMember(name="Ana");db.session.add(staff);db.session.commit();staff_id=staff.id
    individual=client.get(f"/admin/staff/{staff_id}/operations?tab=blocks").get_data(as_text=True)
    assert "vacation" in individual and "training" in individual


def test_full_day_and_partial_blocks_reject_public_availability(app,client,monkeypatch):
    target=date.today()+timedelta(days=(7-date.today().weekday())%7+7)
    with app.app_context():
        salon,service=_catalog("public-block")
        db.session.add(SalonSchedulePeriod(salon=salon,weekday=target.weekday(),start_time=time(9),end_time=time(18),schedule_type="online_booking"))
        db.session.add(StaffBlock(salon=salon,block_type="salon_partial",starts_at=datetime.combine(target,time(10)),ends_at=datetime.combine(target,time(12)),is_active=True))
        db.session.commit();service_id=service.id
    monkeypatch.setattr("salon.routes.get_calendar_events",lambda day:[])
    with client.session_transaction() as session:session["salon_slug"]="public-block"
    slots=client.get("/api/available-times",query_string={"date":target.isoformat(),"service_id":service_id}).get_json()
    assert "10:00" not in slots and "11:00" not in slots and "12:00" in slots
    with app.app_context():
        salon=Salon.query.filter_by(slug="public-block").one();service=db.session.get(Service,service_id)
        assert "bloqueio" in " ".join(validate_booking_slot(salon,service,target,time(10))).lower()


def test_block_outlook_create_update_failure_and_no_configuration(app,monkeypatch):
    with app.app_context():
        salon,_=_catalog("outlook-block","calendar-1")
        block=StaffBlock(salon=salon,block_type="salon_partial",starts_at=datetime(2026,8,3,10),ends_at=datetime(2026,8,3,12),reason="Manutenção")
        db.session.add(block);db.session.commit()
        created=[]
        monkeypatch.setattr("salon.block_sync.create_block_calendar_event",lambda **kwargs:created.append(kwargs) or "event-1")
        assert sync_block(block) and block.outlook_event_id=="event-1" and block.sync_status=="synced"
        updated=[];monkeypatch.setattr("salon.block_sync.update_block_calendar_event",lambda **kwargs:updated.append(kwargs) or True)
        block.reason="Novo título";assert sync_block(block) and len(updated)==1 and len(created)==1
        monkeypatch.setattr("salon.block_sync.update_block_calendar_event",lambda **kwargs:(_ for _ in ()).throw(GraphError("offline")))
        assert not sync_block(block) and block.sync_status=="failed" and "offline" in block.last_sync_error
        salon.outlook_calendar_id=None;db.session.commit();assert not sync_block(block) and block.sync_status=="not_configured"


def test_calendar_multi_salon_filter_is_preserved(app,client):
    with app.app_context():
        _admin(client);first,_=_catalog("filter-one");second,_=_catalog("filter-two");ids=first.id,second.id
    html=client.get("/admin/calendar",query_string=[("view","week"),("date","2026-08-03"),("salon_ids",str(ids[0])),("salon_ids",str(ids[1]))]).get_data(as_text=True)
    assert html.count('name="salon_ids"') >= 2
    assert f"salon_ids={ids[0]}" in html and f"salon_ids={ids[1]}" in html


def test_booking_list_exact_date_and_combined_filters(app,client):
    with app.app_context():
        _admin(client);salon,service=_catalog("booking-filter")
        db.session.add_all([
            Booking(client_name="Dia escolhido",client_phone="1",salon=salon,service=service,service_price=40,service_duration_minutes=60,appointment_date=date(2026,8,3),appointment_time=time(10),status="confirmed"),
            Booking(client_name="Outro dia",client_phone="2",salon=salon,service=service,service_price=40,service_duration_minutes=60,appointment_date=date(2026,8,4),appointment_time=time(10),status="confirmed")])
        db.session.commit();salon_id=salon.id
    html=client.get("/admin/bookings",query_string={"date":"2026-08-03","salon_id":salon_id,"status":"confirmed"}).get_data(as_text=True)
    assert "Dia escolhido" in html and "Outro dia" not in html
    assert "Dia anterior" in html and "Dia seguinte" in html and 'type="date"' in html


def test_general_block_missing_salon_rerenders_with_values(app, client):
    with app.app_context():
        _admin(client)
        _catalog("validation")
    response = client.post("/admin/calendar/blocks/new", data={
        "duration_type": "partial", "start_date": "2026-08-03",
        "end_date": "2026-08-03", "start_time": "10:00",
        "end_time": "11:00", "reason": "Formação interna",
    })
    html = response.get_data(as_text=True)
    assert response.status_code == 422
    assert "Selecione pelo menos um salão" in html
    assert "Formação interna" in html and 'value="2026-08-03"' in html
    assert 'data-validation-priority' in html


def test_outlook_calendar_requires_per_salon_id_unless_compatibility_opt_in(app, monkeypatch):
    with app.app_context():
        salon, _ = _catalog("calendar-diagnostic")
        monkeypatch.setenv("MS_CALENDAR_ID", "global-calendar")
        app.config["SALON_BLOCKS_USE_GLOBAL_CALENDAR"] = False
        assert calendar_configuration(salon) == (None, "not_configured")
        app.config["SALON_BLOCKS_USE_GLOBAL_CALENDAR"] = True
        assert calendar_configuration(salon) == ("global-calendar", "global_compatibility")
        salon.outlook_calendar_id = "salon-calendar"
        assert calendar_configuration(salon) == ("salon-calendar", "salon")


def test_full_day_block_has_civil_day_semantics_even_for_legacy_boundaries(app):
    with app.app_context():
        salon, service = _catalog("civil-day")
        target = date(2026, 8, 3)
        db.session.add(StaffBlock(
            salon=salon, block_type="salon_full_day",
            starts_at=datetime.combine(target, time(10)),
            ends_at=datetime.combine(target, time(18)), is_active=True,
        ))
        db.session.commit()
        assert "bloqueio" in " ".join(
            validate_booking_slot(salon, service, target, time(9))
        ).lower()


def test_lisbon_timestamp_filter_applies_dst(app):
    from salon.time_utils import format_lisbon_datetime
    assert format_lisbon_datetime(datetime(2026, 8, 1, 12)) == "01/08/2026 13:00"
    assert format_lisbon_datetime(datetime(2026, 1, 1, 12)) == "01/01/2026 12:00"


def test_existing_synced_calendar_block_edit_renders_complete_form_context(app, client):
    with app.app_context():
        _admin(client)
        salon, _ = _catalog("editable-block", "calendar-edit")
        block = StaffBlock(
            salon=salon, block_type="salon_partial",
            starts_at=datetime(2026, 8, 10, 10, 15),
            ends_at=datetime(2026, 8, 10, 11, 45),
            reason="Formação Outlook", notes="Manter equipa informada",
            color="#123456", sync_status="synced",
            outlook_event_id="outlook-event-1",
        )
        db.session.add(block)
        db.session.commit()
        block_id = block.id

    response = client.get(f"/admin/calendar/blocks/{block_id}/edit")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'value="2026-08-10"' in html
    assert 'value="10:15"' in html and 'value="11:45"' in html
    assert 'value="Formação Outlook"' in html
    assert "Manter equipa informada" in html
    assert 'value="#123456"' in html
    assert "Sincronizado" in html
    assert "Guardar alterações" in html


def test_full_day_inclusive_boundaries_single_month_year():
    cases = [
        (date(2026, 8, 5), date(2026, 8, 5), datetime(2026, 8, 6)),
        (date(2026, 8, 5), date(2026, 8, 9), datetime(2026, 8, 10)),
        (date(2026, 8, 30), date(2026, 9, 2), datetime(2026, 9, 3)),
        (date(2026, 12, 30), date(2027, 1, 2), datetime(2027, 1, 3)),
    ]
    for first, last, expected_end in cases:
        start, end = full_day_interval(first, last)
        assert start == datetime.combine(first, time.min)
        assert end == expected_end
        assert full_day_last_inclusive_date(start, end) == last


def test_full_day_create_edit_multi_salon_views_public_and_outlook(app, client, monkeypatch):
    monkeypatch.setattr("salon.admin.staff_operations.sync_block", lambda block: True)
    monkeypatch.setattr("salon.routes.get_calendar_events", lambda day: [])
    with app.app_context():
        _admin(client)
        first, service = _catalog("inclusive-first", "calendar-first")
        second, _ = _catalog("inclusive-second")
        for salon in (first, second):
            for weekday in range(7):
                db.session.add(SalonSchedulePeriod(
                    salon=salon, weekday=weekday, start_time=time(9),
                    end_time=time(18), schedule_type="online_booking",
                ))
        db.session.commit()
        first_id, second_id, service_id = first.id, second.id, service.id

    response = client.post("/admin/calendar/blocks/new", data={
        "salon_ids": [str(first_id), str(second_id)],
        "duration_type": "full_day", "start_date": "2026-08-05",
        "end_date": "2026-08-09", "reason": "Fecho inclusivo",
    })
    assert response.status_code == 302
    with app.app_context():
        blocks = StaffBlock.query.order_by(StaffBlock.salon_id).all()
        assert len(blocks) == 2
        assert all(block.starts_at == datetime(2026, 8, 5) for block in blocks)
        assert all(block.ends_at == datetime(2026, 8, 10) for block in blocks)
        assert len({block.recurrence_group for block in blocks}) == 1
        block_id = blocks[0].id

    for query in (
        "/admin/calendar?view=day&date=2026-08-09",
        "/admin/calendar?view=week&date=2026-08-09",
        "/admin/calendar?view=month&date=2026-08-09",
    ):
        html = client.get(query).get_data(as_text=True)
        assert "Fecho inclusivo" in html
        assert "Dia inteiro · 05/08/2026 a 09/08/2026" in html
        assert "05/08/2026 00:00" not in html
        assert "10/08/2026 00:00" not in html

    with client.session_transaction() as session:
        session["salon_slug"] = "inclusive-first"
    slots = client.get("/api/available-times", query_string={
        "date": "2026-08-09", "service_id": service_id,
    }).get_json()
    assert slots == []

    edit_html = client.get(f"/admin/calendar/blocks/{block_id}/edit").get_data(as_text=True)
    assert 'name="end_date" type="date" value="2026-08-09"' in edit_html
    edited = client.post(f"/admin/calendar/blocks/{block_id}/edit", data={
        "salon_ids": [str(first_id), str(second_id)],
        "duration_type": "full_day", "start_date": "2026-08-05",
        "end_date": "2026-08-12", "reason": "Fecho inclusivo",
    })
    assert edited.status_code == 302
    with app.app_context():
        assert all(block.ends_at == datetime(2026, 8, 13) for block in StaffBlock.query.all())

        outlook_block = StaffBlock.query.filter_by(salon_id=first_id).one()
        captured = {}
        monkeypatch.setattr(
            "salon.block_sync.update_block_calendar_event",
            lambda **kwargs: captured.update(kwargs) or True,
        )
        outlook_block.outlook_event_id = "existing-event"
        outlook_block.outlook_calendar_id = "calendar-first"
        assert sync_block(outlook_block)
        assert captured["start_datetime"] == datetime(2026, 8, 5)
        assert captured["end_datetime"] == datetime(2026, 8, 13)


def test_daily_calendar_uses_localized_pt_pt_weekday_and_mobile_layout(app, client):
    expected = {
        date(2026, 8, 3): "03/08/2026 · Segunda-feira",
        date(2026, 8, 4): "04/08/2026 · Terça-feira",
        date(2026, 8, 30): "30/08/2026 · Domingo",
        date(2026, 9, 1): "01/09/2026 · Terça-feira",
    }
    with app.app_context():
        _admin(client)
        _catalog("weekday-label")
        for selected, label in expected.items():
            assert localized_calendar_day_label(selected) == label

    html = client.get("/admin/calendar?view=day&date=2026-08-04").get_data(as_text=True)
    css = client.get("/static/css/admin.css").get_data(as_text=True)
    assert "04/08/2026 · Terça-feira" in html
    assert 'class="admin-calendar-day-title"' in html
    assert 'aria-label="04/08/2026 · Terça-feira"' in html
    assert ".admin-calendar-day-title { max-width: 100%; overflow-wrap: anywhere; }" in css
    assert ".admin-calendar-day-title { white-space: normal; line-height: 1.2; }" in css


def test_full_day_presentation_uses_inclusive_dates_without_hours():
    cases = [
        (datetime(2026, 8, 5), datetime(2026, 8, 6),
         "Dia inteiro · 05/08/2026 a 05/08/2026"),
        (datetime(2026, 8, 5), datetime(2026, 8, 11),
         "Dia inteiro · 05/08/2026 a 10/08/2026"),
        (datetime(2026, 8, 30), datetime(2026, 9, 3),
         "Dia inteiro · 30/08/2026 a 02/09/2026"),
        (datetime(2026, 12, 30), datetime(2027, 1, 3),
         "Dia inteiro · 30/12/2026 a 02/01/2027"),
    ]
    for starts_at, ends_at, expected in cases:
        block = StaffBlock(
            block_type="salon_full_day", starts_at=starts_at, ends_at=ends_at
        )
        label = format_block_interval(block)
        assert label == expected
        assert "00:00" not in label

    partial = StaffBlock(
        block_type="salon_partial", starts_at=datetime(2026, 8, 5, 10, 15),
        ends_at=datetime(2026, 8, 5, 11, 45),
    )
    assert format_block_interval(partial) == (
        "Parcial · 05/08/2026 10:15 a 05/08/2026 11:45"
    )
