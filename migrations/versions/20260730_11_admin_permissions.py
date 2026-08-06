"""Add administrative roles, permissions and staff associations."""

from alembic import op
import sqlalchemy as sa


revision = "20260730_11"
down_revision = "20260730_10"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("admin_users") as batch_op:
        batch_op.add_column(sa.Column("role", sa.String(20), nullable=False, server_default="superadmin"))
        batch_op.add_column(sa.Column("language", sa.String(2), nullable=False, server_default="pt"))
        batch_op.add_column(sa.Column("permissions_json", sa.Text(), nullable=False, server_default="[]"))
        batch_op.add_column(sa.Column("staff_member_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("primary_salon_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("last_login_at", sa.DateTime(), nullable=True))
        batch_op.create_unique_constraint("uq_admin_user_staff", ["staff_member_id"])
        batch_op.create_foreign_key("fk_admin_user_staff", "staff_members", ["staff_member_id"], ["id"])
        batch_op.create_foreign_key("fk_admin_user_primary_salon", "salons", ["primary_salon_id"], ["id"])


def downgrade():
    with op.batch_alter_table("admin_users") as batch_op:
        batch_op.drop_constraint("fk_admin_user_primary_salon", type_="foreignkey")
        batch_op.drop_constraint("fk_admin_user_staff", type_="foreignkey")
        batch_op.drop_constraint("uq_admin_user_staff", type_="unique")
        batch_op.drop_column("last_login_at")
        batch_op.drop_column("primary_salon_id")
        batch_op.drop_column("staff_member_id")
        batch_op.drop_column("permissions_json")
        batch_op.drop_column("language")
        batch_op.drop_column("role")
