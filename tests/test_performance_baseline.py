import json
from pathlib import Path
from time import perf_counter

import pytest
from sqlalchemy import event

from salon.app import db
from salon.models.models import AdminUser, Salon, Service, ServiceCategory


PAGES = (
    ("home", "/", False),
    ("services", "/services", False),
    ("booking", "/book", False),
    ("contact", "/contact", False),
    ("dashboard", "/admin/", True),
    ("calendar", "/admin/calendar?view=day", True),
    ("statistics", "/admin/statistics", True),
)
PUBLIC_IMAGES = Path(__file__).parents[1] / "salon" / "static" / "images"


def _seed_baseline(client):
    salon = Salon(
        name="Lagos",
        slug="lagos",
        address="Lagos",
        is_active=True,
        online_booking_enabled=True,
    )
    category = ServiceCategory(salon=salon, name_pt="Manicure", name_en="Manicure")
    service = Service(
        category=category,
        name_pt="Manicure",
        name_en="Manicure",
        duration_minutes=30,
        price=25,
        active=True,
    )
    administrator = AdminUser(
        name="Performance Baseline",
        email="performance-baseline@example.com",
        is_active=True,
        role="superadmin",
    )
    administrator.set_password("baseline-password")
    db.session.add_all((salon, category, service, administrator))
    db.session.commit()
    with client.session_transaction() as session:
        session["salon_slug"] = salon.slug
        session["lang"] = "pt"
        session["admin_user_id"] = administrator.id
        session["admin_session_version"] = administrator.session_version


@pytest.mark.parametrize("name,url,requires_admin", PAGES)
def test_page_performance_baseline(app, client, record_property, name, url, requires_admin):
    del requires_admin  # Authentication is seeded for the shared public/admin baseline.
    with app.app_context():
        _seed_baseline(client)
        query_count = 0

        def count_query(*_args, **_kwargs):
            nonlocal query_count
            query_count += 1

        event.listen(db.engine, "before_cursor_execute", count_query)
        started = perf_counter()
        try:
            response = client.get(url)
        finally:
            elapsed_ms = round((perf_counter() - started) * 1000, 2)
            event.remove(db.engine, "before_cursor_execute", count_query)

    measurement = {
        "page": name,
        "html_bytes": len(response.data),
        "sql_queries": query_count,
        "local_ms": elapsed_ms,
    }
    record_property("performance_baseline", json.dumps(measurement, sort_keys=True))

    assert response.status_code == 200
    assert measurement["html_bytes"] < 250_000
    assert measurement["sql_queries"] < 100
    assert measurement["local_ms"] < 5_000


def test_image_size_performance_baseline(record_property):
    sizes = {
        path.name: path.stat().st_size
        for path in sorted(PUBLIC_IMAGES.iterdir())
        if path.is_file()
    }
    record_property("public_image_bytes", json.dumps(sizes, sort_keys=True))
    assert sizes
    assert sum(sizes.values()) < 1_600_000
