"""Add staff resource authorization and operational metadata."""
from alembic import op
import sqlalchemy as sa
revision="20260730_14"; down_revision="20260730_13"; branch_labels=None; depends_on=None
def upgrade():
    with op.batch_alter_table("staff_schedule_periods") as b: b.add_column(sa.Column("salon_id",sa.Integer())); b.create_foreign_key("fk_staff_schedule_salon","salons",["salon_id"],["id"]); b.create_index("ix_staff_schedule_salon",["salon_id"])
    with op.batch_alter_table("staff_blocks") as b: b.add_column(sa.Column("salon_id",sa.Integer())); b.add_column(sa.Column("recurrence_group",sa.String(36))); b.create_foreign_key("fk_staff_block_salon","salons",["salon_id"],["id"]); b.create_index("ix_staff_block_salon",["salon_id"]); b.create_index("ix_staff_block_recurrence",["recurrence_group"])
    with op.batch_alter_table("resources") as b: b.add_column(sa.Column("display_order",sa.Integer(),nullable=False,server_default="0"))
    op.create_table("staff_resource_assignments",sa.Column("id",sa.Integer(),primary_key=True),sa.Column("staff_member_id",sa.Integer(),sa.ForeignKey("staff_members.id",ondelete="CASCADE"),nullable=False),sa.Column("resource_id",sa.Integer(),sa.ForeignKey("resources.id",ondelete="CASCADE"),nullable=False),sa.Column("is_active",sa.Boolean(),nullable=False,server_default=sa.true()),sa.Column("notes",sa.Text()),sa.Column("created_at",sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.Column("updated_at",sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.UniqueConstraint("staff_member_id","resource_id",name="uq_staff_resource"))
    op.create_index("ix_staff_resource_staff","staff_resource_assignments",["staff_member_id"]); op.create_index("ix_staff_resource_resource","staff_resource_assignments",["resource_id"])
def downgrade():
    op.drop_index("ix_staff_resource_resource",table_name="staff_resource_assignments"); op.drop_index("ix_staff_resource_staff",table_name="staff_resource_assignments"); op.drop_table("staff_resource_assignments")
    with op.batch_alter_table("resources") as b: b.drop_column("display_order")
    with op.batch_alter_table("staff_blocks") as b: b.drop_index("ix_staff_block_recurrence"); b.drop_index("ix_staff_block_salon"); b.drop_constraint("fk_staff_block_salon",type_="foreignkey"); b.drop_column("recurrence_group"); b.drop_column("salon_id")
    with op.batch_alter_table("staff_schedule_periods") as b: b.drop_index("ix_staff_schedule_salon"); b.drop_constraint("fk_staff_schedule_salon",type_="foreignkey"); b.drop_column("salon_id")
