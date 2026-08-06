"""Track the final operational notification for expired waiting-list entries.

Revision ID: 20260803_23
Revises: 20260803_22
"""
from alembic import op
import sqlalchemy as sa

revision = "20260803_23"
down_revision = "20260803_22"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("waiting_list_entries") as batch:
        batch.add_column(sa.Column("expiry_notification_attempted_at", sa.DateTime()))
        batch.add_column(sa.Column("expiry_notification_channel", sa.String(20)))
        batch.add_column(sa.Column("expiry_notification_status", sa.String(30)))
        batch.add_column(sa.Column("expiry_notification_error", sa.String(500)))


def downgrade():
    with op.batch_alter_table("waiting_list_entries") as batch:
        batch.drop_column("expiry_notification_error")
        batch.drop_column("expiry_notification_status")
        batch.drop_column("expiry_notification_channel")
        batch.drop_column("expiry_notification_attempted_at")
