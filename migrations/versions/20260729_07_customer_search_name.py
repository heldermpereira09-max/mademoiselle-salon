"""Add accent-insensitive customer name search key."""

import unicodedata

from alembic import op
import sqlalchemy as sa


revision = "20260729_07"
down_revision = "20260727_06"
branch_labels = None
depends_on = None


def _normalize(value):
    text = unicodedata.normalize("NFKD", (value or "").strip().lower())
    return "".join(char for char in text if not unicodedata.combining(char))


def upgrade():
    with op.batch_alter_table("customers") as batch_op:
        batch_op.add_column(
            sa.Column("search_name", sa.String(100), nullable=True)
        )

    connection = op.get_bind()
    customers = connection.execute(
        sa.text("SELECT id, name FROM customers")
    ).mappings().all()
    for customer in customers:
        connection.execute(
            sa.text(
                "UPDATE customers SET search_name = :search_name "
                "WHERE id = :customer_id"
            ),
            {
                "search_name": _normalize(customer["name"]),
                "customer_id": customer["id"],
            },
        )

    with op.batch_alter_table("customers") as batch_op:
        batch_op.alter_column(
            "search_name",
            existing_type=sa.String(100),
            nullable=False,
        )
        batch_op.create_index(
            "ix_customers_search_name", ["search_name"], unique=False
        )


def downgrade():
    with op.batch_alter_table("customers") as batch_op:
        batch_op.drop_index("ix_customers_search_name")
        batch_op.drop_column("search_name")
