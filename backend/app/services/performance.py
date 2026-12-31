"""Figures about stock, suppliers, warehouses and deliveries. Every page, alert and answer uses these same queries.

A value that the data cannot support is None, never zero.
"""
import math
from datetime import date, timedelta

from sqlalchemy import Date, Float, and_, case, cast, func, literal, or_, select
from sqlalchemy.orm import Session

from ..models import (Batch, Category, Company, DeliveryOrder as D, DeliveryRoute as R, InventoryTransaction as T, Product as P,
                      PurchaseOrder as PO, PurchaseOrderItem as PI, SalesOrder as S, SalesOrderItem as I, Supplier, Vehicle, Warehouse as W,
                      WarehouseInventory as B)
from .stock import today

SALES_DAYS = 90
AGES = (30, 60, 90)


def _f(x):
    return func.coalesce(func.sum(x), 0).cast(Float)


def stock(db: Session, company: Company, *where) -> list[dict]:
    """One row per product and warehouse with stock: how long it lasts, how old it is, and the best order size.

    excess    units beyond 90 days of sales at the rate of the last 90 days
    dead      no sale in 90 days, although some of the stock has been there longer than that
    age       first in, first out: what is left is what came in last
    eoq       sqrt(2 * yearly units * cost of one order / yearly holding cost of one unit)
    """
    cid, day = company.id, today(company)
    since = day - timedelta(days=SALES_DAYS)
    sold = (select(S.warehouse_id, I.product_id, func.sum(I.qty_ordered).filter(S.order_date >= since).label("units"), func.max(S.order_date).label("last"))
            .join(I, I.order_id == S.id).where(S.company_id == cid, S.status.in_(("confirmed", "dispatched", "delivered")), S.order_date < day)
            .group_by(S.warehouse_id, I.product_id).subquery())
    held = (select(B.warehouse_id, B.product_id, func.sum(B.on_hand).label("on_hand"), func.sum(B.damaged).label("damaged"),
                   func.sum(case((Batch.expiry_date <= day, B.on_hand), else_=0)).label("expired"))
            .outerjoin(Batch, Batch.id == B.batch_id).where(B.company_id == cid).group_by(B.warehouse_id, B.product_id)
            .having(func.sum(B.on_hand) > 0).subquery())
    # newest arrivals first; an arrival still lies here as far as the later ones do not explain the stock
    came = select(T.warehouse_id, T.product_id, T.txn_date, T.quantity, (func.sum(T.quantity).over(
        partition_by=(T.warehouse_id, T.product_id), order_by=(T.txn_date.desc(), T.id.desc())) - T.quantity).label("later")).where(
        T.company_id == cid, T.quantity > 0).subquery()
    here = func.greatest(func.least(came.c.quantity, held.c.on_hand - came.c.later), 0)
    age = literal(day, Date) - came.c.txn_date
    ages = (select(held.c.warehouse_id, held.c.product_id, func.max(case((here > 0, age))).label("oldest"),
                   *[func.sum(case((and_(age > lo, *([age <= hi] if hi else [])), here), else_=0)).label(f"age{n}")
                     for n, (lo, hi) in enumerate(zip((-1, *AGES), (*AGES, None)))])
            .join(came, and_(came.c.warehouse_id == held.c.warehouse_id, came.c.product_id == held.c.product_id))
            .group_by(held.c.warehouse_id, held.c.product_id).subquery())
    same = lambda t: and_(t.c.warehouse_id == held.c.warehouse_id, t.c.product_id == held.c.product_id)  # noqa: E731
    first = select(func.min(S.order_date)).where(S.company_id == cid).scalar_subquery()
    rows = db.execute(select(held.c.warehouse_id, W.name.label("warehouse_name"), held.c.product_id, P.sku, P.name.label("product_name"), P.unit,
                             Category.name.label("category_name"), held.c.on_hand.cast(Float), held.c.damaged.cast(Float), held.c.expired.cast(Float),
                             P.purchase_cost.cast(Float), W.holding_rate_annual.cast(Float), func.coalesce(sold.c.units, 0).cast(Float).label("sold"),
                             sold.c.last.label("last_sale"), ages.c.oldest, *[ages.c[f"age{n}"].cast(Float) for n in range(4)], first.label("first"))
                      .select_from(held).join(W, W.id == held.c.warehouse_id).join(P, P.id == held.c.product_id).join(Category, Category.id == P.category_id)
                      .outerjoin(sold, same(sold)).outerjoin(ages, same(ages)).where(*where).order_by(W.name, P.name)).mappings().all()
    out = []
    for r in rows:
        r = dict(r)
        first_sale, rate = r.pop("first"), r.pop("holding_rate_annual")
        known = min(SALES_DAYS, (day - first_sale).days) if first_sale else 0          # a young company has fewer days to go by
        per_day = r["sold"] / known if known > 0 else 0.0
        old = known >= SALES_DAYS and (r["oldest"] or 0) > SALES_DAYS
        cost, year = r["purchase_cost"], per_day * 365
        r |= {"per_day": per_day, "days_left": r["on_hand"] / per_day if per_day else None, "dead": per_day == 0 and old,
              "excess": max(0.0, r["on_hand"] - per_day * SALES_DAYS) if per_day else 0.0, "value": r["on_hand"] * cost,
              "turns": year / r["on_hand"] if known >= 30 else None,
              "eoq": math.sqrt(2 * year * float(company.order_cost) / (rate * cost)) if company.order_cost and rate and cost and year else None}
        r["excess_value"] = (r["on_hand"] if r["dead"] else r["excess"]) * cost
        out.append(r)
    return out


def suppliers(db: Session, company: Company, since: date | None = None) -> list[dict]:
    """Judged by orders that arrived completely or are overdue. On time: complete by the expected date."""
    day = today(company)
    since = since or day - timedelta(days=365)
    done = and_(PO.status == "received", PO.received_date.is_not(None), PO.expected_date.is_not(None))
    overdue = and_(PO.status.in_(("placed", "partially_received")), PO.expected_date < day)
    lines = (select(PI.order_id, func.sum(PI.qty_ordered).label("ordered"), func.sum(PI.qty_received).label("good"), func.sum(PI.qty_damaged).label("damaged"),
                    func.sum((PI.qty_received + PI.qty_damaged) * PI.unit_cost).label("bought"))
             .where(PI.company_id == company.id).group_by(PI.order_id).subquery())
    n = lambda *w: func.count().filter(PO.id.is_not(None), *w)  # noqa: E731
    took = func.avg(PO.received_date - PO.order_date).filter(PO.status == "received").cast(Float)
    rows = db.execute(select(Supplier.id.label("supplier_id"), Supplier.name.label("supplier_name"), n().label("orders"), n(done).label("completed"),
                             n(done, PO.received_date <= PO.expected_date).label("on_time"), n(overdue).label("overdue"), took.label("days_taken"),
                             func.max(case((overdue, day - PO.expected_date), (done, PO.received_date - PO.expected_date))).label("worst_delay"),
                             _f(case((PO.status == "received", lines.c.ordered))).label("ordered"), _f(case((PO.status == "received", lines.c.good))).label("good"),
                             _f(lines.c.good + lines.c.damaged).label("arrived"), _f(lines.c.damaged).label("damaged"), _f(lines.c.bought).label("bought"))
                      .select_from(Supplier).outerjoin(PO, and_(PO.supplier_id == Supplier.id, PO.order_date >= since, PO.status.in_(("placed", "partially_received", "received"))))
                      .outerjoin(lines, lines.c.order_id == PO.id).where(Supplier.company_id == company.id, or_(Supplier.is_active, PO.id.is_not(None)))
                      .group_by(Supplier.id).order_by(Supplier.name, Supplier.id)).mappings()
    out = []
    for r in rows:
        r = dict(r)
        judged, ordered, arrived, good = r["completed"] + r["overdue"], r.pop("ordered"), r.pop("arrived"), r.pop("good")
        out.append(r | {"delay_rate": (judged - r["on_time"]) / judged if judged else None, "fill_rate": good / ordered if ordered else None,
                        "damage_rate": r.pop("damaged") / arrived if arrived else None, "worst_delay": max(0, r["worst_delay"]) if r["worst_delay"] is not None else None})
    return sorted(out, key=lambda r: (r["delay_rate"] is None, -(r["delay_rate"] or 0), r["supplier_name"]))


def warehouses(db: Session, company: Company) -> list[dict]:
    """Space, money in stock, and how much of the demand of the last 90 days was supplied."""
    cid, day = company.id, today(company)
    rows = {r["warehouse_id"]: dict(r) for r in db.execute(
        select(W.id.label("warehouse_id"), W.name.label("warehouse_name"), W.capacity_m3.cast(Float), _f((B.on_hand + B.damaged) * P.volume_m3).label("used_m3"),
               _f(B.on_hand * P.purchase_cost).label("value"), func.count(B.id).filter(P.volume_m3.is_(None), B.on_hand + B.damaged > 0).label("unmeasured"))
        .select_from(W).outerjoin(B, B.warehouse_id == W.id).outerjoin(P, P.id == B.product_id).where(W.company_id == cid, W.is_active)
        .group_by(W.id).order_by(W.name)).mappings()}
    sales = {w: v for w, *v in db.execute(
        select(S.warehouse_id, func.count(S.id.distinct()), _f(I.qty_ordered), _f(I.qty_fulfilled), _f(I.qty_fulfilled * P.purchase_cost), func.min(S.order_date))
        .join(I, I.order_id == S.id).join(P, P.id == I.product_id).where(S.company_id == cid, S.status.in_(("dispatched", "delivered")),
                                                                         S.order_date >= day - timedelta(days=SALES_DAYS)).group_by(S.warehouse_id))}
    for w, r in rows.items():
        orders, ordered, supplied, cost, first = sales.get(w, (0, 0.0, 0.0, 0.0, None))
        days = (day - first).days + 1 if first else 0
        r |= {"used": r["used_m3"] / r["capacity_m3"], "orders": orders, "fill_rate": supplied / ordered if ordered else None,
              "turns": cost * 365 / days / r["value"] if days >= 30 and r["value"] else None}
    return list(rows.values())


def deliveries(db: Session, company: Company, start: date, end: date, warehouse_id: int | None = None) -> dict:
    """Routes that were driven in a period."""
    where = [R.company_id == company.id, R.status.in_(("dispatched", "completed")), R.route_date.between(start, end)]
    if warehouse_id:
        where.append(R.warehouse_id == warehouse_id)
    full = func.greatest(R.load_kg / Vehicle.capacity_kg, R.load_m3 / Vehicle.capacity_m3)
    head = db.execute(select(func.count().label("routes"), _f(R.distance_km).label("km"), _f(R.total_cost).label("cost"),
                             func.avg(full).cast(Float).label("utilisation")).join(Vehicle, Vehicle.id == R.vehicle_id).where(*where)).mappings().one()
    stops = db.execute(select(func.count().filter(D.status == "delivered").label("delivered"), func.count().filter(D.status == "failed").label("failed"))
                       .join(R, R.id == D.route_id).where(*where, D.stop_sequence.is_not(None))).mappings().one()
    known = stops["delivered"] + stops["failed"]
    return dict(head) | dict(stops) | {"success_rate": stops["delivered"] / known if known else None}


def last_order_day(db: Session, company: Company) -> date | None:
    return db.scalar(select(cast(func.max(S.order_date), Date)).where(S.company_id == company.id, S.status.in_(("confirmed", "dispatched", "delivered"))))
