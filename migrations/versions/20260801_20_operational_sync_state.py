"""Persist block Outlook sync and booking cancellation Outlook state."""
from alembic import op
import sqlalchemy as sa

revision = "20260801_20"
down_revision = "20260731_19"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("staff_blocks") as batch:
        batch.add_column(sa.Column("outlook_event_id", sa.String(255)))
        batch.add_column(sa.Column("outlook_calendar_id", sa.String(200)))
        batch.add_column(sa.Column("sync_status", sa.String(30), nullable=False,
                                   server_default="pending"))
        batch.add_column(sa.Column("synced_at", sa.DateTime()))
        batch.add_column(sa.Column("last_sync_attempt_at", sa.DateTime()))
        batch.add_column(sa.Column("last_sync_error", sa.String(255)))
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("cancellation_outlook_status", sa.String(30)))
        batch.add_column(sa.Column("cancellation_outlook_attempted_at", sa.DateTime()))
        batch.add_column(sa.Column("cancellation_outlook_error", sa.String(255)))


def downgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.drop_column("cancellation_outlook_error")
        batch.drop_column("cancellation_outlook_attempted_at")
        batch.drop_column("cancellation_outlook_status")
    with op.batch_alter_table("staff_blocks") as batch:
        batch.drop_column("last_sync_error")
        batch.drop_column("last_sync_attempt_at")
        batch.drop_column("synced_at")
        batch.drop_column("sync_status")
        batch.drop_column("outlook_calendar_id")
        batch.drop_column("outlook_event_id")
