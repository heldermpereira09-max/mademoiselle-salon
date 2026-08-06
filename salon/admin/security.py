import json
from flask import request
from ..app import db
from ..models.models import AdminAuditLog


def audit_event(action, result="success", administrator=None, object_type=None, object_id=None, old=None, new=None, commit=True):
    entry = AdminAuditLog(admin_user_id=administrator.id if administrator else None, role_key=administrator.role if administrator else None, ip_address=request.remote_addr, user_agent=(request.user_agent.string or "")[:255], action=action, result=result, object_type=object_type, object_id=str(object_id) if object_id is not None else None, old_values_json=json.dumps(old, default=str) if old is not None else None, new_values_json=json.dumps(new, default=str) if new is not None else None)
    db.session.add(entry)
    if commit: db.session.commit()
    return entry
