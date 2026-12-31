"""Demand history from the orders, and forecast runs that are trained in the background and stored."""
import csv
import io
import logging
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import numpy as np
from sqlalchemy import Date, Float, delete, func, literal_column, select, update
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import Company, ForecastResult, ForecastRun, Product, SalesOrder, SalesOrderItem, User, Warehouse
from . import forecasting as fc
from .stock import today

log = logging.getLogger("supplysense.forecast")

DEMAND = ("confirmed", "dispatched", "delivered")       # a draft is not demand yet; why an order was cancelled is not known
MAX_DAYS = 1100
STUCK = timedelta(minutes=30)                           # the server was stopped while training
KEEP = 3                                                # runs per grain whose daily numbers are kept; scores are kept for all
_one_at_a_time = threading.Lock()                       # training uses several processor cores


def start_of(day: date, grain: str) -> date:
    return {"day": day, "week": day - timedelta(days=day.weekday()), "month": day.replace(day=1)}[grain]


def add(start: date, n: int, grain: str) -> date:
    if grain == "month":
        m = start.year * 12 + start.month - 1 + n
        return date(m // 12, m % 12 + 1, 1)
    return start + timedelta(days=n * (7 if grain == "week" else 1))


def between(a: date, b: date, grain: str) -> int:
    """Whole periods from start a to start b."""
    if grain == "month":
        return (b.year - a.year) * 12 + b.month - a.month
    return (b - a).days // (7 if grain == "week" else 1)


def period(grain: str):
    """SQL: first day of the period of an order."""
    return func.date_trunc(literal_column(f"'{grain}'"), SalesOrder.order_date).cast(Date)


@dataclass
class Span:
    first: date                     # start of the first complete period
    end: date                       # start of the first period that is not complete

    def periods(self, grain: str) -> int:
        return max(0, between(self.first, self.end, grain))


def span(db: Session, company: Company, grain: str) -> Span | None:
    """Complete periods only. The history ends with the last order: later days are more likely not entered yet than empty.
    Today is left out because it is not over."""
    oldest, last = db.execute(select(func.min(SalesOrder.order_date), func.max(SalesOrder.order_date)).where(
        SalesOrder.company_id == company.id, SalesOrder.status.in_(DEMAND),
        SalesOrder.order_date < today(company))).one()
    if last is None:
        return None
    oldest = max(oldest, last - timedelta(days=MAX_DAYS))
    first = start_of(oldest, grain)
    return Span(first if first == oldest else add(first, 1, grain), start_of(last + timedelta(days=1), grain))


SERIES = (SalesOrder.warehouse_id, SalesOrderItem.product_id)


def demand(db: Session, company_id: int, grain: str, start: date, end: date, *where, by=SERIES):
    """(*by, period, ordered, not supplied) for periods with orders. Returns do not reduce demand."""
    I = SalesOrderItem
    p = period(grain)
    return db.execute(
        select(*by, p, func.sum(I.qty_ordered).cast(Float),
               func.sum(I.qty_ordered - I.qty_fulfilled).cast(Float))
        .join(I, I.order_id == SalesOrder.id).join(Product, Product.id == I.product_id)
        .join(Warehouse, Warehouse.id == SalesOrder.warehouse_id)
        .where(SalesOrder.company_id == company_id, SalesOrder.status.in_(DEMAND), SalesOrder.order_date >= start,
               SalesOrder.order_date < end, *where).group_by(*by, p)).all()


@dataclass
class History:
    keys: np.ndarray                # [series, 2]: warehouse, product
    y: np.ndarray                   # [series, period], NaN before the first sale there
    groups: np.ndarray              # [series, 2]: warehouse and category as small numbers
    category: dict[int, int]        # of each product


def load(db: Session, company_id: int, grain: str, s: Span) -> History:
    """Products and warehouses that are switched off are left out."""
    rows = demand(db, company_id, grain, s.first, s.end, Product.is_active, Warehouse.is_active)
    keys = sorted({(r[0], r[1]) for r in rows})
    at = {k: i for i, k in enumerate(keys)}
    y = np.zeros((len(keys), s.periods(grain)))
    for w, p, day, ordered, _ in rows:
        y[at[w, p], between(s.first, day, grain)] = ordered
    if len(keys):
        y[np.arange(y.shape[1]) < np.argmax(y > 0, axis=1)[:, None]] = np.nan
    category = dict(db.execute(select(Product.id, Product.category_id).where(Product.company_id == company_id)).all())
    small = lambda v: np.unique(np.asarray(v, dtype=np.int64), return_inverse=True)[1]  # noqa: E731
    groups = np.stack([small([w for w, _ in keys]), small([category[p] for _, p in keys])], axis=1)
    return History(np.asarray(keys, dtype=np.int64).reshape(-1, 2), y, groups, category)


def calendar(first: date, n: int, grain: str) -> np.ndarray:
    """What is known about future periods. The month is left out: one year of sales cannot tell a season from a trend."""
    days = [add(first, k, grain) for k in range(n)]
    return np.array([[d.weekday(), d.day] for d in days], dtype=float)


def expire(db: Session, company_id: int) -> None:
    db.execute(update(ForecastRun).where(ForecastRun.company_id == company_id, ForecastRun.status == "running",
                                         ForecastRun.created_at < func.now() - STUCK)
               .values(status="failed", message="The server was stopped during this run.", finished_at=func.now()))


def begin(db: Session, user: User, grain: str) -> ForecastRun:
    """Checks that a forecast is possible and records the run. `train` does the work."""
    g, s = fc.GRAINS[grain], span(db, user.company, grain)
    have, need = s.periods(grain) if s else 0, fc.periods_needed(g)
    if have < need:
        raise ApiError(422, "not_enough_history", f"Forecasts by {grain} need {need} complete {grain}s of sales, so that they "
                       f"can be tested. There are {have}. Past sales can be added with Import data.")
    expire(db, user.company_id)
    db.scalar(select(Company.id).where(Company.id == user.company_id).with_for_update())     # two clicks at the same time
    if db.scalar(select(ForecastRun.id).where(ForecastRun.company_id == user.company_id, ForecastRun.grain == grain,
                                              ForecastRun.status == "running")):
        raise ApiError(409, "already_running", "This forecast is already being made.")
    run = ForecastRun(company_id=user.company_id, model_name="pending", grain=grain, status="running",
                      trained_until=s.end - timedelta(days=1), horizon=g.horizon, created_by=user.id)
    db.add(run)
    db.flush()
    return run


def train(sessions, run_id: int) -> None:
    """Runs after the response was sent. The database is not kept busy while the models are fitted."""
    try:
        with _one_at_a_time:
            _train(sessions, run_id)
    except Exception as e:                              # nobody is waiting for the answer: record it for the page
        log.exception("forecast run %s failed", run_id)
        with sessions() as db:
            db.execute(update(ForecastRun).where(ForecastRun.id == run_id, ForecastRun.status == "running").values(
                status="failed", finished_at=datetime.now(timezone.utc),
                message=str(e.detail) if isinstance(e, ApiError) else "Something went wrong on our side."))
            db.commit()


def _train(sessions, run_id: int) -> None:
    from . import events                                # it uses this module
    began = time.monotonic()
    with sessions() as db:
        run = db.get(ForecastRun, run_id)
        company, grain = db.get(Company, run.company_id), run.grain
        s = span(db, company, grain)
        s.end = run.trained_until + timedelta(days=1)   # as promised when the run was started
        past = load(db, company.id, grain, s)
        plans = events.planned(db, company.id, run.trained_until, grain)
        db.commit()
    g, t = fc.GRAINS[grain], s.periods(grain)
    ready = fc.old_enough(past.y, t, g)
    if not ready.any():
        raise ApiError(422, "not_enough_history", "No active product has been sold long enough to forecast it.")
    days = calendar(s.first, t + g.horizon, grain)
    found = fc.compare(past.y, past.groups, days, g)
    best_mean, best_band = found["mean"][0]["method"], found["band"][0]["method"]
    means, bands = fc.forecasts(past.y[ready], past.groups[ready], days, t, g)
    starts = [add(s.end, k, grain) for k in range(g.horizon)]
    more = events.factors(plans, past.keys[ready, 1], past.category, starts, grain)
    mean, band = means[best_mean] * more, bands[best_band] * more
    metrics = {"events": events.summary(plans), "mean": found["mean"], "band": found["band"], "history_from": str(s.first), "periods": t,
               "tests": [{"date_from": str(add(s.first, o, grain)), "date_to": str(add(s.first, o + g.horizon, grain) - timedelta(days=1))}
                         for o in found["origins"]],
               "series": int(ready.sum()), "too_new": int((~ready).sum()),
               "seconds": round(time.monotonic() - began, 1)}
    with sessions() as db:
        _save(db, run_id, company.id, past.keys[ready], starts, mean, band)
        done = db.execute(update(ForecastRun).where(ForecastRun.id == run_id, ForecastRun.status == "running").values(
            status="done", model_name=f"{best_mean} + {best_band}", metrics=metrics,
            finished_at=datetime.now(timezone.utc)))
        if done.rowcount != 1:                          # given up as stuck in the meantime
            db.rollback()
            return
        old = (select(ForecastRun.id).where(ForecastRun.company_id == company.id, ForecastRun.grain == grain,
                                            ForecastRun.status == "done").order_by(ForecastRun.id.desc()).offset(KEEP))
        db.execute(delete(ForecastResult).where(ForecastResult.company_id == company.id, ForecastResult.run_id.in_(old)))
        db.commit()


def describe(db: Session, company_id: int, end: date, first: date, *where) -> dict[tuple[int, int], tuple]:
    """{(warehouse, product): (demand class of the last half year, (trend, change per week) of the last 12 weeks)}"""
    start = max(first, end - timedelta(days=182))
    rows = defaultdict(lambda: np.zeros((end - start).days))
    for w, p, day, ordered, _ in demand(db, company_id, "day", start, end, *where):
        rows[w, p][(day - start).days] = ordered
    out = {}
    for key, daily in rows.items():
        daily = daily[np.argmax(daily > 0):]            # before the first sale the product may not have been offered
        weeks = min(12, len(daily) // 7)
        out[key] = fc.demand_class(daily), fc.trend(daily[len(daily) - 7 * weeks:].reshape(weeks, 7).sum(axis=1)) if weeks else None
    return out


def _save(db: Session, run_id: int, company_id: int, keys, starts, mean, band) -> None:
    """PostgreSQL COPY: thousands of products times 28 days in seconds."""
    text = io.StringIO()
    out = csv.writer(text)
    mean, band = np.round(mean, 3), np.round(band, 3)
    for i, (w, p) in enumerate(keys.tolist()):
        for k, day in enumerate(starts):
            out.writerow((company_id, run_id, w, p, day, *band[:, i, k].tolist(), mean[i, k].item()))
    text.seek(0)
    db.connection().connection.cursor().execute(
        "COPY forecast_results (company_id, run_id, warehouse_id, product_id, forecast_date, p10, p50, p90, mean) "
        "FROM STDIN WITH (FORMAT csv)", stream=text)


def latest(db: Session, company_id: int, grain: str) -> ForecastRun | None:
    return db.scalar(select(ForecastRun).where(ForecastRun.company_id == company_id, ForecastRun.grain == grain,
                                               ForecastRun.status == "done").order_by(ForecastRun.id.desc()).limit(1))
