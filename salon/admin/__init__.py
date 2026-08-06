import secrets

from flask import Blueprint, abort, current_app, redirect, request, session, url_for

admin = Blueprint(
    "admin",
    __name__,
    url_prefix="/admin",
    template_folder="../templates",
)


def _csrf_token():
    return session.setdefault("admin_csrf_token", secrets.token_urlsafe(32))


@admin.context_processor
def inject_admin_csrf():
    return {"admin_csrf_token": _csrf_token}


@admin.before_request
def protect_admin_posts():
    if request.method != "POST" or not current_app.config.get("WTF_CSRF_ENABLED", True):
        return None
    expected = session.get("admin_csrf_token")
    supplied = request.form.get("csrf_token", "")
    if not expected or not secrets.compare_digest(expected, supplied):
        abort(400, description="Pedido administrativo inválido ou expirado.")
    return None


@admin.before_request
def require_password_change():
    if request.endpoint in ("admin.login", "admin.logout", "admin.change_password", "static"):
        return None
    from .auth import get_current_admin
    administrator = get_current_admin()
    if administrator and administrator.must_change_password:
        return redirect(url_for("admin.change_password"))
    return None

from . import routes
from . import catalog_routes
from . import service_routes
from . import user_routes
from . import customer_routes
from . import resource_routes
from . import staff_operations
from . import waiting_list_routes
from . import statistics_routes
