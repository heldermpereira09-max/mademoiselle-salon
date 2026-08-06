import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from . import admin
from .auth import admin_required, get_current_admin, permission_required
from .catalog_service import copy_services
from .security import audit_event
from ..app import db
from ..booking_validation import valid_email
from ..block_sync import calendar_configuration
from ..models.models import (
    Booking,
    Salon,
    Service,
    ServiceCategory,
    StaffMember,
    StaffBlock,
    StaffSalonAssignment,
    StaffServiceAssignment,
)
from ..waiting_list_operations import safe_scan_waiting_list
from ..opening_hours_service import (
    OPENING,
    ONLINE_BOOKING,
    WEEKDAYS_PT,
    copy_schedule_days,
    schedules_for_admin,
)


SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _audit(action, entity, previous, new):
    administrator = get_current_admin()
    current_app.logger.info(
        "Admin action admin_id=%s admin=%s action=%s entity=%s previous=%r new=%r",
        administrator.id,
        administrator.email,
        action,
        entity,
        previous,
        new,
    )
    object_type, _, object_id = entity.partition(":")
    audit_event(action, "success", administrator, object_type, object_id or None, previous, new)


def _salon_values(form=None, salon=None):
    source = form or {}
    return {
        "name": source.get("name", salon.name if salon else "") or "",
        "public_name": source.get("public_name", salon.public_name if salon else "") or "",
        "slug": source.get("slug", salon.slug if salon else "") or "",
        "address": source.get("address", salon.address if salon else "") or "",
        "postal_code": source.get("postal_code", salon.postal_code if salon else "") or "",
        "city": source.get("city", salon.city if salon else "") or "",
        "phone": source.get("phone", salon.phone if salon else "") or "",
        "email": source.get("email", salon.email if salon else "") or "",
        "timezone": source.get("timezone", salon.timezone if salon else "Europe/Lisbon") or "Europe/Lisbon",
        "outlook_calendar_id": source.get(
            "outlook_calendar_id", salon.outlook_calendar_id if salon else ""
        ) or "",
        "is_active": source.get("is_active") == "yes" if form is not None else (
            salon.is_active if salon else True
        ),
        "online_booking_enabled": source.get("online_booking_enabled") == "yes"
        if form is not None else (salon.online_booking_enabled if salon else True),
        "staff_selection_mode": source.get("staff_selection_mode", salon.staff_selection_mode if salon else "disabled"),
    }


def _validate_salon(values, salon=None):
    errors = {}
    if values["staff_selection_mode"] not in ("disabled", "automatic", "manual", "no_preference"):
        errors["staff_selection_mode"] = "Selecione um modo de funcionária válido."
    if not values["name"].strip() or len(values["name"]) > 100:
        errors["name"] = "Introduza um nome válido até 100 caracteres."
    slug = values["slug"].strip().lower()
    if not SLUG_PATTERN.fullmatch(slug):
        errors["slug"] = "Use apenas letras minúsculas, números e hífen."
    existing_slug = Salon.query.filter_by(slug=slug).first()
    if existing_slug and (salon is None or existing_slug.id != salon.id):
        errors["slug"] = "Este slug já está em utilização."
    if not valid_email(values["email"].strip()):
        errors["email"] = "Introduza um email válido."
    try:
        ZoneInfo(values["timezone"].strip())
    except (ZoneInfoNotFoundError, ValueError):
        errors["timezone"] = "Introduza uma timezone IANA válida."
    calendar_id = values["outlook_calendar_id"].strip()
    if calendar_id:
        existing_calendar = Salon.query.filter_by(outlook_calendar_id=calendar_id).first()
        if existing_calendar and (salon is None or existing_calendar.id != salon.id):
            errors["outlook_calendar_id"] = "Este calendário Outlook já está associado."
        if StaffMember.query.filter_by(outlook_calendar_id=calendar_id).first():
            errors["outlook_calendar_id"] = "Este calendário Outlook já está associado."
    for field, maximum in (
        ("public_name", 100), ("address", 255), ("postal_code", 20),
        ("city", 100), ("phone", 30), ("email", 150),
        ("outlook_calendar_id", 200),
    ):
        if len(values[field].strip()) > maximum:
            errors[field] = f"Máximo de {maximum} caracteres."
    return errors


def _apply_salon(salon, values):
    for field in (
        "name", "public_name", "slug", "address", "postal_code", "city",
        "phone", "email", "timezone", "outlook_calendar_id",
    ):
        value = values[field].strip()
        setattr(salon, field, value or None)
    salon.slug = values["slug"].strip().lower()
    salon.is_active = values["is_active"]
    salon.online_booking_enabled = values["online_booking_enabled"]
    salon.staff_selection_mode = values["staff_selection_mode"]


@admin.route("/salons")
@admin_required
@permission_required("salons", superadmin_only=True)
def salons():
    items = Salon.query.order_by(Salon.name, Salon.id).all()
    return render_template(
        "admin/salons.html", admin_user=get_current_admin(), salons=items
    )


@admin.route("/salons/outlook-diagnostics")
@admin_required
@permission_required("salons", superadmin_only=True)
def salon_outlook_diagnostics():
    diagnostics=[]
    for salon in Salon.query.order_by(Salon.name).all():
        calendar_id,source=calendar_configuration(salon)
        diagnostics.append({"salon":salon,"configured":bool(calendar_id),"source":source,
            "last_block":StaffBlock.query.filter_by(salon_id=salon.id).order_by(StaffBlock.last_sync_attempt_at.desc()).first()})
    return render_template("admin/salon_outlook_diagnostics.html",admin_user=get_current_admin(),diagnostics=diagnostics)


@admin.route("/salons/new", methods=["GET", "POST"])
@admin_required
@permission_required("salons", superadmin_only=True)
def salon_new():
    values = _salon_values(request.form if request.method == "POST" else None)
    errors = _validate_salon(values) if request.method == "POST" else {}
    source_id = request.form.get("copy_source_id", type=int)
    copy_mode = request.form.get("copy_schedule_mode", "closed")
    source = db.session.get(Salon, source_id) if source_id else None
    if request.method == "POST" and copy_mode != "closed" and source is None:
        errors["copy_source_id"] = "Selecione um salão de origem válido."
    copy_services_requested = request.form.get("copy_services") == "yes"
    if copy_services_requested and request.form.get("confirm_copy_services") != "yes":
        errors["copy_services"] = "Confirme explicitamente a cópia dos serviços."
    if request.method == "POST" and not errors:
        salon = Salon()
        _apply_salon(salon, values)
        try:
            db.session.add(salon)
            db.session.flush()
            modes = {
                "opening": (OPENING,),
                "online": (ONLINE_BOOKING,),
                "both": (OPENING, ONLINE_BOOKING),
            }
            if source and copy_mode in modes:
                for weekday in range(7):
                    copy_schedule_days(
                        source, salon, weekday, (weekday,), modes[copy_mode]
                    )
            copied_services = copy_services(source, salon) if (
                source and copy_services_requested
            ) else []
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception("Erro ao criar salão")
            errors["form"] = "Não foi possível criar o salão."
        else:
            _audit("create", f"salon:{salon.id}", None, values)
            if copied_services:
                _audit("copy_services", f"salon:{salon.id}", source.id, copied_services)
            flash("Salão criado com sucesso.", "success")
            return redirect(url_for("admin.salon_detail", salon_id=salon.id))
    return render_template(
        "admin/salon_form.html", admin_user=get_current_admin(), salon=None,
        values=values, errors=errors, salons=Salon.query.order_by(Salon.name).all(),
    )


@admin.route("/salons/<int:salon_id>")
@admin_required
@permission_required("salons", superadmin_only=True)
def salon_detail(salon_id):
    salon = Salon.query.options(joinedload(Salon.categories)).filter_by(id=salon_id).first_or_404()
    future_count = Booking.query.filter(
        Booking.salon_id == salon.id,
        Booking.appointment_date >= datetime.now(ZoneInfo("Europe/Lisbon")).date(),
        Booking.status.notin_(("cancelled", "rejected")),
    ).count()
    return render_template(
        "admin/salon_detail.html", admin_user=get_current_admin(), salon=salon,
        future_count=future_count,
    )


@admin.route("/salons/<int:salon_id>/edit", methods=["GET", "POST"])
@admin_required
@permission_required("salons", superadmin_only=True)
def salon_edit(salon_id):
    salon = Salon.query.filter_by(id=salon_id).first_or_404()
    values = _salon_values(request.form if request.method == "POST" else None, salon)
    if request.method == "POST":
        values["is_active"] = salon.is_active
    errors = _validate_salon(values, salon) if request.method == "POST" else {}
    if request.method == "POST" and not errors:
        previous = _salon_values(None, salon)
        _apply_salon(salon, values)
        db.session.commit()
        _audit("update", f"salon:{salon.id}", previous, values)
        flash("Salão atualizado com sucesso.", "success")
        return redirect(url_for("admin.salon_detail", salon_id=salon.id))
    return render_template(
        "admin/salon_form.html", admin_user=get_current_admin(), salon=salon,
        values=values, errors=errors, salons=Salon.query.filter(Salon.id != salon.id).all(),
    )


@admin.route("/salons/<int:salon_id>/toggle", methods=["POST"])
@admin_required
@permission_required("salons", superadmin_only=True)
def salon_toggle(salon_id):
    salon = Salon.query.filter_by(id=salon_id).first_or_404()
    activating = not salon.is_active
    if not activating:
        future_count = Booking.query.filter(
            Booking.salon_id == salon.id,
            Booking.appointment_date >= datetime.now(ZoneInfo("Europe/Lisbon")).date(),
            Booking.status.notin_(("cancelled", "rejected")),
        ).count()
        if future_count and request.form.get("confirm_future") != "yes":
            flash("Existem marcações futuras. Confirme a desativação.", "warning")
            return redirect(url_for("admin.salon_detail", salon_id=salon.id))
        other_active = Salon.query.filter(Salon.id != salon.id, Salon.is_active.is_(True)).count()
        if not other_active and request.form.get("confirm_last_active") != "yes":
            flash("Confirme claramente a desativação do último salão ativo.", "warning")
            return redirect(url_for("admin.salon_detail", salon_id=salon.id))
    previous = salon.is_active
    salon.is_active = activating
    db.session.commit()
    _audit("activate" if activating else "deactivate", f"salon:{salon.id}", previous, activating)
    flash("Estado do salão atualizado.", "success")
    return redirect(url_for("admin.salon_detail", salon_id=salon.id))


@admin.route("/opening-hours/copy", methods=["POST"])
@admin_required
@permission_required("opening_hours", superadmin_only=True)
def opening_hours_copy():
    source = db.session.get(Salon, request.form.get("source_salon_id", type=int))
    destination = db.session.get(Salon, request.form.get("destination_salon_id", type=int))
    source_weekday = request.form.get("source_weekday", type=int)
    destination_weekdays = sorted(set(request.form.getlist("destination_weekdays", type=int)))
    requested_type = request.form.get("schedule_type")
    schedule_types = {
        "opening": (OPENING,), "online": (ONLINE_BOOKING,),
        "both": (OPENING, ONLINE_BOOKING),
    }.get(requested_type)
    if not source or not destination or source_weekday not in range(7) or not destination_weekdays or not schedule_types:
        flash("A operação de cópia contém dados inválidos.", "error")
        return redirect(url_for("admin.opening_hours"))
    destination_schedules = schedules_for_admin([destination])
    context = {
        "source": source, "destination": destination,
        "source_weekday": source_weekday,
        "destination_weekdays": destination_weekdays,
        "schedule_types": schedule_types,
        "weekday_names": WEEKDAYS_PT,
        "replaced": {
            (schedule_type, weekday): destination_schedules[
                schedule_type
            ][destination.id][weekday]
            for schedule_type in schedule_types
            for weekday in destination_weekdays
        },
    }
    if request.form.get("confirmed") != "yes":
        return render_template(
            "admin/opening_hours_copy_confirm.html",
            admin_user=get_current_admin(), **context,
        )
    try:
        copied = copy_schedule_days(
            source, destination, source_weekday, destination_weekdays, schedule_types
        )
        db.session.commit()
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        current_app.logger.exception("Erro ao copiar horários")
        flash("Não foi possível copiar os horários.", "error")
        return redirect(url_for("admin.opening_hours"))
    _audit("copy_hours", f"salon:{destination.id}", None, {
        "source": source.id, "source_weekday": source_weekday,
        "destinations": destination_weekdays, "types": schedule_types,
        "periods": copied,
    })
    flash("Horários copiados com sucesso.", "success")
    return redirect(url_for("admin.opening_hours"))


def _staff_values(form=None, staff=None):
    source = form or {}
    return {
        "name": source.get("name", staff.name if staff else "") or "",
        "email": source.get("email", staff.email if staff else "") or "",
        "phone": source.get("phone", staff.phone if staff else "") or "",
        "display_order": source.get("display_order", str(staff.display_order) if staff else "0"),
        "notes": source.get("notes", staff.notes if staff else "") or "",
        "outlook_calendar_id": source.get("outlook_calendar_id", staff.outlook_calendar_id if staff else "") or "",
        "is_active": source.get("is_active") == "yes" if form is not None else (staff.is_active if staff else True),
    }


def _save_staff_assignments(staff, salon_ids, service_ids):
    services = Service.query.options(joinedload(Service.category)).filter(Service.id.in_(service_ids)).all() if service_ids else []
    invalid = [service for service in services if service.category.salon_id not in salon_ids]
    if len(services) != len(set(service_ids)) or invalid:
        raise ValueError("Selecione apenas serviços dos salões associados.")
    StaffSalonAssignment.query.filter_by(staff_member_id=staff.id).delete(synchronize_session=False)
    StaffServiceAssignment.query.filter_by(staff_member_id=staff.id).delete(synchronize_session=False)
    for salon_id in salon_ids:
        db.session.add(StaffSalonAssignment(staff_member=staff, salon_id=salon_id, is_active=True))
    for service_id in service_ids:
        db.session.add(StaffServiceAssignment(staff_member=staff, service_id=service_id, is_active=True))


@admin.route("/staff")
@admin_required
@permission_required("staff")
def staff():
    query_text = request.args.get("q", "").strip()
    query = StaffMember.query
    if query_text:
        query = query.filter(StaffMember.name.ilike(f"%{query_text}%"))
    items = query.order_by(StaffMember.display_order, StaffMember.name, StaffMember.id).all()
    return render_template("admin/staff.html", admin_user=get_current_admin(), staff_members=items, search=query_text)


def _staff_form(staff=None, errors=None, values=None, selected_salons=None, selected_services=None):
    return render_template(
        "admin/staff_form.html", admin_user=get_current_admin(), staff=staff,
        errors=errors or {}, values=values or _staff_values(None, staff),
        salons=Salon.query.order_by(Salon.name).all(),
        services=Service.query.options(joinedload(Service.category)).filter(Service.active.is_(True)).order_by(Service.name_pt).all(),
        selected_salons=selected_salons or [], selected_services=selected_services or [],
    )


def _staff_save(staff=None):
    values = _staff_values(request.form, staff)
    errors = {}
    if not values["name"].strip() or len(values["name"]) > 100:
        errors["name"] = "Introduza um nome válido."
    if not valid_email(values["email"].strip()):
        errors["email"] = "Introduza um email válido."
    calendar_id = values["outlook_calendar_id"].strip()
    if calendar_id:
        existing_calendar = StaffMember.query.filter_by(
            outlook_calendar_id=calendar_id
        ).first()
        if existing_calendar and (staff is None or existing_calendar.id != staff.id):
            errors["outlook_calendar_id"] = "Este calendário Outlook já está associado."
        if Salon.query.filter_by(outlook_calendar_id=calendar_id).first():
            errors["outlook_calendar_id"] = "Este calendário Outlook já está associado."
    for field, maximum in (
        ("email", 150), ("phone", 30), ("notes", 2000),
        ("outlook_calendar_id", 200),
    ):
        if len(values[field]) > maximum:
            errors[field] = f"Máximo de {maximum} caracteres."
    try:
        display_order = int(values["display_order"])
    except ValueError:
        display_order = 0
        errors["display_order"] = "Introduza uma ordem válida."
    salon_ids = sorted(set(request.form.getlist("salon_ids", type=int)))
    service_ids = sorted(set(request.form.getlist("service_ids", type=int)))
    valid_salon_ids = {item.id for item in Salon.query.filter(Salon.id.in_(salon_ids)).all()} if salon_ids else set()
    if valid_salon_ids != set(salon_ids):
        errors["salon_ids"] = "Selecione salões válidos."
    services = Service.query.options(joinedload(Service.category)).filter(Service.id.in_(service_ids)).all() if service_ids else []
    if len(services) != len(service_ids) or any(service.category.salon_id not in valid_salon_ids for service in services):
        errors["service_ids"] = "Selecione apenas serviços dos salões associados."
    if errors:
        return _staff_form(staff, errors, values, salon_ids, service_ids)
    creating = staff is None
    staff = staff or StaffMember()
    previous = None if creating else _staff_values(None, staff)
    staff.name = values["name"].strip()
    staff.email = values["email"].strip() or None
    staff.phone = values["phone"].strip() or None
    staff.display_order = display_order
    staff.notes = values["notes"].strip() or None
    staff.outlook_calendar_id = values["outlook_calendar_id"].strip() or None
    staff.is_active = values["is_active"]
    try:
        db.session.add(staff)
        db.session.flush()
        _save_staff_assignments(staff, salon_ids, service_ids)
        db.session.commit()
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        current_app.logger.exception("Erro ao guardar funcionária")
        errors["form"] = "Não foi possível guardar a funcionária."
        return _staff_form(staff if not creating else None, errors, values, salon_ids, service_ids)
    _audit("create" if creating else "update", f"staff:{staff.id}", previous, values)
    flash("Funcionária guardada com sucesso.", "success")
    return redirect(url_for("admin.staff_detail", staff_id=staff.id))


@admin.route("/staff/new", methods=["GET", "POST"])
@admin_required
@permission_required("staff")
def staff_new():
    return _staff_save() if request.method == "POST" else _staff_form()


@admin.route("/staff/<int:staff_id>")
@admin_required
@permission_required("staff")
def staff_detail(staff_id):
    member = StaffMember.query.filter_by(id=staff_id).first_or_404()
    return render_template("admin/staff_detail.html", admin_user=get_current_admin(), staff=member)


@admin.route("/staff/<int:staff_id>/edit", methods=["GET", "POST"])
@admin_required
@permission_required("staff")
def staff_edit(staff_id):
    member = StaffMember.query.filter_by(id=staff_id).first_or_404()
    if request.method == "POST":
        return _staff_save(member)
    return _staff_form(
        member,
        selected_salons=[a.salon_id for a in member.salon_assignments if a.is_active],
        selected_services=[a.service_id for a in member.service_assignments if a.is_active],
    )


@admin.route("/staff/<int:staff_id>/toggle", methods=["POST"])
@admin_required
@permission_required("staff")
def staff_toggle(staff_id):
    member = StaffMember.query.filter_by(id=staff_id).first_or_404()
    previous = member.is_active
    member.is_active = not member.is_active
    db.session.commit()
    _audit("activate" if member.is_active else "deactivate", f"staff:{member.id}", previous, member.is_active)
    if member.is_active:
        safe_scan_waiting_list(administrator=get_current_admin(), origin=f"staff_activated:{member.id}")
    flash("Estado da funcionária atualizado; as relações foram preservadas.", "success")
    return redirect(url_for("admin.staff_detail", staff_id=member.id))
