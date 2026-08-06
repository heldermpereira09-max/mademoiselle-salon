from flask import flash, redirect, render_template, request, url_for
from . import admin
from .auth import get_current_admin, permission_required
from .security import audit_event
from ..app import db
from ..consent_service import CONSENT_TYPES, current_consents, record_consent
from ..consent_policy import BOOKING_CONSENTS
from ..models.models import Customer, CustomerSalonReviewState, Salon, WaitingListEntry, WaitingListOffer
from ..review_service import mark_customer_salon_reviewed, reset_review_request_counter, review_request_limit


@admin.route("/customers/<int:customer_id>")
@permission_required("customers")
def customer_detail(customer_id):
    customer = Customer.query.filter_by(id=customer_id).first_or_404()
    entries = WaitingListEntry.query.filter_by(customer_id=customer.id)
    offers = WaitingListOffer.query.join(WaitingListEntry).filter(WaitingListEntry.customer_id == customer.id)
    waitlist_metrics = {
        "entries": entries.count(),
        "accepted": offers.filter(WaitingListOffer.status == "accepted").count(),
        "declined": offers.filter(WaitingListOffer.status == "declined").count(),
        "expired": offers.filter(WaitingListOffer.status == "expired").count(),
        "last_offer": offers.order_by(WaitingListOffer.created_at.desc()).first(),
        "last_acceptance": offers.filter(WaitingListOffer.status == "accepted").order_by(WaitingListOffer.responded_at.desc()).first(),
    }
    salon_ids = {booking.salon_id for booking in customer.bookings if booking.salon_id}
    review_states = {state.salon_id: state for state in customer.review_states}
    state_salon_ids = set(review_states)
    review_salons = Salon.query.filter(Salon.id.in_(salon_ids | state_salon_ids)).order_by(Salon.name).all() if salon_ids or state_salon_ids else []
    return render_template("admin/customer_detail.html", admin_user=get_current_admin(), customer=customer, consents=current_consents(customer), consent_types=CONSENT_TYPES, waitlist_metrics=waitlist_metrics,
                           review_salons=review_salons, review_states=review_states, review_request_limit=review_request_limit(),
                           waitlist_entries=entries.order_by(WaitingListEntry.created_at.desc()).all(),consent_definitions=BOOKING_CONSENTS)


@admin.route("/customers/<int:customer_id>/reviews/<int:salon_id>/reset", methods=["POST"])
@permission_required("customers", superadmin_only=True)
def customer_review_reset(customer_id, salon_id):
    customer = Customer.query.filter_by(id=customer_id).first_or_404()
    state = CustomerSalonReviewState.query.filter_by(customer_id=customer.id, salon_id=salon_id).first_or_404()
    if request.form.get("confirmed") != "yes":
        return ("Confirmação obrigatória.", 400)
    old = {"requests_sent": state.requests_sent, "limit_reached_at": state.limit_reached_at}
    reset_review_request_counter(state)
    audit_event("customer_salon_review_counter_reset", "success", get_current_admin(), "customer_salon_review_state", state.id, old=old, new={"requests_sent": 0, "reset_count": state.reset_count})
    db.session.commit()
    flash("Contador de pedidos de avaliação reposto.", "success")
    return redirect(url_for("admin.customer_detail", customer_id=customer.id))


@admin.route("/customers/<int:customer_id>/reviews/<int:salon_id>/reviewed", methods=["POST"])
@permission_required("customers")
def customer_review_mark_reviewed(customer_id, salon_id):
    customer = Customer.query.filter_by(id=customer_id).first_or_404()
    Salon.query.filter_by(id=salon_id).first_or_404()
    if request.form.get("confirmed") != "yes":
        return ("Confirmação obrigatória.", 400)
    state = mark_customer_salon_reviewed(customer.id, salon_id)
    audit_event("customer_salon_review_recorded", "success", get_current_admin(), "customer_salon_review_state", state.id, new={"customer_id": customer.id, "salon_id": salon_id, "reviewed_at": state.reviewed_at})
    db.session.commit()
    flash("Avaliação registada para este salão.", "success")
    return redirect(url_for("admin.customer_detail", customer_id=customer.id))


@admin.route("/customers/<int:customer_id>/consents", methods=["POST"])
@permission_required("consents")
def customer_consents(customer_id):
    customer = Customer.query.filter_by(id=customer_id).first_or_404()
    administrator = get_current_admin()
    consent_type = request.form.get("consent_type", "")
    granted = request.form.get("granted") == "yes"
    if consent_type in ("marketing", "marketing_whatsapp", "marketing_email") and granted:
        audit_event("customer_marketing_consent_grant_denied", "denied", administrator, "customer", customer.id, new={"type": consent_type})
        db.session.commit()
        return ("A administração não pode conceder consentimento de marketing.", 403)
    try:
        record_consent(
            customer, consent_type, granted,
            "admin_withdrawal" if consent_type.startswith("marketing") else "admin",
            request.form.get("text_version", "admin-v1"), administrator,
            status="withdrawn" if consent_type.startswith("marketing") else None,
            reason=request.form.get("reason", "").strip(),
        )
        db.session.commit()
    except ValueError:
        db.session.rollback(); return ("", 400)
    audit_event("customer_consent_changed", "success", administrator, "customer", customer.id, new={"type": consent_type, "granted": granted})
    flash("Consentimento atualizado.", "success")
    return redirect(url_for("admin.customer_detail", customer_id=customer.id))
