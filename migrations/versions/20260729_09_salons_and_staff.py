"""Add salon administration fields and staff relationships."""

from alembic import op
import sqlalchemy as sa


revision = "20260729_09"
down_revision = "20260729_08"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("salons") as batch_op:
        batch_op.add_column(sa.Column("public_name", sa.String(100)))
        batch_op.add_column(sa.Column("postal_code", sa.String(20)))
        batch_op.add_column(sa.Column("city", sa.String(100)))
        batch_op.add_column(
            sa.Column(
                "timezone", sa.String(50), nullable=False,
                server_default="Europe/Lisbon",
            )
        )
        batch_op.add_column(
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(
            sa.Column(
                "online_booking_enabled", sa.Boolean(), nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.add_column(sa.Column("outlook_calendar_id", sa.String(200)))
        batch_op.add_column(
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now())
        )
        batch_op.add_column(
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now())
        )
        batch_op.create_unique_constraint(
            "uq_salons_outlook_calendar_id", ["outlook_calendar_id"]
        )

    op.create_table(
        "staff_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("email", sa.String(150)),
        sa.Column("phone", sa.String(30)),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text()),
        sa.Column("outlook_calendar_id", sa.String(200), unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "staff_salon_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("staff_member_id", sa.Integer(), nullable=False),
        sa.Column("salon_id", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["staff_member_id"], ["staff_members.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["salon_id"], ["salons.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("staff_member_id", "salon_id", name="uq_staff_salon_assignment"),
    )
    op.create_index("ix_staff_salon_assignments_staff_member_id", "staff_salon_assignments", ["staff_member_id"])
    op.create_index("ix_staff_salon_assignments_salon_id", "staff_salon_assignments", ["salon_id"])
    op.create_table(
        "staff_service_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("staff_member_id", sa.Integer(), nullable=False),
        sa.Column("service_id", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["staff_member_id"], ["staff_members.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["service_id"], ["services.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("staff_member_id", "service_id", name="uq_staff_service_assignment"),
    )
    op.create_index("ix_staff_service_assignments_staff_member_id", "staff_service_assignments", ["staff_member_id"])
    op.create_index("ix_staff_service_assignments_service_id", "staff_service_assignments", ["service_id"])


def downgrade():
    op.drop_index("ix_staff_service_assignments_service_id", table_name="staff_service_assignments")
    op.drop_index("ix_staff_service_assignments_staff_member_id", table_name="staff_service_assignments")
    op.drop_table("staff_service_assignments")
    op.drop_index("ix_staff_salon_assignments_salon_id", table_name="staff_salon_assignments")
    op.drop_index("ix_staff_salon_assignments_staff_member_id", table_name="staff_salon_assignments")
    op.drop_table("staff_salon_assignments")
    op.drop_table("staff_members")
    with op.batch_alter_table("salons") as batch_op:
        batch_op.drop_constraint("uq_salons_outlook_calendar_id", type_="unique")
        for column in (
            "updated_at", "created_at", "outlook_calendar_id",
            "online_booking_enabled", "is_active", "timezone", "city",
            "postal_code", "public_name",
        ):
            batch_op.drop_column(column)
