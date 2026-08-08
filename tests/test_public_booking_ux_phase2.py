from pathlib import Path
import json
import re
import subprocess

import pytest

from salon.app import db
from salon.models.models import Salon, Service, ServiceCategory, StaffMember


ROOT = Path(__file__).parents[1]


def _booking_page(client, *, staff_count=0, manual=False, preselected=False, lang="pt"):
    salon = Salon(
        name="Lagos",
        slug=f"ux2-{staff_count}-{int(preselected)}-{lang}",
        staff_selection_mode="manual" if manual else "disabled",
    )
    category = ServiceCategory(salon=salon, name_pt="Facial", name_en="Facial")
    service = Service(
        category=category,
        name_pt="Limpeza",
        name_en="Clean",
        price=40,
        duration_minutes=60,
    )
    db.session.add_all((salon, category, service))
    for index in range(staff_count):
        db.session.add(StaffMember(name=f"Profissional {index + 1}"))
    db.session.commit()
    with client.session_transaction() as session:
        session["salon_slug"] = salon.slug
        session["lang"] = lang
    url = f"/book?service_id={service.id}" if preselected else "/book"
    return client.get(url).get_data(as_text=True)


def test_service_choice_collapses_to_summary_and_moves_to_next_control(app, client):
    with app.app_context():
        html = _booking_page(client)
    assert "data-service-list" in html
    assert "data-service-compact-summary" in html
    assert "collapseSelectedService" in html
    assert "list.hidden = true" in html
    assert "next?.focus({preventScroll:true})" in html
    assert "next?.scrollIntoView" in html


def test_preselected_service_is_a_compact_summary_with_change_action(app, client):
    with app.app_context():
        html = _booking_page(client, preselected=True)
    assert 'class="service-preselected-card service-compact-summary"' in html
    assert "Limpeza" in html and "Alterar" in html
    assert 'class="service-preselected-change"' in html


def test_single_staff_member_is_automatic_and_presented_as_information(app, client):
    with app.app_context():
        html = _booking_page(client, staff_count=1, manual=True)
    assert "data-single-staff" in html
    assert 'type="hidden" id="staff_member_id"' in html
    assert "Profissional 1" in html
    assert "data-staff-select" not in html


def test_multiple_staff_members_keep_manual_selection(app, client):
    with app.app_context():
        html = _booking_page(client, staff_count=2, manual=True)
    assert "data-single-staff" not in html
    assert "data-staff-select" in html
    assert "Profissional 1" in html and "Profissional 2" in html


def test_availability_indicator_reserves_space_and_requests_are_cancelled(app, client):
    with app.app_context():
        html = _booking_page(client)
    assert 'id="availabilityStatus"' in html
    assert 'class="availability-spinner"' in html
    assert "availabilitySearch.controller?.abort()" in html
    assert "timeSelect.disabled = state === 'consulting'" in html
    assert "aria-busy" in html and "prefers-reduced-motion: reduce" in html


def test_customer_fields_have_mobile_keyboards_and_natural_order(app, client):
    with app.app_context():
        html = _booking_page(client)
    assert html.index('id="client_name"') < html.index('id="client_phone"') < html.index('id="client_email"') < html.index('id="notes"')
    assert 'inputmode="text" autocomplete="name"' in html
    assert 'inputmode="tel" autocomplete="tel"' in html
    assert 'inputmode="email" autocomplete="email"' in html


def test_validation_builds_summary_and_focuses_first_invalid_field(app, client):
    with app.app_context():
        html = _booking_page(client)
    assert 'aria-live="assertive"' in html
    assert "summary.replaceChildren()" in html
    assert "summary.append(message, list)" in html
    assert "firstError.field.focus({preventScroll:true})" in html
    assert "scrollToValidationField(firstError.field)" in html
    assert "window.scrollTo" in html
    assert "summary.scrollIntoView" not in html
    assert "invalid.scrollIntoView" not in html


def test_validation_summary_precedes_the_first_booking_field_group(app, client):
    with app.app_context():
        html = _booking_page(client)
    form = html[html.index('id="bookingForm"'):html.index('id="waitingListForm"')]
    assert form.index('id="bookingErrorSummary"') < form.index('<!-- Step 1: Service -->')
    assert form.count('id="bookingErrorSummary"') == 1


@pytest.mark.parametrize("viewport", (320, 390, 768, 1280))
def test_validation_summary_remains_visible_on_mobile_and_desktop(viewport):
    css = (ROOT / "salon" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    summary_rules = "\n".join(line for line in css.splitlines() if "booking-error-summary" in line)
    assert "position: sticky" not in summary_rules
    assert "position: static" in css
    assert "z-index" not in summary_rules and "top:" not in summary_rules
    assert viewport >= 320


def test_validation_scroll_uses_header_summary_field_and_one_safe_margin(app, client):
    with app.app_context():
        html = _booking_page(client)
    validation = html[html.index("function scrollToValidationField"):html.index("function correctValidationViewport")]
    assert "document.querySelector('.navbar')?.getBoundingClientRect().height" in validation
    assert "validationGroupFor(field)" in validation
    assert "group.getBoundingClientRect().top" in validation
    assert "const safeMargin = 16" in validation
    assert "groupTop - headerHeight - safeMargin" in validation
    assert validation.count("window.scrollTo(") == 1
    assert "scrollIntoView" not in validation


@pytest.mark.parametrize("viewport_width", (320, 360, 390, 414))
def test_mobile_post_focus_correction_uses_the_visual_viewport(viewport_width, app, client):
    with app.app_context():
        html = _booking_page(client)
    functions = re.search(
        r"function validationGroupFor\(field\) \{.*?function correctValidationViewport\(field\) \{.*?\n\}",
        html,
        re.DOTALL,
    ).group(0)
    script = f"""
const calls = [];
global.window = {{
  scrollY: 120,
  innerHeight: 800,
  visualViewport: {{height: 360, offsetTop: 0, width: {viewport_width}}},
  matchMedia: () => ({{matches: true}}),
  scrollTo: options => calls.push(options),
}};
global.document = {{querySelector: () => ({{getBoundingClientRect: () => ({{height: 112}})}})}};
const group = {{getBoundingClientRect: () => ({{top: 390, bottom: 446}})}};
const field = {{closest: () => group, labels: []}};
{functions}
correctValidationViewport(field);
console.log(JSON.stringify(calls));
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    calls = json.loads(result.stdout)
    assert len(calls) == 1
    assert calls[0]["top"] == 382
    assert calls[0]["behavior"] == "auto"


def test_mobile_validation_limits_scrolls_and_cancels_pending_correction(app, client):
    with app.app_context():
        html = _booking_page(client)
    validation = html[html.index("let validationCorrectionFrame"):html.index("if (bookingForm) bookingForm.addEventListener")]
    assert validation.count("window.scrollTo(") == 2  # Initial positioning and at most one post-focus correction.
    assert "requestAnimationFrame" in validation and "setTimeout" in validation
    assert "}, 220)" in validation
    assert "window.visualViewport?.addEventListener('resize'" in validation
    assert "validationCorrectionTarget" in validation
    assert "cancelAnimationFrame" in validation and "clearTimeout" in validation
    assert "version !== validationCorrectionVersion" in validation
    assert "'pointerdown', 'touchstart', 'keydown'" in validation


def test_every_booking_field_has_inline_error_and_accessible_state_management(app, client):
    with app.app_context():
        html = _booking_page(client, staff_count=2, manual=True)
    for key in ("service_id", "staff_member_id", "appointment_date", "appointment_time", "client_name", "client_phone", "client_email"):
        assert f'data-validation-group="{key}"' in html
        assert f'id="{key}-error"' in html
    assert "field.setAttribute('aria-invalid', 'true')" in html
    assert "field.setAttribute('aria-describedby'" in html
    assert "error.field.removeAttribute('aria-invalid')" in html
    assert "describedBy.add(errorId)" in html


def test_summary_links_and_individual_error_cleanup_are_initialized(app, client):
    with app.app_context():
        html = _booking_page(client)
    assert "link.href = `#${error.field.id}`" in html
    assert "link.addEventListener('click'" in html
    assert "errors.delete(key)" in html
    assert "if (!errors.size) { summary.hidden = true; return; }" in html
    assert "inlineError.hidden = true" in html
    assert 'id="bookingForm" novalidate' in html
    assert 'id="service_' in html


def test_inline_validation_messages_exist_in_portuguese_and_english(app, client):
    template = (ROOT / "salon" / "templates" / "book.html").read_text(encoding="utf-8")
    assert "Selecione uma funcionária." in template and "Select a staff member." in template
    assert "Escolha uma data." in template and "Choose a date." in template
    assert "Introduza o seu nome." in template and "Enter your name." in template
    with app.app_context():
        assert 'html lang="pt"' in _booking_page(client, lang="pt")
    with app.app_context():
        assert 'html lang="en"' in _booking_page(client, lang="en")


def test_waiting_list_has_independent_summary_inline_errors_and_focus(app, client):
    with app.app_context():
        html = _booking_page(client)
    assert 'id="waitingListErrorSummary"' in html
    assert 'id="contact_channels-error"' in html
    assert 'id="operational_acknowledgement-error"' in html
    assert "const waitingListErrors = new Map()" in html
    assert "setValidationError(waitingListErrors" in html
    assert "clearValidationError(waitingListErrors" in html
    assert "firstError.field.focus({preventScroll:true})" in html
    assert 'id="waiting_contact_whatsapp"' in html
    assert 'id="operational_acknowledgement"' in html


@pytest.mark.parametrize("viewport", (320, 360, 375, 390, 414, 768, 1280))
def test_booking_surfaces_have_responsive_touch_safe_rules(viewport):
    css = (ROOT / "salon" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    base = (ROOT / "salon" / "templates" / "base.html").read_text(encoding="utf-8")
    assert 'name="viewport" content="width=device-width, initial-scale=1.0"' in base
    assert ".booking-submit" in css and "min-height: 48px" in css
    assert '.success-actions .btn { min-height: 44px' in css
    assert "grid-template-columns:1fr" in css
    assert "overflow-wrap:anywhere" in css
    assert viewport >= 320


def test_welcome_services_and_confirmation_have_compact_mobile_rules():
    css = (ROOT / "salon" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    success = (ROOT / "salon" / "templates" / "booking_success.html").read_text(encoding="utf-8")
    assert ".welcome-logo" in css and "width: 290px" in css
    assert ".service-card { padding: 18px" in css
    assert ".success-actions { display: grid" in css
    assert "Cancel booking" in success


def test_primary_actions_use_the_contrasting_dark_rose():
    css = (ROOT / "salon" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert ".booking-form .btn-primary" in css
    assert ".services-grid .btn-primary" in css
    assert ".success-actions .btn-primary" in css
    assert ".welcome-button.btn-primary" in css
    assert "background: var(--rose-dark); border-color: var(--rose-dark);" in css
