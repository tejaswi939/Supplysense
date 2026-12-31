from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Query, Request
from pydantic import BaseModel
from sqlalchemy import Float, func, or_, select, tuple_

from ..core.errors import ApiError
from ..models import ForecastResult, ForecastRun, Product, SalesOrder, SalesOrderItem, User, Warehouse
from ..services import events, forecast_runs as runs
from ..services.audit import record
from ..services.forecasting import GRAINS, periods_needed
from .deps import Db, Paging, Sessions, given, require
from .schemas import Input, Output, PageOut

router = APIRouter(prefix="/forecasts", tags=["forecasts"])
GrainName = Literal["day", "week", "month"]
SHOWN = {"day": 90, "week": 26, "month": 24}            # periods of history beside a forecast


class RunIn(Input):
    grain: GrainName


class MeanScore(BaseModel):
    rmse: float
    wape: float
    bias: float


class BandScore(BaseModel):
    pinball: float
    below_p10: float
    within_p90: float


class MeanMethod(BaseModel):
    method: str
    choice: MeanScore                    # tests used to choose the method
    check: MeanScore                     # newest test, not used for the choice


class BandMethod(BaseModel):
    method: str
    choice: BandScore
    check: BandScore


class Test(BaseModel):
    date_from: date
    date_to: date


class PlannedEvent(BaseModel):
    id: int
    name: str
    starts: date
    ends: date
    category_id: int | None
    product_id: int | None
    change: float


class Metrics(BaseModel):
    events: list[PlannedEvent] = []      # planned festivals and promotions in this forecast
    mean: list[MeanMethod]               # best first
    band: list[BandMethod]
    history_from: date
    periods: int
    tests: list[Test]
    series: int
    too_new: int
    seconds: float


class RunOut(Output):
    id: int
    grain: GrainName
    status: Literal["running", "done", "failed"]
    message: str | None
    trained_until: date
    horizon: int
    created_at: datetime
    finished_at: datetime | None
    metrics: Metrics | None


class Summary(BaseModel):
    latest: RunOut | None                # what the page shows
    newest: RunOut | None                # may still be running, or have failed
    plans_changed: bool                  # events were added, changed or removed since
    periods: int                         # complete periods of sales available now
    periods_needed: int


class ForecastRow(BaseModel):
    warehouse_id: int
    warehouse_name: str
    product_id: int
    sku: str
    product_name: str
    unit: str
    expected: float                      # sum of the mean demand over the horizon
    before: float                        # ordered in as many periods before the forecast
    pattern: Literal["smooth", "intermittent", "erratic", "lumpy"] | None        # None: too few sales to tell
    trend: Literal["rising", "falling", "steady"] | None
    trend_per_week: float | None


class Past(BaseModel):
    start: date
    ordered: float
    short: float


class Ahead(BaseModel):
    start: date
    mean: float
    p10: float | None                    # only for one product in one warehouse: percentiles cannot be added up
    p50: float | None
    p90: float | None


class Series(BaseModel):
    history: list[Past]
    forecast: list[Ahead]


@router.get("/summary")
def summary(db: Db, grain: GrainName = "day", user: User = require("forecasts:read")) -> Summary:
    runs.expire(db, user.company_id)
    newest = db.scalar(select(ForecastRun).where(ForecastRun.company_id == user.company_id, ForecastRun.grain == grain)
                       .order_by(ForecastRun.id.desc()).limit(1).execution_options(populate_existing=True))
    span = runs.span(db, user.company, grain)
    latest = runs.latest(db, user.company_id, grain)
    plans = events.summary(events.planned(db, user.company_id, latest.trained_until, grain)) if latest else []
    return Summary(latest=latest, plans_changed=bool(latest) and plans != latest.metrics.get("events", []), newest=newest,
                   periods=span.periods(grain) if span else 0, periods_needed=periods_needed(GRAINS[grain]))


@router.post("/runs", status_code=202)
def start(body: RunIn, request: Request, db: Db, sessions: Sessions, after: BackgroundTasks,
          user: User = require("forecasts:write")) -> RunOut:
    """Answers at once; the training goes on afterwards. Ask /summary for the result."""
    run = runs.begin(db, user, body.grain)
    record(db, request, user, "forecast.started", "forecast_run", run.id, {"grain": [None, body.grain]})
    after.add_task(runs.train, sessions, run.id)
    return run


def _latest(db, user: User, grain: str) -> ForecastRun:
    run = runs.latest(db, user.company_id, grain)
    if run is None:
        raise ApiError(404, "no_forecast", "There is no forecast yet.")
    return run


@router.get("")
def list_forecasts(db: Db, paging: Paging, grain: GrainName = "day", q: Annotated[str, Query(max_length=100)] = "",
                   warehouse_id: int | None = None, category_id: int | None = None,
                   user: User = require("forecasts:read")) -> PageOut[ForecastRow]:
    run = _latest(db, user, grain)
    F = ForecastResult
    where = [F.company_id == user.company_id, F.run_id == run.id, Product.is_active, Warehouse.is_active]
    where += given((warehouse_id, lambda v: F.warehouse_id == v), (category_id, lambda v: Product.category_id == v))
    if q.strip():
        where.append(or_(*[c.icontains(q.strip(), autoescape=True) for c in (Product.sku, Product.name)]))
    expected = func.sum(F.mean).cast(Float)
    grouped = (select(F.warehouse_id, Warehouse.name.label("warehouse_name"), F.product_id, Product.sku,
                      Product.name.label("product_name"), Product.unit, expected.label("expected"))
               .join(Product, Product.id == F.product_id).join(Warehouse, Warehouse.id == F.warehouse_id).where(*where)
               .group_by(F.warehouse_id, Warehouse.name, F.product_id, Product.sku, Product.name, Product.unit))
    total = db.scalar(select(func.count()).select_from(grouped.subquery()))
    rows = db.execute(grouped.order_by(expected.desc(), F.product_id, F.warehouse_id).offset(paging.offset)
                      .limit(paging.size)).mappings().all()
    end = runs.add(run.trained_until, 1, "day")
    keys = tuple_(SalesOrder.warehouse_id, SalesOrderItem.product_id).in_([(r["warehouse_id"], r["product_id"]) for r in rows])
    before: dict[tuple, float] = {}
    for w, p, _, ordered, _ in runs.demand(db, user.company_id, grain, runs.add(end, -run.horizon, grain), end, keys):
        before[w, p] = before.get((w, p), 0) + ordered
    about = runs.describe(db, user.company_id, end, date.fromisoformat(run.metrics["history_from"]), keys) if rows else {}

    def view(r):
        key = r["warehouse_id"], r["product_id"]
        pattern, trend = about.get(key, (None, None))
        return ForecastRow(**r, before=before.get(key, 0), pattern=pattern, trend=trend and trend[0], trend_per_week=trend and round(trend[1], 4))

    return PageOut(items=[view(r) for r in rows],
                   total=total, page=paging.page, size=paging.size)


@router.get("/series")
def series(db: Db, grain: GrainName = "day", warehouse_id: int | None = None, category_id: int | None = None,
           product_id: int | None = None, user: User = require("forecasts:read")) -> Series:
    """History and forecast of one product in one warehouse, or added up over what the filters leave."""
    run = _latest(db, user, grain)
    F = ForecastResult
    single = warehouse_id is not None and product_id is not None
    chosen = [Product.is_active, Warehouse.is_active, *given((category_id, lambda v: Product.category_id == v))]
    ahead = db.execute(select(F.forecast_date, *[func.sum(c).cast(Float) for c in (F.mean, F.p10, F.p50, F.p90)])
                       .join(Product, Product.id == F.product_id).join(Warehouse, Warehouse.id == F.warehouse_id)
                       .where(F.company_id == user.company_id, F.run_id == run.id, *chosen,
                              *given((warehouse_id, lambda v: F.warehouse_id == v), (product_id, lambda v: F.product_id == v)))
                       .group_by(F.forecast_date).order_by(F.forecast_date)).all()
    end = runs.add(run.trained_until, 1, "day")
    first = max(runs.add(end, -SHOWN[grain], grain), date.fromisoformat(run.metrics["history_from"]))
    past = {runs.add(first, k, grain): [0.0, 0.0] for k in range(runs.between(first, end, grain))}
    for day, ordered, short in runs.demand(
            db, user.company_id, grain, first, end, *chosen,
            *given((warehouse_id, lambda v: SalesOrder.warehouse_id == v), (product_id, lambda v: SalesOrderItem.product_id == v)), by=()):
        past[day] = [ordered, short]
    return Series(history=[Past(start=d, ordered=o, short=s) for d, (o, s) in past.items()],
                  forecast=[Ahead(start=d, mean=m, **dict(zip(("p10", "p50", "p90"), band if single else (None,) * 3)))
                            for d, m, *band in ahead])
