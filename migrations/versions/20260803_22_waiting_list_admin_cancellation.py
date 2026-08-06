"""Add administrative waiting-list cancellation metadata.

Revision ID: 20260803_22
Revises: 20260803_21
"""
from alembic import op
import sqlalchemy as sa

revision = "20260803_22"
down_revision = "20260803_21"
branch_labels = None
depends_on = None

def upgrade():
    with op.batch_alter_table("waiting_list_entries") as batch:
        batch.add_column(sa.Column("cancelled_at", sa.DateTime()))
        batch.add_column(sa.Column("cancelled_by_admin_user_id", sa.Integer()))
        batch.add_column(sa.Column("cancellation_reason", sa.String(100)))
        batch.create_foreign_key("fk_waiting_entry_cancelled_admin", "admin_users", ["cancelled_by_admin_user_id"], ["id"])

def downgrade():
    with op.batch_alter_table("waiting_list_entries") as batch:
        batch.drop_constraint("fk_waiting_entry_cancelled_admin", type_="foreignkey")
        batch.drop_column("cancellation_reason")
        batch.drop_column("cancelled_by_admin_user_id")
        batch.drop_column("cancelled_at")
