"""Add secure client booking cancellation."""
from alembic import op
import sqlalchemy as sa

revision = "20260731_18"
down_revision = "20260731_17"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("customers") as batch:
        batch.add_column(sa.Column("cancellation_count", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("last_cancellation_at", sa.DateTime()))
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("cancellation_token_hash", sa.String(64)))
        batch.add_column(sa.Column("cancellation_token_expires_at", sa.DateTime()))
        batch.add_column(sa.Column("cancellation_token_used_at", sa.DateTime()))
        batch.add_column(sa.Column("cancelled_at", sa.DateTime()))
        batch.add_column(sa.Column("cancellation_reason", sa.String(150)))
        batch.add_column(sa.Column("cancelled_by", sa.String(30)))
        batch.add_column(sa.Column("cancellation_ip", sa.String(45)))
        batch.add_column(sa.Column("cancellation_user_agent", sa.String(255)))
        batch.add_column(sa.Column("cancellation_notification_status", sa.String(30)))
        batch.create_index("ix_bookings_cancellation_token_hash", ["cancellation_token_hash"], unique=True)


def downgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.drop_index("ix_bookings_cancellation_token_hash")
        for column in ("cancellation_notification_status", "cancellation_user_agent",
                       "cancellation_ip", "cancelled_by", "cancellation_reason",
                       "cancelled_at", "cancellation_token_used_at",
                       "cancellation_token_expires_at", "cancellation_token_hash"):
            batch.drop_column(column)
    with op.batch_alter_table("customers") as batch:
        batch.drop_column("last_cancellation_at")
        batch.drop_column("cancellation_count")
