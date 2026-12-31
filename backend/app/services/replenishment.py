"""What to order, how much and from where, from the daily forecast, the stock and the suppliers' lead times.

You order once every `review` days, so today's order must last until the next one has arrived: lead time + review days.
    safety stock  = z * sqrt(days * demand variance + (demand per day * lead time deviation) ** 2)
    order level   = expected demand over those days + safety stock
    order up to   = order level + expected demand of another `review` days
The variance is that of past daily orders. The P10 to P90 band is not used: for slow products it is often zero, and on past
data it covered demand less often.

Limits, applied to the most urgent products first:
    spare stock   when it cannot cover every warehouse in need, it is shared so that all of them last equally long
    space         what is free now, less what is on its way, plus what will be sold before the goods arrive
    budget        for purchases before GST. What does not fit is reduced, or postponed and shown with the reason
A supplier's price is compared after its record: damaged goods make it dearer, and so do late orders (`late_weight`).
"""
import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from statistics import NormalDist
from types import SimpleNamespace

import numpy as np
from sqlalchemy import Float, case, func, insert, select, update
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import (Batch, Company, ForecastResult, Product, PurchaseOrder, PurchaseOrderItem, ReplenishmentRecommendation,
                      StockTransfer, StockTransferItem, Supplier, SupplierProduct, User, Warehouse, WarehouseInventory)
from . import forecast_runs, performance, purchasing, transfers
from .stock import today

VARIATION_DAYS = 84
JUDGED = 5                      # finished or overdue orders before a supplier's record counts
DEFAULTS = {"review_days": 7, "service_level": 0.95, "budget": None, "late_weight": 0.1}


@dataclass(frozen=True)
class Offer:
    supplier_id: int
    cost: float
    minimum: float
    lead: float
    lead_sd: float | None
    record: dict = field(default_factory=dict)      # what the choice was based on; contains no prices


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
    volume: float | None = None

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


def share(needs: list[tuple[float, float, int]], stock: float) -> list[int]:
    """Whole units for each (position, demand per day, wanted). Too little stock is shared so that all last equally long."""
    if sum(want for *_, want in needs) <= stock:
        return [want for *_, want in needs]
    parts = lambda days: [min(max(days * rate - have, 0), want) for have, rate, want in needs]  # noqa: E731
    low, high = 0.0, max(((have + want) / rate for have, rate, want in needs if rate), default=0.0)
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if sum(parts(mid)) <= stock else (low, mid)
    # less than a day's sales is not worth a transfer
    return [q if q >= max(1, rate) else 0 for q, (_, rate, _) in ((math.floor(q + 1e-6), need) for q, need in zip(parts(low), needs))]


def plan(items: list[Item], review: int, service: float, budget: float | None = None, space: dict[int, float] | None = None) -> list[dict]:
    """What to order now, the most urgent first. Spare stock elsewhere is used before anything is bought.

    space: free m3 per warehouse. A recommendation with `postponed` set does not fit into the space or the budget."""
    level = {(i.warehouse_id, i.product_id): levels(i, review, service) for i in items if i.offer}
    urgency = lambda i: (i.position / i.per_day if i.per_day else math.inf, i.warehouse_id, i.product_id)  # noqa: E731
    spare, needs = defaultdict(dict), defaultdict(list)
    for i in sorted((i for i in items if i.offer), key=urgency):
        lv = level[i.warehouse_id, i.product_id]
        if i.position >= lv.order_at or lv.up_to <= 0:
            # only what is really there can be sent, and the sender must stay at its own full level
            if (free := math.floor(min(i.available - i.leaving, i.position - lv.up_to))) > 0:
                spare[i.product_id][i.warehouse_id] = free
            continue
        want = round(lv.up_to - i.position, 6)          # 71.0000000001 must not become 72
        room = math.inf if i.max_stock is None else i.max_stock - i.position
        whole = math.floor(room) if want > room else math.ceil(want)
        if whole >= 1:
            needs[i.product_id].append((i, whole, ["limited_by_max_stock"] if want > room else [], room))
    moved = {}
    for p, rows in needs.items():
        if stock := sum(spare[p].values()):
            got = share([(i.position, i.per_day, whole) for i, whole, *_ in rows], stock)
            short = sum(got) < sum(whole for _, whole, *_ in rows)
            moved |= {(i.warehouse_id, p): (q, short and len(rows) > 1) for (i, *_), q in zip(rows, got) if q}

    by_place = defaultdict(list)
    for i in items:
        if i.volume and i.available > 0:
            by_place[i.warehouse_id].append(i)
    placed, sold = defaultdict(float), {}

    def fits(i: Item, days: int) -> float:
        """Units that find a place in `days` days."""
        if space is None or not i.volume:
            return math.inf
        if (key := (i.warehouse_id, days)) not in sold:
            sold[key] = sum(min(k.available, k.demand(days)) * k.volume for k in by_place[i.warehouse_id]) if days else 0.0
        return max(0, math.floor((space[i.warehouse_id] + sold[key] - placed[i.warehouse_id]) / i.volume + 1e-6))

    out = []
    for i, whole, notes, room in sorted((r for rows in needs.values() for r in rows), key=lambda r: urgency(r[0])):
        lv, o, key = level[i.warehouse_id, i.product_id], i.offer, (i.warehouse_id, i.product_id)

        def add(quantity, notes, postponed=None, **more):
            total = i.position + already + quantity
            if i.shelf_life and i.per_day and total / i.per_day > i.shelf_life:
                notes = [*notes, "may_expire"]
            if space is not None and not i.volume:
                notes = [*notes, "size_unknown"]
            if not postponed:
                placed[i.warehouse_id] += quantity * (i.volume or 0)
            out.append({"warehouse_id": i.warehouse_id, "product_id": i.product_id, "supplier_id": None, "from_warehouse_id": None,
                        "quantity": quantity, "lead": None, "postponed": postponed, **more, "explanation": {
                "available": round(i.available, 3), "incoming": round(i.incoming, 3), "leaving": round(i.leaving, 3),
                "per_day": round(i.per_day, 3), "days": lv.days, "expected_demand": round(i.demand(lv.days), 3),
                "safety_stock": round(lv.safety, 3), "order_level": round(lv.order_at, 3), "order_up_to": round(lv.up_to, 3),
                "days_left": round(max(i.position, 0) / i.per_day, 1) if i.per_day else None,
                "lead_time_days": o.lead, "review_days": review, "service_level": service, "notes": notes,
                "moved": already, "postponed": postponed, "supplier": o.record if "supplier_id" in more else None,
                # what is on the shelf runs out before a new order could arrive
                "urgent": i.available - i.leaving < i.demand(math.ceil(o.lead)) and i.position < i.demand(math.ceil(o.lead))}})

        already = 0
        send, scarce = moved.get(key, (0, False))
        while send:
            place = max(spare[i.product_id], key=lambda w: (spare[i.product_id][w], -w))
            free = fits(i, 0)
            quantity = min(send, spare[i.product_id][place], free)
            if quantity < 1:
                break
            more = (["shared_fairly"] if scarce else []) + (["limited_by_space"] if free < min(send, spare[i.product_id][place]) else [])
            add(quantity, notes + more, source="transfer", from_warehouse_id=place)
            spare[i.product_id][place] -= quantity
            already += quantity
            send = 0 if spare[i.product_id][place] else send - quantity
        if already and i.position + already >= lv.order_at or already >= whole:
            continue
        rest, notes = whole - already, list(notes)
        least = max(1, math.ceil(o.minimum))
        wanted = max(rest, least)
        if wanted > rest:
            notes.append("raised_to_minimum_order")
        if wanted > room - already:
            notes.append("above_max_stock")
        if o.lead_sd is None:
            notes.append("lead_time_variation_unknown")
        quantity, postponed = wanted, None
        for name, most in (("space", fits(i, math.ceil(o.lead))),
                           ("budget", math.inf if budget is None or not o.cost else math.floor(budget / o.cost + 1e-6))):
            if postponed or most >= quantity:
                continue
            if most >= least:
                quantity = most
                notes = [m for m in notes if m != "raised_to_minimum_order"] + [f"limited_by_{name}"]
            else:
                quantity, postponed = wanted, name
        if not postponed and budget is not None:
            budget -= quantity * o.cost
        add(quantity, notes, postponed, source="supplier", supplier_id=o.supplier_id, lead=o.lead, cost=quantity * o.cost)
    return out


def _sum(col):
    return func.sum(col).cast(Float)


def best_offers(db: Session, company: Company, late_weight: float) -> dict[int, Offer]:
    """The best active supplier with a known lead time, per product. An unknown lead time is not guessed.

    Compared is the cost of a usable unit, plus `late_weight` times the share of late orders. Fewer than JUDGED orders say
    nothing about a supplier, so then only the price counts."""
    P = SupplierProduct
    past = {r["supplier_id"]: r for r in performance.suppliers(db, company) if r["completed"] + r["overdue"] >= JUDGED}
    found = defaultdict(list)
    for p, s, name, c, m, lead, sd in db.execute(
            select(P.product_id, P.supplier_id, Supplier.name, P.unit_cost, P.min_order_qty, P.lead_time_mean_days, P.lead_time_std_days)
            .join(Supplier, Supplier.id == P.supplier_id)
            .where(P.company_id == company.id, P.is_active, Supplier.is_active, P.lead_time_mean_days.is_not(None))):
        r = past.get(s)
        late, damaged = (r["delay_rate"], r["damage_rate"] or 0.0) if r else (None, None)
        real = float(c) * (1 + late_weight * (late or 0)) / max(1 - (damaged or 0), 0.01)
        record = {"name": name, "orders": r["completed"] + r["overdue"] if r else None, "late": late and round(late, 4) if r else None,
                  "damaged": damaged and round(damaged, 4) if r else None}
        found[p].append(((real, float(lead), s), Offer(s, float(c), float(m), float(lead), None if sd is None else float(sd), record)))
    out = {}
    for p, rows in found.items():
        best = min(rows, key=lambda r: r[0])[1]
        cheap = min((o for _, o in rows), key=lambda o: o.cost)
        out[p] = replace(best, record=best.record | {"cheaper": cheap.record if cheap.cost < best.cost else None})
    return out


def settings_of(company: Company) -> dict:
    return DEFAULTS | {k: v for k, v in (company.replenishment or {}).items() if k in DEFAULTS}


def free_space(db: Session, company: Company) -> dict[int, float]:
    """m3 per active warehouse that neither stock nor goods on the way need. Goods of unknown size are not counted."""
    cid, PO, PI, T, TI, P = company.id, PurchaseOrder, PurchaseOrderItem, StockTransfer, StockTransferItem, Product
    free = {r["warehouse_id"]: r["capacity_m3"] - r["used_m3"] for r in performance.warehouses(db, company)}
    for stmt in (select(PO.warehouse_id, _sum(purchasing.open_quantity() * P.volume_m3)).join(PI, PI.order_id == PO.id).join(P, P.id == PI.product_id)
                 .where(PO.company_id == cid, PO.status.in_(("draft", "placed", "partially_received"))).group_by(PO.warehouse_id),
                 select(T.to_warehouse_id, _sum(TI.quantity * P.volume_m3)).join(TI, TI.transfer_id == T.id).join(P, P.id == TI.product_id)
                 .where(T.company_id == cid, T.status.in_(("draft", "in_transit"))).group_by(T.to_warehouse_id)):
        for w, m3 in db.execute(stmt):
            if w in free:
                free[w] -= m3 or 0.0
    return free


def gather(db: Session, company: Company, late_weight: float | None = None) -> tuple[int, list[Item]]:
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
    offers = best_offers(db, company, settings_of(company)["late_weight"] if late_weight is None else late_weight)
    limits = {p: rest for p, *rest in db.execute(
        select(Product.id, Product.min_stock.cast(Float), Product.max_stock.cast(Float), Product.shelf_life_days, Product.volume_m3.cast(Float))
        .where(Product.company_id == cid))}
    items = [Item(w, p, tuple(d), float(past[w, p].std()), available.get((w, p), 0.0),
                  bought.get((w, p), 0.0) + coming.get((w, p), 0.0), leaving.get((w, p), 0.0), offers.get(p), *limits[p])
             for (w, p), d in daily.items()]
    return run.id, items


def calculate(db: Session, user: User, review: int, service: float, budget: Decimal | None, late_weight: float) -> int:
    """Replaces the open recommendations. Returns how many can be ordered now."""
    R, cid, day = ReplenishmentRecommendation, user.company_id, today(user.company)
    # two calculations at the same time wait for each other
    company = db.scalar(select(Company).where(Company.id == cid).with_for_update().execution_options(populate_existing=True))
    run_id, items = gather(db, company, late_weight)
    db.execute(update(R).where(R.company_id == cid, R.status.in_(("open", "postponed"))).values(status="expired"))
    found = plan(items, review, service, None if budget is None else float(budget), free_space(db, company))
    rows = [{"company_id": cid, "forecast_run_id": run_id, "order_by": day, "status": "postponed" if r["postponed"] else "open",
             "expected_date": day + timedelta(days=math.ceil(r["lead"])) if r["lead"] is not None else None,
             "expected_cost": round(r["cost"], 2) if "cost" in r else None,
             **{k: r[k] for k in ("warehouse_id", "product_id", "source", "supplier_id", "from_warehouse_id", "quantity",
                                  "explanation")}} for r in found]
    if rows:
        db.execute(insert(R).returning(R.id), rows).all()
    company.replenishment = {"review_days": review, "service_level": service, "budget": None if budget is None else str(budget),
                             "late_weight": late_weight, "calculated_at": datetime.now(timezone.utc).isoformat()}
    db.flush()
    return sum(r["status"] == "open" for r in rows)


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
