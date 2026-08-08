"""Add persistent internal booking notification state.

Revision ID: 20260807_28
Revises: 20260807_27
"""
from alembic import op
import sqlalchemy as sa


revision = "20260807_28"
down_revision = "20260807_27"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("booking_source", sa.String(20), nullable=False, server_default="legacy"))
        batch.add_column(sa.Column("admin_notification_status", sa.String(30), nullable=False, server_default="pending"))
        batch.add_column(sa.Column("admin_notification_channel", sa.String(20)))
        batch.add_column(sa.Column("admin_notification_attempts", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("admin_notification_attempted_at", sa.DateTime()))
        batch.add_column(sa.Column("admin_notification_sent_at", sa.DateTime()))
        batch.add_column(sa.Column("admin_notification_error", sa.String(500)))
        batch.create_index("ix_bookings_admin_notification_status", ["admin_notification_status"])
        batch.create_index("ix_bookings_booking_source", ["booking_source"])


def downgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.drop_index("ix_bookings_booking_source")
        batch.drop_index("ix_bookings_admin_notification_status")
        for column in (
            "admin_notification_error", "admin_notification_sent_at",
            "admin_notification_attempted_at", "admin_notification_attempts",
            "admin_notification_channel", "admin_notification_status",
        ):
            batch.drop_column(column)
        batch.drop_column("booking_source")
