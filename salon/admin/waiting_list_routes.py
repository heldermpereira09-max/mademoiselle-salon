import csv
import hashlib
import io
import secrets
from datetime import date, datetime, timedelta
from flask import Response, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import or_
from . import admin
from .auth import any_permission_required, get_current_admin, permission_required
from .security import audit_event
from ..app import db
from ..models.models import AdminAuditLog, Salon, Service, StaffMember, WaitingListEntry, WaitingListOffer
from ..waiting_list_service import add_history, compatible_staff, create_offer
from ..waiting_list_operations import ReleasedSlot, process_expired_and_advance, process_released_slot, scan_waiting_list


def filtered_entries():
    query = WaitingListEntry.query
    if request.args.get("q"):
        pattern = f"%{request.args['q'].strip()}%"
        query = query.filter(or_(WaitingListEntry.client_name.ilike(pattern), WaitingListEntry.client_phone.ilike(pattern), WaitingListEntry.client_email.ilike(pattern)))
    for key, column in (("salon_id", WaitingListEntry.salon_id), ("service_id", WaitingListEntry.service_id),
                        ("staff_id", WaitingListEntry.preferred_staff_id), ("status", WaitingListEntry.status),
                        ("priority", WaitingListEntry.priority), ("customer_id", WaitingListEntry.customer_id)):
        if request.args.get(key):
            query = query.filter(column == request.args[key])
    if request.args.get("channel"):
        query = query.filter(WaitingListEntry.contact_channel == request.args["channel"])
    if request.args.get("validity") == "valid":
        query = query.filter(or_(WaitingListEntry.valid_until.is_(None), WaitingListEntry.valid_until >= datetime.now().date()))
    elif request.args.get("validity") == "expired":
        query = query.filter(WaitingListEntry.valid_until < datetime.now().date())
    if request.args.get("active_offer") == "yes":
        query = query.filter(WaitingListEntry.offers.any(WaitingListOffer.status == "pending"))
    if request.args.get("created_from"):
        try: query = query.filter(WaitingListEntry.created_at >= datetime.strptime(request.args["created_from"], "%Y-%m-%d"))
        except ValueError: pass
    if request.args.get("created_to"):
        try: query = query.filter(WaitingListEntry.created_at < datetime.strptime(request.args["created_to"], "%Y-%m-%d") + timedelta(days=1))
        except ValueError: pass
    return query


@admin.route("/waiting-list")
@any_permission_required("waiting_list_view", "waitlist")
def waiting_list():
    orders = {"oldest": WaitingListEntry.created_at.asc(), "newest": WaitingListEntry.created_at.desc(),
              "validity": WaitingListEntry.valid_until.asc()}
    order = orders.get(request.args.get("order"), WaitingListEntry.priority.desc())
    entries=filtered_entries().order_by(order, WaitingListEntry.created_at, WaitingListEntry.id).all()
    if request.args.get("order") == "next_preference":
        entries.sort(key=lambda entry: min((item.preferred_date for item in entry.preferences if item.preferred_date),default=date.max))
    return render_template("admin/waiting_list.html", admin_user=get_current_admin(),
        entries=entries,
        salons=Salon.query.order_by(Salon.name).all(), services=Service.query.order_by(Service.name_pt).all(),
        staff_members=StaffMember.query.order_by(StaffMember.name).all(),
        active_offers=WaitingListOffer.query.filter_by(status="pending").order_by(WaitingListOffer.expires_at).all(),
        expired_count=WaitingListOffer.query.filter_by(status="expired").count())


@admin.route("/waiting-list/scan", methods=["POST"])
@permission_required("waitlist_scan")
def waiting_list_scan():
    result = scan_waiting_list(administrator=get_current_admin())
    audit_event("waiting_list_manual_scan", administrator=get_current_admin(), object_type="waiting_list", new=result)
    flash(f"Verificação concluída: {result['opportunities']} oportunidade(s), {result['offers']} oferta(s).", "success")
    return redirect(url_for("admin.waiting_list"))


@admin.route("/waiting-list/process-expired", methods=["POST"])
@permission_required("waitlist_process_expired")
def waiting_list_process_expired():
    result = process_expired_and_advance()
    audit_event("waiting_list_manual_expiration", administrator=get_current_admin(), object_type="waiting_list", new=result)
    flash(f"{result['expired']} oferta(s) expirada(s); {result['advanced']} passagem(ns) ao cliente seguinte.", "success")
    return redirect(url_for("admin.waiting_list"))


@admin.route("/waiting-list/calendar-offer", methods=["POST"])
@permission_required("waitlist_offer")
def waiting_list_calendar_offer():
    salon = db.session.get(Salon, request.form.get("salon_id", type=int))
    service = db.session.get(Service, request.form.get("service_id", type=int))
    try:
        start = datetime.fromisoformat(request.form.get("starts_at", ""))
    except ValueError:
        abort(400)
    if not salon or not service:
        abort(400)
    slot = ReleasedSlot(salon, start, start + __import__("datetime").timedelta(hours=8),
                        service, origin="admin_calendar",
                        event_reference=f"calendar:{salon.id}:{service.id}:{start.isoformat()}")
    result = process_released_slot(slot, administrator=get_current_admin(),
                                   entry_id=request.form.get("entry_id", type=int))
    audit_event("waiting_list_calendar_action", administrator=get_current_admin(),
                object_type="waiting_list_opportunity", object_id=slot.event_reference,
                new={"compatible": result["compatible_count"], "offer_id": result["offer"].id if result["offer"] else None})
    flash("Oferta criada." if result["offer"] else "Não foi possível criar uma oferta válida.", "success" if result["offer"] else "warning")
    return redirect(url_for("admin.calendar", view="day", date=start.date().isoformat()))


@admin.route("/waiting-list/<int:entry_id>")
@any_permission_required("waiting_list_view", "waitlist")
def waiting_list_detail(entry_id):
    entry=WaitingListEntry.query.get_or_404(entry_id)
    audit_logs=AdminAuditLog.query.filter_by(object_type="waiting_list_entry",object_id=str(entry.id)).order_by(AdminAuditLog.created_at.desc()).all()
    return render_template("admin/waiting_list_detail.html", admin_user=get_current_admin(), entry=entry,audit_logs=audit_logs)


@admin.route("/waiting-list/<int:entry_id>/edit", methods=["POST"])
@any_permission_required("waiting_list_edit", "waitlist_edit")
def waiting_list_edit(entry_id):
    entry = WaitingListEntry.query.get_or_404(entry_id)
    old = {"priority": entry.priority, "notes": entry.notes, "valid_until":str(entry.valid_until),"contact_channel":entry.contact_channel}
    if get_current_admin().can("waiting_list_priority") or get_current_admin().can("waitlist_edit"):
        entry.priority = request.form.get("priority", type=int) or 0
    entry.notes = request.form.get("notes", "").strip()
    entry.contact_channel=request.form.get("contact_channel",entry.contact_channel)
    if request.form.get("valid_until"):
        entry.valid_until=datetime.strptime(request.form["valid_until"],"%Y-%m-%d").date()
    event = "priority_changed" if old["priority"] != entry.priority else "edited"
    add_history(entry, event, administrator=get_current_admin(), details={"old": old})
    audit_event("waiting_list_edit", administrator=get_current_admin(), object_type="waiting_list_entry", object_id=entry.id, old=old, commit=False)
    db.session.commit()
    return redirect(url_for("admin.waiting_list_detail", entry_id=entry.id))


@admin.route("/waiting-list/<int:entry_id>/extend",methods=["POST"])
@any_permission_required("waiting_list_edit", "waitlist_edit")
def waiting_list_extend(entry_id):
    entry=WaitingListEntry.query.get_or_404(entry_id);old=str(entry.valid_until)
    entry.valid_until=max(entry.valid_until or datetime.now().date(),datetime.now().date())+timedelta(days=30)
    add_history(entry,"validity_extended",administrator=get_current_admin(),details={"old":old,"new":str(entry.valid_until)})
    audit_event("waiting_list_validity_extended",administrator=get_current_admin(),object_type="waiting_list_entry",object_id=entry.id,old={"valid_until":old},new={"valid_until":str(entry.valid_until)},commit=False);db.session.commit()
    return redirect(url_for("admin.waiting_list_detail",entry_id=entry.id))


def _cancel_entry(entry, administrator, reason):
    if entry.status == "cancelled": return 0
    now=datetime.utcnow(); invalidated=0
    for offer in entry.offers:
        if offer.status == "pending":
            offer.status="cancelled";offer.responded_at=now
            offer.token_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest();invalidated+=1
            add_history(entry,"offer_invalidated",administrator=administrator,details={"offer_id":offer.id,"reason":"entry_cancelled"})
    entry.status="cancelled";entry.cancelled_at=now;entry.cancelled_by_admin=administrator;entry.cancellation_reason=reason
    add_history(entry,"cancelled",administrator=administrator,details={"reason":reason,"offers_invalidated":invalidated})
    audit_event("waiting_list_cancel",administrator=administrator,object_type="waiting_list_entry",object_id=entry.id,
                new={"reason":reason,"offers_invalidated":invalidated},commit=False)
    return invalidated


@admin.route("/waiting-list/<int:entry_id>/cancel", methods=["GET", "POST"])
@any_permission_required("waiting_list_cancel", "waitlist_cancel")
def waiting_list_cancel(entry_id):
    entry = WaitingListEntry.query.get_or_404(entry_id)
    if request.method == "GET":
        return render_template("admin/waiting_list_cancel_confirm.html",admin_user=get_current_admin(),entry=entry)
    if request.form.get("confirmed") != "yes": abort(400)
    _cancel_entry(entry,get_current_admin(),request.form.get("reason","Outro").strip() or "Outro")
    db.session.commit()
    flash("Cliente retirado da Lista de Espera. Nenhuma mensagem foi enviada.","success")
    return redirect(url_for("admin.waiting_list_detail", entry_id=entry.id))


@admin.route("/waiting-list/<int:entry_id>/reactivate",methods=["POST"])
@any_permission_required("waiting_list_edit", "waitlist_edit")
def waiting_list_reactivate(entry_id):
    entry=WaitingListEntry.query.get_or_404(entry_id)
    if entry.status != "cancelled" or not entry.contact_consent: abort(409)
    old={"status":entry.status,"reason":entry.cancellation_reason};entry.status="waiting"
    entry.cancelled_at=None;entry.cancelled_by_admin_user_id=None;entry.cancellation_reason=None
    add_history(entry,"reactivated",administrator=get_current_admin(),details={"old":old})
    audit_event("waiting_list_reactivated",administrator=get_current_admin(),object_type="waiting_list_entry",object_id=entry.id,old=old,commit=False)
    db.session.commit();return redirect(url_for("admin.waiting_list_detail",entry_id=entry.id))


@admin.route("/waiting-list/<int:entry_id>/operational-consent",methods=["POST"])
@any_permission_required("waiting_list_edit", "waitlist_edit")
def waiting_list_operational_consent(entry_id):
    entry=WaitingListEntry.query.get_or_404(entry_id);old=entry.contact_consent
    entry.contact_consent=request.form.get("granted")=="yes"
    add_history(entry,"operational_consent_changed",administrator=get_current_admin(),details={"old":old,"new":entry.contact_consent})
    audit_event("waiting_list_operational_consent_changed",administrator=get_current_admin(),object_type="waiting_list_entry",object_id=entry.id,
                old={"contact_consent":old},new={"contact_consent":entry.contact_consent},commit=False)
    db.session.commit();return redirect(url_for("admin.waiting_list_detail",entry_id=entry.id))


@admin.route("/waiting-list/bulk-cancel",methods=["POST"])
@permission_required("waiting_list_bulk_cancel")
def waiting_list_bulk_cancel():
    ids=sorted(set(request.form.getlist("entry_ids",type=int)))
    if request.form.get("confirmed") != "yes" or not ids: abort(400)
    entries=WaitingListEntry.query.filter(WaitingListEntry.id.in_(ids)).all()
    reason=request.form.get("reason","Outro").strip() or "Outro";invalidated=0
    for entry in entries: invalidated+=_cancel_entry(entry,get_current_admin(),reason)
    audit_event("waiting_list_bulk_cancel",administrator=get_current_admin(),object_type="waiting_list",
                new={"entry_ids":ids,"count":len(entries),"offers_invalidated":invalidated,"reason":reason},commit=False)
    db.session.commit();flash(f"{len(entries)} entrada(s) retiradas; {invalidated} oferta(s) invalidadas.","success")
    return redirect(url_for("admin.waiting_list"))


@admin.route("/waiting-list/<int:entry_id>/duplicate", methods=["POST"])
@permission_required("waitlist_edit")
def waiting_list_duplicate(entry_id):
    source = WaitingListEntry.query.get_or_404(entry_id)
    clone = WaitingListEntry(customer=source.customer, client_name=source.client_name, client_phone=source.client_phone,
        client_email=source.client_email, language=source.language, contact_consent=source.contact_consent,
        salon=source.salon, any_salon=source.any_salon, service=source.service, category=source.category,
        preferred_staff=source.preferred_staff, no_staff_preference=source.no_staff_preference,
        resource=source.resource, priority=source.priority, status="waiting", notes=source.notes)
    db.session.add(clone); db.session.flush()
    add_history(clone, "duplicated", administrator=get_current_admin(), details={"source_id": source.id})
    db.session.commit()
    return redirect(url_for("admin.waiting_list_detail", entry_id=clone.id))


@admin.route("/waiting-list/<int:entry_id>/offer", methods=["POST"])
@any_permission_required("waiting_list_offer", "waitlist_offer")
def waiting_list_offer(entry_id):
    entry = WaitingListEntry.query.get_or_404(entry_id)
    try:
        start = datetime.strptime(request.form.get("starts_at", ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        abort(400)
    staff = compatible_staff(entry, entry.salon, start)
    offer, token = create_offer(entry, salon=entry.salon, staff=staff, start=start, administrator=get_current_admin()) if staff else (None, None)
    if offer:
        flash(f"Oferta criada: {url_for('main.waiting_list_accept', token=token, _external=True)}", "success")
    else:
        flash("Vaga incompatível ou já oferecida.", "danger")
    return redirect(url_for("admin.waiting_list_detail", entry_id=entry.id))


@admin.route("/waiting-list/export.csv")
@permission_required("waitlist_export")
def waiting_list_export():
    output = io.StringIO()
    writer = csv.writer(output); writer.writerow(("id", "cliente", "telefone", "serviço", "salão", "estado", "prioridade"))
    for entry in filtered_entries().order_by(WaitingListEntry.created_at).all():
        writer.writerow((entry.id, entry.client_name, entry.client_phone, entry.service.name_pt, entry.salon.name if entry.salon else "", entry.status, entry.priority))
    audit_event("waiting_list_export", administrator=get_current_admin(), object_type="waiting_list")
    return Response(output.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=lista-espera.csv"})
