"""Automatic alert checks."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.models import Company
from app.services import alerts, timer


@pytest.fixture(autouse=True)
def others(db):
    """Tests of simultaneous access leave real companies in the database: they count as just checked."""
    db.execute(update(Company).values(alerts_checked_at=datetime.now(timezone.utc)))
    db.commit()


def test_only_companies_whose_check_is_old(db, shop, register, monkeypatch):
    register("Other", "o@other.example")
    a, b = db.scalars(select(Company.id).order_by(Company.id)).all()[-2:]
    checked, real = [], alerts.check
    monkeypatch.setattr(alerts, "check", lambda db, i: (checked.append(i), real(db, i)))
    sessions = lambda: nullcontext(db)  # noqa: E731
    assert timer.due(sessions, 60) == 2 and checked == [a, b]                 # never checked before
    assert timer.due(sessions, 60) == 0
    db.execute(update(Company).where(Company.id == b).values(alerts_checked_at=datetime.now(timezone.utc) - timedelta(minutes=61)))
    assert timer.due(sessions, 60) == 1 and checked == [a, b, b]
    s = shop.ok("GET", "/alerts/status")
    assert s["checked_at"] and s["every_minutes"] == 0                        # switched off in tests


def test_one_failure_does_not_stop_the_others(db, shop, register, monkeypatch):
    register("Other", "o@other.example")
    seen = []

    def check(db, i):
        seen.append(i)
        if len(seen) == 1:
            raise RuntimeError("broken data")
    monkeypatch.setattr(alerts, "check", check)
    assert timer.due(lambda: nullcontext(db), 60) == 1 and len(seen) == 2
