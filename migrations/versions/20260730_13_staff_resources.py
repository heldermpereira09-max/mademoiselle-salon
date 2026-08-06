"""Add staff scheduling, booking ownership and resources."""
from alembic import op
import sqlalchemy as sa
revision="20260730_13"; down_revision="20260730_12"; branch_labels=None; depends_on=None

def upgrade():
    with op.batch_alter_table("salons") as b: b.add_column(sa.Column("staff_selection_mode", sa.String(20), nullable=False, server_default="disabled"))
    with op.batch_alter_table("staff_members") as b:
        b.add_column(sa.Column("booking_buffer_minutes", sa.Integer(), nullable=False, server_default="0")); b.add_column(sa.Column("calendar_provider", sa.String(20), nullable=False, server_default="outlook")); b.add_column(sa.Column("calendar_name", sa.String(100))); b.add_column(sa.Column("calendar_color", sa.String(20), nullable=False, server_default="#765276")); b.add_column(sa.Column("calendar_active", sa.Boolean(), nullable=False, server_default=sa.true()))
    with op.batch_alter_table("staff_service_assignments") as b: b.add_column(sa.Column("duration_minutes", sa.Integer())); b.add_column(sa.Column("commission_type", sa.String(20))); b.add_column(sa.Column("commission_value", sa.Numeric(10,2)))
    with op.batch_alter_table("bookings") as b: b.add_column(sa.Column("staff_member_id", sa.Integer())); b.create_foreign_key("fk_booking_staff", "staff_members", ["staff_member_id"], ["id"]); b.create_index("ix_booking_staff", ["staff_member_id"])
    op.create_table("staff_schedule_periods", sa.Column("id",sa.Integer(),primary_key=True),sa.Column("staff_member_id",sa.Integer(),sa.ForeignKey("staff_members.id",ondelete="CASCADE"),nullable=False),sa.Column("weekday",sa.Integer(),nullable=False),sa.Column("start_time",sa.Time(),nullable=False),sa.Column("end_time",sa.Time(),nullable=False),sa.Column("break_start",sa.Time()),sa.Column("break_end",sa.Time()),sa.Column("is_active",sa.Boolean(),nullable=False,server_default=sa.true()),sa.Column("created_at",sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.Column("updated_at",sa.DateTime(),nullable=False,server_default=sa.func.now()))
    op.create_table("staff_blocks",sa.Column("id",sa.Integer(),primary_key=True),sa.Column("staff_member_id",sa.Integer(),sa.ForeignKey("staff_members.id",ondelete="CASCADE"),nullable=False),sa.Column("block_type",sa.String(20),nullable=False),sa.Column("starts_at",sa.DateTime(),nullable=False),sa.Column("ends_at",sa.DateTime(),nullable=False),sa.Column("reason",sa.String(150)),sa.Column("notes",sa.Text()),sa.Column("is_active",sa.Boolean(),nullable=False,server_default=sa.true()),sa.Column("created_at",sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.Column("updated_at",sa.DateTime(),nullable=False,server_default=sa.func.now()))
    op.create_table("resources",sa.Column("id",sa.Integer(),primary_key=True),sa.Column("salon_id",sa.Integer(),sa.ForeignKey("salons.id"),nullable=False),sa.Column("name",sa.String(100),nullable=False),sa.Column("description",sa.Text()),sa.Column("notes",sa.Text()),sa.Column("is_active",sa.Boolean(),nullable=False,server_default=sa.true()),sa.Column("created_at",sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.Column("updated_at",sa.DateTime(),nullable=False,server_default=sa.func.now()))
    op.create_table("service_resources",sa.Column("id",sa.Integer(),primary_key=True),sa.Column("service_id",sa.Integer(),sa.ForeignKey("services.id",ondelete="CASCADE"),nullable=False),sa.Column("resource_id",sa.Integer(),sa.ForeignKey("resources.id",ondelete="CASCADE"),nullable=False),sa.UniqueConstraint("service_id","resource_id",name="uq_service_resource"))
    op.create_table("booking_resources",sa.Column("id",sa.Integer(),primary_key=True),sa.Column("booking_id",sa.Integer(),sa.ForeignKey("bookings.id",ondelete="CASCADE"),nullable=False),sa.Column("resource_id",sa.Integer(),sa.ForeignKey("resources.id"),nullable=False),sa.UniqueConstraint("booking_id","resource_id",name="uq_booking_resource"))

def downgrade():
    op.drop_table("booking_resources"); op.drop_table("service_resources"); op.drop_table("resources"); op.drop_table("staff_blocks"); op.drop_table("staff_schedule_periods")
    with op.batch_alter_table("bookings") as b: b.drop_index("ix_booking_staff"); b.drop_constraint("fk_booking_staff",type_="foreignkey"); b.drop_column("staff_member_id")
    with op.batch_alter_table("staff_service_assignments") as b: b.drop_column("commission_value"); b.drop_column("commission_type"); b.drop_column("duration_minutes")
    with op.batch_alter_table("staff_members") as b:
        for c in ("calendar_active","calendar_color","calendar_name","calendar_provider","booking_buffer_minutes"): b.drop_column(c)
    with op.batch_alter_table("salons") as b: b.drop_column("staff_selection_mode")
