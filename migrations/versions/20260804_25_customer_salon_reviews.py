"""Track review requests and reviews by customer and salon.

Revision ID: 20260804_25
Revises: 20260804_24
"""
from alembic import op
import sqlalchemy as sa

revision = "20260804_25"
down_revision = "20260804_24"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "customer_salon_review_states",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("salon_id", sa.Integer(), sa.ForeignKey("salons.id"), nullable=False),
        sa.Column("requests_sent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_request_at", sa.DateTime()),
        sa.Column("limit_reached_at", sa.DateTime()),
        sa.Column("reviewed_at", sa.DateTime()),
        sa.Column("reset_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("customer_id", "salon_id", name="uq_customer_salon_review_state"),
        sa.CheckConstraint("requests_sent >= 0", name="ck_review_state_requests_nonnegative"),
    )
    op.create_index("ix_review_state_customer_id", "customer_salon_review_states", ["customer_id"])
    op.create_index("ix_review_state_salon_id", "customer_salon_review_states", ["salon_id"])


def downgrade():
    op.drop_index("ix_review_state_salon_id", table_name="customer_salon_review_states")
    op.drop_index("ix_review_state_customer_id", table_name="customer_salon_review_states")
    op.drop_table("customer_salon_review_states")
