"""Add WhatsApp reminder delivery timestamp to bookings."""

from alembic import op
import sqlalchemy as sa


revision = "20260727_04"
down_revision = "20260723_03"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bookings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "whatsapp_reminder_sent_at",
                sa.DateTime(),
                nullable=True,
            )
        )


def downgrade():
    with op.batch_alter_table("bookings") as batch_op:
        batch_op.drop_column("whatsapp_reminder_sent_at")
