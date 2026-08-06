from datetime import datetime, timedelta
from salon.app import db
from salon.consent_service import current_consents, record_consent
from salon.models.models import AdminAuditLog, AdminRole, AdminUser, Customer


def _user(email="admin3@example.com", role="superadmin", permissions=()):
    user = AdminUser(name="Admin", email=email, role=role, is_active=True)
    user.set_password("correct-password")
    user.set_permissions(permissions)
    db.session.add(user); db.session.commit()
    return user


def test_role_permissions_allow_individual_grants_and_denials(app):
    with app.app_context():
        role = AdminRole(key="reception", name="Rececionista", permissions_json='["calendar", "customers"]')
        user = _user(role="staff", permissions={"reports"}); user.role_record = role
        user.denied_permissions_json = '["customers"]'; db.session.add(role); db.session.commit()
        assert user.can("calendar") and user.can("reports") and not user.can("customers")


def test_failed_logins_are_counted_and_temporarily_locked(app, client):
    with app.app_context(): _user()
    for _ in range(5): client.post("/admin/login", data={"email":"admin3@example.com", "password":"wrong"})
    with app.app_context():
        user = AdminUser.query.filter_by(email="admin3@example.com").one()
        assert user.failed_login_attempts == 5 and user.locked_until > datetime.utcnow()
    assert client.post("/admin/login", data={"email":"admin3@example.com", "password":"correct-password"}).status_code == 429


def test_login_records_ip_and_audit_and_logout(app, client):
    with app.app_context(): _user()
    client.post("/admin/login", data={"email":"admin3@example.com", "password":"correct-password"}, environ_base={"REMOTE_ADDR":"203.0.113.8"})
    client.post("/admin/logout")
    with app.app_context():
        user = AdminUser.query.filter_by(email="admin3@example.com").one()
        assert user.last_login_ip == "203.0.113.8" and user.last_login_at
        assert {row.action for row in AdminAuditLog.query.all()} >= {"login", "logout"}


def test_permission_denial_is_audited(app, client):
    with app.app_context():
        user = _user(role="staff")
        with client.session_transaction() as session: session["admin_user_id"] = user.id
    assert client.get("/admin/services").status_code == 403
    with app.app_context(): assert AdminAuditLog.query.filter_by(action="permission_denied", result="denied").count() == 1


def test_independent_consent_history_and_withdrawal(app):
    with app.app_context():
        customer = Customer(name="Cliente", search_name="cliente", phone="912345678", phone_normalized="351912345678")
        db.session.add(customer); db.session.flush()
        record_consent(customer, "whatsapp", True, "website", "v1")
        record_consent(customer, "marketing", False, "admin", "v2")
        record_consent(customer, "whatsapp", False, "admin", "v2")
        db.session.commit()
        assert len(customer.consent_history) == 3
        assert current_consents(customer)["whatsapp"].granted is False
        assert customer.consent_history[0].withdrawn_at is not None
        assert customer.marketing_consent is False


def test_csrf_rejects_admin_post_without_token(app, client):
    app.config["WTF_CSRF_ENABLED"] = True
    with app.app_context(): _user()
    response = client.post("/admin/login", data={"email":"admin3@example.com", "password":"correct-password"})
    assert response.status_code == 400


def test_password_reset_revokes_sessions_and_forces_change(app, client):
    with app.app_context():
        principal = _user()
        employee = _user("employee@example.com", "staff", {"dashboard"})
        employee_id = employee.id
        with client.session_transaction() as session: session["admin_user_id"] = principal.id
    response = client.post(f"/admin/users/{employee_id}/reset-password", data={"password":"replacement-password"})
    assert response.status_code == 302
    with app.app_context():
        employee = db.session.get(AdminUser, employee_id)
        assert employee.must_change_password and employee.session_version == 2
