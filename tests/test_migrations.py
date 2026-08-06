from decimal import Decimal

from alembic import command
from alembic.config import Config
import sqlalchemy as sa

from salon.app import create_app, db


def test_crm_migration_backfills_without_losing_bookings(tmp_path):
    database_path = tmp_path / "legacy.db"
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path.as_posix()}",
    })
    config = Config("migrations/alembic.ini")

    with app.app_context():
        command.upgrade(config, "20260720_01")
        engine = db.engine

        legacy_booking = {
            "id": 1,
            "client_name": "Legacy Client",
            "client_email": "legacy@example.com",
            "client_phone": "+351 912 345 678",
            "salon_id": 1,
            "service_id": 1,
            "appointment_date": "2025-05-20",
            "appointment_time": "11:30:00.000000",
            "notes": "Keep this note",
            "status": "pending",
            "created_at": "2025-01-01 12:00:00.000000",
            "outlook_event_id": "existing-event-id",
        }

        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO salons (id, name, slug) "
                "VALUES (1, 'Legacy Salon', 'legacy-salon')"
            ))
            connection.execute(sa.text(
                "INSERT INTO salons (id, name, slug) VALUES "
                "(2, 'Lagos', 'lagos'), (3, 'Praia da Luz', 'praia-da-luz')"
            ))
            connection.execute(sa.text(
                "INSERT INTO service_categories "
                "(id, salon_id, name_pt, name_en) "
                "VALUES (1, 1, 'Categoria', 'Category')"
            ))
            connection.execute(sa.text(
                "INSERT INTO services "
                "(id, name_pt, name_en, duration_minutes, price, "
                "category_id, active) "
                "VALUES (1, 'Serviço', 'Service', 45, 42.75, 1, 1)"
            ))
            connection.execute(
                sa.text(
                    "INSERT INTO bookings "
                    "(id, client_name, client_email, client_phone, salon_id, "
                    "service_id, appointment_date, appointment_time, notes, "
                    "status, created_at, outlook_event_id) "
                    "VALUES (:id, :client_name, :client_email, :client_phone, "
                    ":salon_id, :service_id, :appointment_date, "
                    ":appointment_time, :notes, :status, :created_at, "
                    ":outlook_event_id)"
                ),
                legacy_booking,
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            booking = connection.execute(sa.text(
                "SELECT * FROM bookings WHERE id = 1"
            )).mappings().one()
            customer = connection.execute(sa.text(
                "SELECT * FROM customers"
            )).mappings().one()
            count = connection.execute(sa.text(
                "SELECT COUNT(*) FROM bookings"
            )).scalar_one()
            opening_count = connection.execute(sa.text(
                "SELECT COUNT(*) FROM salon_schedule_periods "
                "WHERE schedule_type = 'opening'"
            )).scalar_one()
            online_count = connection.execute(sa.text(
                "SELECT COUNT(*) FROM salon_schedule_periods "
                "WHERE schedule_type = 'online_booking'"
            )).scalar_one()
            lagos_tuesday = connection.execute(sa.text(
                "SELECT start_time, end_time FROM salon_schedule_periods "
                "WHERE salon_id = 2 AND weekday = 1 "
                "AND schedule_type = 'online_booking'"
            )).mappings().one()

        assert count == 1
        for field in (
            "client_name",
            "client_email",
            "client_phone",
            "notes",
            "status",
            "outlook_event_id",
        ):
            assert booking[field] == legacy_booking[field]
        assert Decimal(str(booking["service_price"])) == Decimal("42.75")
        assert booking["service_duration_minutes"] == 45
        assert booking["customer_id"] == customer["id"]
        assert customer["total_bookings"] == 1
        assert Decimal(str(customer["total_spent"])) == Decimal("42.75")
        assert customer["search_name"] == "legacy client"
        assert opening_count == 15
        assert online_count == 9
        assert str(lagos_tuesday["start_time"]).startswith("09:00")
        assert str(lagos_tuesday["end_time"]).startswith("13:00")

        inspector = sa.inspect(engine)
        category_columns = {column["name"] for column in inspector.get_columns("service_categories")}
        service_columns = {column["name"] for column in inspector.get_columns("services")}
        assert {"is_active", "created_at", "updated_at"} <= category_columns
        assert {"display_order", "created_at", "updated_at"} <= service_columns
        admin_columns = {column["name"] for column in inspector.get_columns("admin_users")}
        assert {"role", "language", "permissions_json", "staff_member_id", "primary_salon_id", "last_login_at"} <= admin_columns
        consent_columns = {column["name"] for column in inspector.get_columns("customer_consents")}
        assert {"status", "ip_address", "user_agent", "reason"} <= consent_columns
        assert "communication_preference_tokens" in inspector.get_table_names()

        command.downgrade(config, "20260804_25")
        inspector = sa.inspect(engine)
        assert "communication_preference_tokens" not in inspector.get_table_names()
        assert "status" not in {column["name"] for column in inspector.get_columns("customer_consents")}
        command.upgrade(config, "head")

        command.downgrade(config, "20260730_10")
        inspector = sa.inspect(engine)
        admin_columns = {column["name"] for column in inspector.get_columns("admin_users")}
        assert "role" not in admin_columns
        command.upgrade(config, "head")

        command.downgrade(config, "20260729_09")
        inspector = sa.inspect(engine)
        category_columns = {column["name"] for column in inspector.get_columns("service_categories")}
        service_columns = {column["name"] for column in inspector.get_columns("services")}
        assert "is_active" not in category_columns
        assert "display_order" not in service_columns

        command.upgrade(config, "head")
        inspector = sa.inspect(engine)
        assert "is_active" in {column["name"] for column in inspector.get_columns("service_categories")}
        assert "display_order" in {column["name"] for column in inspector.get_columns("services")}

        command.downgrade(config, "20260729_08")
        inspector = sa.inspect(engine)
        assert "staff_members" not in inspector.get_table_names()
        assert "staff_salon_assignments" not in inspector.get_table_names()
        assert "staff_service_assignments" not in inspector.get_table_names()
        assert "salon_schedule_periods" in inspector.get_table_names()

        command.upgrade(config, "head")
        inspector = sa.inspect(engine)
        assert "staff_members" in inspector.get_table_names()
        with engine.connect() as connection:
            preserved_count = connection.execute(
                sa.text("SELECT COUNT(*) FROM bookings WHERE id = 1")
            ).scalar_one()
        assert preserved_count == 1
