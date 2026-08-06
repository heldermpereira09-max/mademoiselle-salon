"""Add WhatsApp review request delivery timestamp to bookings."""

from alembic import op
import sqlalchemy as sa


revision = "20260727_05"
down_revision = "20260727_04"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bookings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "whatsapp_review_request_sent_at",
                sa.DateTime(),
                nullable=True,
            )
        )


def downgrade():
    with op.batch_alter_table("bookings") as batch_op:
        batch_op.drop_column("whatsapp_review_request_sent_at")
