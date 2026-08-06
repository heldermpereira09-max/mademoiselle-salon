"""Allow salon-wide calendar blocks and persist their color."""
from alembic import op
import sqlalchemy as sa
revision="20260730_15"; down_revision="20260730_14"; branch_labels=None; depends_on=None
def upgrade():
    with op.batch_alter_table("staff_blocks") as b:
        b.alter_column("staff_member_id",existing_type=sa.Integer(),nullable=True)
        b.add_column(sa.Column("color",sa.String(20)))
def downgrade():
    op.execute("DELETE FROM staff_blocks WHERE staff_member_id IS NULL")
    with op.batch_alter_table("staff_blocks") as b:
        b.drop_column("color")
        b.alter_column("staff_member_id",existing_type=sa.Integer(),nullable=False)
