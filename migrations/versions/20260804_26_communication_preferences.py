"""Add secure communication preference tokens and consent metadata.

Revision ID: 20260804_26
Revises: 20260804_25
"""
from alembic import op
import sqlalchemy as sa

revision = "20260804_26"
down_revision = "20260804_25"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("customer_consents") as batch:
        batch.add_column(sa.Column("status", sa.String(20)))
        batch.add_column(sa.Column("ip_address", sa.String(45)))
        batch.add_column(sa.Column("user_agent", sa.String(255)))
        batch.add_column(sa.Column("reason", sa.String(255)))
    op.execute("UPDATE customer_consents SET status = CASE WHEN withdrawn_at IS NOT NULL THEN 'withdrawn' WHEN granted = 1 THEN 'granted' ELSE 'denied' END")
    op.create_table(
        "communication_preference_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("last_used_at", sa.DateTime()),
        sa.Column("rate_window_started_at", sa.DateTime()),
        sa.Column("rate_request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_communication_preference_tokens_customer_id", "communication_preference_tokens", ["customer_id"])
    op.create_index("ix_communication_preference_tokens_token_hash", "communication_preference_tokens", ["token_hash"], unique=True)
    op.create_index("ix_communication_preference_tokens_expires_at", "communication_preference_tokens", ["expires_at"])


def downgrade():
    op.drop_index("ix_communication_preference_tokens_expires_at", table_name="communication_preference_tokens")
    op.drop_index("ix_communication_preference_tokens_token_hash", table_name="communication_preference_tokens")
    op.drop_index("ix_communication_preference_tokens_customer_id", table_name="communication_preference_tokens")
    op.drop_table("communication_preference_tokens")
    with op.batch_alter_table("customer_consents") as batch:
        batch.drop_column("reason")
        batch.drop_column("user_agent")
        batch.drop_column("ip_address")
        batch.drop_column("status")
