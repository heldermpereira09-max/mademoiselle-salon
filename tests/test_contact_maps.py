from datetime import time
from urllib.parse import quote

from salon.app import db
from salon.models.models import Salon, SalonSchedulePeriod
from salon.public_contact import PUBLIC_CONTACT, SALON_MAPS


def contact_salons(client):
    lagos = Salon(
        name="Lagos",
        slug="lagos",
        address="Rua de Lagos 10, 8600-000 Lagos",
        phone="+351 910 000 001",
        email="lagos@mademoiselle.test",
    )
    luz = Salon(
        name="Praia da Luz",
        slug="praia-da-luz",
        address="Urb. St. James Lt 4 Fração U, Montes da Luz, 8600-174 Luz",
        phone="+351 910 000 002",
        email="luz@mademoiselle.test",
    )
    db.session.add_all([lagos, luz])
    db.session.flush()
    for salon in (lagos, luz):
        db.session.add(SalonSchedulePeriod(
            salon=salon,
            weekday=0,
            start_time=time(9),
            end_time=time(18),
            schedule_type="opening",
        ))
    db.session.commit()
    with client.session_transaction() as session:
        session["salon_slug"] = lagos.slug
        session["lang"] = "pt"
    return lagos, luz


def test_contact_replaces_outlook_with_only_active_google_map(app, client):
    with app.app_context():
        lagos, luz = contact_salons(client)
        luz_query = quote(luz.address, safe="")

    html = client.get("/contact").get_data(as_text=True)

    assert "Localização" in html
    assert html.count('<iframe id="contactMap"') == 1
    assert SALON_MAPS["lagos"]["map_embed_url"].replace("&", "&amp;") in html
    assert f'title="Localização da Mademoiselle Estética & Beleza — {lagos.name}"' in html
    assert 'target="_blank"' in html and 'rel="noopener noreferrer"' in html
    assert "Abrir no Google Maps" in html
    assert luz_query not in html.split('<iframe id="contactMap"', 1)[1].split("</iframe>", 1)[0]
    for removed in ("Calendar Integration", "Microsoft Outlook", "Coming Soon", "Integração com Calendário"):
        assert removed not in html


def test_contact_salon_ajax_selection_persists_without_redirect(app, client):
    with app.app_context():
        _, luz = contact_salons(client)
        luz_slug = luz.slug
        luz_address = luz.address

    response = client.get(
        f"/set-salon/{luz_slug}",
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert response.status_code == 200
    assert response.get_json() == {"success": True, "salon_slug": luz_slug}
    assert "Praia da Luz" in client.get("/contact").get_data(as_text=True)
    assert quote(luz_address, safe="") in client.get("/contact").get_data(as_text=True)


def test_praia_da_luz_uses_specific_business_profile_query_and_lagos_is_unchanged(app, client):
    with app.app_context():
        lagos, luz = contact_salons(client)
        luz_slug = luz.slug
    client.get(
        f"/set-salon/{luz_slug}",
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    html = client.get("/contact").get_data(as_text=True)
    iframe = html.split('<iframe id="contactMap"', 1)[1].split("</iframe>", 1)[0]
    profile_query = quote(
        "Mademoiselle por Daniela Alves, Urb. St. James Lt 4 Fração U, "
        "Montes da Luz, 8600-174 Luz",
        safe="",
    )

    assert profile_query in iframe
    assert "Femme" not in html and "Studio" not in iframe
    assert f"query={profile_query}" in html
    assert html.count(profile_query) >= 2

    with client.session_transaction() as session:
        session["salon_slug"] = "lagos"
    lagos_html = client.get("/contact").get_data(as_text=True)
    lagos_iframe = lagos_html.split('<iframe id="contactMap"', 1)[1].split("</iframe>", 1)[0]
    assert "ftid=0xd1b31bc2f99d455%3A0xaa379bd247dee899" in lagos_iframe
    assert SALON_MAPS["lagos"]["map_open_url"] in lagos_html
    assert "Mademoiselle%20por%20Daniela%20Alves" not in lagos_iframe


def test_public_email_is_consistent_in_contact_footer_privacy_pt_and_en(app, client):
    with app.app_context():
        contact_salons(client)
    expected = PUBLIC_CONTACT["email"]
    mailto = f"mailto:{expected}"

    for language in ("pt", "en"):
        with client.session_transaction() as session:
            session["lang"] = language
        contact_html = client.get("/contact").get_data(as_text=True)
        privacy_html = client.get("/privacidade").get_data(as_text=True)
        assert expected in contact_html and mailto in contact_html
        assert expected in privacy_html and mailto in privacy_html
        assert "dany_alves.7@hotmail.com" not in contact_html
        assert "dany_alves.7@hotmail.com" not in privacy_html


def test_lagos_button_uses_official_share_link_and_iframe_exact_google_identifier(app, client):
    with app.app_context():
        contact_salons(client)
    html = client.get("/contact").get_data(as_text=True)
    iframe = html.split('<iframe id="contactMap"', 1)[1].split("</iframe>", 1)[0]

    assert 'href="https://maps.app.goo.gl/F9sFycgRHybQmhht9"' in html
    assert "ftid=0xd1b31bc2f99d455%3A0xaa379bd247dee899" in iframe
    assert "q=Mademoiselle%20Est%C3%A9tica%20%26%20Beleza" in iframe
    assert "Rua%20de%20Lagos" not in iframe


def test_contact_javascript_updates_map_link_and_details_without_reload(client):
    javascript = client.get("/static/js/main.js").get_data(as_text=True)

    assert 'contactSalonSelector.addEventListener("change"' in javascript
    assert "renderContactSalon(salon)" in javascript
    assert "map.src = salon.map_embed_url" in javascript
    assert "mapLink.href = salon.map_open_url" in javascript
    assert "address.textContent = salon.address" in javascript
    assert "phone.textContent = salon.phone" in javascript
    assert "email.textContent = salon.email" in javascript
    assert "hours.replaceChildren" in javascript
    assert '"X-Requested-With": "XMLHttpRequest"' in javascript
    assert "location.reload" not in javascript


def test_contact_map_has_desktop_and_mobile_responsive_rules(client):
    css = client.get("/static/css/style.css").get_data(as_text=True)

    assert ".contact-container { display: grid; grid-template-columns: 1fr 1fr" in css
    assert ".contact-map { display: block; width: 100%" in css
    assert ".contact-map-link { display: flex; width: 100%" in css
    assert ".contact-info, .contact-location, .contact-map-card { min-width: 0; max-width: 100%; }" in css
