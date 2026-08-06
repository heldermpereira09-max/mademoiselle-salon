from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from flask import current_app, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from . import admin
from .auth import admin_required, get_current_admin, permission_required
from .catalog_routes import _audit
from ..app import db
from ..models.models import (
    Booking, Salon, Service, ServiceCategory, StaffMember,
    StaffSalonAssignment, StaffServiceAssignment,
)


SUPPORTED_ICONS = {
    "none", "nails", "pedicure", "massage", "facial", "waxing", "lashes",
    "brows", "makeup", "hair", "spa", "beauty", "favorites", "star",
    "diamond", "flower", "sparkles", "leaf", "heart", "hand", "palette", "scissors",
}


def _categories_query():
    return ServiceCategory.query.options(joinedload(ServiceCategory.salon))


@admin.route("/service-categories")
@admin_required
@permission_required("categories")
def service_categories():
    categories = _categories_query().order_by(
        ServiceCategory.salon_id, ServiceCategory.display_order, ServiceCategory.id
    ).all()
    return render_template(
        "admin/service_categories.html", admin_user=get_current_admin(),
        categories=categories, salons=Salon.query.order_by(Salon.name).all(),
    )


def _category_form(category=None, errors=None):
    values = request.form if request.method == "POST" else {
        "salon_id": category.salon_id if category else "",
        "name_pt": category.name_pt if category else "",
        "name_en": category.name_en if category else "",
        "icon": category.icon if category else "none",
        "display_order": category.display_order if category else 0,
        "is_active": "yes" if category is None or category.is_active else "",
    }
    selected_salon_ids = (
        request.form.getlist("salon_ids", type=int)
        if request.method == "POST" else ([category.salon_id] if category else [])
    )
    return render_template(
        "admin/service_category_form.html", admin_user=get_current_admin(),
        category=category, values=values, errors=errors or {},
        salons=Salon.query.order_by(Salon.name).all(), icons=sorted(SUPPORTED_ICONS),
        selected_salon_ids=selected_salon_ids,
    )


def _save_category(category=None):
    errors = {}
    salon_ids = request.form.getlist("salon_ids", type=int)
    if not salon_ids:
        salon_ids = [request.form.get("salon_id", type=int)]
    salons = Salon.query.filter(Salon.id.in_(salon_ids)).all() if salon_ids else []
    name_pt = request.form.get("name_pt", "").strip()
    name_en = request.form.get("name_en", "").strip()
    icon = request.form.get("icon", "").strip()
    try:
        order = int(request.form.get("display_order", "0"))
    except ValueError:
        order = 0
        errors["display_order"] = "Introduza uma ordem válida."
    if not salon_ids or len(salons) != len(set(salon_ids)):
        errors["salon_id"] = "Selecione pelo menos um salão válido."
    if not name_pt or len(name_pt) > 100:
        errors["name_pt"] = "Introduza o nome em português."
    if not name_en or len(name_en) > 100:
        errors["name_en"] = "Introduza o nome em inglês."
    if icon not in SUPPORTED_ICONS:
        errors["icon"] = "Selecione um ícone suportado."
    salon = salons[0] if len(salons) == 1 else None
    if category is not None and salon:
        duplicate = ServiceCategory.query.filter(
            ServiceCategory.salon_id == salon.id,
            db.func.lower(ServiceCategory.name_pt) == name_pt.lower(),
        ).first()
        if duplicate and (category is None or duplicate.id != category.id):
            errors["name_pt"] = "Já existe esta categoria neste salão."
    if errors:
        return _category_form(category, errors)
    if category is None:
        created = []
        for selected_salon in salons:
            duplicate = ServiceCategory.query.filter(
                ServiceCategory.salon_id == selected_salon.id,
                db.func.lower(ServiceCategory.name_pt) == name_pt.lower(),
            ).first()
            if duplicate:
                continue
            item = ServiceCategory(
                salon=selected_salon, name_pt=name_pt, name_en=name_en,
                icon=icon, display_order=order,
                is_active=request.form.get("is_active") == "yes",
            )
            db.session.add(item)
            created.append(item)
        if not created:
            return _category_form(None, {
                "name_pt": "Já existe esta categoria em todos os salões selecionados."
            })
        db.session.commit()
        for item in created:
            _audit("create_category", f"category:{item.id}", None, {
                "salon_id": item.salon_id, "name_pt": name_pt,
            })
        flash(f"Categoria criada em {len(created)} salão(ões).", "success")
        return redirect(url_for("admin.service_categories"))
    creating = category is None
    category = category or ServiceCategory()
    previous = None if creating else {
        "salon_id": category.salon_id, "name_pt": category.name_pt,
        "name_en": category.name_en, "icon": category.icon,
        "display_order": category.display_order, "is_active": category.is_active,
    }
    category.salon = salon
    category.name_pt, category.name_en = name_pt, name_en
    category.icon, category.display_order = icon, order
    category.is_active = request.form.get("is_active") == "yes"
    db.session.add(category)
    db.session.commit()
    _audit("create_category" if creating else "update_category", f"category:{category.id}", previous, {
        "salon_id": salon.id, "name_pt": name_pt, "name_en": name_en,
        "icon": icon, "display_order": order, "is_active": category.is_active,
    })
    flash("Categoria guardada com sucesso.", "success")
    return redirect(url_for("admin.service_categories"))


@admin.route("/service-categories/new", methods=["GET", "POST"])
@admin_required
@permission_required("categories")
def service_category_new():
    return _save_category() if request.method == "POST" else _category_form()


@admin.route("/service-categories/<int:category_id>/edit", methods=["GET", "POST"])
@admin_required
@permission_required("categories")
def service_category_edit(category_id):
    category = ServiceCategory.query.filter_by(id=category_id).first_or_404()
    return _save_category(category) if request.method == "POST" else _category_form(category)


@admin.route("/service-categories/<int:category_id>/toggle", methods=["POST"])
@admin_required
@permission_required("categories")
def service_category_toggle(category_id):
    category = ServiceCategory.query.filter_by(id=category_id).first_or_404()
    activating = not category.is_active
    active_services = Service.query.filter_by(category_id=category.id, active=True).count()
    if not activating and active_services and request.form.get("confirm_active_services") != "yes":
        flash("A categoria tem serviços ativos. Confirme que deixarão de aparecer publicamente.", "warning")
        return redirect(url_for("admin.service_categories"))
    previous = category.is_active
    category.is_active = activating
    db.session.commit()
    _audit("toggle_category", f"category:{category.id}", previous, activating)
    flash("Estado da categoria atualizado.", "success")
    return redirect(url_for("admin.service_categories"))


@admin.route("/service-categories/<int:category_id>/delete", methods=["POST"])
@permission_required("categories", superadmin_only=True)
def service_category_delete(category_id):
    category = ServiceCategory.query.filter_by(id=category_id).first_or_404()
    if request.form.get("confirmed") != "yes":
        flash("Confirme explicitamente a eliminação definitiva.", "warning")
        return redirect(url_for("admin.service_category_edit", category_id=category.id))
    if category.services:
        flash("A categoria tem serviços ou histórico associado e não pode ser eliminada. Desative-a.", "error")
        return redirect(url_for("admin.service_category_edit", category_id=category.id))
    previous = {"name_pt": category.name_pt, "salon_id": category.salon_id}
    db.session.delete(category)
    db.session.commit()
    _audit("delete_category", f"category:{category_id}", previous, None)
    flash("Categoria eliminada definitivamente.", "success")
    return redirect(url_for("admin.service_categories"))


def _service_query():
    return Service.query.options(
        joinedload(Service.category).joinedload(ServiceCategory.salon)
    )


@admin.route("/services")
@admin_required
@permission_required("services")
def services_admin():
    salon_id = request.args.get("salon_id", type=int)
    category_id = request.args.get("category_id", type=int)
    state = request.args.get("state", "all")
    search = request.args.get("q", "").strip()
    query = _service_query().join(ServiceCategory)
    if salon_id:
        query = query.filter(ServiceCategory.salon_id == salon_id)
    if category_id:
        query = query.filter(Service.category_id == category_id)
    if state == "active":
        query = query.filter(Service.active.is_(True))
    elif state == "inactive":
        query = query.filter(Service.active.is_(False))
    if search:
        query = query.filter(db.or_(Service.name_pt.ilike(f"%{search}%"), Service.name_en.ilike(f"%{search}%")))
    items = query.order_by(
        ServiceCategory.salon_id, ServiceCategory.display_order,
        ServiceCategory.id, Service.display_order, Service.id,
    ).all()
    staff_counts = dict(
        db.session.query(StaffServiceAssignment.service_id, db.func.count(StaffServiceAssignment.id))
        .filter(StaffServiceAssignment.is_active.is_(True))
        .group_by(StaffServiceAssignment.service_id).all()
    )
    return render_template(
        "admin/services.html", admin_user=get_current_admin(), services=items,
        salons=Salon.query.order_by(Salon.name).all(),
        categories=_categories_query().order_by(ServiceCategory.name_pt).all(),
        staff_counts=staff_counts, filters={"salon_id": salon_id, "category_id": category_id, "state": state, "q": search},
    )


def _service_form(service=None, errors=None):
    values = request.form if request.method == "POST" else {
        "salon_id": service.category.salon_id if service else "",
        "category_id": service.category_id if service else "",
        "name_pt": service.name_pt if service else "", "name_en": service.name_en if service else "",
        "description_pt": service.description_pt if service else "", "description_en": service.description_en if service else "",
        "price": service.price if service else "", "duration_minutes": service.duration_minutes if service else 30,
        "display_order": service.display_order if service else 0,
        "active": "yes" if service is None or service.active else "",
    }
    selected_staff = request.form.getlist("staff_ids", type=int) if request.method == "POST" else (
        [a.staff_member_id for a in StaffServiceAssignment.query.filter_by(service_id=service.id, is_active=True)] if service else []
    )
    return render_template(
        "admin/service_form.html", admin_user=get_current_admin(), service=service,
        values=values, errors=errors or {}, salons=Salon.query.order_by(Salon.name).all(),
        categories=_categories_query().order_by(ServiceCategory.salon_id, ServiceCategory.display_order).all(),
        staff_members=StaffMember.query.order_by(StaffMember.display_order, StaffMember.name).all(),
        staff_salon_ids={(a.staff_member_id, a.salon_id) for a in StaffSalonAssignment.query.filter_by(is_active=True)},
        selected_staff=selected_staff,
    )


def _save_service(service=None):
    errors = {}
    salon = db.session.get(Salon, request.form.get("salon_id", type=int))
    category = db.session.get(ServiceCategory, request.form.get("category_id", type=int))
    name_pt, name_en = request.form.get("name_pt", "").strip(), request.form.get("name_en", "").strip()
    description_pt = request.form.get("description_pt", "").strip()
    description_en = request.form.get("description_en", "").strip()
    try:
        price = Decimal(request.form.get("price", ""))
        if price < 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        price = Decimal("0")
        errors["price"] = "Introduza um preço válido e não negativo."
    try:
        duration = int(request.form.get("duration_minutes", ""))
        if duration <= 0 or duration % 15:
            raise ValueError
    except ValueError:
        duration = 0
        errors["duration_minutes"] = "A duração deve ser positiva e múltipla de 15 minutos."
    try:
        order = int(request.form.get("display_order", "0"))
    except ValueError:
        order = 0
        errors["display_order"] = "Introduza uma ordem válida."
    if salon is None:
        errors["salon_id"] = "Selecione um salão válido."
    if category is None or salon is None or category.salon_id != salon.id:
        errors["category_id"] = "Selecione uma categoria válida deste salão."
    if not name_pt or len(name_pt) > 100:
        errors["name_pt"] = "Introduza o nome em português."
    if not name_en or len(name_en) > 100:
        errors["name_en"] = "Introduza o nome em inglês."
    if not description_pt:
        errors["description_pt"] = "Introduza a descrição em português."
    if not description_en:
        errors["description_en"] = "Introduza a descrição em inglês."
    if category:
        duplicate = Service.query.filter(
            Service.category_id == category.id,
            db.func.lower(Service.name_pt) == name_pt.lower(),
        ).first()
        if duplicate and (service is None or duplicate.id != service.id):
            errors["name_pt"] = "Já existe este serviço nesta categoria."
    staff_ids = sorted(set(request.form.getlist("staff_ids", type=int)))
    eligible_staff_ids = {
        assignment.staff_member_id for assignment in StaffSalonAssignment.query.filter_by(
            salon_id=salon.id if salon else -1, is_active=True
        )
    }
    if any(staff_id not in eligible_staff_ids for staff_id in staff_ids):
        errors["staff_ids"] = "Associe apenas funcionárias que trabalham neste salão."
    if errors:
        return _service_form(service, errors)
    creating = service is None
    service = service or Service()
    previous = None if creating else {"category_id": service.category_id, "price": service.price, "duration": service.duration_minutes, "active": service.active}
    service.category = category
    service.name_pt, service.name_en = name_pt, name_en
    service.description_pt = description_pt
    service.description_en = description_en
    service.price, service.duration_minutes = float(price), duration
    service.display_order = order
    service.active = request.form.get("active") == "yes"
    try:
        db.session.add(service)
        db.session.flush()
        StaffServiceAssignment.query.filter_by(service_id=service.id).delete(synchronize_session=False)
        for staff_id in staff_ids:
            db.session.add(StaffServiceAssignment(staff_member_id=staff_id, service=service, is_active=True))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Erro ao guardar serviço")
        return _service_form(service if not creating else None, {"form": "Não foi possível guardar o serviço."})
    _audit("create_service" if creating else "update_service", f"service:{service.id}", previous, {"category_id": category.id, "price": str(price), "duration": duration, "active": service.active})
    flash("Serviço guardado com sucesso.", "success")
    return redirect(url_for("admin.service_detail", service_id=service.id))


@admin.route("/services/new", methods=["GET", "POST"])
@admin_required
@permission_required("services")
def service_new():
    return _save_service() if request.method == "POST" else _service_form()


@admin.route("/services/<int:service_id>")
@admin_required
@permission_required("services")
def service_detail(service_id):
    service = _service_query().filter_by(id=service_id).first_or_404()
    assignments = StaffServiceAssignment.query.options(joinedload(StaffServiceAssignment.staff_member)).filter_by(service_id=service.id).all()
    future_count = Booking.query.filter(Booking.service_id == service.id, Booking.appointment_date >= datetime.now(ZoneInfo("Europe/Lisbon")).date(), Booking.status.notin_(("cancelled", "rejected"))).count()
    return render_template(
        "admin/service_detail.html", admin_user=get_current_admin(),
        service=service, assignments=assignments, future_count=future_count,
        salons=Salon.query.filter(Salon.id != service.category.salon_id).order_by(Salon.name).all(),
    )


@admin.route("/services/<int:service_id>/edit", methods=["GET", "POST"])
@admin_required
@permission_required("services")
def service_edit(service_id):
    service = _service_query().filter_by(id=service_id).first_or_404()
    return _save_service(service) if request.method == "POST" else _service_form(service)


@admin.route("/services/<int:service_id>/toggle", methods=["POST"])
@admin_required
@permission_required("services")
def service_toggle(service_id):
    service = Service.query.filter_by(id=service_id).first_or_404()
    activating = not service.active
    future_count = Booking.query.filter(Booking.service_id == service.id, Booking.appointment_date >= datetime.now(ZoneInfo("Europe/Lisbon")).date(), Booking.status.notin_(("cancelled", "rejected"))).count()
    if not activating and future_count and request.form.get("confirm_future") != "yes":
        flash("Existem marcações futuras. Confirme a desativação do serviço.", "warning")
        return redirect(url_for("admin.service_detail", service_id=service.id))
    previous = service.active
    service.active = activating
    db.session.commit()
    _audit("toggle_service", f"service:{service.id}", previous, activating)
    flash("Estado do serviço atualizado.", "success")
    return redirect(url_for("admin.service_detail", service_id=service.id))


@admin.route("/services/<int:service_id>/delete", methods=["POST"])
@permission_required("services", superadmin_only=True)
def service_delete(service_id):
    service = Service.query.filter_by(id=service_id).first_or_404()
    if request.form.get("confirmed") != "yes":
        flash("Confirme explicitamente a eliminação definitiva.", "warning")
        return redirect(url_for("admin.service_detail", service_id=service.id))
    if Booking.query.filter_by(service_id=service.id).count() or StaffServiceAssignment.query.filter_by(service_id=service.id).count():
        flash("O serviço tem marcações, histórico ou associações e não pode ser eliminado. Desative-o.", "error")
        return redirect(url_for("admin.service_detail", service_id=service.id))
    previous = {"name_pt": service.name_pt, "category_id": service.category_id}
    db.session.delete(service)
    db.session.commit()
    _audit("delete_service", f"service:{service_id}", previous, None)
    flash("Serviço eliminado definitivamente.", "success")
    return redirect(url_for("admin.services_admin"))


def _copy_selection(mode, source_id):
    if mode == "service":
        service = _service_query().filter_by(id=source_id).first()
        return [service] if service else []
    if mode == "category":
        return _service_query().filter(Service.category_id == source_id).order_by(Service.display_order, Service.id).all()
    if mode == "salon":
        return _service_query().join(ServiceCategory).filter(ServiceCategory.salon_id == source_id).order_by(ServiceCategory.display_order, Service.display_order).all()
    return []


@admin.route("/services/copy", methods=["POST"])
@admin_required
@permission_required("services")
def service_copy():
    mode = request.form.get("mode")
    source_id = request.form.get("source_id", type=int)
    destination = db.session.get(Salon, request.form.get("destination_salon_id", type=int))
    selected = _copy_selection(mode, source_id)
    if not destination or not selected:
        flash("Origem ou destino inválido para a cópia.", "error")
        return redirect(url_for("admin.services_admin"))
    equivalents = []
    for item in selected:
        existing = Service.query.join(ServiceCategory).filter(
            ServiceCategory.salon_id == destination.id,
            db.func.lower(ServiceCategory.name_pt) == item.category.name_pt.lower(),
            db.func.lower(Service.name_pt) == item.name_pt.lower(),
        ).first()
        equivalents.append((item, existing))
    if request.form.get("confirmed") != "yes":
        return render_template("admin/service_copy_confirm.html", admin_user=get_current_admin(), mode=mode, source_id=source_id, destination=destination, equivalents=equivalents)
    update_existing = request.form.get("update_existing") == "yes"
    prices = {}
    try:
        for source, _ in equivalents:
            price_text = request.form.get(f"price_{source.id}", "").strip()
            if not price_text:
                price_text = request.form.get("price_override", "").strip()
            prices[source.id] = Decimal(price_text) if price_text else Decimal(str(source.price))
            if prices[source.id] < 0:
                raise InvalidOperation
    except InvalidOperation:
        flash("Um dos preços indicados não é válido.", "error")
        return redirect(url_for("admin.services_admin"))
    try:
        for source, existing in equivalents:
            if existing:
                if not update_existing:
                    continue
                target = existing
            else:
                category = ServiceCategory.query.filter(
                    ServiceCategory.salon_id == destination.id,
                    db.func.lower(ServiceCategory.name_pt) == source.category.name_pt.lower(),
                ).first()
                if category is None:
                    category = ServiceCategory(salon=destination, name_pt=source.category.name_pt, name_en=source.category.name_en, icon=source.category.icon, display_order=source.category.display_order, is_active=source.category.is_active)
                    db.session.add(category)
                target = Service(category=category, name_pt=source.name_pt, name_en=source.name_en)
                db.session.add(target)
            target.description_pt, target.description_en = source.description_pt, source.description_en
            target.price = float(prices[source.id])
            target.duration_minutes, target.display_order, target.active = source.duration_minutes, source.display_order, source.active
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Erro ao copiar catálogo de serviços")
        flash("A cópia falhou sem alterações parciais.", "error")
        return redirect(url_for("admin.services_admin"))
    _audit("copy_services", f"salon:{destination.id}", {"mode": mode, "source": source_id}, {"update_existing": update_existing, "count": len(selected)})
    flash("Cópia de serviços concluída.", "success")
    return redirect(url_for("admin.services_admin", salon_id=destination.id))
