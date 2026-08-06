import pytest
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import event

from salon.app import create_app, db
from salon.models.models import Salon, SalonSchedulePeriod


LISBON_TZ = ZoneInfo("Europe/Lisbon")


def future_date(days=7):
    """Return a date safely in the future using the application's timezone."""
    return datetime.now(LISBON_TZ).date() + timedelta(days=days)


def next_weekday(weekday, *, days=7):
    """Return the requested weekday at least ``days`` days in the future."""
    earliest = future_date(days)
    return earliest + timedelta(days=(weekday - earliest.weekday()) % 7)


def future_range(*, weekday=None, days=7, length=14):
    """Return an inclusive future range, optionally anchored to a weekday."""
    start = next_weekday(weekday, days=days) if weekday is not None else future_date(days)
    return start, start + timedelta(days=length)


def _seed_test_schedules(mapper, connection, salon):
    online = {
        "lagos": {
            1: ((time(9), time(13)),), 2: ((time(14), time(19)),),
            3: ((time(9), time(13)),), 4: ((time(9), time(13)),),
        },
        "praia-da-luz": {
            0: ((time(9), time(19)),), 1: ((time(14), time(19)),),
            2: ((time(9), time(13)),), 3: ((time(14), time(19)),),
            4: ((time(14), time(19)),),
        },
    }
    if salon.slug not in online:
        return
    rows = [
        {
            "salon_id": salon.id, "weekday": weekday,
            "start_time": time(10), "end_time": time(18),
            "schedule_type": "opening", "is_active": True,
        }
        for weekday in range(5)
    ]
    for weekday, periods in online.get(salon.slug, {}).items():
        rows.extend(
            {
                "salon_id": salon.id, "weekday": weekday,
                "start_time": start, "end_time": end,
                "schedule_type": "online_booking", "is_active": True,
            }
            for start, end in periods
        )
    if rows:
        connection.execute(SalonSchedulePeriod.__table__.insert(), rows)


@pytest.fixture
def app():
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED": False,
        "SALON_BLOCKS_USE_GLOBAL_CALENDAR": False,
    })

    with app.app_context():
        db.create_all()
        event.listen(Salon, "after_insert", _seed_test_schedules)
        yield app
        event.remove(Salon, "after_insert", _seed_test_schedules)
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()
