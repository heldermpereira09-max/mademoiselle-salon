"""Normalize roles and add security, consent and audit records."""
from alembic import op
import sqlalchemy as sa

revision = "20260730_12"
down_revision = "20260730_11"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("admin_roles", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("key", sa.String(50), nullable=False, unique=True), sa.Column("name", sa.String(100), nullable=False), sa.Column("permissions_json", sa.Text(), nullable=False, server_default="[]"), sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()), sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()), sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()))
    op.bulk_insert(sa.table("admin_roles", sa.column("key"), sa.column("name"), sa.column("permissions_json"), sa.column("is_system")), [
        {"key":"superadmin","name":"Administradora Principal","permissions_json":"[]","is_system":True},
        {"key":"admin","name":"Administradora","permissions_json":"[\"dashboard\",\"calendar\",\"customers\",\"booking_create\",\"booking_edit\",\"booking_cancel\",\"services\",\"categories\",\"staff\",\"opening_hours\",\"reports\"]","is_system":True},
        {"key":"staff","name":"Funcionária","permissions_json":"[\"dashboard\",\"calendar\",\"customers\",\"booking_create\"]","is_system":True},
    ])
    with op.batch_alter_table("admin_users") as b:
        b.add_column(sa.Column("denied_permissions_json", sa.Text(), nullable=False, server_default="[]")); b.add_column(sa.Column("role_id", sa.Integer())); b.add_column(sa.Column("phone", sa.String(30))); b.add_column(sa.Column("photo_url", sa.String(255))); b.add_column(sa.Column("last_login_ip", sa.String(45))); b.add_column(sa.Column("failed_login_attempts", sa.Integer(), nullable=False, server_default="0")); b.add_column(sa.Column("locked_until", sa.DateTime())); b.add_column(sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.false())); b.add_column(sa.Column("session_version", sa.Integer(), nullable=False, server_default="1")); b.create_foreign_key("fk_admin_user_role", "admin_roles", ["role_id"], ["id"])
    op.execute("UPDATE admin_users SET role_id=(SELECT id FROM admin_roles WHERE admin_roles.key=admin_users.role)")
    op.create_table("admin_audit_logs", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("admin_user_id", sa.Integer(), sa.ForeignKey("admin_users.id")), sa.Column("role_key", sa.String(50)), sa.Column("ip_address", sa.String(45)), sa.Column("user_agent", sa.String(255)), sa.Column("action", sa.String(100), nullable=False), sa.Column("result", sa.String(30), nullable=False), sa.Column("object_type", sa.String(50)), sa.Column("object_id", sa.String(100)), sa.Column("old_values_json", sa.Text()), sa.Column("new_values_json", sa.Text()), sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_audit_action", "admin_audit_logs", ["action"]); op.create_index("ix_audit_created", "admin_audit_logs", ["created_at"])
    op.create_table("customer_consents", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False), sa.Column("consent_type", sa.String(30), nullable=False), sa.Column("granted", sa.Boolean(), nullable=False), sa.Column("source", sa.String(50), nullable=False), sa.Column("text_version", sa.String(50), nullable=False), sa.Column("recorded_by_admin_id", sa.Integer(), sa.ForeignKey("admin_users.id")), sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()), sa.Column("withdrawn_at", sa.DateTime()))
    op.create_index("ix_consent_customer", "customer_consents", ["customer_id"]); op.create_index("ix_consent_type", "customer_consents", ["consent_type"])
    op.execute("INSERT INTO customer_consents (customer_id,consent_type,granted,source,text_version) SELECT id,'marketing',marketing_consent,'migration','legacy-v1' FROM customers")


def downgrade():
    op.drop_index("ix_consent_type", table_name="customer_consents"); op.drop_index("ix_consent_customer", table_name="customer_consents"); op.drop_table("customer_consents")
    op.drop_index("ix_audit_created", table_name="admin_audit_logs"); op.drop_index("ix_audit_action", table_name="admin_audit_logs"); op.drop_table("admin_audit_logs")
    with op.batch_alter_table("admin_users") as b:
        b.drop_constraint("fk_admin_user_role", type_="foreignkey")
        for column in ("session_version","must_change_password","locked_until","failed_login_attempts","last_login_ip","photo_url","phone","role_id","denied_permissions_json"): b.drop_column(column)
    op.drop_table("admin_roles")
