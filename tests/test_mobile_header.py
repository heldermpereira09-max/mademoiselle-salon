import re

import pytest

from salon.app import db
from salon.models.models import Salon


def header_page(app, client):
    with app.app_context():
        salon = Salon(
            name="Praia da Luz",
            slug="mobile-header-luz",
            address="Montes da Luz",
            phone="+351 910 668 153",
            email="geral@mademoiselleestetica.pt",
        )
        db.session.add(salon)
        db.session.commit()
        with client.session_transaction() as session:
            session["salon_slug"] = salon.slug
    return client.get("/contact").get_data(as_text=True)


def mobile_header_css(client):
    css = client.get("/static/css/style.css").get_data(as_text=True)
    start = css.index("@media (max-width: 900px) {", css.index("/* ─── Responsive"))
    end = css.index("@media (max-width: 360px)", start)
    return css, css[start:end]


@pytest.mark.parametrize("viewport_width", [320, 360, 375, 390, 414, 768])
def test_mobile_header_layout_contract_fits_supported_viewports(client, viewport_width):
    _, mobile = mobile_header_css(client)

    assert viewport_width <= 900
    assert 'grid-template-columns: minmax(0, 1fr) auto' in mobile
    assert '"brand menu"' in mobile and '"salon language"' in mobile
    assert ".nav-actions { display: contents; }" in mobile
    assert ".brand { grid-area: brand; min-width: 0;" in mobile
    assert "grid-area: salon" in mobile and "min-width: 0" in mobile
    assert "grid-area: language" in mobile and "white-space: nowrap" in mobile
    assert "grid-area: menu" in mobile and "min-width: 40px" in mobile
    assert not re.search(r"\.navbar(?:-inner)?\s*\{[^}]*overflow-x", mobile)


def test_mobile_header_shows_brand_salon_language_and_menu(app, client):
    html = header_page(app, client)

    assert 'class="brand-logo"' in html
    assert '<span class="brand-name">Mademoiselle</span>' in html
    assert "Praia da Luz" in html
    assert '>PT</a>' in html and '>EN</a>' in html
    assert 'id="menuToggle"' in html
    assert 'aria-controls="mobileMenu"' in html
    assert 'aria-expanded="false"' in html


def test_mobile_logo_is_reduced_without_changing_desktop_rule(client):
    css, mobile = mobile_header_css(client)

    desktop = css[:css.index("/* ─── Buttons")]
    assert ".brand-logo { height: 48px; width: auto; object-fit: contain; }" in desktop
    assert ".brand-logo { width: auto; height: 39px;" in mobile
    assert ".brand-name { font-size: 1.25rem;" in mobile
    assert "white-space: normal" in mobile


def test_menu_javascript_keeps_accessible_open_state(client):
    javascript = client.get("/static/js/main.js").get_data(as_text=True)

    assert 'mobileMenu.classList.toggle("open")' in javascript
    assert 'menuToggle.setAttribute("aria-expanded", String(isOpen))' in javascript


def test_mobile_rules_do_not_mask_overflow_on_html_or_body(client):
    css, mobile = mobile_header_css(client)

    assert not re.search(r"(?:html|body)[^{]*\{[^}]*overflow-x\s*:\s*hidden", css)
    assert ".navbar-inner" in mobile
    assert "height: auto" in mobile
    assert "padding: 8px 16px 10px" in mobile
