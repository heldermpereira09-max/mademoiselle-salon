"""Persist client cancellation notification delivery metadata."""
from alembic import op
import sqlalchemy as sa

revision = "20260731_19"
down_revision = "20260731_18"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("cancellation_notification_channel", sa.String(20)))
        batch.add_column(sa.Column("cancellation_notification_attempted_at", sa.DateTime()))
        batch.add_column(sa.Column("cancellation_notification_error", sa.String(255)))
        batch.add_column(sa.Column("cancellation_notification_fallback", sa.Boolean()))


def downgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.drop_column("cancellation_notification_fallback")
        batch.drop_column("cancellation_notification_error")
        batch.drop_column("cancellation_notification_attempted_at")
        batch.drop_column("cancellation_notification_channel")
