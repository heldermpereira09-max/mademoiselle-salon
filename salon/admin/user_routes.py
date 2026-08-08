from flask import flash, redirect, render_template, request, session, url_for

from . import admin
from .auth import get_current_admin, permission_required
from .auth import ADMIN_SESSION_VERSION_KEY, admin_required
from .catalog_routes import _audit
from ..app import db
from ..models.models import AdminRole, AdminUser, Salon, StaffMember


PERMISSIONS = (
    ("dashboard", "Dashboard"), ("calendar", "Agenda"),
    ("customers", "Clientes"), ("booking_create", "Nova marcação"),
    ("booking_edit", "Editar marcações"), ("booking_cancel", "Cancelar marcações"),
    ("services", "Serviços"), ("categories", "Categorias"),
    ("salons", "Salões"), ("staff", "Funcionárias"),
    ("users", "Utilizadores"), ("opening_hours", "Horários"),
    ("waitlist", "Lista de espera"), ("settings", "Configurações"),
    ("waiting_list_view", "Ver lista de espera"),
    ("waiting_list_edit", "Editar preferências da lista de espera"),
    ("waiting_list_cancel", "Retirar da lista de espera"),
    ("waiting_list_offer", "Criar ofertas da lista de espera"),
    ("waiting_list_priority", "Alterar prioridade da lista de espera"),
    ("waiting_list_bulk_cancel", "Retirar entradas da lista em massa"),
    ("reports", "Relatórios"), ("logs", "Logs"), ("exports", "Exportações"),
    ("imports", "Importações"), ("marketing", "Marketing"),
    ("consents", "Consentimentos"), ("whatsapp", "WhatsApp"),
    ("email", "Email"), ("backups", "Backups"),
    ("resources", "Recursos"),
    ("waitlist_edit", "Editar lista de espera"),
    ("waitlist_offer", "Oferecer vagas da lista de espera"),
    ("waitlist_cancel", "Cancelar entradas da lista de espera"),
    ("waitlist_delete", "Eliminar entradas da lista de espera"),
    ("waitlist_export", "Exportar lista de espera"),
    ("waitlist_scan", "Procurar oportunidades da lista de espera"),
    ("waitlist_process_expired", "Processar ofertas expiradas"),
    ("waitlist_opportunities", "Ver oportunidades da lista de espera"),
    ("staff_schedule_view", "Ver horários de funcionárias"),
    ("staff_schedule_edit", "Editar horários de funcionárias"),
    ("staff_blocks_manage", "Gerir bloqueios"), ("staff_vacations_manage", "Gerir férias"),
    ("staff_resources_assign", "Atribuir recursos"),
    ("calendar_all_staff", "Calendário de todas as funcionárias"),
    ("calendar_own", "Próprio calendário"), ("booking_edit_others", "Editar marcações de outras funcionárias"),
    ("statistics_view", "Ver estatísticas"),
    ("statistics_financial", "Ver valores financeiros"),
    ("statistics_customers", "Ver indicadores de clientes"),
    ("statistics_staff", "Ver indicadores de funcionárias"),
    ("statistics_export", "Exportar estatísticas"),
    ("booking_notification_retry", "Reenviar notificações internas"),
)
PERMISSION_KEYS = {key for key, _ in PERMISSIONS}


def _form(user=None, errors=None):
    values = request.form if request.method == "POST" else {
        "name": user.name if user else "", "email": user.email if user else "",
        "language": user.language if user else "pt", "staff_member_id": user.staff_member_id if user else "",
        "primary_salon_id": user.primary_salon_id if user else "", "is_active": "yes" if user is None or user.is_active else "",
        "role": user.role if user else "staff", "phone": user.phone if user else "",
        "photo_url": user.photo_url if user else "", "must_change_password": "yes" if user and user.must_change_password else "",
    }
    selected = set(request.form.getlist("permissions")) if request.method == "POST" else (user.permissions if user else set())
    return render_template(
        "admin/user_form.html", admin_user=get_current_admin(), user=user, values=values,
        errors=errors or {}, permissions=PERMISSIONS, selected_permissions=selected,
        staff_members=StaffMember.query.order_by(StaffMember.name).all(),
        salons=Salon.query.order_by(Salon.name).all(), roles=(("admin", "Administradora"), ("staff", "Funcionária")),
    )


def _save(user=None):
    errors = {}
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    language = request.form.get("language", "pt")
    staff = db.session.get(StaffMember, request.form.get("staff_member_id", type=int))
    salon = db.session.get(Salon, request.form.get("primary_salon_id", type=int))
    permissions = set(request.form.getlist("permissions")) & PERMISSION_KEYS
    denied_permissions = set(request.form.getlist("denied_permissions")) & PERMISSION_KEYS
    role = request.form.get("role", "staff")
    if not name:
        errors["name"] = "Introduza o nome."
    if "@" not in email:
        errors["email"] = "Introduza um email válido."
    duplicate = AdminUser.query.filter(db.func.lower(AdminUser.email) == email).first()
    if duplicate and (user is None or duplicate.id != user.id):
        errors["email"] = "Já existe uma conta com este email."
    if user is None and len(password) < 12:
        errors["password"] = "A palavra-passe deve ter pelo menos 12 caracteres."
    if password and len(password) < 12:
        errors["password"] = "A palavra-passe deve ter pelo menos 12 caracteres."
    if language not in ("pt", "en"):
        errors["language"] = "Selecione um idioma válido."
    if role not in ("admin", "staff"):
        errors["role"] = "Selecione um papel válido."
    if request.form.get("staff_member_id") and staff is None:
        errors["staff_member_id"] = "Selecione uma funcionária válida."
    if request.form.get("primary_salon_id") and salon is None:
        errors["primary_salon_id"] = "Selecione um salão válido."
    staff_duplicate = AdminUser.query.filter_by(staff_member_id=staff.id).first() if staff else None
    if staff_duplicate and (user is None or staff_duplicate.id != user.id):
        errors["staff_member_id"] = "Esta funcionária já tem uma conta."
    if errors:
        return _form(user, errors)
    creating = user is None
    user = user or AdminUser(role="staff")
    previous = None if creating else {"email": user.email, "active": user.is_active, "permissions": sorted(user.permissions)}
    user.name, user.email, user.language = name, email, language
    user.phone = request.form.get("phone", "").strip() or None
    user.photo_url = request.form.get("photo_url", "").strip() or None
    user.staff_member, user.primary_salon = staff, salon
    user.is_active = request.form.get("is_active") == "yes"
    user.role = role
    user.role_record = AdminRole.query.filter_by(key=role).first()
    user.set_permissions(permissions)
    user.denied_permissions_json = __import__("json").dumps(sorted(denied_permissions))
    user.must_change_password = request.form.get("must_change_password") == "yes"
    if password:
        user.set_password(password)
    db.session.add(user)
    db.session.commit()
    _audit("create_admin_user" if creating else "update_admin_user", f"admin_user:{user.id}", previous, {"email": email, "active": user.is_active, "permissions": sorted(permissions)})
    flash("Utilizador guardado com sucesso.", "success")
    return redirect(url_for("admin.users"))


@admin.route("/users")
@permission_required("users", superadmin_only=True)
def users():
    return render_template("admin/users.html", admin_user=get_current_admin(), users=AdminUser.query.order_by(AdminUser.name).all())


@admin.route("/users/new", methods=["GET", "POST"])
@permission_required("users", superadmin_only=True)
def user_new():
    return _save() if request.method == "POST" else _form()


@admin.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@permission_required("users", superadmin_only=True)
def user_edit(user_id):
    user = AdminUser.query.filter_by(id=user_id).first_or_404()
    if user.is_superadmin:
        flash("A conta da administradora principal não pode ser alterada nesta área.", "warning")
        return redirect(url_for("admin.users"))
    return _save(user) if request.method == "POST" else _form(user)


@admin.route("/users/<int:user_id>/reset-password", methods=["POST"])
@permission_required("users", superadmin_only=True)
def user_reset_password(user_id):
    user = AdminUser.query.filter_by(id=user_id).first_or_404()
    if user.is_superadmin:
        return ("", 403)
    password = request.form.get("password", "")
    if len(password) < 12:
        flash("A palavra-passe deve ter pelo menos 12 caracteres.", "error")
        return redirect(url_for("admin.user_edit", user_id=user.id))
    user.set_password(password)
    user.must_change_password = True
    user.session_version += 1
    db.session.commit()
    _audit("reset_admin_password", f"admin_user:{user.id}", None, {"sessions_revoked": True})
    flash("Palavra-passe redefinida e sessões terminadas.", "success")
    return redirect(url_for("admin.user_edit", user_id=user.id))


@admin.route("/change-password", methods=["GET", "POST"])
@admin_required
def change_password():
    user = get_current_admin()
    error = None
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        if not user.check_password(current):
            error = "A palavra-passe atual está incorreta."
        elif len(new) < 12:
            error = "A nova palavra-passe deve ter pelo menos 12 caracteres."
        else:
            user.set_password(new); user.must_change_password = False; user.session_version += 1
            db.session.commit(); session[ADMIN_SESSION_VERSION_KEY] = user.session_version
            _audit("change_password", f"admin_user:{user.id}", None, {"password_changed": True})
            flash("Palavra-passe alterada.", "success")
            return redirect(url_for("admin.dashboard"))
    return render_template("admin/change_password.html", admin_user=user, error=error)
