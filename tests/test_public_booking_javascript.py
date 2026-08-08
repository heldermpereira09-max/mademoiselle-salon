import re
import subprocess

from salon.app import db
from salon.models.models import Salon, Service, ServiceCategory


def rendered_book(client):
    salon=Salon(name="Lagos",slug="javascript-book")
    category=ServiceCategory(salon=salon,name_pt="Facial",name_en="Facial")
    service=Service(category=category,name_pt="Limpeza",name_en="Clean",price=40,duration_minutes=60)
    db.session.add_all([salon,category,service]);db.session.commit()
    with client.session_transaction() as session:session["salon_slug"]=salon.slug
    return client.get(f"/book?service_id={service.id}").get_data(as_text=True)


def test_booking_script_ids_and_optional_listener_guards(app,client):
    with app.app_context():html=rendered_book(client)
    for element_id in (
        "bookingForm","appointment_date","appointment_time","waitingListPanel",
        "waitingServiceId","waitingDate","waitingClientName","waitingClientPhone",
        "waitingClientEmail","waitingNotes","customAlert","closeAlert",
    ):
        assert f'id="{element_id}"' in html
    assert "data-open-waiting" not in html
    assert "data-booking-alternatives" in html
    assert "if (waitingForm) waitingForm.addEventListener" in html
    assert "if (closeAlert) closeAlert.addEventListener" in html
    assert "if (bookingForm) bookingForm.addEventListener" in html
    assert not re.search(r"document\.querySelector\([^\n]+\)\.addEventListener",html)


def test_rendered_booking_javascript_has_one_booking_form_declaration_and_parses(app,client,tmp_path):
    with app.app_context():html=rendered_book(client)
    scripts=re.findall(r"<script>(.*?)</script>",html,re.DOTALL)
    script=max(scripts,key=len)
    assert len(re.findall(r"\bconst\s+bookingForm\b",script))==1
    assert len(re.findall(r"\bconst\s+waitingForm\b",script))==1
    path=tmp_path/"rendered-book.js";path.write_text(script,encoding="utf-8")
    result=subprocess.run(["node","--check",str(path)],capture_output=True,text=True)
    assert result.returncode==0,result.stderr


def test_booking_validation_summary_focus_and_scroll_are_initialized(app,client):
    with app.app_context():html=rendered_book(client)
    assert "bookingErrorSummary" in html and "bookingI18n.reviewErrors" in html
    assert "firstError.field.focus({preventScroll:true})" in html
    assert "scrollToValidationField(firstError.field)" in html
    assert "window.scrollTo" in html and "prefers-reduced-motion" in html
    assert "scheduleValidationCorrection(invalid)" in html
    assert "window.visualViewport" in html
    assert "summary.scrollIntoView" not in html
    assert "invalid.scrollIntoView" not in html


def test_date_change_initializes_availability_and_renders_all_outcomes(app,client):
    with app.app_context():html=rendered_book(client)
    assert 'dateInput.addEventListener("change", () =>' in html
    assert "const preservedTime = timeSelect.dataset.preservedValue || timeSelect.value" in html
    assert "timeSelect.value = preservedTime" in html
    assert "if (dateInput?.value && getSelectedServiceId()) loadTimes()" in html
    assert "fetch(`/api/available-times?date=${date}&service_id=${serviceId}${staffQuery}`, {signal: requestState.signal})" in html
    assert "fetch(`/api/nearest-available-times?date=${date}&service_id=${serviceId}${staffQuery}`, {signal: requestState.signal})" in html
    assert "slots.forEach" in html and "timeSelect.appendChild(opt)" in html
    assert "availabilitySearch.emptyDates.add(date)" in html
    assert "bookingI18n.noSlots" in html
    assert "if (!res.ok) throw new Error" in html
    assert "bookingI18n.availabilityError" in html
    assert "hideAvailabilityHelp();" in html


def test_optional_waiting_list_absence_cannot_stop_core_initialization(app,client):
    with app.app_context():html=rendered_book(client)
    open_guard=html.index("if (waitingForm) waitingForm.addEventListener")
    date_listener=html.index('dateInput.addEventListener("change", () =>')
    assert open_guard < date_listener
    assert "if (!dateInput || !timeSelect) return;" in html
    assert "if (panel) panel.hidden = true" in html
    assert "Cannot read properties of null" not in html


def test_distinct_date_counter_context_reset_and_waiting_threshold(app,client):
    with app.app_context():html=rendered_book(client)
    assert "emptyDates: new Set()" in html
    assert "availabilitySearch.emptyDates.add(date)" in html
    assert "availabilitySearch.emptyDates.size >= 3" in html
    assert "availabilitySearch.context !== currentAvailabilityContext()" in html
    assert "if (timeSelect.value) resetAvailabilitySearch()" in html
    assert "if (staffSelect) staffSelect.addEventListener" in html
    assert "result.blocked ? !result.nearby" in html
    assert "AbortController" in html and "requestState.id !== availabilitySearch.requestId" in html
