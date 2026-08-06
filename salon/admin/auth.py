from functools import wraps

from flask import abort, redirect, request, session, url_for
from .security import audit_event

from ..models.models import AdminUser


ADMIN_SESSION_KEY = "admin_user_id"
ADMIN_SESSION_VERSION_KEY = "admin_session_version"


def get_current_admin():
    admin_id = session.get(ADMIN_SESSION_KEY)
    if admin_id is None:
        return None

    admin_user = AdminUser.query.filter_by(
        id=admin_id,
        is_active=True,
    ).first()

    if admin_user is None:
        session.pop(ADMIN_SESSION_KEY, None)
    elif session.get(ADMIN_SESSION_VERSION_KEY, admin_user.session_version) != admin_user.session_version:
        session.clear()
        return None

    return admin_user


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if get_current_admin() is None:
            return redirect(
                url_for("admin.login", next=request.full_path.rstrip("?"))
            )
        return view(*args, **kwargs)

    return wrapped_view


def permission_required(permission, *, superadmin_only=False):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            administrator = get_current_admin()
            if administrator is None:
                return redirect(url_for("admin.login", next=request.full_path.rstrip("?")))
            if superadmin_only and not administrator.is_superadmin:
                audit_event("permission_denied", "denied", administrator, "permission", permission)
                abort(403)
            if not superadmin_only and not administrator.can(permission):
                audit_event("permission_denied", "denied", administrator, "permission", permission)
                abort(403)
            return view(*args, **kwargs)
        return wrapped_view
    return decorator


def any_permission_required(*permissions):
    """Require one of the supplied permissions, retaining legacy permission compatibility."""
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            administrator = get_current_admin()
            if administrator is None:
                return redirect(url_for("admin.login", next=request.full_path.rstrip("?")))
            if not any(administrator.can(permission) for permission in permissions):
                audit_event("permission_denied", "denied", administrator, "permission", ",".join(permissions))
                abort(403)
            return view(*args, **kwargs)
        return wrapped_view
    return decorator
