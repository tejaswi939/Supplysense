"""Finds risks in the current data. Each risk is one alert, however often it is found; it closes itself once it is gone.

An alert never contains money, because not every role that sees alerts may see costs.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import mean, stdev

from sqlalchemy import Float, func, select, update
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import (Alert, Batch, Company, DeliveryRoute, InventoryTransaction, Product, PurchaseOrder, PurchaseOrderItem, Supplier, Warehouse,
                      WarehouseInventory)
from . import delivery, forecast_runs, performance, purchasing, replenishment
from .stock import today

EXPIRY_DAYS = 30
OVERSTOCK_DAYS = 180                    # stock for longer than this
WEEKS = 8                               # normal weeks that the last one is compared with
FULL = 0.9
RANK = {"info": 0, "warning": 1, "critical": 2}


@dataclass(frozen=True)
class Risk:
    kind: str
    key: str
    severity: str
    title: str
    action: str
    details: dict = field(default_factory=dict)


def n(x) -> str:
    return f"{float(x):,.3f}".rstrip("0").rstrip(".")


def _stock_out(db: Session, company: Company, skipped: dict) -> list[Risk]:
    try:
        _, items = replenishment.gather(db, company)
    except ApiError as e:
        skipped["stockout"] = e.detail
        return []
    names = _names(db, company)
    out = []
    for i in items:
        if i.per_day <= 0:
            continue
        lead = i.offer.lead if i.offer else 7
        left, gone = i.available / i.per_day, i.available <= 0
        if not gone and i.available >= i.demand(max(1, round(lead))):
            continue
        covered = i.position >= i.demand(max(1, round(lead)))
        w, p = names[0][i.warehouse_id], names[1][i.product_id]
        title = f"{p} is out of stock in {w}" if gone else f"{p} in {w} lasts {n(round(left, 1))} days"
        out.append(Risk("stockout", f"stockout:{i.warehouse_id}:{i.product_id}", "info" if covered else "critical" if gone or left < 3 else "warning", title,
                        "Enough is on order. Check that it arrives in time." if covered else "Order it or move stock from another warehouse. See Replenishment.",
                        {"path": f"/inventory?q={_sku(names, i.product_id)}", "available": round(i.available, 3), "per_day": round(i.per_day, 3), "incoming": round(i.incoming, 3)}))
    return out


def _names(db: Session, company: Company) -> tuple[dict, dict, dict]:
    products = db.execute(select(Product.id, Product.name, Product.sku).where(Product.company_id == company.id)).all()
    return (dict(db.execute(select(Warehouse.id, Warehouse.name).where(Warehouse.company_id == company.id)).all()),
            {i: name for i, name, _ in products}, {i: sku for i, _, sku in products})


def _sku(names, product_id: int) -> str:
    from urllib.parse import quote
    return quote(names[2][product_id])


def unusual(weeks: list[float], last: float) -> str | None:
    """Compare a week with the ones before. Three standard deviations, and at least half as much again (or half as little)."""
    normal, spread = mean(weeks), stdev(weeks)
    if last > normal + 3 * spread and last > 1.5 * normal and last - normal >= 5:
        return "spike"
    if last < normal - 3 * spread and last < 0.5 * normal and normal >= 5:
        return "drop"
    return None


def _demand(db: Session, company: Company, skipped: dict) -> list[Risk]:
    day, last = today(company), performance.last_order_day(db, company)
    span = forecast_runs.span(db, company, "day")
    if span is None or span.periods("day") < 7 * (WEEKS + 1):
        skipped["demand"] = f"Needs {WEEKS + 1} weeks of sales."
        return []
    if last < day - timedelta(days=7):
        skipped["demand"] = f"No orders since {last:%d %b %Y}. Enter or import the latest sales."
        return []
    first = span.end - timedelta(days=7 * (WEEKS + 1))
    sums = defaultdict(lambda: [0.0] * (WEEKS + 1))
    for w, p, d, ordered, _ in forecast_runs.demand(db, company.id, "day", first, span.end):
        sums[w, p][(d - first).days // 7] += ordered
    names, out = _names(db, company), []
    for (w, p), weeks in sums.items():
        if what := unusual(weeks[:-1], weeks[-1]):
            normal, spike = mean(weeks[:-1]), what == "spike"
            out.append(Risk(f"demand_{what}", f"{what}:{w}:{p}", "warning", f"Demand for {names[1][p]} in {names[0][w]} {'jumped' if spike else 'fell'}: "
                            f"{n(weeks[-1])} units in a week, normally {n(round(normal, 1))}",
                            "Check the reason and the stock. Update the forecast if it will last." if spike else "Ask the retailers for the reason. Hold back new orders if it lasts.",
                            {"path": "/forecast", "last_week": weeks[-1], "normal_week": round(normal, 1)}))
    return out


def _stock_levels(db: Session, company: Company) -> list[Risk]:
    out = []
    for r in performance.stock(db, company):
        where = f"{r['product_name']} in {r['warehouse_name']}"
        path = {"path": "/reports", "on_hand": r["on_hand"]}
        if r["dead"]:
            out.append(Risk("dead_stock", f"dead:{r['warehouse_id']}:{r['product_id']}", "warning", f"{where}: {n(r['on_hand'])} units without a sale in {performance.SALES_DAYS} days",
                            "Offer a discount, move it to another warehouse or return it to the supplier.", path))
        elif r["days_left"] and r["days_left"] > OVERSTOCK_DAYS:
            out.append(Risk("overstock", f"over:{r['warehouse_id']}:{r['product_id']}", "info", f"{where} lasts {round(r['days_left'])} days",
                            "Stop ordering it and consider moving some to another warehouse.", path | {"days_left": round(r["days_left"], 1)}))
    return out


def _expiry(db: Session, company: Company) -> list[Risk]:
    day, B = today(company), WarehouseInventory
    rows = db.execute(select(B.id, Product.name, Product.sku, Warehouse.name, Batch.code, Batch.expiry_date, B.on_hand).join(Batch, Batch.id == B.batch_id)
                      .join(Product, Product.id == B.product_id).join(Warehouse, Warehouse.id == B.warehouse_id)
                      .where(B.company_id == company.id, B.on_hand > 0, Batch.expiry_date <= day + timedelta(days=EXPIRY_DAYS)))
    out = []
    for i, name, sku, place, code, expiry, units in rows:
        left = (expiry - day).days
        out.append(Risk("expiry", f"expiry:{i}", "critical" if left <= 7 else "warning",
                        f"{n(units)} units of {name}, batch {code}, in {place} " + ("have expired" if left <= 0 else f"expire on {expiry:%d %b %Y}"),
                        "Take them out of stock as expired, under Inventory." if left <= 0 else "Sell them first, at a discount if needed.",
                        {"path": f"/inventory?q={sku}", "days": left}))
    return out


def _suppliers(db: Session, company: Company) -> list[Risk]:
    day, PO = today(company), PurchaseOrder
    rows = db.execute(select(PO.id, PO.number, Supplier.name, PO.expected_date).join(Supplier, Supplier.id == PO.supplier_id)
                      .where(PO.company_id == company.id, PO.status.in_(("placed", "partially_received")), PO.expected_date < day))
    return [Risk("supplier_delay", f"po:{i}", "critical" if (day - due).days > 7 else "warning", f"{number} from {name} is {(day - due).days} days late",
                 "Call the supplier. Receive what has arrived, or close the order and buy elsewhere.", {"path": f"/purchase-orders/{i}", "days": (day - due).days})
            for i, number, name, due in rows]


def _space(db: Session, company: Company) -> list[Risk]:
    PO, PI = PurchaseOrder, PurchaseOrderItem
    coming = dict(db.execute(select(PO.warehouse_id, func.sum(purchasing.open_quantity() * Product.volume_m3).cast(Float)).join(PI, PI.order_id == PO.id)
                             .join(Product, Product.id == PI.product_id).where(PO.company_id == company.id, PO.status.in_(("placed", "partially_received")))
                             .group_by(PO.warehouse_id)).all())
    out = []
    for r in performance.warehouses(db, company):
        after = (r["used_m3"] + (coming.get(r["warehouse_id"]) or 0)) / r["capacity_m3"]
        if r["used"] >= FULL or after > 1:
            out.append(Risk("space", f"space:{r['warehouse_id']}", "critical" if r["used"] >= 1 else "warning",
                            f"{r['warehouse_name']} is {r['used']:.0%} full" + (f", and {after:.0%} with the goods on order" if after > r["used"] + 0.005 else ""),
                            "Move stock to another warehouse, or delay deliveries that do not fit.", {"path": "/warehouses", "used": round(r["used"], 3)}))
    return out


def _movements(db: Session, company: Company) -> list[Risk]:
    """A write-off or correction of a fifth of a product's stock or more, in the last week."""
    T, B, day = InventoryTransaction, WarehouseInventory, today(company)
    now = select(func.coalesce(func.sum(B.on_hand), 0)).where(B.warehouse_id == T.warehouse_id, B.product_id == T.product_id).correlate(T).scalar_subquery()
    L = InventoryTransaction.__table__.alias("l")
    later = select(func.coalesce(func.sum(L.c.quantity), 0)).where(L.c.company_id == T.company_id, L.c.warehouse_id == T.warehouse_id, L.c.product_id == T.product_id,
                                                                  L.c.id >= T.id).correlate(T).scalar_subquery()
    before = now - later
    rows = db.execute(select(T.id, T.txn_type, T.quantity, T.txn_date, Product.name, Product.sku, Warehouse.name, before.label("before"))
                      .join(Product, Product.id == T.product_id).join(Warehouse, Warehouse.id == T.warehouse_id)
                      .where(T.company_id == company.id, T.txn_type.in_(("ADJUSTMENT", "DAMAGE")), T.txn_date > day - timedelta(days=7),
                             func.abs(T.quantity) >= 5, func.abs(T.quantity) >= 0.2 * before))
    what = {"ADJUSTMENT": "Correction", "DAMAGE": "Damage"}
    return [Risk("movement", f"move:{i}", "warning", f"{what[kind]} of {n(q)} units of {name} in {place} on {d:%d %b %Y}; there were {n(had)}",
                 "Check who recorded it and why, and count the stock again.", {"path": f"/inventory?q={sku}"}) for i, kind, q, d, name, sku, place, had in rows]


def _routes(db: Session, company: Company) -> list[Risk]:
    day, now, out = today(company), datetime.now(timezone.utc), []
    for r in db.scalars(select(DeliveryRoute).where(DeliveryRoute.company_id == company.id, DeliveryRoute.status.in_(("planned", "dispatched")))
                        .order_by(DeliveryRoute.id).execution_options(populate_existing=True)).all():
        path = {"path": f"/routes/{r.id}"}
        if r.status == "dispatched":
            if (late := now - r.return_at) > timedelta(hours=1):
                out.append(Risk("delivery_delay", f"route:{r.id}", "critical" if late > timedelta(hours=12) else "warning", f"Route {r.number} should have been back at its planned time",
                                "Call the driver, then record the result of each stop.", path))
            continue
        if r.route_date < day:
            out.append(Risk("delivery_delay", f"route:{r.id}", "warning", f"Route {r.number}, planned for {r.route_date:%d %b %Y}, was never sent", "Send it, or cancel it and plan the orders again.", path))
        kg, m3, v = delivery.load_now(db, r)
        if kg > v.capacity_kg or m3 > v.capacity_m3:
            out.append(Risk("overload", f"load:{r.id}", "critical", f"Vehicle {v.code} is overloaded on route {r.number}: {n(round(kg, 1))} of {n(v.capacity_kg)} kg, {n(round(m3, 2))} of {n(v.capacity_m3)} m³",
                            "Take an order off the route. It cannot be sent like this.", path))
    return out


def find(db: Session, company: Company) -> tuple[list[Risk], dict]:
    """(risks, {check that was not possible: why})"""
    skipped: dict[str, str] = {}
    risks = [*_stock_out(db, company, skipped), *_demand(db, company, skipped), *_stock_levels(db, company), *_expiry(db, company), *_suppliers(db, company),
             *_space(db, company), *_movements(db, company), *_routes(db, company)]
    return risks, skipped


def check(db: Session, company_id: int) -> dict:
    """Compare what is found now with the alerts that are still open."""
    company = db.scalar(select(Company).where(Company.id == company_id).with_for_update().execution_options(populate_existing=True))
    risks, skipped = find(db, company)
    now = datetime.now(timezone.utc)
    old = {a.dedupe_key: a for a in db.scalars(select(Alert).where(Alert.company_id == company_id, Alert.status != "resolved").execution_options(populate_existing=True))}
    new = 0
    for r in risks:
        a = old.pop(r.key, None)
        values = {"severity": r.severity, "title": r.title[:200], "recommended_action": r.action, "details": r.details}
        if a is None:
            db.add(Alert(company_id=company_id, alert_type=r.kind, dedupe_key=r.key, **values))
            new += 1
            continue
        if a.status == "acknowledged" and RANK[r.severity] > RANK[a.severity]:
            a.status = "open"                   # it got worse since somebody took note of it
        for k, v in values.items():
            if getattr(a, k) != v:
                setattr(a, k, v)
    unknown = {"stockout": ("stockout",), "demand": ("demand_spike", "demand_drop")}
    keep = {kind for name in skipped for kind in unknown[name]}
    gone = [a.id for a in old.values() if a.alert_type not in keep]         # a check that did not run proves nothing
    db.execute(update(Alert).where(Alert.id.in_(gone)).values(status="resolved", resolved_at=now).execution_options(synchronize_session=False))
    company.alerts_checked_at = now
    db.flush()
    return {"new": new, "resolved": len(gone), "skipped": skipped}
