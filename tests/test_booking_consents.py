from salon.app import db
from salon.consent_policy import (
    BOOKING_CONSENTS, BOOKING_CONSENT_TEXT_VERSION, apply_booking_consents,
    effective_consents, validate_booking_consents,
)
from salon.consent_service import current_consents
from salon.models.models import AdminUser, Customer, Salon, Service, ServiceCategory


def catalog(client):
    salon=Salon(name="Lagos",slug="booking-consents",staff_selection_mode="disabled")
    category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial")
    service=Service(category=category,name_pt="Limpeza",name_en="Clean",price=40,duration_minutes=60)
    db.session.add_all([salon,category,service]);db.session.commit()
    with client.session_transaction() as session:session["salon_slug"]=salon.slug
    return salon,service


def customer():
    return Customer(name="Maria",phone="+351912345678",phone_normalized="351912345678",email="maria@example.com",preferred_language="pt")


def test_public_booking_shows_separate_accessible_consents_next_to_contacts(app,client):
    with app.app_context():_,service=catalog(client);service_id=service.id
    html=client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    assert html.index('id="client_email"') < html.index('class="booking-consents') < html.index('id="bookingPreview"')
    for text in ("Comunicações","WhatsApp","Email","Aceito receber novidades e promoções.","acompanhamento desta marcação"):
        assert text in html
    assert "Não alterar" not in html
    assert 'aria-describedby="operational-consent-help"' in html
    assert "Usaremos o telefone ou email indicado apenas para confirmação, alterações, lembretes, cancelamento e acompanhamento desta marcação." in html
    assert html.count('name="marketing_consent"')==1
    assert html.count('name="marketing_channels"')==2
    marketing=html[html.index('name="marketing_consent"'):html.index('class="privacy-link"')]
    assert "required" not in marketing
    assert 'name="consent_review"' not in html and "pedido de avaliação após o serviço" not in html
    assert 'name="consent_whatsapp"' not in html and 'name="consent_email"' not in html
    assert 'value="unchanged"' not in html


def test_public_communications_are_compact_in_english_and_marketing_is_optional(app,client):
    with app.app_context():_,service=catalog(client);service_id=service.id
    with client.session_transaction() as session:session["lang"]="en"
    html=client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    assert "We will use the phone number or email provided only for confirmations, changes, reminders, cancellations and follow-up regarding this appointment." in html
    assert "I agree to receive news and promotions." in html
    assert "I agree to receive a review request" not in html
    assert "Aceito receber" not in html and "acompanhamento desta marcação" not in html


def test_at_least_one_operational_channel_is_required_but_marketing_is_optional(app):
    with app.app_context():
        person=customer();db.session.add(person);db.session.commit()
        unchanged={key:"unchanged" for key in BOOKING_CONSENTS}
        errors,_=validate_booking_consents(person,unchanged,phone=person.phone_normalized,email=person.email)
        assert "pelo menos um canal" in errors[0]
        choices={**unchanged,"email":"granted"}
        errors,effective=validate_booking_consents(person,choices,phone=person.phone_normalized,email=person.email)
        assert errors==[] and effective["email"] and not effective["whatsapp"]
        assert not effective["marketing_email"] and not effective["marketing_whatsapp"]


def test_existing_customer_is_preserved_without_change_and_explicit_changes_are_versioned(app):
    with app.app_context():
        person=customer();db.session.add(person);db.session.flush()
        initial={key:"unchanged" for key in BOOKING_CONSENTS};initial["whatsapp"]="granted"
        apply_booking_consents(person,initial,source="website");db.session.commit()
        count=len(person.consent_history)
        apply_booking_consents(person,{key:"unchanged" for key in BOOKING_CONSENTS},source="website");db.session.commit()
        assert len(person.consent_history)==count and effective_consents(person,{})["whatsapp"]
        changed={key:"unchanged" for key in BOOKING_CONSENTS};changed["whatsapp"]="denied";changed["marketing_email"]="granted"
        apply_booking_consents(person,changed,source="website");db.session.commit()
        assert len(person.consent_history)==count+2
        assert current_consents(person)["whatsapp"].granted is False
        assert current_consents(person)["marketing_email"].text_version==BOOKING_CONSENT_TEXT_VERSION
        assert current_consents(person)["marketing_email"].source=="website"


def test_admin_origin_responsible_user_and_revocation_keep_history(app):
    with app.app_context():
        person=customer();admin=AdminUser(name="Admin",email="consent-admin@example.com",role="superadmin");admin.set_password("password123")
        db.session.add_all([person,admin]);db.session.flush()
        choices={key:"unchanged" for key in BOOKING_CONSENTS};choices["email"]="granted";choices["review"]="granted"
        apply_booking_consents(person,choices,source="admin",administrator=admin);db.session.commit()
        revoke={key:"unchanged" for key in BOOKING_CONSENTS};revoke["review"]="denied"
        apply_booking_consents(person,revoke,source="admin",administrator=admin);db.session.commit()
        review=[item for item in person.consent_history if item.consent_type=="review"]
        assert len(review)==2 and review[0].withdrawn_at and review[-1].granted is False
        assert all(item.source=="admin" and item.recorded_by_admin_id==admin.id for item in review)


def test_admin_form_and_customer_summary_hide_all_communication_state(app,client):
    with app.app_context():
        person=customer();admin=AdminUser(name="Admin",email="payload-admin@example.com",role="superadmin");admin.set_password("password123")
        db.session.add_all([person,admin]);db.session.flush()
        choices={key:"unchanged" for key in BOOKING_CONSENTS};choices["whatsapp"]="granted"
        apply_booking_consents(person,choices,source="website");db.session.commit();admin_id=admin.id
    with client.session_transaction() as session:session["admin_user_id"]=admin_id
    html=client.get("/admin/bookings/new").get_data(as_text=True)
    for field in ("consent_whatsapp", "consent_email", "consent_review", "consent_marketing_whatsapp", "consent_marketing_email"):
        assert f'name="{field}"' not in html
    for text in ("Comunicações operacionais", "WhatsApp operacional", "Email operacional", "Avaliação facultativa", "Não alterar", "Autorizar", "Não autorizar"):
        assert text not in html
    javascript=client.get("/static/js/admin.js").get_data(as_text=True)
    assert "setConsentCustomerMode" not in javascript
    assert "Pedido de avaliação" not in javascript
    payload=client.get("/admin/customers/search",query_string={"q":"Maria"}).get_json()["results"][0]
    assert "consents" not in payload


def test_unchanged_requires_an_identified_existing_customer(app):
    with app.app_context():
        choices={key:"unchanged" for key in BOOKING_CONSENTS}
        errors,_=validate_booking_consents(None,choices,phone="+351912345678",
            email="maria@example.com",allow_unchanged=False)
        assert "cliente existente identificada" in errors[0]


def test_public_existing_phone_does_not_reveal_or_authorize_unchanged(app,client):
    with app.app_context():
        _,service=catalog(client);person=customer();db.session.add(person);db.session.commit();service_id=service.id
    with client.session_transaction() as session:session["lang"]="en"
    html=client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    assert "unchanged" not in html.lower() and "Não alterar" not in html


def test_waiting_list_has_only_its_own_operational_consent_and_mobile_layout(app,client):
    with app.app_context():_,service=catalog(client);service_id=service.id
    html=client.get(f"/book?service_id={service_id}").get_data(as_text=True)
    waiting=html[html.index('id="waitingListPanel"'):html.index('id="client_name"')]
    assert "Como podemos avisar?" in waiting and "Lista de Espera" in waiting
    assert "marketing_whatsapp" not in waiting and "marketing_email" not in waiting
    css=client.get("/static/css/style.css").get_data(as_text=True)
    assert ".booking-consents" in css and "min-width:0" in css and "overflow-wrap:anywhere" in css
