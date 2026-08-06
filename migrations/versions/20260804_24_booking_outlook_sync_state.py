"""Track booking Outlook synchronization independently from booking validity.

Revision ID: 20260804_24
Revises: 20260803_23
"""
from alembic import op
import sqlalchemy as sa

revision="20260804_24"
down_revision="20260803_23"
branch_labels=None
depends_on=None


def upgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("outlook_sync_status",sa.String(30),nullable=False,server_default="pending_sync"))
        batch.add_column(sa.Column("outlook_sync_attempted_at",sa.DateTime()))
        batch.add_column(sa.Column("outlook_sync_error",sa.String(500)))
        batch.create_index("ix_bookings_outlook_sync_status",["outlook_sync_status"])


def downgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.drop_index("ix_bookings_outlook_sync_status")
        batch.drop_column("outlook_sync_error")
        batch.drop_column("outlook_sync_attempted_at")
        batch.drop_column("outlook_sync_status")
