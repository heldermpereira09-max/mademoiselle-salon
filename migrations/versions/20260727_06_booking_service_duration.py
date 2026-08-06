"""Store the historical service duration on each booking."""

from alembic import op
import sqlalchemy as sa


revision = "20260727_06"
down_revision = "20260727_05"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bookings") as batch_op:
        batch_op.add_column(
            sa.Column("service_duration_minutes", sa.Integer(), nullable=True)
        )

    connection = op.get_bind()
    connection.execute(
        sa.text(
            "UPDATE bookings "
            "SET service_duration_minutes = ("
            "SELECT services.duration_minutes FROM services "
            "WHERE services.id = bookings.service_id"
            ")"
        )
    )
    missing = connection.execute(
        sa.text(
            "SELECT COUNT(*) FROM bookings "
            "WHERE service_duration_minutes IS NULL"
        )
    ).scalar_one()
    if missing:
        raise RuntimeError(
            "Não foi possível obter a duração do serviço para todas as "
            "marcações."
        )

    with op.batch_alter_table("bookings") as batch_op:
        batch_op.alter_column(
            "service_duration_minutes",
            existing_type=sa.Integer(),
            nullable=False,
        )


def downgrade():
    with op.batch_alter_table("bookings") as batch_op:
        batch_op.drop_column("service_duration_minutes")
