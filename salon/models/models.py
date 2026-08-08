from datetime import datetime
import json
from decimal import Decimal
import unicodedata
from ..app import db


def _customer_search_name(context):
    name = context.get_current_parameters().get("name", "")
    text = unicodedata.normalize("NFKD", name.strip().lower())
    return "".join(char for char in text if not unicodedata.combining(char))


class AdminUser(db.Model):
    __tablename__ = "admin_users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    role = db.Column(db.String(20), nullable=False, default="superadmin")
    language = db.Column(db.String(2), nullable=False, default="pt")
    permissions_json = db.Column(db.Text, nullable=False, default="[]")
    denied_permissions_json = db.Column(db.Text, nullable=False, default="[]")
    role_id = db.Column(db.Integer, db.ForeignKey("admin_roles.id"))
    staff_member_id = db.Column(db.Integer, db.ForeignKey("staff_members.id"), unique=True)
    primary_salon_id = db.Column(db.Integer, db.ForeignKey("salons.id"))
    last_login_at = db.Column(db.DateTime)
    phone = db.Column(db.String(30))
    photo_url = db.Column(db.String(255))
    last_login_ip = db.Column(db.String(45))
    failed_login_attempts = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime)
    must_change_password = db.Column(db.Boolean, nullable=False, default=False)
    session_version = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    def set_password(self, password):
        from werkzeug.security import generate_password_hash

        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        from werkzeug.security import check_password_hash

        return check_password_hash(self.password_hash, password)

    @property
    def is_superadmin(self):
        return self.role == "superadmin"

    @property
    def permissions(self):
        try:
            value = json.loads(self.permissions_json or "[]")
        except (TypeError, ValueError):
            return set()
        return set(value) if isinstance(value, list) else set()

    def set_permissions(self, permissions):
        self.permissions_json = json.dumps(sorted(set(permissions)))

    def can(self, permission):
        if self.is_superadmin:
            return True
        denied = self._json_set(self.denied_permissions_json)
        if permission in denied:
            return False
        role_permissions = self.role_record.permission_set if self.role_record else set()
        return permission in self.permissions or permission in role_permissions

    @staticmethod
    def _json_set(value):
        try:
            parsed = json.loads(value or "[]")
        except (TypeError, ValueError):
            return set()
        return set(parsed) if isinstance(parsed, list) else set()

    staff_member = db.relationship("StaffMember", foreign_keys=[staff_member_id])
    primary_salon = db.relationship("Salon", foreign_keys=[primary_salon_id])
    role_record = db.relationship("AdminRole", foreign_keys=[role_id])


class AdminRole(db.Model):
    __tablename__ = "admin_roles"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(50), nullable=False, unique=True)
    name = db.Column(db.String(100), nullable=False)
    permissions_json = db.Column(db.Text, nullable=False, default="[]")
    is_system = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def permission_set(self):
        return AdminUser._json_set(self.permissions_json)


class AdminAuditLog(db.Model):
    __tablename__ = "admin_audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    admin_user_id = db.Column(db.Integer, db.ForeignKey("admin_users.id"), index=True)
    role_key = db.Column(db.String(50))
    ip_address = db.Column(db.String(45))
    user_agent = db.Column(db.String(255))
    action = db.Column(db.String(100), nullable=False, index=True)
    result = db.Column(db.String(30), nullable=False)
    object_type = db.Column(db.String(50))
    object_id = db.Column(db.String(100))
    old_values_json = db.Column(db.Text)
    new_values_json = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)


class Salon(db.Model):
    __tablename__ = "salons"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    public_name = db.Column(db.String(100))
    slug = db.Column(db.String(100), unique=True, nullable=False)
    
    address = db.Column(db.String(255))
    postal_code = db.Column(db.String(20))
    city = db.Column(db.String(100))
    phone = db.Column(db.String(30))
    email = db.Column(db.String(150))
    opening_hours_pt = db.Column(db.String(100))
    opening_hours_en = db.Column(db.String(100))
    timezone = db.Column(db.String(50), nullable=False, default="Europe/Lisbon")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    online_booking_enabled = db.Column(db.Boolean, nullable=False, default=True)
    outlook_calendar_id = db.Column(db.String(200), unique=True)
    staff_selection_mode = db.Column(db.String(20), nullable=False, default="disabled")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    categories = db.relationship(
        "ServiceCategory",
        back_populates="salon",
        cascade="all, delete-orphan"
    )

    bookings = db.relationship(
        "Booking",
        back_populates="salon",
        cascade="all, delete-orphan"
    )

    schedule_periods = db.relationship(
        "SalonSchedulePeriod",
        back_populates="salon",
        cascade="all, delete-orphan",
        lazy=True,
    )

    staff_assignments = db.relationship(
        "StaffSalonAssignment", back_populates="salon", cascade="all, delete-orphan"
    )


class SalonSchedulePeriod(db.Model):
    __tablename__ = "salon_schedule_periods"

    id = db.Column(db.Integer, primary_key=True)
    salon_id = db.Column(
        db.Integer,
        db.ForeignKey("salons.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    weekday = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    schedule_type = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    salon = db.relationship("Salon", back_populates="schedule_periods")

    __table_args__ = (
        db.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_schedule_weekday"),
        db.CheckConstraint(
            "schedule_type IN ('opening', 'online_booking')",
            name="ck_schedule_type",
        ),
        db.CheckConstraint("start_time < end_time", name="ck_schedule_time_order"),
        db.UniqueConstraint(
            "salon_id", "weekday", "start_time", "end_time", "schedule_type",
            name="uq_schedule_period",
        ),
    )


class StaffMember(db.Model):
    __tablename__ = "staff_members"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150))
    phone = db.Column(db.String(30))
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    display_order = db.Column(db.Integer, nullable=False, default=0)
    notes = db.Column(db.Text)
    outlook_calendar_id = db.Column(db.String(200), unique=True)
    booking_buffer_minutes = db.Column(db.Integer, nullable=False, default=0)
    calendar_provider = db.Column(db.String(20), nullable=False, default="outlook")
    calendar_name = db.Column(db.String(100))
    calendar_color = db.Column(db.String(20), nullable=False, default="#765276")
    calendar_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    salon_assignments = db.relationship(
        "StaffSalonAssignment", back_populates="staff_member",
        cascade="all, delete-orphan", lazy=True,
    )
    service_assignments = db.relationship(
        "StaffServiceAssignment", back_populates="staff_member",
        cascade="all, delete-orphan", lazy=True,
    )
    schedule_periods = db.relationship("StaffSchedulePeriod", back_populates="staff_member", cascade="all, delete-orphan")
    blocks = db.relationship("StaffBlock", back_populates="staff_member", cascade="all, delete-orphan")


class StaffSchedulePeriod(db.Model):
    __tablename__ = "staff_schedule_periods"
    id = db.Column(db.Integer, primary_key=True)
    staff_member_id = db.Column(db.Integer, db.ForeignKey("staff_members.id", ondelete="CASCADE"), nullable=False, index=True)
    salon_id = db.Column(db.Integer, db.ForeignKey("salons.id"), nullable=True, index=True)
    weekday = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    break_start = db.Column(db.Time)
    break_end = db.Column(db.Time)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    staff_member = db.relationship("StaffMember", back_populates="schedule_periods")
    salon = db.relationship("Salon")


class StaffBlock(db.Model):
    __tablename__ = "staff_blocks"
    id = db.Column(db.Integer, primary_key=True)
    staff_member_id = db.Column(db.Integer, db.ForeignKey("staff_members.id", ondelete="CASCADE"), nullable=True, index=True)
    salon_id = db.Column(db.Integer, db.ForeignKey("salons.id"), nullable=True, index=True)
    block_type = db.Column(db.String(20), nullable=False)
    starts_at = db.Column(db.DateTime, nullable=False, index=True)
    ends_at = db.Column(db.DateTime, nullable=False)
    reason = db.Column(db.String(150))
    notes = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    recurrence_group = db.Column(db.String(36), index=True)
    color = db.Column(db.String(20))
    outlook_event_id = db.Column(db.String(255))
    outlook_calendar_id = db.Column(db.String(200))
    sync_status = db.Column(db.String(30), nullable=False, default="pending")
    synced_at = db.Column(db.DateTime)
    last_sync_attempt_at = db.Column(db.DateTime)
    last_sync_error = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    staff_member = db.relationship("StaffMember", back_populates="blocks")
    salon = db.relationship("Salon")


class StaffSalonAssignment(db.Model):
    __tablename__ = "staff_salon_assignments"

    id = db.Column(db.Integer, primary_key=True)
    staff_member_id = db.Column(
        db.Integer, db.ForeignKey("staff_members.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    salon_id = db.Column(
        db.Integer, db.ForeignKey("salons.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    staff_member = db.relationship("StaffMember", back_populates="salon_assignments")
    salon = db.relationship("Salon", back_populates="staff_assignments")

    __table_args__ = (
        db.UniqueConstraint(
            "staff_member_id", "salon_id", name="uq_staff_salon_assignment"
        ),
    )


class StaffServiceAssignment(db.Model):
    __tablename__ = "staff_service_assignments"

    id = db.Column(db.Integer, primary_key=True)
    staff_member_id = db.Column(
        db.Integer, db.ForeignKey("staff_members.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    service_id = db.Column(
        db.Integer, db.ForeignKey("services.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    duration_minutes = db.Column(db.Integer)
    commission_type = db.Column(db.String(20))
    commission_value = db.Column(db.Numeric(10, 2))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    staff_member = db.relationship("StaffMember", back_populates="service_assignments")
    service = db.relationship("Service")

    __table_args__ = (
        db.UniqueConstraint(
            "staff_member_id", "service_id", name="uq_staff_service_assignment"
        ),
    )


class Customer(db.Model):
    __tablename__ = "customers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    search_name = db.Column(
        db.String(100), nullable=False, index=True, default=_customer_search_name
    )
    email = db.Column(db.String(150))
    phone = db.Column(db.String(30), nullable=False)
    phone_normalized = db.Column(
        db.String(30), nullable=False, unique=True, index=True
    )
    preferred_language = db.Column(db.String(5))
    marketing_consent = db.Column(db.Boolean, nullable=False, default=False)
    birth_date = db.Column(db.Date)
    preferred_contact = db.Column(db.String(20))
    total_bookings = db.Column(db.Integer, nullable=False, default=0)
    total_spent = db.Column(
        db.Numeric(10, 2), nullable=False, default=Decimal("0.00")
    )
    first_visit = db.Column(db.Date)
    last_visit = db.Column(db.Date)
    loyalty_points = db.Column(db.Integer, nullable=False, default=0)
    loyalty_level = db.Column(
        db.String(30), nullable=False, default="STANDARD"
    )
    cancellation_count = db.Column(db.Integer, nullable=False, default=0)
    last_cancellation_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    bookings = db.relationship("Booking", back_populates="customer", lazy=True)
    review_states = db.relationship("CustomerSalonReviewState", back_populates="customer", lazy=True)
    consent_history = db.relationship("CustomerConsent", back_populates="customer", lazy=True, order_by="CustomerConsent.created_at")

    __table_args__ = (
        db.CheckConstraint(
            "preferred_contact IS NULL OR "
            "preferred_contact IN ('WHATSAPP', 'EMAIL', 'PHONE')",
            name="ck_customers_preferred_contact",
        ),
        db.CheckConstraint(
            "total_bookings >= 0",
            name="ck_customers_total_bookings_nonnegative",
        ),
        db.CheckConstraint(
            "total_spent >= 0",
            name="ck_customers_total_spent_nonnegative",
        ),
        db.CheckConstraint(
            "loyalty_points >= 0",
            name="ck_customers_loyalty_points_nonnegative",
        ),
    )


class CustomerConsent(db.Model):
    __tablename__ = "customer_consents"
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False, index=True)
    consent_type = db.Column(db.String(30), nullable=False, index=True)
    granted = db.Column(db.Boolean, nullable=False)
    source = db.Column(db.String(50), nullable=False)
    text_version = db.Column(db.String(50), nullable=False)
    recorded_by_admin_id = db.Column(db.Integer, db.ForeignKey("admin_users.id"))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    withdrawn_at = db.Column(db.DateTime)
    status = db.Column(db.String(20))
    ip_address = db.Column(db.String(45))
    user_agent = db.Column(db.String(255))
    reason = db.Column(db.String(255))
    customer = db.relationship("Customer", back_populates="consent_history")
    recorded_by_admin = db.relationship("AdminUser", foreign_keys=[recorded_by_admin_id])


class CommunicationPreferenceToken(db.Model):
    __tablename__ = "communication_preference_tokens"
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    last_used_at = db.Column(db.DateTime)
    rate_window_started_at = db.Column(db.DateTime)
    rate_request_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    customer = db.relationship("Customer")


class CustomerSalonReviewState(db.Model):
    __tablename__ = "customer_salon_review_states"
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False, index=True)
    salon_id = db.Column(db.Integer, db.ForeignKey("salons.id"), nullable=False, index=True)
    requests_sent = db.Column(db.Integer, nullable=False, default=0)
    last_request_at = db.Column(db.DateTime)
    limit_reached_at = db.Column(db.DateTime)
    reviewed_at = db.Column(db.DateTime)
    reset_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    customer = db.relationship("Customer", back_populates="review_states")
    salon = db.relationship("Salon")
    __table_args__ = (
        db.UniqueConstraint("customer_id", "salon_id", name="uq_customer_salon_review_state"),
        db.CheckConstraint("requests_sent >= 0", name="ck_review_state_requests_nonnegative"),
    )


class ServiceCategory(db.Model):
    __tablename__ = "service_categories"

    id = db.Column(db.Integer, primary_key=True)

    salon_id = db.Column(
        db.Integer,
        db.ForeignKey("salons.id"),
        nullable=False
    )

    salon = db.relationship(
        "Salon",
        back_populates="categories"
    )

    name_pt = db.Column(db.String(100), nullable=False)
    name_en = db.Column(db.String(100), nullable=False)
    icon = db.Column(db.String(50), default="sparkles")
    display_order = db.Column(db.Integer, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    services = db.relationship(
        "Service", back_populates="category", lazy=True,
        order_by=lambda: (Service.display_order, Service.id),
    )

    def name(self, lang="pt"):
        return self.name_pt if lang == "pt" else self.name_en


class Service(db.Model):
    __tablename__ = "services"

    id = db.Column(db.Integer, primary_key=True)
    name_pt = db.Column(db.String(100), nullable=False)
    name_en = db.Column(db.String(100), nullable=False)
    description_pt = db.Column(db.Text)
    description_en = db.Column(db.Text)
    duration_minutes = db.Column(db.Integer, default=60)
    price = db.Column(db.Float, nullable=False)

    category_id = db.Column(
        db.Integer,
        db.ForeignKey("service_categories.id"),
        nullable=False
    )

    category = db.relationship("ServiceCategory", back_populates="services")
    active = db.Column(db.Boolean, default=True)
    display_order = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    def name(self, lang="pt"):
        return self.name_pt if lang == "pt" else self.name_en

    def description(self, lang="pt"):
        return self.description_pt if lang == "pt" else self.description_en


class Resource(db.Model):
    __tablename__ = "resources"
    id = db.Column(db.Integer, primary_key=True)
    salon_id = db.Column(db.Integer, db.ForeignKey("salons.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    notes = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    display_order = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    salon = db.relationship("Salon")


class ServiceResource(db.Model):
    __tablename__ = "service_resources"
    id = db.Column(db.Integer, primary_key=True)
    service_id = db.Column(db.Integer, db.ForeignKey("services.id", ondelete="CASCADE"), nullable=False)
    resource_id = db.Column(db.Integer, db.ForeignKey("resources.id", ondelete="CASCADE"), nullable=False)
    service = db.relationship("Service")
    resource = db.relationship("Resource")
    __table_args__ = (db.UniqueConstraint("service_id", "resource_id", name="uq_service_resource"),)


class StaffResourceAssignment(db.Model):
    __tablename__ = "staff_resource_assignments"
    id = db.Column(db.Integer, primary_key=True)
    staff_member_id = db.Column(db.Integer, db.ForeignKey("staff_members.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_id = db.Column(db.Integer, db.ForeignKey("resources.id", ondelete="CASCADE"), nullable=False, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    staff_member = db.relationship("StaffMember")
    resource = db.relationship("Resource")
    __table_args__ = (db.UniqueConstraint("staff_member_id", "resource_id", name="uq_staff_resource"),)


class BookingResource(db.Model):
    __tablename__ = "booking_resources"
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False)
    resource_id = db.Column(db.Integer, db.ForeignKey("resources.id"), nullable=False)
    resource = db.relationship("Resource")
    __table_args__ = (db.UniqueConstraint("booking_id", "resource_id", name="uq_booking_resource"),)


class Booking(db.Model):
    __tablename__ = "bookings"

    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(
        db.Integer,
        db.ForeignKey("customers.id"),
        nullable=True,
        index=True,
    )
    customer = db.relationship("Customer", back_populates="bookings")
    client_name = db.Column(db.String(100), nullable=False)
    client_email = db.Column(db.String(150), nullable=True)
    client_phone = db.Column(db.String(30), nullable=False)
    submission_token_hash = db.Column(db.String(64), unique=True, index=True)
    booking_source = db.Column(db.String(20), nullable=False, default="website", index=True)

    salon_id = db.Column(
        db.Integer,
        db.ForeignKey("salons.id"),
        nullable=False
    )

    salon = db.relationship(
        "Salon",
        back_populates="bookings"
    )

    service_id = db.Column(db.Integer, db.ForeignKey("services.id"), nullable=False)
    service = db.relationship("Service")
    service_price = db.Column(db.Numeric(10, 2), nullable=True)
    service_duration_minutes = db.Column(db.Integer, nullable=False)
    staff_member_id = db.Column(db.Integer, db.ForeignKey("staff_members.id"), nullable=True, index=True)
    staff_member = db.relationship("StaffMember")
    resources = db.relationship("BookingResource", cascade="all, delete-orphan")

    appointment_date = db.Column(db.Date, nullable=False)
    appointment_time = db.Column(db.Time, nullable=False)
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), default="pending")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    outlook_event_id = db.Column(db.String(200))
    outlook_sync_status = db.Column(db.String(30), nullable=False, default="pending_sync", index=True)
    outlook_sync_attempted_at = db.Column(db.DateTime)
    outlook_sync_error = db.Column(db.String(500))
    admin_notification_status = db.Column(db.String(30), nullable=False, default="pending", index=True)
    admin_notification_channel = db.Column(db.String(20))
    admin_notification_attempts = db.Column(db.Integer, nullable=False, default=0)
    admin_notification_attempted_at = db.Column(db.DateTime)
    admin_notification_sent_at = db.Column(db.DateTime)
    admin_notification_error = db.Column(db.String(500))
    whatsapp_reminder_sent_at = db.Column(db.DateTime, nullable=True)
    whatsapp_review_request_sent_at = db.Column(db.DateTime, nullable=True)
    cancellation_token_hash = db.Column(db.String(64), unique=True, index=True)
    cancellation_token_expires_at = db.Column(db.DateTime)
    cancellation_token_used_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)
    cancellation_reason = db.Column(db.String(150))
    cancelled_by = db.Column(db.String(30))
    cancellation_ip = db.Column(db.String(45))
    cancellation_user_agent = db.Column(db.String(255))
    cancellation_notification_status = db.Column(db.String(30))
    cancellation_notification_channel = db.Column(db.String(20))
    cancellation_notification_attempted_at = db.Column(db.DateTime)
    cancellation_notification_error = db.Column(db.String(255))
    cancellation_notification_fallback = db.Column(db.Boolean)
    cancellation_outlook_status = db.Column(db.String(30))
    cancellation_outlook_attempted_at = db.Column(db.DateTime)
    cancellation_outlook_error = db.Column(db.String(255))

    @property
    def appointment_datetime(self):
        return datetime.combine(self.appointment_date, self.appointment_time)


class WaitingListEntry(db.Model):
    __tablename__ = "waiting_list_entries"
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False, index=True)
    client_name = db.Column(db.String(100), nullable=False)
    client_phone = db.Column(db.String(30), nullable=False)
    client_email = db.Column(db.String(150))
    language = db.Column(db.String(5), nullable=False, default="pt")
    contact_consent = db.Column(db.Boolean, nullable=False, default=False)
    operational_consent_at = db.Column(db.DateTime)
    contact_channel = db.Column(db.String(20), nullable=False, default="whatsapp")
    preference_mode = db.Column(db.String(20), nullable=False, default="single_date")
    valid_until = db.Column(db.Date, index=True)
    salon_id = db.Column(db.Integer, db.ForeignKey("salons.id"), nullable=True, index=True)
    any_salon = db.Column(db.Boolean, nullable=False, default=False)
    service_id = db.Column(db.Integer, db.ForeignKey("services.id"), nullable=False, index=True)
    category_id = db.Column(db.Integer, db.ForeignKey("service_categories.id"), nullable=False)
    preferred_staff_id = db.Column(db.Integer, db.ForeignKey("staff_members.id"), index=True)
    no_staff_preference = db.Column(db.Boolean, nullable=False, default=True)
    resource_id = db.Column(db.Integer, db.ForeignKey("resources.id"))
    priority = db.Column(db.Integer, nullable=False, default=0, index=True)
    status = db.Column(db.String(20), nullable=False, default="waiting", index=True)
    notes = db.Column(db.Text)
    cancelled_at = db.Column(db.DateTime)
    cancelled_by_admin_user_id = db.Column(db.Integer, db.ForeignKey("admin_users.id"))
    cancellation_reason = db.Column(db.String(100))
    expiry_notification_attempted_at = db.Column(db.DateTime)
    expiry_notification_channel = db.Column(db.String(20))
    expiry_notification_status = db.Column(db.String(30))
    expiry_notification_error = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    customer = db.relationship("Customer")
    salon = db.relationship("Salon")
    service = db.relationship("Service")
    category = db.relationship("ServiceCategory")
    preferred_staff = db.relationship("StaffMember")
    cancelled_by_admin = db.relationship("AdminUser", foreign_keys=[cancelled_by_admin_user_id])
    resource = db.relationship("Resource")
    preferences = db.relationship("WaitingListPreference", cascade="all, delete-orphan", order_by="WaitingListPreference.id")
    offers = db.relationship("WaitingListOffer", cascade="all, delete-orphan", order_by="WaitingListOffer.created_at")
    history = db.relationship("WaitingListHistory", cascade="all, delete-orphan", order_by="WaitingListHistory.created_at")


class WaitingListPreference(db.Model):
    __tablename__ = "waiting_list_preferences"
    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("waiting_list_entries.id", ondelete="CASCADE"), nullable=False, index=True)
    preferred_date = db.Column(db.Date)
    weekday = db.Column(db.Integer)
    start_time = db.Column(db.Time)
    end_time = db.Column(db.Time)
    any_time = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (
        db.CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_waiting_preference_weekday"),
        db.CheckConstraint("start_time IS NULL OR end_time IS NULL OR start_time < end_time", name="ck_waiting_preference_time_order"),
    )


class WaitingListOffer(db.Model):
    __tablename__ = "waiting_list_offers"
    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("waiting_list_entries.id", ondelete="CASCADE"), nullable=False, index=True)
    salon_id = db.Column(db.Integer, db.ForeignKey("salons.id"), nullable=False)
    staff_member_id = db.Column(db.Integer, db.ForeignKey("staff_members.id"), nullable=False)
    starts_at = db.Column(db.DateTime, nullable=False, index=True)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("bookings.id"))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    responded_at = db.Column(db.DateTime)
    whatsapp_sent_at = db.Column(db.DateTime)
    email_sent_at = db.Column(db.DateTime)
    notification_attempts = db.Column(db.Integer, nullable=False, default=0)
    last_notification_attempt_at = db.Column(db.DateTime)
    last_notification_error = db.Column(db.String(500))
    notification_status = db.Column(db.String(30), nullable=False, default="never_notified", index=True)
    entry = db.relationship("WaitingListEntry", overlaps="offers")
    salon = db.relationship("Salon")
    staff_member = db.relationship("StaffMember")
    booking = db.relationship("Booking")


class WaitingListHistory(db.Model):
    __tablename__ = "waiting_list_history"
    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("waiting_list_entries.id", ondelete="CASCADE"), nullable=False, index=True)
    event = db.Column(db.String(30), nullable=False, index=True)
    actor_admin_id = db.Column(db.Integer, db.ForeignKey("admin_users.id"))
    details_json = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)


def seed_data():
    if Salon.query.first():
        return

    lagos = Salon(
        name="Lagos",
        slug="lagos",
        address="R. José Ventura Neto Cabrita, Lote 1 Loja A, 8600-774 Lagos",
        phone="+351 910 668 153",
        email="geral@mademoiselleestetica.pt",
        opening_hours_pt="Seg–Sex: 10h – 18h",
        opening_hours_en="Mon–Fri: 10am – 6pm",
    )

    luz = Salon(
        name="Praia da Luz",
        slug="praia-da-luz",
        address="Urb. St. James Lt 4 Fração U, Montes da Luz, 8600-174 Luz",
        phone="+351 910 668 153",
        email="geral@mademoiselleestetica.pt",
        opening_hours_pt="Seg–Sex: 10h – 18h",
        opening_hours_en="Mon–Fri: 10am – 6pm",
    )   

    db.session.add_all([lagos, luz])
    db.session.flush()

    for salon in (lagos, luz):
        for weekday in range(5):
            db.session.add(
                SalonSchedulePeriod(
                    salon=salon,
                    weekday=weekday,
                    start_time=datetime.strptime("10:00", "%H:%M").time(),
                    end_time=datetime.strptime("18:00", "%H:%M").time(),
                    schedule_type="opening",
                )
            )
    online_periods = {
        lagos: {
            1: (("09:00", "13:00"),),
            2: (("14:00", "19:00"),),
            3: (("09:00", "13:00"),),
            4: (("09:00", "13:00"),),
        },
        luz: {
            0: (("09:00", "19:00"),),
            1: (("14:00", "19:00"),),
            2: (("09:00", "13:00"),),
            3: (("14:00", "19:00"),),
            4: (("14:00", "19:00"),),
        },
    }
    for salon, weekdays in online_periods.items():
        for weekday, periods in weekdays.items():
            for start_text, end_text in periods:
                db.session.add(
                    SalonSchedulePeriod(
                        salon=salon,
                        weekday=weekday,
                        start_time=datetime.strptime(start_text, "%H:%M").time(),
                        end_time=datetime.strptime(end_text, "%H:%M").time(),
                        schedule_type="online_booking",
                    )
                )

    def criar_categorias(salon, incluir_massagem=False):
        categorias = {
            "pedicure": ServiceCategory(
                name_pt="Pedicure",
                name_en="Pedicure",
                icon="sparkles",
                display_order=1,
                salon=salon,
            ),
            "manicure": ServiceCategory(
                name_pt="Manicure",
                name_en="Manicure",
                icon="hand",
                display_order=2,
                salon=salon,
            ),
            "depilacao": ServiceCategory(
                name_pt="Depilação",
                name_en="Waxing",
                icon="leaf",
                display_order=3,
                salon=salon,
            ),
            "sobrancelhas": ServiceCategory(
                name_pt="Sobrancelhas",
                name_en="Eyebrows",
                icon="palette",
                display_order=4,
                salon=salon,
            ),
            "pestanas": ServiceCategory(
                name_pt="Pestanas",
                name_en="Eyelashes",
                icon="scissors",
                display_order=5,
                salon=salon,
            ),
            "faciais": ServiceCategory(
                name_pt="Faciais",
                name_en="Facials",
                icon="flower",
                display_order=6,
                salon=salon,
            ),
        }

        if incluir_massagem:
            categorias["massagem"] = ServiceCategory(
                name_pt="Massagem",
                name_en="Massage",
                icon="flower",
                display_order=7,
                salon=salon,
            )

        db.session.add_all(categorias.values())
        db.session.flush()

        return categorias

    cat_lagos = criar_categorias(lagos, incluir_massagem=True)
    cat_luz = criar_categorias(luz)

    # =========================================================
    # LAGOS — nomes e preços novos
    # =========================================================

    servicos_lagos = [
        # Pedicure
        (
            "pedicure",
            "Pedicure Completa",
            "Complete Pedicure",
            "Pedicure completa com cuidado dos pés.",
            "Complete pedicure with foot care.",
            30,
            25.00,
        ),
        (
            "pedicure",
            "SPA Pedicure",
            "SPA Pedicure",
            "Pedicure relaxante com tratamento SPA.",
            "Relaxing pedicure with SPA treatment.",
            40,
            30.00,
        ),
        (
            "pedicure",
            "Verniz de Gel",
            "Gel Polish",
            "Verniz gel de longa duração.",
            "Long-lasting gel polish.",
            60,
            28.00,
        ),
        (
            "pedicure",
            "Cortar + Pintar",
            "Cut + Paint",
            "Corte e pintura das unhas dos pés.",
            "Nail cut and polish for feet.",
            15,
            10.00,
        ),

        # Manicure
        (
            "manicure",
            "Manicure Normal",
            "Regular Manicure",
            "Manicure clássica com cuidado completo das mãos.",
            "Classic manicure with complete hand care.",
            30,
            15.00,
        ),
        (
            "manicure",
            "SPA das Mãos",
            "Hand SPA",
            "Tratamento SPA hidratante para as mãos.",
            "Moisturising SPA treatment for hands.",
            30,
            20.00,
        ),
        (
            "manicure",
            "Verniz de Gel",
            "Gel Polish",
            "Verniz gel de longa duração.",
            "Long-lasting gel polish.",
            60,
            18.00,
        ),
        (
            "manicure",
            "Extensões",
            "Extensions",
            "Extensões de unhas em gel.",
            "Gel nail extensions.",
            90,
            35.00,
        ),
        (
            "manicure",
            "Manutenção",
            "Maintenance",
            "Manutenção e retoque das unhas em gel.",
            "Maintenance and touch-up of gel nails.",
            60,
            25.00,
        ),
        (
            "manicure",
            "Manicure Francesa",
            "French Manicure",
            "Manicure francesa com acabamento clássico.",
            "French manicure with a classic finish.",
            120,
            30.00,
        ),
        (
            "manicure",
            "Remover Gel",
            "Gel Removal",
            "Remoção segura do gel com cuidado das unhas.",
            "Safe gel removal with nail care.",
            30,
            10.00,
        ),

        # Depilação
        (
            "depilacao",
            "Meia Perna",
            "Half Leg",
            "Depilação da meia perna com cera.",
            "Half leg waxing.",
            15,
            10.00,
        ),
        (
            "depilacao",
            "Perna Inteira",
            "Full Leg",
            "Depilação da perna inteira com cera.",
            "Full leg waxing.",
            30,
            17.00,
        ),
        (
            "depilacao",
            "Perna + Virilha",
            "Leg + Bikini",
            "Depilação da perna e virilha com cera.",
            "Leg and bikini waxing.",
            30,
            25.00,
        ),
        (
            "depilacao",
            "Virilha",
            "Bikini",
            "Depilação da virilha com cera.",
            "Bikini waxing.",
            15,
            10.00,
        ),
        (
            "depilacao",
            "Virilha Completa",
            "Full Bikini",
            "Depilação completa da virilha com cera.",
            "Full bikini waxing.",
            30,
            15.00,
        ),
        (
            "depilacao",
            "Axilas",
            "Underarms",
            "Depilação das axilas com cera.",
            "Underarm waxing.",
            10,
            5.00,
        ),
        (
            "depilacao",
            "Buço ou Queixo",
            "Upper Lip or Chin",
            "Depilação do buço ou queixo com cera.",
            "Upper lip or chin waxing.",
            5,
            3.50,
        ),
        (
            "depilacao",
            "Sobrancelha",
            "Eyebrow",
            "Depilação da sobrancelha com cera.",
            "Eyebrow waxing.",
            10,
            6.00,
        ),
        (
            "depilacao",
            "Braços",
            "Arms",
            "Depilação dos braços com cera.",
            "Arm waxing.",
            15,
            10.00,
        ),
        (
            "depilacao",
            "Costas e Peito",
            "Back & Chest",
            "Depilação das costas e peito com cera.",
            "Back and chest waxing.",
            45,
            20.00,
        ),

        # Sobrancelhas
        (
            "sobrancelhas",
            "Cera ou Threading + Tintura",
            "Waxing or Threading + Tint",
            "Design com cera ou linha e aplicação de tintura.",
            "Waxing or threading design with tint application.",
            20,
            15.00,
        ),
        (
            "sobrancelhas",
            "Design de Sobrancelha SPA",
            "SPA Eyebrow Design",
            "Design de sobrancelha com tratamento SPA completo.",
            "Eyebrow design with full SPA treatment.",
            30,
            20.00,
        ),

        # Pestanas
        (
            "pestanas",
            "Extensões de Pestanas",
            "Eyelash Extensions",
            "Aplicação de extensões de pestanas.",
            "Eyelash extension application.",
            120,
            35.00,
        ),
        (
            "pestanas",
            "Volume Brasileiro",
            "Brazilian Volume",
            "Extensão de pestanas em volume brasileiro.",
            "Brazilian volume lash extensions.",
            120,
            40.00,
        ),
        (
            "pestanas",
            "Lifting de Pestanas",
            "Lash Lift",
            "Lifting natural para pestanas com efeito duradouro.",
            "Natural lash lift with a long-lasting effect.",
            120,
            35.00,
        ),

        # Faciais
        (
            "faciais",
            "Limpeza de Pele Desintoxicação",
            "Detox Facial Cleansing",
            "Limpeza facial desintoxicante.",
            "Detox facial cleansing.",
            30,
            35.00,
        ),
        (
            "faciais",
            "Limpeza de Pele Premium com Tratamento Personalizado",
            "Premium Facial Cleansing with Personalised Treatment",
            "Limpeza facial premium com tratamento personalizado.",
            "Premium facial cleansing with personalised treatment.",
            60,
            60.00,
        ),
        (
            "faciais",
            "Hydragloss + Cor",
            "Hydragloss + Color",
            "Tratamento hidratante para os lábios com efeito gloss e cor.",
            "Hydrating lip treatment with gloss effect and color.",
            30,
            35.00,
        ),

        # Massagem
        (
            "massagem",
            "Massagem de Relaxamento 35 min",
            "Relaxing Massage 35 min",
            "Massagem de relaxamento com duração de 35 minutos.",
            "Relaxing massage lasting 35 minutes.",
            35,
            35.00,
        ),
        (
            "massagem",
            "Massagem de Relaxamento 60 min",
            "Relaxing Massage 60 min",
            "Massagem de relaxamento com duração de 60 minutos.",
            "Relaxing massage lasting 60 minutes.",
            60,
            60.00,
        ),
    ]

    # =========================================================
    # PRAIA DA LUZ — nomes, serviços e preços antigos
    # =========================================================

    servicos_luz = [
        # Pedicure
        (
            "pedicure",
            "Pedicure Normal",
            "Regular Pedicure",
            "Pedicure clássica com cuidado completo dos pés.",
            "Classic pedicure with complete foot care.",
            30,
            25.00,
        ),
        (
            "pedicure",
            "Pedicure SPA",
            "SPA Pedicure",
            "Pedicure relaxante com tratamento SPA.",
            "Relaxing pedicure with SPA treatment.",
            40,
            40.00,
        ),
        (
            "pedicure",
            "Verniz Gel / Shellac",
            "Gel Polish / Shellac",
            "Verniz gel de longa duração com acabamento perfeito.",
            "Long-lasting gel polish with a perfect finish.",
            60,
            35.00,
        ),
        (
            "pedicure",
            "Cortar + Pintar",
            "Cut + Paint",
            "Corte e pintura das unhas dos pés.",
            "Nail cut and polish for feet.",
            15,
            12.50,
        ),

        # Manicure
        (
            "manicure",
            "Manicure Normal",
            "Regular Manicure",
            "Manicure clássica com cuidado completo das mãos.",
            "Classic manicure with complete hand care.",
            30,
            15.00,
        ),
        (
            "manicure",
            "SPA das Mãos",
            "Hand SPA",
            "Tratamento SPA hidratante para as mãos.",
            "Moisturising SPA treatment for hands.",
            30,
            25.00,
        ),
        (
            "manicure",
            "Verniz Gel Shellac",
            "Shellac Gel Polish",
            "Verniz gel shellac de longa duração.",
            "Long-lasting shellac gel polish.",
            60,
            25.00,
        ),
        (
            "manicure",
            "Aplicação Gel",
            "Gel Nail Application",
            "Aplicação de gel para unhas resistentes e elegantes.",
            "Gel nail application for strong and elegant nails.",
            90,
            45.00,
        ),
        (
            "manicure",
            "Manutenção Gel",
            "Gel Maintenance",
            "Manutenção e retoque das unhas em gel.",
            "Maintenance and touch-up of gel nails.",
            60,
            30.00,
        ),
        (
            "manicure",
            "Gel Manicure Francesa",
            "French Gel Manicure",
            "Manicure francesa em gel com acabamento clássico.",
            "French gel manicure with a classic finish.",
            120,
            35.00,
        ),
        (
            "manicure",
            "Remover Gel",
            "Gel Removal",
            "Remoção segura do gel com cuidado das unhas.",
            "Safe gel removal with nail care.",
            30,
            12.50,
        ),

        # Depilação
        (
            "depilacao",
            "Meia Perna",
            "Half Leg",
            "Depilação da meia perna com cera.",
            "Half leg waxing.",
            15,
            15.00,
        ),
        (
            "depilacao",
            "Perna Inteira",
            "Full Leg",
            "Depilação da perna inteira com cera.",
            "Full leg waxing.",
            30,
            22.00,
        ),
        (
            "depilacao",
            "Perna + Virilha",
            "Leg + Bikini",
            "Depilação da perna e virilha com cera.",
            "Leg and bikini waxing.",
            30,
            30.00,
        ),
        (
            "depilacao",
            "Virilha",
            "Bikini",
            "Depilação da virilha com cera.",
            "Bikini waxing.",
            15,
            12.00,
        ),
        (
            "depilacao",
            "Virilha Completa",
            "Full Bikini",
            "Depilação completa da virilha com cera.",
            "Full bikini waxing.",
            30,
            17.00,
        ),
        (
            "depilacao",
            "Axilas",
            "Underarms",
            "Depilação das axilas com cera.",
            "Underarm waxing.",
            10,
            8.00,
        ),
        (
            "depilacao",
            "Buço e Queixo",
            "Upper Lip & Chin",
            "Depilação do buço e queixo com cera.",
            "Upper lip and chin waxing.",
            5,
            5.00,
        ),
        (
            "depilacao",
            "Sobrancelha",
            "Eyebrow",
            "Depilação da sobrancelha com cera.",
            "Eyebrow waxing.",
            10,
            6.00,
        ),
        (
            "depilacao",
            "Braços",
            "Arms",
            "Depilação dos braços com cera.",
            "Arm waxing.",
            15,
            15.00,
        ),
        (
            "depilacao",
            "Costas e Peito",
            "Back & Chest",
            "Depilação das costas e peito com cera.",
            "Back and chest waxing.",
            45,
            25.00,
        ),

        # Sobrancelhas
        (
            "sobrancelhas",
            "Design Sobrancelha + Tintura",
            "Eyebrow Design + Tint",
            "Design personalizado com tintura para sobrancelhas perfeitas.",
            "Personalised design with tint for perfect eyebrows.",
            20,
            15.00,
        ),
        (
            "sobrancelhas",
            "Design de Sobrancelha SPA",
            "SPA Eyebrow Design",
            "Design de sobrancelha com tratamento SPA completo.",
            "Eyebrow design with full SPA treatment.",
            30,
            20.00,
        ),

        # Pestanas
        (
            "pestanas",
            "Volume Brasileiro",
            "Brazilian Volume",
            "Extensão de pestanas em volume brasileiro.",
            "Brazilian volume lash extensions.",
            120,
            40.00,
        ),
        (
            "pestanas",
            "Volume Egípcio",
            "Egyptian Volume",
            "Extensão de pestanas em volume egípcio.",
            "Egyptian volume lash extensions.",
            120,
            35.00,
        ),
        (
            "pestanas",
            "Lifting de Pestana",
            "Lash Lift",
            "Lifting natural para pestanas com efeito duradouro.",
            "Natural lash lift with a long-lasting effect.",
            120,
            35.00,
        ),

        # Faciais
        (
            "faciais",
            "Limpeza de Pele",
            "Facial Cleansing",
            "Limpeza facial para uma pele fresca e renovada.",
            "Facial cleansing for fresh and renewed skin.",
            30,
            25.00,
        ),
        (
            "faciais",
            "Limpeza de Pele Profunda",
            "Deep Facial Cleansing",
            "Limpeza profunda com extração e tratamento especializado.",
            "Deep cleansing with extraction and specialist treatment.",
            60,
            45.00,
        ),
        (
            "faciais",
            "Hydragloss + Cor",
            "Hydragloss + Color",
            "Tratamento hidratante para os lábios com efeito gloss e aplicação de cor, proporcionando hidratação profunda, brilho intenso e um aspeto saudável e natural.",
            "Hydrating lip treatment with gloss effect and color application, providing deep hydration, intense shine, and a healthy, natural-looking finish.",
            30,
            40.00,
        ),
    ]

    services = []

    for (
        categoria,
        nome_pt,
        nome_en,
        desc_pt,
        desc_en,
        duracao,
        preco,
    ) in servicos_lagos:
        services.append(
            Service(
                name_pt=nome_pt,
                name_en=nome_en,
                description_pt=desc_pt,
                description_en=desc_en,
                duration_minutes=duracao,
                price=preco,
                category=cat_lagos[categoria],
            )
        )

    for (
        categoria,
        nome_pt,
        nome_en,
        desc_pt,
        desc_en,
        duracao,
        preco,
    ) in servicos_luz:
        services.append(
            Service(
                name_pt=nome_pt,
                name_en=nome_en,
                description_pt=desc_pt,
                description_en=desc_en,
                duration_minutes=duracao,
                price=preco,
                category=cat_luz[categoria],
            )
        )

    db.session.add_all(services)
    db.session.commit()
