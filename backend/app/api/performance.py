from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from ..core.errors import ApiError
from ..models import Alert, Category, Product, PurchaseOrder as PO, User, Warehouse
from ..services import forecast_runs, performance, policy
from ..services.stock import owned, today
from . import sales
from .deps import Db, given, permissions_of, require

router = APIRouter(tags=["performance"])


class StockRow(BaseModel):
    warehouse_id: int
    warehouse_name: str
    product_id: int
    sku: str
    product_name: str
    category_name: str
    unit: str
    on_hand: float
    expired: float
    per_day: float
    days_left: float | None
    last_sale: date | None
    oldest: int | None                       # days
    dead: bool
    excess: float
    eoq: float | None
    value: float | None
    excess_value: float | None
    turns: float | None


class Ageing(BaseModel):
    label: str
    units: float
    value: float | None


class StockReport(BaseModel):
    rows: list[StockRow]
    total: int
    value: float | None
    excess_value: float | None               # beyond 90 days of sales, and dead stock
    dead: int
    ageing: list[Ageing]
    eoq_missing: list[str]                   # what has to be entered for the best order size


class SupplierRow(BaseModel):
    supplier_id: int
    supplier_name: str
    orders: int
    completed: int
    on_time: int
    overdue: int
    delay_rate: float | None
    days_taken: float | None
    worst_delay: int | None
    fill_rate: float | None
    damage_rate: float | None
    bought: float | None


class WarehouseRow(BaseModel):
    warehouse_id: int
    warehouse_name: str
    capacity_m3: float
    used_m3: float
    used: float
    unmeasured: int                          # products in stock without a volume
    orders: int
    fill_rate: float | None
    turns: float | None
    value: float | None


class Dashboard(BaseModel):
    """A section is null for roles that may not see it."""
    sales: dict | None
    stock: dict | None
    alerts: dict | None
    purchasing: dict | None
    deliveries: dict | None
    forecast: dict | None


def _hide(rows: list[dict], user: User, *names: str) -> list[dict]:
    return rows if "analytics:read" in permissions_of(user) else [r | dict.fromkeys(names) for r in rows]


def _filters(warehouse_id, category_id, product_id):
    return given((warehouse_id, lambda v: Warehouse.id == v), (category_id, lambda v: Category.id == v), (product_id, lambda v: Product.id == v))


class PolicyResult(BaseModel):
    name: Literal["yours", "supplysense"]
    demand: float                            # units
    supplied: float                          # share of the demand
    stock_value: float                       # average
    purchase_orders: float
    ordering: float | None                   # None: the cost of one order is not entered
    holding: float | None                    # None: a warehouse has no yearly holding cost
    missed_profit: float
    total: float | None


class PolicyReport(BaseModel):
    date_from: date
    date_to: date
    products: int                            # per warehouse
    left_out: int                            # too new, or no supplier with a known lead time
    runs: int
    cheaper_runs: int | None                 # in how many of them the second rule cost less
    results: list[PolicyResult]
    service_level: float
    review_days: int


@router.get("/performance/policy")
def policy_report(db: Db, order_below: Annotated[int, Query(ge=0, le=180)] = 7, fill_to: Annotated[int, Query(ge=1, le=365)] = 30,
                  check_every: Annotated[int, Query(ge=1, le=60)] = 7, days: Annotated[int, Query(ge=60, le=365)] = 180, warehouse_id: int | None = None,
                  user: User = require("analytics:read")) -> PolicyReport:
    """Two ways to order, tried on the same past demand. A simulation, not what happened."""
    if fill_to <= order_below:
        raise ApiError(422, "invalid_rule", "Fill up to more days than you order at.", fields={"fill_to": "Must be higher"})
    return PolicyReport(**policy.compare(db, user.company, order_below, fill_to, check_every, days, warehouse_id))


@router.get("/performance/stock")
def stock(db: Db, show: Literal["all", "dead", "excess", "low"] = "all", warehouse_id: int | None = None, category_id: int | None = None,
          product_id: int | None = None, limit: Annotated[int, Query(ge=1, le=5000)] = 500, user: User = require("inventory:read")) -> StockReport:
    rows = performance.stock(db, user.company, *_filters(warehouse_id, category_id, product_id))
    money = "analytics:read" in permissions_of(user)
    ages = [Ageing(label=label, units=sum(r[f"age{n}"] or 0 for r in rows), value=sum((r[f"age{n}"] or 0) * r["purchase_cost"] for r in rows) if money else None)
            for n, label in enumerate(("Up to 30 days", "31 to 60 days", "61 to 90 days", "Over 90 days"))]
    chosen = {"all": rows, "dead": [r for r in rows if r["dead"]], "excess": [r for r in rows if r["excess"] > 0],
              "low": [r for r in rows if r["days_left"] is not None and r["days_left"] < 14]}[show]
    chosen = sorted(chosen, key=(lambda r: r["days_left"]) if show == "low" else (lambda r: -r["excess_value"]) if show != "all" else (lambda r: -r["value"]))
    missing = [] if user.company.order_cost else ["the cost of placing one order, under Settings"]
    if db.scalar(select(func.count()).select_from(Warehouse).where(Warehouse.company_id == user.company_id, Warehouse.is_active, Warehouse.holding_rate_annual.is_(None))):
        missing.append("the yearly holding cost of each warehouse")
    return StockReport(rows=_hide(chosen[:limit], user, "value", "excess_value"), total=len(chosen), ageing=ages, eoq_missing=missing, dead=sum(r["dead"] for r in rows),
                       value=sum(r["value"] for r in rows) if money else None, excess_value=sum(r["excess_value"] for r in rows) if money else None)


@router.get("/performance/suppliers")
def suppliers(db: Db, user: User = require("purchasing:read")) -> list[SupplierRow]:
    return _hide(performance.suppliers(db, user.company), user, "bought")


@router.get("/performance/warehouses")
def warehouses(db: Db, user: User = require("inventory:read")) -> list[WarehouseRow]:
    return _hide(performance.warehouses(db, user.company), user, "value")


@router.get("/dashboard")
def dashboard(db: Db, date_from: date | None = None, date_to: date | None = None, warehouse_id: int | None = None, category_id: int | None = None,
              product_id: int | None = None, retailer_id: int | None = None, user: User = require("catalog:read")) -> Dashboard:
    company, may = user.company, permissions_of(user)
    date_to = date_to or today(company)
    date_from = date_from or date_to - timedelta(days=29)
    if warehouse_id:
        owned(db, Warehouse, user.company_id, warehouse_id, "warehouse_id")
    money, out = "analytics:read" in may, dict.fromkeys(Dashboard.model_fields)
    if "sales:read" in may:
        r = sales.analysis(db, "day", date_from, date_to, product_id, category_id, retailer_id, warehouse_id, user)
        t = r.totals
        out["sales"] = {"revenue": t.net_revenue, "orders": t.orders, "fill_rate": float(t.units_supplied / t.units_ordered) if t.units_ordered else None,
                        "last_day": performance.last_order_day(db, company), "days": [{"key": x.key, "label": x.label, "value": x.net_revenue} for x in r.rows]}
    if "inventory:read" in may:
        rows = performance.stock(db, company, *_filters(warehouse_id, category_id, product_id))
        value, year = sum(r["value"] for r in rows), sum(r["per_day"] * 365 * r["purchase_cost"] for r in rows)
        out["stock"] = {"products": len({r["product_id"] for r in rows}), "dead": sum(r["dead"] for r in rows), "value": value if money else None,
                        "excess_value": sum(r["excess_value"] for r in rows) if money else None, "turns": year / value if value and any(r["turns"] is not None for r in rows) else None}
    if "alerts:read" in may:
        found = db.execute(select(Alert.alert_type, Alert.severity, func.count()).where(Alert.company_id == company.id, Alert.status == "open")
                           .group_by(Alert.alert_type, Alert.severity)).all()
        out["alerts"] = {"checked_at": company.alerts_checked_at, "critical": sum(c for _, s, c in found if s == "critical"), "warning": sum(c for _, s, c in found if s == "warning"),
                         "stockout": sum(c for k, s, c in found if k == "stockout" and s != "info")}
    if "purchasing:read" in may:
        where = [PO.company_id == company.id, *given((warehouse_id, lambda v: PO.warehouse_id == v))]
        waiting = PO.status.in_(("placed", "partially_received"))
        pending, late, drafts = db.execute(select(func.count().filter(waiting), func.count().filter(waiting, PO.expected_date < today(company)),
                                                  func.count().filter(PO.status == "draft")).select_from(PO).where(*where)).one()
        judged = [s for s in performance.suppliers(db, company) if s["delay_rate"] is not None]
        orders = sum(s["completed"] + s["overdue"] for s in judged)
        out["purchasing"] = {"pending": pending, "late": late, "drafts": drafts, "on_time_rate": sum(s["on_time"] for s in judged) / orders if orders else None}
    if "logistics:read" in may:
        d = performance.deliveries(db, company, date_from, date_to, warehouse_id)
        out["deliveries"] = d | ({} if money or "logistics:write" in may else {"cost": None})
    if "forecasts:read" in may and (run := forecast_runs.latest(db, company.id, "day")):
        best = run.metrics["mean"][0]
        out["forecast"] = {"method": best["method"], "wape": best["check"]["wape"], "bias": best["check"]["bias"], "trained_until": run.trained_until}
    return Dashboard(**out)
