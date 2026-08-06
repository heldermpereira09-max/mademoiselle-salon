"""Add relational opening and online booking schedules."""

from alembic import op
import sqlalchemy as sa


revision = "20260729_08"
down_revision = "20260729_07"
branch_labels = None
depends_on = None


ONLINE_PERIODS = {
    "lagos": {
        1: (("09:00", "13:00"),),
        2: (("14:00", "19:00"),),
        3: (("09:00", "13:00"),),
        4: (("09:00", "13:00"),),
    },
    "praia-da-luz": {
        0: (("09:00", "19:00"),),
        1: (("14:00", "19:00"),),
        2: (("09:00", "13:00"),),
        3: (("14:00", "19:00"),),
        4: (("14:00", "19:00"),),
    },
}


def upgrade():
    op.create_table(
        "salon_schedule_periods",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("salon_id", sa.Integer(), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("schedule_type", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_schedule_weekday"),
        sa.CheckConstraint(
            "schedule_type IN ('opening', 'online_booking')",
            name="ck_schedule_type",
        ),
        sa.CheckConstraint("start_time < end_time", name="ck_schedule_time_order"),
        sa.ForeignKeyConstraint(["salon_id"], ["salons.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "salon_id", "weekday", "start_time", "end_time", "schedule_type",
            name="uq_schedule_period",
        ),
    )
    op.create_index(
        "ix_salon_schedule_periods_salon_id",
        "salon_schedule_periods",
        ["salon_id"],
    )

    connection = op.get_bind()
    salons = connection.execute(sa.text("SELECT id, slug FROM salons")).mappings()
    rows = []
    for salon in salons:
        for weekday in range(5):
            rows.append(
                {
                    "salon_id": salon["id"], "weekday": weekday,
                    "start_time": "10:00", "end_time": "18:00",
                    "schedule_type": "opening",
                }
            )
        for weekday, periods in ONLINE_PERIODS.get(salon["slug"], {}).items():
            for start_time, end_time in periods:
                rows.append(
                    {
                        "salon_id": salon["id"], "weekday": weekday,
                        "start_time": start_time, "end_time": end_time,
                        "schedule_type": "online_booking",
                    }
                )
    for row in rows:
        connection.execute(
            sa.text(
                "INSERT INTO salon_schedule_periods "
                "(salon_id, weekday, start_time, end_time, schedule_type, is_active, created_at, updated_at) "
                "SELECT :salon_id, :weekday, :start_time, :end_time, :schedule_type, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
                "WHERE NOT EXISTS (SELECT 1 FROM salon_schedule_periods WHERE "
                "salon_id=:salon_id AND weekday=:weekday AND start_time=:start_time "
                "AND end_time=:end_time AND schedule_type=:schedule_type)"
            ),
            row,
        )


def downgrade():
    op.drop_index(
        "ix_salon_schedule_periods_salon_id",
        table_name="salon_schedule_periods",
    )
    op.drop_table("salon_schedule_periods")
