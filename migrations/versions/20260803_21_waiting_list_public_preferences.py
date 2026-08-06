"""Add public waiting-list validity and operational preference metadata.

Revision ID: 20260803_21
Revises: 20260801_20
"""
from alembic import op
import sqlalchemy as sa


revision = "20260803_21"
down_revision = "20260801_20"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("waiting_list_entries") as batch:
        batch.add_column(sa.Column("operational_consent_at", sa.DateTime()))
        batch.add_column(sa.Column("contact_channel", sa.String(20), nullable=False, server_default="whatsapp"))
        batch.add_column(sa.Column("preference_mode", sa.String(20), nullable=False, server_default="single_date"))
        batch.add_column(sa.Column("valid_until", sa.Date()))
        batch.create_index("ix_waiting_list_entries_valid_until", ["valid_until"])


def downgrade():
    with op.batch_alter_table("waiting_list_entries") as batch:
        batch.drop_index("ix_waiting_list_entries_valid_until")
        batch.drop_column("valid_until")
        batch.drop_column("preference_mode")
        batch.drop_column("contact_channel")
        batch.drop_column("operational_consent_at")
