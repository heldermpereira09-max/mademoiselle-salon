import hashlib
from datetime import date, datetime, timedelta

from salon.app import db
from salon.models.models import (
    AdminAuditLog, AdminUser, Customer, Salon, Service, ServiceCategory,
    StaffMember, WaitingListEntry, WaitingListHistory, WaitingListOffer,
    WaitingListPreference,
)


def setup_entry(client, *, status="waiting", name="Maria Silva"):
    salon=Salon(name="Lagos",slug=f"admin-wait-{name.lower().replace(' ','-')}")
    category=ServiceCategory(salon=salon,name_pt="Massagem",name_en="Massage")
    service=Service(category=category,name_pt="Relaxante",name_en="Relax",price=50,duration_minutes=60)
    customer=Customer(name=name,phone="+351912345678",phone_normalized="351912345678",email="maria@example.com",preferred_language="pt")
    staff=StaffMember(name="Ana")
    entry=WaitingListEntry(customer=customer,client_name=name,client_phone=customer.phone,
        client_email=customer.email,contact_consent=True,operational_consent_at=datetime.utcnow(),
        contact_channel="whatsapp",salon=salon,service=service,category=category,
        preferred_staff=staff,no_staff_preference=False,priority=5,status=status,
        valid_until=date.today()+timedelta(days=10))
    entry.preferences.append(WaitingListPreference(preferred_date=date.today()+timedelta(days=2),any_time=True))
    admin=AdminUser(name="Principal",email=f"{name.replace(' ','')}@admin.test",role="superadmin")
    admin.set_password("password123")
    db.session.add_all([salon,category,service,customer,staff,entry,admin]);db.session.commit()
    with client.session_transaction() as session:session["admin_user_id"]=admin.id
    return entry,admin,customer,staff


def test_menu_dashboard_listing_search_filters_and_portuguese_states(app,client):
    with app.app_context():entry,_,_,_=setup_entry(client);entry_id=entry.id
    dashboard=client.get("/admin/").get_data(as_text=True)
    assert "Lista de Espera" in dashboard and "Gerir Lista de Espera" in dashboard
    page=client.get("/admin/waiting-list",query_string={"q":"Maria","status":"waiting","channel":"whatsapp","validity":"valid","active_offer":""}).get_data(as_text=True)
    assert "Maria Silva" in page and "Em espera" in page and "Sem preferência" not in page
    assert "Pesquisa e filtros" in page and "Mais recentes primeiro" in page and "admin-waitlist-cards" in page
    assert client.get("/admin/waiting-list",query_string={"q":"inexistente"}).get_data(as_text=True).count("Maria Silva")==0


def test_detail_separates_consents_and_customer_profile_lists_entries(app,client):
    with app.app_context():entry,_,customer,_=setup_entry(client);entry_id,customer_id=entry.id,customer.id
    detail=client.get(f"/admin/waiting-list/{entry_id}").get_data(as_text=True)
    for text in ("Consentimento operacional","Consentimento WhatsApp","Consentimento email","Consentimento marketing","Ofertas enviadas","Histórico","Auditoria relevante"):
        assert text in detail
    profile=client.get(f"/admin/customers/{customer_id}").get_data(as_text=True)
    assert "Lista de Espera" in profile and "Relaxante" in profile and "Consentimento operacional" in profile


def test_individual_cancel_requires_confirmation_invalidates_offer_and_preserves_history(app,client):
    with app.app_context():
        entry,admin,_,staff=setup_entry(client);entry_id=entry.id
        offer=WaitingListOffer(entry=entry,salon=entry.salon,staff_member=staff,starts_at=datetime.now()+timedelta(days=2),
            expires_at=datetime.now()+timedelta(days=1),status="pending",token_hash=hashlib.sha256(b"usable-token").hexdigest())
        entry.status="offered";db.session.add(offer);db.session.commit();offer_id=offer.id;old_hash=offer.token_hash;admin_id=admin.id
    confirmation=client.get(f"/admin/waiting-list/{entry_id}/cancel")
    assert confirmation.status_code==200 and "Tem a certeza" in confirmation.get_data(as_text=True)
    assert client.post(f"/admin/waiting-list/{entry_id}/cancel").status_code==400
    response=client.post(f"/admin/waiting-list/{entry_id}/cancel",data={"confirmed":"yes","reason":"Pedido do cliente"})
    assert response.status_code==302
    with app.app_context():
        entry=db.session.get(WaitingListEntry,entry_id);offer=db.session.get(WaitingListOffer,offer_id)
        assert entry.status=="cancelled" and entry.cancelled_at and entry.cancelled_by_admin_user_id==admin_id
        assert entry.cancellation_reason=="Pedido do cliente" and offer.status=="cancelled" and offer.token_hash!=old_hash
        assert WaitingListHistory.query.filter_by(entry_id=entry_id,event="offer_invalidated").count()==1
        assert AdminAuditLog.query.filter_by(action="waiting_list_cancel",object_id=str(entry_id)).count()==1
        assert db.session.get(WaitingListEntry,entry_id) is not None


def test_granular_permissions_reactivation_and_bulk_cancel(app,client):
    with app.app_context():
        first,admin,_,_=setup_entry(client,name="Primeira Cliente")
        second=WaitingListEntry(customer=first.customer,client_name="Segunda Cliente",client_phone="+351911111111",
            contact_consent=True,salon=first.salon,service=first.service,category=first.category,status="waiting")
        db.session.add(second);db.session.commit();first_id,second_id,admin_id=first.id,second.id,admin.id
        admin.role="staff";admin.set_permissions(["waiting_list_view"]);db.session.commit()
    assert client.get("/admin/waiting-list").status_code==200
    assert client.get(f"/admin/waiting-list/{first_id}/cancel").status_code==403
    with app.app_context():admin=db.session.get(AdminUser,admin_id);admin.set_permissions(["waiting_list_view","waiting_list_cancel","waiting_list_edit","waiting_list_bulk_cancel"]);db.session.commit()
    assert client.post("/admin/waiting-list/bulk-cancel",data={"confirmed":"yes","reason":"Duplicado","entry_ids":[first_id,second_id]}).status_code==302
    with app.app_context():assert {db.session.get(WaitingListEntry,value).status for value in (first_id,second_id)}=={"cancelled"}
    assert client.post(f"/admin/waiting-list/{first_id}/reactivate").status_code==302
    with app.app_context():assert db.session.get(WaitingListEntry,first_id).status=="waiting"


def test_mobile_structure_has_cards_collapsible_filters_and_touch_targets(client):
    css=client.get("/static/css/admin.css").get_data(as_text=True)
    assert "admin-waitlist-cards" in css and "@media(max-width:700px)" in css
    assert "min-height:44px" in css and "overflow-x:hidden" in css
