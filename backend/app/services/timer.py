"""Checks the risks of every company now and then, inside the API process. Several processes share the work."""
import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select

from ..models import Company
from . import alerts

log = logging.getLogger("supplysense.timer")


def due(sessions, minutes: int) -> int:
    """Check every company whose last check is older than this. One that another process works on is skipped."""
    old = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    late = or_(Company.alerts_checked_at.is_(None), Company.alerts_checked_at < old)
    with sessions() as db:
        ids = db.scalars(select(Company.id).where(late).order_by(Company.id)).all()
    done = 0
    for i in ids:
        try:
            with sessions() as db:
                if db.scalar(select(Company.id).where(Company.id == i, late).with_for_update(skip_locked=True)):
                    alerts.check(db, i)
                    done += 1
                db.commit()
        except Exception:                               # one company must not stop the others
            log.exception("alert check failed for company %s", i)
    return done


def start(sessions, minutes: int) -> threading.Event:
    """Runs until the returned event is set. The first round is a minute after the start."""
    stop = threading.Event()

    def loop():
        while not stop.wait(60):
            try:
                due(sessions, minutes)
            except Exception:                           # the database may be away for a while
                log.exception("alert timer")

    threading.Thread(target=loop, name="alerts", daemon=True).start()
    return stop
