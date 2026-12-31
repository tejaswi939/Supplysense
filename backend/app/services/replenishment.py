"""What to order, how much and from where, from the daily forecast, the stock and the suppliers' lead times.

You order once every `review` days, so today's order must last until the next one has arrived: lead time + review days.
    safety stock  = z * sqrt(days * demand variance + (demand per day * lead time deviation) ** 2)
    order level   = expected demand over those days + safety stock
    order up to   = order level + expected demand of another `review` days
The variance is that of past daily orders. The P10 to P90 band is not used: for slow products it is often zero, and on past
data it covered demand less often.
"""
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import NormalDist
from types import SimpleNamespace

import numpy as np
from sqlalchemy import Float, case, func, insert, select, update
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import (Batch, Company, ForecastResult, Product, PurchaseOrder, PurchaseOrderItem, ReplenishmentRecommendation,
                      StockTransfer, StockTransferItem, Supplier, SupplierProduct, User, Warehouse, WarehouseInventory)
from . import forecast_runs, purchasing, transfers
from .stock import today

VARIATION_DAYS = 84


@dataclass(frozen=True)
class Offer:
    supplier_id: int
    cost: float
    minimum: float
    lead: float
    lead_sd: float | None


@dataclass(frozen=True)
class Item:
    warehouse_id: int
    product_id: int
    daily: tuple[float, ...]        # expected demand from today on
    sigma: float                    # standard deviation of daily demand
    available: float                # unreserved and not expired
    incoming: float                 # on open purchase orders and transfers, drafts included
    leaving: float                  # on draft transfers to other warehouses
    offer: Offer | None
    min_stock: float | None = None
    max_stock: float | None = None
    shelf_life: int | None = None

    @property
    def position(self) -> float:
        return self.available + self.incoming - self.leaving

    @property
    def per_day(self) -> float:
        return sum(self.daily) / len(self.daily)

    def demand(self, days: int) -> float:
        """Beyond the forecast the average day is repeated."""
        return sum(self.daily[:days]) + max(0, days - len(self.daily)) * self.per_day


@dataclass(frozen=True)
class Levels:
    days: int
    safety: float
    order_at: float
    up_to: float


def levels(item: Item, review: int, service: float) -> Levels:
    o = item.offer
    days = math.ceil(o.lead) + review
    spread = math.sqrt(days * item.sigma ** 2 + (item.per_day * (o.lead_sd or 0)) ** 2)
    safety = max(NormalDist().inv_cdf(service) * spread, item.min_stock or 0)
    at = item.demand(days) + safety
    return Levels(days, safety, at, at + item.demand(days + review) - item.demand(days))


def plan(items: list[Item], review: int, service: float) -> list[dict]:
    """One recommendation per product and warehouse that is below its order level. Spare stock elsewhere is used first."""
    level = {(i.warehouse_id, i.product_id): levels(i, review, service) for i in items if i.offer}
    spare = defaultdict(dict)
    for i in items:
        if lv := level.get((i.warehouse_id, i.product_id)):
            # only what is really there can be sent, and the sender must stay at its own full level
            spare[i.product_id][i.warehouse_id] = math.floor(min(i.available - i.leaving, i.position - lv.up_to))
    out = []
    urgency = lambda i: i.position / i.per_day if i.per_day else math.inf  # noqa: E731
    for i in sorted((i for i in items if i.offer), key=lambda i: (urgency(i), i.warehouse_id, i.product_id)):
        lv, o, notes = level[i.warehouse_id, i.product_id], i.offer, []
        if i.position >= lv.order_at or lv.up_to <= 0:
            continue
        want = round(lv.up_to - i.position, 6)          # 71.0000000001 must not become 72
        room = math.inf if i.max_stock is None else i.max_stock - i.position
        if want > room:
            want = room
            notes.append("limited_by_max_stock")
        if want <= 0:
            continue
        whole = math.floor(want) if room <= want else math.ceil(want)
        if whole < 1:
            continue
        found = max(((free, w) for w, free in spare[i.product_id].items() if w != i.warehouse_id), default=(0, 0))
        base = {"warehouse_id": i.warehouse_id, "product_id": i.product_id, "supplier_id": None, "from_warehouse_id": None}
        if found[0] >= whole:
            spare[i.product_id][found[1]] -= whole
            rec = base | {"source": "transfer", "from_warehouse_id": found[1], "quantity": whole, "lead": None}
        else:
            quantity = max(whole, math.ceil(o.minimum))
            if quantity > whole:
                notes.append("raised_to_minimum_order")
            if quantity > room:
                notes.append("above_max_stock")
            rec = base | {"source": "supplier", "supplier_id": o.supplier_id, "quantity": quantity, "lead": o.lead,
                          "cost": quantity * o.cost}
            if o.lead_sd is None:
                notes.append("lead_time_variation_unknown")
        if i.shelf_life and i.per_day and (i.position + rec["quantity"]) / i.per_day > i.shelf_life:
            notes.append("may_expire")
        rec["explanation"] = {
            "available": round(i.available, 3), "incoming": round(i.incoming, 3), "leaving": round(i.leaving, 3),
            "per_day": round(i.per_day, 3), "days": lv.days, "expected_demand": round(i.demand(lv.days), 3),
            "safety_stock": round(lv.safety, 3), "order_level": round(lv.order_at, 3), "order_up_to": round(lv.up_to, 3),
            "days_left": round(max(i.position, 0) / i.per_day, 1) if i.per_day else None,
            "lead_time_days": o.lead, "review_days": review, "service_level": service, "notes": notes,
            # what is on the shelf runs out before a new order could arrive
            "urgent": i.available - i.leaving < i.demand(math.ceil(o.lead)) and i.position < i.demand(math.ceil(o.lead))}
        out.append(rec)
    return out


def _sum(col):
    return func.sum(col).cast(Float)


def best_offers(db: Session, company_id: int) -> dict[int, Offer]:
    """The cheapest active supplier with a known lead time, per product. An unknown lead time is not guessed."""
    P = SupplierProduct
    rows = db.execute(select(P.product_id, P.supplier_id, P.unit_cost, P.min_order_qty, P.lead_time_mean_days, P.lead_time_std_days)
                      .join(Supplier, Supplier.id == P.supplier_id)
                      .where(P.company_id == company_id, P.is_active, Supplier.is_active, P.lead_time_mean_days.is_not(None))
                      .order_by(P.product_id, P.unit_cost.desc(), P.lead_time_mean_days.desc(), P.id.desc()))
    return {p: Offer(s, float(c), float(m), float(lead), None if sd is None else float(sd)) for p, s, c, m, lead, sd in rows}


def gather(db: Session, company: Company) -> tuple[int, list[Item]]:
    """(forecast run, everything it covers)"""
    cid, day = company.id, today(company)
    run = forecast_runs.latest(db, cid, "day")
    if run is None:
        raise ApiError(409, "no_forecast", "Make a daily demand forecast first.")
    if run.trained_until + timedelta(days=run.horizon) < day + timedelta(days=6):
        raise ApiError(409, "forecast_too_old", "The daily forecast is too old. Update it first.")
    F, W, PO, PI, T, TI = (ForecastResult, WarehouseInventory, PurchaseOrder, PurchaseOrderItem, StockTransfer, StockTransferItem)
    daily = defaultdict(list)
    for w, p, m in db.execute(select(F.warehouse_id, F.product_id, F.mean.cast(Float)).join(Product, Product.id == F.product_id)
                              .join(Warehouse, Warehouse.id == F.warehouse_id)
                              .where(F.company_id == cid, F.run_id == run.id, F.forecast_date >= day, Product.is_active,
                                     Warehouse.is_active).order_by(F.forecast_date)):
        daily[w, p].append(m)
    end = run.trained_until + timedelta(days=1)
    start = max(end - timedelta(days=VARIATION_DAYS), date.fromisoformat(run.metrics["history_from"]))
    past = defaultdict(lambda: np.zeros((end - start).days))
    for w, p, d, ordered, _ in forecast_runs.demand(db, cid, "day", start, end):
        past[w, p][(d - start).days] = ordered

    def totals(col, w, p, *where, joins):
        stmt = select(w, p, _sum(col))
        for target, on in joins:
            stmt = stmt.outerjoin(target, on)
        return {(a, b): q or 0.0 for a, b, q in db.execute(stmt.where(*where).group_by(w, p))}

    available = totals(case((Batch.expiry_date <= day, 0), else_=W.on_hand - W.reserved), W.warehouse_id, W.product_id,
                       W.company_id == cid, joins=[(Batch, Batch.id == W.batch_id)])
    bought = totals(purchasing.open_quantity(), PO.warehouse_id, PI.product_id, PI.company_id == cid,
                    PO.status.in_(("draft", "placed", "partially_received")), joins=[(PO, PO.id == PI.order_id)])
    link = [(T, T.id == TI.transfer_id)]
    coming = totals(TI.quantity, T.to_warehouse_id, TI.product_id, TI.company_id == cid, T.status.in_(("draft", "in_transit")), joins=link)
    leaving = totals(TI.quantity, T.from_warehouse_id, TI.product_id, TI.company_id == cid, T.status == "draft", joins=link)
    offers = best_offers(db, cid)
    limits = {p: (lo, hi, life) for p, lo, hi, life in db.execute(
        select(Product.id, Product.min_stock.cast(Float), Product.max_stock.cast(Float), Product.shelf_life_days)
        .where(Product.company_id == cid))}
    items = [Item(w, p, tuple(d), float(past[w, p].std()), available.get((w, p), 0.0),
                  bought.get((w, p), 0.0) + coming.get((w, p), 0.0), leaving.get((w, p), 0.0), offers.get(p), *limits[p])
             for (w, p), d in daily.items()]
    return run.id, items


def calculate(db: Session, user: User, review: int, service: float) -> int:
    """Replaces the open recommendations."""
    R, cid, day = ReplenishmentRecommendation, user.company_id, today(user.company)
    db.scalar(select(Company.id).where(Company.id == cid).with_for_update())        # two calculations at the same time
    run_id, items = gather(db, user.company)
    db.execute(update(R).where(R.company_id == cid, R.status == "open").values(status="expired"))
    rows = [{"company_id": cid, "forecast_run_id": run_id, "order_by": day,
             "expected_date": day + timedelta(days=math.ceil(r["lead"])) if r["lead"] is not None else None,
             "expected_cost": round(r["cost"], 2) if "cost" in r else None,
             **{k: r[k] for k in ("warehouse_id", "product_id", "source", "supplier_id", "from_warehouse_id", "quantity",
                                  "explanation")}} for r in plan(items, review, service)]
    if rows:
        db.execute(insert(R).returning(R.id), rows).all()
    return len(rows)


def _open(db: Session, user: User, ids: list[int]) -> list[ReplenishmentRecommendation]:
    R = ReplenishmentRecommendation
    rows = list(db.scalars(select(R).where(R.company_id == user.company_id, R.id.in_(ids)).order_by(R.id).with_for_update()
                           .execution_options(populate_existing=True)))
    if len(rows) != len(set(ids)) or any(r.status != "open" for r in rows):
        raise ApiError(409, "changed", "The recommendations have changed. Reload the page.")
    return rows


def accept(db: Session, user: User, ids: list[int]) -> tuple[list[PurchaseOrder], list[StockTransfer]]:
    """Draft documents: one per supplier and warehouse, and one per pair of warehouses. Nothing is ordered yet."""
    rows = _open(db, user, ids)
    buy, move = defaultdict(list), defaultdict(list)
    for r in rows:
        line = SimpleNamespace(product_id=r.product_id, quantity=r.quantity, unit_cost=None)
        if r.source == "supplier":
            buy[r.supplier_id, r.warehouse_id].append(line)
        else:
            move[r.from_warehouse_id, r.warehouse_id].append(line)
        r.status = "accepted"
    bought = [purchasing.save(db, user, None, supplier_id=s, warehouse_id=w, expected_date=None, items=lines)
              for (s, w), lines in buy.items()]
    moved = [transfers.save(db, user, None, from_warehouse_id=a, to_warehouse_id=b, items=lines) for (a, b), lines in move.items()]
    db.flush()
    return bought, moved


def reject(db: Session, user: User, ids: list[int]) -> None:
    for r in _open(db, user, ids):
        r.status = "rejected"
    db.flush()
