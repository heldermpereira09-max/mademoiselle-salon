"""Add idempotency token to public bookings.

Revision ID: 20260807_27
Revises: 20260804_26
"""
from alembic import op
import sqlalchemy as sa

revision = "20260807_27"
down_revision = "20260804_26"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("submission_token_hash", sa.String(64), nullable=True))
        batch.create_index("ix_bookings_submission_token_hash", ["submission_token_hash"], unique=True)


def downgrade():
    with op.batch_alter_table("bookings") as batch:
        batch.drop_index("ix_bookings_submission_token_hash")
        batch.drop_column("submission_token_hash")
