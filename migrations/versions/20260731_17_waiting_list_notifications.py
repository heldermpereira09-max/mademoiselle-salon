"""Persist waiting-list offer notification state."""
from alembic import op
import sqlalchemy as sa

revision = "20260731_17"
down_revision = "20260731_16"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("waiting_list_offers") as batch:
        batch.add_column(sa.Column("whatsapp_sent_at", sa.DateTime()))
        batch.add_column(sa.Column("email_sent_at", sa.DateTime()))
        batch.add_column(sa.Column("notification_attempts", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("last_notification_attempt_at", sa.DateTime()))
        batch.add_column(sa.Column("last_notification_error", sa.String(500)))
        batch.add_column(sa.Column("notification_status", sa.String(30), nullable=False, server_default="never_notified"))
        batch.create_index("ix_waiting_list_offers_notification_status", ["notification_status"])


def downgrade():
    with op.batch_alter_table("waiting_list_offers") as batch:
        batch.drop_index("ix_waiting_list_offers_notification_status")
        batch.drop_column("notification_status")
        batch.drop_column("last_notification_error")
        batch.drop_column("last_notification_attempt_at")
        batch.drop_column("notification_attempts")
        batch.drop_column("email_sent_at")
        batch.drop_column("whatsapp_sent_at")
