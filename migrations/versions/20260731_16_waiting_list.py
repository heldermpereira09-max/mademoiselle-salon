"""Add the intelligent waiting list."""
from alembic import op
import sqlalchemy as sa

revision = "20260731_16"
down_revision = "20260730_15"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("waiting_list_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("client_name", sa.String(100), nullable=False),
        sa.Column("client_phone", sa.String(30), nullable=False),
        sa.Column("client_email", sa.String(150)),
        sa.Column("language", sa.String(5), nullable=False, server_default="pt"),
        sa.Column("contact_consent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("salon_id", sa.Integer(), sa.ForeignKey("salons.id")),
        sa.Column("any_salon", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("service_id", sa.Integer(), sa.ForeignKey("services.id"), nullable=False),
        sa.Column("category_id", sa.Integer(), sa.ForeignKey("service_categories.id"), nullable=False),
        sa.Column("preferred_staff_id", sa.Integer(), sa.ForeignKey("staff_members.id")),
        sa.Column("no_staff_preference", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("resources.id")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="waiting"),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False))
    op.create_index("ix_waiting_list_entries_status", "waiting_list_entries", ["status"])
    op.create_index("ix_waiting_list_entries_service_id", "waiting_list_entries", ["service_id"])
    op.create_table("waiting_list_preferences",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entry_id", sa.Integer(), sa.ForeignKey("waiting_list_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("preferred_date", sa.Date()), sa.Column("weekday", sa.Integer()),
        sa.Column("start_time", sa.Time()), sa.Column("end_time", sa.Time()),
        sa.Column("any_time", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_waiting_preference_weekday"),
        sa.CheckConstraint("start_time IS NULL OR end_time IS NULL OR start_time < end_time", name="ck_waiting_preference_time_order"))
    op.create_table("waiting_list_offers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entry_id", sa.Integer(), sa.ForeignKey("waiting_list_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("salon_id", sa.Integer(), sa.ForeignKey("salons.id"), nullable=False),
        sa.Column("staff_member_id", sa.Integer(), sa.ForeignKey("staff_members.id"), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False), sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.id")),
        sa.Column("created_at", sa.DateTime(), nullable=False), sa.Column("responded_at", sa.DateTime()))
    op.create_table("waiting_list_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entry_id", sa.Integer(), sa.ForeignKey("waiting_list_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.String(30), nullable=False),
        sa.Column("actor_admin_id", sa.Integer(), sa.ForeignKey("admin_users.id")),
        sa.Column("details_json", sa.Text()), sa.Column("created_at", sa.DateTime(), nullable=False))


def downgrade():
    op.drop_table("waiting_list_history")
    op.drop_table("waiting_list_offers")
    op.drop_table("waiting_list_preferences")
    op.drop_index("ix_waiting_list_entries_service_id", table_name="waiting_list_entries")
    op.drop_index("ix_waiting_list_entries_status", table_name="waiting_list_entries")
    op.drop_table("waiting_list_entries")
