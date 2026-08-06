from datetime import datetime, time, timedelta
import uuid
from flask import abort, flash, redirect, render_template, request, url_for
from . import admin
from .auth import get_current_admin, permission_required
from .catalog_routes import _audit
from ..app import db
from ..models.models import Resource, Salon, StaffBlock, StaffMember, StaffResourceAssignment, StaffSalonAssignment, StaffSchedulePeriod
from ..waiting_list_operations import safe_scan_waiting_list
from ..block_sync import remove_block_from_outlook, sync_block
from ..block_intervals import full_day_interval, full_day_last_inclusive_date
from ..block_conflicts import booking_conflicts_for_block
from ..opening_hours_service import OPENING, get_schedule_windows

BLOCK_TYPES=("vacation","holiday","day_off","sick","lunch","training","meeting","maintenance","event","other","manual")
BLOCK_COLORS={"vacation":"#c62828","holiday":"#7b1fa2","day_off":"#ad1457","sick":"#d32f2f","lunch":"#f9a825","training":"#ef6c00","meeting":"#1976d2","maintenance":"#616161","event":"#00897b","other":"#765276","manual":"#765276"}
MAX_BLOCK_DAYS = 366


def _authorized_salons():
    administrator = get_current_admin()
    query = Salon.query
    if not administrator.is_superadmin and administrator.primary_salon_id:
        query = query.filter_by(id=administrator.primary_salon_id)
    return query.order_by(Salon.name).all()


def _block_form_values(source):
    raw_ids = source.getlist("salon_ids") if hasattr(source, "getlist") else source.get("salon_ids", [])
    return {"salon_ids":[int(value) for value in raw_ids if str(value).isdigit()],
            "duration_type":source.get("duration_type", "partial"),
            "start_date":source.get("start_date", source.get("date", "")),
            "end_date":source.get("end_date", source.get("date", "")),
            "start_time":source.get("start_time", source.get("time", "")),
            "end_time":source.get("end_time", ""), "reason":source.get("reason", ""),
            "notes":source.get("notes", ""), "color":source.get("color", "#765276")}


def _render_general_block_form(values, salons, errors=None, status=200, **extra):
    return render_template("admin/calendar_block_form.html", admin_user=get_current_admin(),
        values=values, salons=salons, errors=errors or {}, editing=False,
        block_types=BLOCK_TYPES, block_colors=BLOCK_COLORS,
        staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
        block=None, booking_conflicts=[],
        **extra), status


def _booking_conflicts(plans, staff_id=None):
    found, seen = [], set()
    for salon_id, starts_at, ends_at in plans:
        for booking in booking_conflicts_for_block(
            salon_id=salon_id, starts_at=starts_at, ends_at=ends_at,
            staff_member_id=staff_id,
        ):
            if booking.id not in seen:
                found.append(booking); seen.add(booking.id)
    return found


def _conflict_response(values, salons, conflicts, editing=False, block=None, operation=None):
    count = len(conflicts)
    message = (f"Não é possível criar ou alterar este bloqueio porque existe {count} marcação no período selecionado."
               if count == 1 else
               f"Não é possível criar ou alterar este bloqueio porque existem {count} marcações no período selecionado.")
    action="calendar_block_repetition_rejected" if operation=="repeat" else "calendar_block_rejected_booking_conflict"
    _audit(action, "block", None,
           {"booking_ids":[item.id for item in conflicts],"operation":operation or ("edit" if editing else "create")})
    context=dict(admin_user=get_current_admin(),errors={"booking_conflicts":message},values=values,
        salons=salons,staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
        block_types=BLOCK_TYPES,block_colors=BLOCK_COLORS,editing=editing,block=block,
        booking_conflicts=conflicts)
    return render_template("admin/calendar_block_form.html",**context),422


def _parse_block_interval(form):
    try:
        start = datetime.combine(
            datetime.strptime(form.get("start_date", form.get("date", "")), "%Y-%m-%d").date(),
            datetime.strptime(form.get("start_time", ""), "%H:%M").time(),
        )
        end = datetime.combine(
            datetime.strptime(form.get("end_date", form.get("date", "")), "%Y-%m-%d").date(),
            datetime.strptime(form.get("end_time", ""), "%H:%M").time(),
        )
    except (TypeError, ValueError):
        return None, None
    if start >= end or end - start > timedelta(days=MAX_BLOCK_DAYS):
        return None, None
    return start, end


def _general_interval(form, salon):
    if form.get("duration_type") != "full_day":
        return _parse_block_interval(form)
    try:
        first = datetime.strptime(form.get("start_date", ""), "%Y-%m-%d").date()
        last = datetime.strptime(form.get("end_date", ""), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None, None
    if last < first or last - first > timedelta(days=MAX_BLOCK_DAYS):
        return None, None
    return full_day_interval(first, last)


def _block_conflict(salon_id, staff_id, start, end, excluded_ids=()):
    query = StaffBlock.query.filter(
        StaffBlock.salon_id == salon_id,
        StaffBlock.is_active.is_(True),
        StaffBlock.starts_at < end,
        StaffBlock.ends_at > start,
    )
    if staff_id is not None:
        query = query.filter(db.or_(
            StaffBlock.staff_member_id == staff_id,
            StaffBlock.staff_member_id.is_(None),
        ))
    if excluded_ids:
        query = query.filter(StaffBlock.id.notin_(excluded_ids))
    return query.first()

def _member(staff_id): return StaffMember.query.filter_by(id=staff_id).first_or_404()

@admin.route("/staff/<int:staff_id>/operations")
@permission_required("staff")
def staff_operations(staff_id):
    member=_member(staff_id); tab=request.args.get("tab","information")
    assigned_resource_ids={a.resource_id for a in StaffResourceAssignment.query.filter_by(staff_member_id=staff_id,is_active=True)}
    return render_template("admin/staff_operations.html",admin_user=get_current_admin(),staff=member,tab=tab,block_types=BLOCK_TYPES,resources=Resource.query.order_by(Resource.salon_id,Resource.display_order,Resource.id).all(),assigned_resource_ids=assigned_resource_ids,all_staff=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all())

@admin.route("/staff/<int:staff_id>/schedule",methods=["POST"])
@permission_required("staff")
def staff_schedule_save(staff_id):
    member=_member(staff_id); weekday=request.form.get("weekday",type=int)
    try:
        start=datetime.strptime(request.form.get("start_time",""),"%H:%M").time(); end=datetime.strptime(request.form.get("end_time",""),"%H:%M").time()
        break_start=datetime.strptime(request.form.get("break_start",""),"%H:%M").time() if request.form.get("break_start") else None; break_end=datetime.strptime(request.form.get("break_end",""),"%H:%M").time() if request.form.get("break_end") else None
    except ValueError: flash("Horário inválido.","error"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="schedule"))
    if weekday not in range(7) or start>=end or bool(break_start)!=bool(break_end) or (break_start and not(start<break_start<break_end<end)):
        flash("O período ou pausa não é válido.","error"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="schedule"))
    overlap=StaffSchedulePeriod.query.filter(StaffSchedulePeriod.staff_member_id==staff_id,StaffSchedulePeriod.weekday==weekday,StaffSchedulePeriod.is_active.is_(True),StaffSchedulePeriod.start_time<end,StaffSchedulePeriod.end_time>start).first()
    if overlap: flash("O horário sobrepõe outro período.","error"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="schedule"))
    item=StaffSchedulePeriod(staff_member=member,weekday=weekday,start_time=start,end_time=end,break_start=break_start,break_end=break_end); db.session.add(item); db.session.commit(); _audit("create_staff_schedule",f"staff:{staff_id}",None,{"weekday":weekday,"start":str(start),"end":str(end)}); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"staff_schedule_created:{item.id}"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="schedule"))

@admin.route("/staff/<int:staff_id>/schedule/<int:period_id>/toggle",methods=["POST"])
@permission_required("staff")
def staff_schedule_toggle(staff_id,period_id):
    item=StaffSchedulePeriod.query.filter_by(id=period_id,staff_member_id=staff_id).first_or_404(); item.is_active=not item.is_active; db.session.commit(); _audit("toggle_staff_schedule",f"schedule:{item.id}",not item.is_active,item.is_active); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"staff_schedule_toggled:{item.id}"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="schedule"))

@admin.route("/staff/<int:staff_id>/schedule/<int:period_id>/edit",methods=["POST"])
@permission_required("staff_schedule_edit")
def staff_schedule_edit(staff_id,period_id):
    item=StaffSchedulePeriod.query.filter_by(id=period_id,staff_member_id=staff_id).first_or_404(); old={"weekday":item.weekday,"start":str(item.start_time),"end":str(item.end_time)}
    try: weekday=int(request.form.get("weekday")); start=datetime.strptime(request.form.get("start_time"),"%H:%M").time(); end=datetime.strptime(request.form.get("end_time"),"%H:%M").time(); bs=datetime.strptime(request.form.get("break_start"),"%H:%M").time() if request.form.get("break_start") else None; be=datetime.strptime(request.form.get("break_end"),"%H:%M").time() if request.form.get("break_end") else None
    except (ValueError,TypeError): return ("",400)
    overlap=StaffSchedulePeriod.query.filter(StaffSchedulePeriod.id!=item.id,StaffSchedulePeriod.staff_member_id==staff_id,StaffSchedulePeriod.weekday==weekday,StaffSchedulePeriod.is_active.is_(True),StaffSchedulePeriod.start_time<end,StaffSchedulePeriod.end_time>start).first()
    if weekday not in range(7) or start>=end or bool(bs)!=bool(be) or (bs and not(start<bs<be<end)) or overlap: _audit("reject_staff_schedule_conflict",f"schedule:{item.id}",old,None); return ("",409)
    item.weekday,item.start_time,item.end_time,item.break_start,item.break_end=weekday,start,end,bs,be; item.is_active=request.form.get("is_active","yes")=="yes"; db.session.commit(); _audit("edit_staff_schedule",f"schedule:{item.id}",old,{"weekday":weekday,"start":str(start),"end":str(end)}); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"staff_schedule_edited:{item.id}"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="schedule"))

@admin.route("/staff/<int:staff_id>/schedule/<int:period_id>/duplicate",methods=["POST"])
@permission_required("staff_schedule_edit")
def staff_schedule_duplicate(staff_id,period_id):
    source=StaffSchedulePeriod.query.filter_by(id=period_id,staff_member_id=staff_id).first_or_404(); weekday=request.form.get("weekday",type=int)
    conflict=StaffSchedulePeriod.query.filter(StaffSchedulePeriod.staff_member_id==staff_id,StaffSchedulePeriod.weekday==weekday,StaffSchedulePeriod.is_active.is_(True),StaffSchedulePeriod.start_time<source.end_time,StaffSchedulePeriod.end_time>source.start_time).first()
    if weekday not in range(7) or conflict: return ("",409)
    copy=StaffSchedulePeriod(staff_member_id=staff_id,salon_id=source.salon_id,weekday=weekday,start_time=source.start_time,end_time=source.end_time,break_start=source.break_start,break_end=source.break_end,is_active=source.is_active); db.session.add(copy); db.session.commit(); _audit("duplicate_staff_schedule",f"schedule:{copy.id}",None,{"source":source.id,"weekday":weekday}); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="schedule"))

@admin.route("/staff/<int:staff_id>/schedule/copy-week",methods=["POST"])
@permission_required("staff_schedule_edit")
def staff_schedule_copy_week(staff_id):
    target=_member(request.form.get("target_staff_id",type=int)); days=set(request.form.getlist("days",type=int) or range(7)); replace=request.form.get("mode")=="replace"; source=StaffSchedulePeriod.query.filter(StaffSchedulePeriod.staff_member_id==staff_id,StaffSchedulePeriod.weekday.in_(days)).all()
    if request.form.get("confirmed")!="yes": return render_template("admin/staff_copy_preview.html",admin_user=get_current_admin(),staff=_member(staff_id),target=target,periods=source,days=days)
    if replace: StaffSchedulePeriod.query.filter(StaffSchedulePeriod.staff_member_id==target.id,StaffSchedulePeriod.weekday.in_(days)).delete(synchronize_session=False)
    created=0
    for p in source:
        conflict=StaffSchedulePeriod.query.filter(StaffSchedulePeriod.staff_member_id==target.id,StaffSchedulePeriod.weekday==p.weekday,StaffSchedulePeriod.is_active.is_(True),StaffSchedulePeriod.start_time<p.end_time,StaffSchedulePeriod.end_time>p.start_time).first()
        if conflict: continue
        db.session.add(StaffSchedulePeriod(staff_member_id=target.id,salon_id=p.salon_id,weekday=p.weekday,start_time=p.start_time,end_time=p.end_time,break_start=p.break_start,break_end=p.break_end,is_active=p.is_active)); created+=1
    db.session.commit(); _audit("copy_staff_week",f"staff:{target.id}",None,{"source":staff_id,"created":created,"replace":replace}); return redirect(url_for("admin.staff_operations",staff_id=target.id,tab="schedule"))

@admin.route("/staff/<int:staff_id>/blocks",methods=["POST"])
@permission_required("staff")
def staff_block_save(staff_id):
    member=_member(staff_id); block_type=request.form.get("block_type")
    try: start=datetime.fromisoformat(request.form.get("starts_at","")); end=datetime.fromisoformat(request.form.get("ends_at",""))
    except ValueError: start=end=None
    if block_type not in BLOCK_TYPES or not start or start>=end: flash("Bloqueio inválido.","error"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))
    conflict=StaffBlock.query.filter(StaffBlock.staff_member_id==staff_id,StaffBlock.is_active.is_(True),StaffBlock.starts_at<end,StaffBlock.ends_at>start).first()
    if conflict: flash("O período sobrepõe outro bloqueio.","error"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))
    salon_ids=[item.salon_id for item in StaffSalonAssignment.query.filter_by(staff_member_id=staff_id,is_active=True).all()]
    bookings=_booking_conflicts([(salon_id,start,end) for salon_id in salon_ids],staff_id)
    if bookings:
        _audit("calendar_block_rejected_booking_conflict",f"staff:{staff_id}",None,{"booking_ids":[item.id for item in bookings]})
        flash(f"Não é possível criar este bloqueio porque existem {len(bookings)} marcações no período selecionado.","error"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))
    item=StaffBlock(staff_member=member,block_type=block_type,starts_at=start,ends_at=end,reason=request.form.get("reason","").strip(),notes=request.form.get("notes","").strip()); db.session.add(item); db.session.commit(); _audit("create_staff_block",f"block:{item.id}",None,{"type":block_type,"start":str(start),"end":str(end)}); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))

@admin.route("/staff/<int:staff_id>/blocks/<int:block_id>/toggle",methods=["POST"])
@permission_required("staff")
def staff_block_toggle(staff_id,block_id):
    item=StaffBlock.query.filter_by(id=block_id,staff_member_id=staff_id).first_or_404()
    if not item.is_active:
        salon_ids=[item.salon_id] if item.salon_id else [assignment.salon_id for assignment in StaffSalonAssignment.query.filter_by(staff_member_id=staff_id,is_active=True).all()]
        bookings=_booking_conflicts([(salon_id,item.starts_at,item.ends_at) for salon_id in salon_ids],staff_id)
        if bookings: _audit("calendar_block_rejected_booking_conflict",f"block:{item.id}",None,{"booking_ids":[booking.id for booking in bookings],"operation":"reactivate"});flash("Não é possível reativar: existem marcações neste período.","error");return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))
    item.is_active=not item.is_active; db.session.commit(); _audit("toggle_staff_block",f"block:{item.id}",not item.is_active,item.is_active); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"staff_block_toggled:{item.id}"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))

@admin.route("/staff/<int:staff_id>/blocks/<int:block_id>/edit",methods=["POST"])
@permission_required("staff_blocks_manage")
def staff_block_edit(staff_id,block_id):
    item=StaffBlock.query.filter_by(id=block_id,staff_member_id=staff_id).first_or_404(); old={"start":str(item.starts_at),"end":str(item.ends_at),"type":item.block_type}
    try: start=datetime.fromisoformat(request.form.get("starts_at")); end=datetime.fromisoformat(request.form.get("ends_at"))
    except (ValueError,TypeError): return ("",400)
    conflict=StaffBlock.query.filter(StaffBlock.id!=item.id,StaffBlock.staff_member_id==staff_id,StaffBlock.is_active.is_(True),StaffBlock.starts_at<end,StaffBlock.ends_at>start).first()
    if start>=end or conflict: _audit("reject_staff_block_conflict",f"block:{item.id}",old,None); return ("",409)
    salon_ids=[item.salon_id] if item.salon_id else [assignment.salon_id for assignment in StaffSalonAssignment.query.filter_by(staff_member_id=staff_id,is_active=True).all()]
    bookings=_booking_conflicts([(salon_id,start,end) for salon_id in salon_ids],staff_id)
    if bookings:
        _audit("calendar_block_rejected_booking_conflict",f"block:{item.id}",old,{"booking_ids":[booking.id for booking in bookings]}); flash(f"Não é possível alterar este bloqueio porque existem {len(bookings)} marcações no período selecionado.","error"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))
    item.starts_at,item.ends_at=start,end; item.block_type=request.form.get("block_type",item.block_type); item.reason=request.form.get("reason","").strip(); item.notes=request.form.get("notes","").strip(); item.is_active=request.form.get("is_active","yes")=="yes"; db.session.commit(); _audit("edit_staff_block",f"block:{item.id}",old,{"start":str(start),"end":str(end)}); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"staff_block_edited:{item.id}"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="blocks"))

@admin.route("/staff/<int:staff_id>/blocks/<int:block_id>/duplicate",methods=["POST"])
@permission_required("staff_blocks_manage")
def staff_block_duplicate(staff_id,block_id):
    source=StaffBlock.query.filter_by(id=block_id,staff_member_id=staff_id).first_or_404(); target_id=request.form.get("target_staff_id",type=int) or staff_id; frequency=request.form.get("frequency","once"); count=min(max(request.form.get("occurrences",type=int) or 1,1),52); start=datetime.fromisoformat(request.form.get("starts_at")) if request.form.get("starts_at") else source.starts_at; delta=start-source.starts_at; group=str(uuid.uuid4()); created=0
    plans=[]
    for index in range(count):
        shift=delta+(timedelta(weeks=index) if frequency=="weekly" else timedelta(days=30*index) if frequency=="monthly" else timedelta())
        new_start=source.starts_at+shift; new_end=source.ends_at+shift
        plans.append((source.salon_id,new_start,new_end))
        if frequency=="once": break
    bookings=_booking_conflicts(plans,target_id)
    if bookings:
        _audit("calendar_block_repetition_rejected",f"staff:{target_id}",None,{"booking_ids":[booking.id for booking in bookings]}); flash(f"Repetição não criada: {len(bookings)} marcação(ões) em conflito.","error"); return redirect(url_for("admin.staff_operations",staff_id=target_id,tab="blocks"))
    for _,new_start,new_end in plans:
        if StaffBlock.query.filter(StaffBlock.staff_member_id==target_id,StaffBlock.is_active.is_(True),StaffBlock.starts_at<new_end,StaffBlock.ends_at>new_start).first(): continue
        db.session.add(StaffBlock(staff_member_id=target_id,salon_id=source.salon_id,block_type=source.block_type,starts_at=new_start,ends_at=new_end,reason=source.reason,notes=source.notes,is_active=True,recurrence_group=group)); created+=1
    db.session.commit(); _audit("duplicate_staff_block",f"staff:{target_id}",None,{"source":source.id,"created":created,"frequency":frequency}); return redirect(url_for("admin.staff_operations",staff_id=target_id,tab="blocks"))

@admin.route("/staff/<int:staff_id>/resources",methods=["POST"])
@permission_required("staff_resources_assign")
def staff_resources_save(staff_id):
    member=_member(staff_id); resource_ids=set(request.form.getlist("resource_ids",type=int)); valid={r.id for r in Resource.query.join(StaffResourceAssignment,StaffResourceAssignment.resource_id==Resource.id,isouter=True).filter(Resource.id.in_(resource_ids)).all()} if resource_ids else set()
    if valid!=resource_ids: return ("",400)
    old=[a.resource_id for a in StaffResourceAssignment.query.filter_by(staff_member_id=staff_id,is_active=True)]; StaffResourceAssignment.query.filter_by(staff_member_id=staff_id).delete(synchronize_session=False)
    for resource_id in sorted(valid): db.session.add(StaffResourceAssignment(staff_member_id=staff_id,resource_id=resource_id,notes=request.form.get(f"notes_{resource_id}","").strip() or None))
    db.session.commit(); _audit("update_staff_resources",f"staff:{staff_id}",old,sorted(valid)); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"staff_resources_changed:{staff_id}"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="resources"))

@admin.route("/staff/<int:staff_id>/calendar-settings",methods=["POST"])
@permission_required("staff")
def staff_calendar_settings(staff_id):
    member=_member(staff_id); old={"provider":member.calendar_provider,"id":member.outlook_calendar_id}; provider=request.form.get("calendar_provider","outlook")
    if provider not in ("outlook","google","apple","other","none"): return ("",400)
    member.calendar_provider=provider; member.calendar_name=request.form.get("calendar_name","").strip() or None; member.calendar_color=request.form.get("calendar_color","#765276"); member.outlook_calendar_id=request.form.get("calendar_id","").strip() or None; member.calendar_active=request.form.get("calendar_active")=="yes"; member.booking_buffer_minutes=request.form.get("booking_buffer_minutes",type=int) or 0
    if member.booking_buffer_minutes not in (0,5,10,15,20,30): return ("",400)
    db.session.commit(); _audit("update_staff_calendar",f"staff:{staff_id}",old,{"provider":provider,"id":bool(member.outlook_calendar_id)}); safe_scan_waiting_list(administrator=get_current_admin(),origin=f"staff_buffer_changed:{staff_id}"); return redirect(url_for("admin.staff_operations",staff_id=staff_id,tab="calendars"))

@admin.route("/calendar/blocks/new",methods=["GET","POST"])
@permission_required("staff_blocks_manage")
def calendar_block_new():
    salons = _authorized_salons()
    allowed_ids = {salon.id for salon in salons}
    if request.method=="GET":
        selected = request.args.get("salon_id", type=int)
        values={"salon_ids":[selected] if selected in allowed_ids else [],"staff_member_id":request.args.get("staff_id",""),"start_date":request.args.get("date",""),"end_date":request.args.get("date",""),"start_time":request.args.get("start_time",request.args.get("time","")),"end_time":request.args.get("end_time","")}
        values.update({"duration_type":"partial","reason":"","notes":"","color":"#765276"})
        return _render_general_block_form(values,salons)[0]
    raw_salon_ids=request.form.getlist("salon_ids") or ([request.form.get("salon_id")] if request.form.get("salon_id") else [])
    values=_block_form_values(request.form)
    if not raw_salon_ids:
        return _render_general_block_form(values,salons,{"salon_ids":"Selecione pelo menos um salão."},422)
    if any(not str(value).isdigit() for value in raw_salon_ids):
        return _render_general_block_form(values,salons,{"salon_ids":"Selecione salões válidos."},422)
    salon_ids=sorted(set(int(value) for value in raw_salon_ids))
    salon_ids=[value for value in salon_ids if value is not None]
    staff_id=request.form.get("staff_member_id",type=int); staff=db.session.get(StaffMember,staff_id) if staff_id else None; block_type=request.form.get("block_type")
    duration_type=request.form.get("duration_type")
    legacy_type=request.form.get("block_type") if not duration_type else None
    block_type=legacy_type if legacy_type in BLOCK_TYPES else ("salon_full_day" if duration_type=="full_day" else "salon_partial")
    if not set(salon_ids)<=allowed_ids:
        return _render_general_block_form(values,salons,{"salon_ids":"Um dos salões não existe ou não está autorizado."},403)
    if duration_type not in ("full_day","partial") and not legacy_type: return ("",400)
    if staff:
        assigned={item.salon_id for item in StaffSalonAssignment.query.filter_by(staff_member_id=staff.id,is_active=True)}
        if not set(salon_ids)<=assigned: return ("",400)
    repeat=request.form.get("repeat","none"); occurrences=min(max(request.form.get("occurrences",type=int) or 1,1),52); group=str(uuid.uuid4()); color=request.form.get("color") or (BLOCK_COLORS.get(block_type) or "#765276")
    created=0
    created_blocks=[]
    base_start=None
    plans=[]
    for salon_id in salon_ids:
        salon=db.session.get(Salon,salon_id); start,end=_general_interval(request.form,salon)
        if not start: return ("",400)
        base_start=base_start or start
        for index in range(occurrences):
            shift=timedelta(weeks=index) if repeat=="weekly" else timedelta(days=index) if repeat=="daily" else timedelta()
            item_start,item_end=start+shift,end+shift
            plans.append((salon_id,item_start,item_end))
            if repeat=="none": break
    conflicts=_booking_conflicts(plans,staff_id)
    if conflicts:
        return _conflict_response(values,salons,conflicts,operation="repeat" if repeat!="none" else "create")
    for salon_id,item_start,item_end in plans:
            if _block_conflict(salon_id, staff_id, item_start, item_end): continue
            block=StaffBlock(staff_member_id=staff_id,salon_id=salon_id,block_type=block_type,starts_at=item_start,ends_at=item_end,reason=request.form.get("reason","").strip(),notes=request.form.get("notes","").strip(),color=color,recurrence_group=group,sync_status="pending")
            db.session.add(block);created_blocks.append(block);created+=1
    db.session.commit()
    sync_results=[sync_block(block) for block in created_blocks]
    _audit("create_calendar_block_group" if len(salon_ids)>1 else "create_calendar_block",f"block-group:{group}",None,{"staff_id":staff_id,"salon_ids":salon_ids,"type":block_type,"created":created,"synced":sum(sync_results)})
    flash(f"{created} bloqueio(s) criado(s); {sum(sync_results)} sincronizado(s) com Outlook.","success" if all(sync_results) else "warning")
    return redirect(url_for("admin.calendar",date=base_start.date().isoformat(),group="staff" if staff else "salon"))


@admin.route("/calendar/blocks/<int:block_id>/edit", methods=["GET", "POST"])
@permission_required("staff_blocks_manage")
def calendar_block_edit(block_id):
    item = StaffBlock.query.filter_by(id=block_id).first_or_404()
    salons = _authorized_salons()
    allowed_ids = {salon.id for salon in salons}
    if item.salon_id not in allowed_ids:
        abort(403)
    group = StaffBlock.query.filter_by(recurrence_group=item.recurrence_group).all() if item.recurrence_group else [item]
    group = [block for block in group if block.salon_id in allowed_ids]
    if request.method == "GET":
        display_end_date = (full_day_last_inclusive_date(item.starts_at, item.ends_at)
                            if item.block_type == "salon_full_day" else item.ends_at.date())
        values={"salon_ids":[block.salon_id for block in group],"duration_type":"full_day" if item.block_type=="salon_full_day" else "partial","start_date":item.starts_at.date().isoformat(),"end_date":display_end_date.isoformat(),"start_time":item.starts_at.strftime("%H:%M"),"end_time":item.ends_at.strftime("%H:%M"),"reason":item.reason or "","notes":item.notes or "","color":item.color or "#765276"}
        return render_template("admin/calendar_block_form.html",admin_user=get_current_admin(),errors={},values=values,salons=salons,staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),block_types=BLOCK_TYPES,block_colors=BLOCK_COLORS,editing=True,block=item,booking_conflicts=[])
    salon_ids=sorted(set(request.form.getlist("salon_ids",type=int))); duration_type=request.form.get("duration_type")
    legacy_type=request.form.get("block_type") if not duration_type else None
    block_type=legacy_type if legacy_type in BLOCK_TYPES else ("salon_full_day" if duration_type=="full_day" else "salon_partial")
    if not salon_ids or not set(salon_ids)<=allowed_ids or (duration_type not in ("full_day","partial") and not legacy_type): return ("",400)
    group_ids=[block.id for block in group]
    intervals={salon_id:_general_interval(request.form,db.session.get(Salon,salon_id)) for salon_id in salon_ids}
    if any(not start or _block_conflict(salon_id,None,start,end,group_ids) for salon_id,(start,end) in intervals.items()): return ("",409)
    conflicts=_booking_conflicts([(salon_id,start,end) for salon_id,(start,end) in intervals.items()])
    if conflicts:
        return _conflict_response(_block_form_values(request.form),salons,conflicts,True,item)
    previous={"salon_ids":[block.salon_id for block in group],"start":str(item.starts_at),"end":str(item.ends_at)}
    group_id=item.recurrence_group or str(uuid.uuid4())
    color=request.form.get("color") or "#765276"
    existing={block.salon_id:block for block in group}
    for salon_id,block in list(existing.items()):
        if salon_id not in salon_ids:
            if not remove_block_from_outlook(block): return ("",502)
            db.session.delete(block)
    changed=[]
    for salon_id in salon_ids:
        start,end=intervals[salon_id]; block=existing.get(salon_id)
        if not block:
            block=StaffBlock(salon_id=salon_id,recurrence_group=group_id,sync_status="pending");db.session.add(block)
        block.staff_member_id=None;block.block_type=block_type;block.starts_at=start;block.ends_at=end
        block.reason=request.form.get("reason","").strip();block.notes=request.form.get("notes","").strip();block.color=color
        changed.append(block)
    db.session.commit();sync_results=[sync_block(block) for block in changed]
    _audit("edit_calendar_block_group",f"block-group:{group_id}",previous,{"salon_ids":salon_ids,"synced":sum(sync_results)})
    return redirect(url_for("admin.calendar",date=min(value[0] for value in intervals.values()).date().isoformat()))


@admin.route("/calendar/blocks/<int:block_id>/delete", methods=["POST"])
@permission_required("staff_blocks_manage")
def calendar_block_delete(block_id):
    item=StaffBlock.query.filter_by(id=block_id).first_or_404()
    allowed_ids={salon.id for salon in _authorized_salons()}
    if item.salon_id not in allowed_ids: abort(403)
    delete_group=request.form.get("scope")=="group" and item.recurrence_group
    targets=StaffBlock.query.filter_by(recurrence_group=item.recurrence_group).all() if delete_group else [item]
    targets=[block for block in targets if block.salon_id in allowed_ids]
    ids=[block.id for block in targets]
    for block in targets:
        if not remove_block_from_outlook(block):
            flash("Não foi possível remover um bloqueio do Outlook. Nada foi eliminado localmente.","error")
            return redirect(url_for("admin.calendar_block_edit",block_id=block.id))
    for block in targets: db.session.delete(block)
    db.session.commit(); _audit("delete_calendar_block_group" if delete_group else "delete_calendar_block",f"block:{block_id}",{"ids":ids},None)
    return redirect(url_for("admin.calendar"))


@admin.route("/calendar/blocks/<int:block_id>/sync",methods=["POST"])
@permission_required("staff_blocks_manage")
def calendar_block_sync(block_id):
    item=StaffBlock.query.filter_by(id=block_id).first_or_404()
    if item.salon_id not in {salon.id for salon in _authorized_salons()}: abort(403)
    ok=sync_block(item);_audit("retry_calendar_block_sync",f"block:{item.id}",None,{"success":ok})
    flash("Bloqueio sincronizado com Outlook." if ok else "A sincronização Outlook voltou a falhar.","success" if ok else "error")
    return redirect(url_for("admin.calendar_block_edit",block_id=item.id))
