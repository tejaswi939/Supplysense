"""Costs and profit. Only for roles with analytics:read.

  net revenue        supplied, after discount and returns, before GST; only sales whose goods cost is known
  - goods cost       purchase cost when the goods left. Good units that came back are not a cost, damaged ones are
  = gross profit
  - delivery cost    of each trip, shared among its stops by weight; every attempt counts, also a failed one
  - stock losses     damage, expiry and count corrections, by the day they were booked
  = profit           before rent, salaries and other overheads

The cost of placing orders and the profit missed because something was not in stock are shown beside it, not subtracted: the
first is mostly working time that is paid anyway, the second never happened.

Sales without a known cost are counted beside the profit, never inside it, unless the user asks for an estimate.
"""
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import Date, case, cast, func, literal_column, select

from ..core.errors import ApiError
from ..models import (Category, DeliveryItem, DeliveryOrder, DeliveryRoute, InventoryTransaction, Product, PurchaseOrder, Retailer, SalesOrder,
                      SalesOrderItem, SalesReturn, User, Warehouse, WarehouseInventory)
from ..services import orders
from ..services.stock import today
from .deps import Db, given, require

router = APIRouter(prefix="/profit", tags=["profit"])
ZERO = Decimal(0)
LIMIT = 200


class ProfitRow(BaseModel):
    key: str
    label: str
    orders: int = 0
    all_revenue: Decimal = ZERO              # net revenue of all sales
    revenue: Decimal = ZERO                  # the part with a known or estimated goods cost
    estimated_revenue: Decimal = ZERO        # the part of `revenue` whose cost is an estimate
    goods_cost: Decimal = ZERO
    gross_profit: Decimal = ZERO
    delivery_cost: Decimal = ZERO
    losses: Decimal | None = ZERO            # not known per retailer
    profit: Decimal = ZERO
    margin: float | None = None              # profit / revenue


class ProfitReport(BaseModel):
    date_from: date
    date_to: date
    totals: ProfitRow
    rows: list[ProfitRow]
    more: bool
    purchased: Decimal                       # goods received in the period, at what was paid. Not a cost until they are sold
    orders_placed: int | None                # purchase orders; not known per category, product or retailer
    ordering_cost: Decimal | None            # with the cost of one order from Settings
    missed_units: Decimal                    # ordered by retailers but not supplied
    missed_sales: Decimal                    # their value after discount, before GST
    missed_profit: Decimal                   # less the goods cost, today's where the cost of the sale is not known
    delivered_without_route: int             # orders in the period whose delivery cost is not known


def _delivery_shares(company_id: int):
    """(order, product, cost): the cost of a trip by the weight of its stops, and within a stop by the weight of the goods."""
    D, R, I, P = DeliveryOrder, DeliveryRoute, DeliveryItem, Product
    stop = (select(D.id, D.sales_order_id, (R.total_cost * D.weight_kg / func.nullif(func.sum(D.weight_kg).over(partition_by=R.id), 0)).label("cost"))
            .join(R, R.id == D.route_id)
            .where(R.company_id == company_id, R.status.in_(("dispatched", "completed")), D.stop_sequence.is_not(None),
                   D.status.in_(("dispatched", "delivered", "failed"))).subquery())
    weight = I.quantity * P.weight_kg        # a weight may have been removed since: then the lines share equally
    whole = func.count(P.weight_kg).over(partition_by=stop.c.id) == func.count().over(partition_by=stop.c.id)
    share = case((whole, weight / func.nullif(func.sum(weight).over(partition_by=stop.c.id), 0)),
                 else_=Decimal(1) / func.count().over(partition_by=stop.c.id))
    return (select(stop.c.sales_order_id, I.product_id, (stop.c.cost * share).label("cost"))
            .join(I, I.delivery_id == stop.c.id).join(P, P.id == I.product_id).subquery())


@router.get("")
def report(db: Db, group: Literal["day", "month", "product", "category", "retailer", "warehouse"] = "month", date_from: date | None = None,
           date_to: date | None = None, category_id: int | None = None, retailer_id: int | None = None, warehouse_id: int | None = None,
           product_id: int | None = None, estimate: bool = False, worst: bool = False,
           user: User = require("analytics:read")) -> ProfitReport:
    """Sales and deliveries by order date. `estimate`: use today's purchase cost where the cost of a past sale is not known."""
    date_to = date_to or today(user.company)
    date_from = date_from or date_to - timedelta(days=29)
    if date_from > date_to or (date_to - date_from).days > 1100:
        raise ApiError(422, "invalid_range", "The start date is after the end date." if date_from > date_to else "Choose at most three years.")
    S, I, T, company = SalesOrder, SalesOrderItem, InventoryTransaction, user.company_id
    of_product = given((product_id, lambda v: Product.id == v), (category_id, lambda v: Product.category_id == v),
                       (warehouse_id, lambda v: Warehouse.id == v))
    of_order = [S.company_id == company, S.order_date.between(date_from, date_to), *of_product, *given((retailer_id, lambda v: S.retailer_id == v))]

    def keyed(day, *sums):
        month = func.to_char(cast(day, Date), literal_column("'YYYY-MM'"))
        key, label = {"day": (day, day), "month": (month, month), "product": (Product.id, Product.name),
                      "category": (Category.id, Category.name), "retailer": (Retailer.id, Retailer.name),
                      "warehouse": (Warehouse.id, Warehouse.name)}[group]
        return select(key.label("k"), label.label("l"), *sums).group_by(key, label)

    rows: dict[str, ProfitRow] = {}

    def add(stmt):
        for r in db.execute(stmt).mappings():
            row = rows.setdefault(str(r["k"]), ProfitRow(key=str(r["k"]), label=str(r["l"])))
            for name in r.keys() - {"k", "l"}:
                setattr(row, name, r[name] or 0)

    def order_lines(stmt, product):
        return (stmt.join(Product, Product.id == product).join(Category, Category.id == Product.category_id)
                .join(Retailer, Retailer.id == S.retailer_id).join(Warehouse, Warehouse.id == S.warehouse_id).where(*of_order))

    back = (select(SalesReturn.order_item_id, func.sum(SalesReturn.quantity).label("qty"),
                   func.sum(SalesReturn.quantity).filter(SalesReturn.disposition == "restock").label("good"))
            .where(SalesReturn.company_id == company).group_by(SalesReturn.order_item_id).subquery())
    cost = func.coalesce(I.unit_cost, Product.purchase_cost) if estimate else I.unit_cost
    net = orders.NET - func.round(func.coalesce(back.c.qty, 0) * I.unit_price * (1 - I.discount_rate), 2)
    sold = S.status.in_(("dispatched", "delivered"))
    add(order_lines(keyed(S.order_date, func.count(S.id.distinct()).label("orders"), func.sum(net).label("all_revenue"),
                          func.sum(net).filter(cost.is_not(None)).label("revenue"),
                          func.sum(net).filter(cost.is_not(None), I.unit_cost.is_(None)).label("estimated_revenue"),
                          func.sum(cost * (I.qty_fulfilled - func.coalesce(back.c.good, 0))).label("goods_cost"))
                    .select_from(S).join(I, I.order_id == S.id).outerjoin(back, back.c.order_item_id == I.id), I.product_id).where(sold))
    trips = _delivery_shares(company)        # whatever became of the order later: the trip was paid for
    add(order_lines(keyed(S.order_date, func.sum(trips.c.cost).label("delivery_cost")).select_from(trips)
                    .join(S, S.id == trips.c.sales_order_id), trips.c.product_id))
    with_losses = group != "retailer" and retailer_id is None
    if with_losses:
        add(keyed(T.txn_date, func.sum(-T.quantity * func.coalesce(T.unit_cost, Product.purchase_cost)).label("losses"))
            .select_from(T).join(Product, Product.id == T.product_id).join(Category, Category.id == Product.category_id)
            .join(Warehouse, Warehouse.id == T.warehouse_id)
            .where(T.company_id == company, T.txn_type.in_(("DAMAGE", "EXPIRY", "ADJUSTMENT")), T.quantity != 0,
                   T.txn_date.between(date_from, date_to), *of_product))

    found = list(rows.values())
    names = ("all_revenue", "revenue", "estimated_revenue", "goods_cost", "delivery_cost", "losses")
    totals = ProfitRow(key="total", label="Total", **{n: sum((getattr(r, n) for r in found), ZERO) for n in names})
    S_only = order_lines(select(S.id).select_from(S).join(I, I.order_id == S.id), I.product_id).where(sold).distinct().subquery()
    carried = select(trips.c.sales_order_id)
    totals.orders, delivered_without_route = db.execute(
        select(func.count(), func.count().filter(S_only.c.id.not_in(carried))).select_from(S_only)).one()
    gap, price = I.qty_ordered - I.qty_fulfilled, I.unit_price * (1 - I.discount_rate)
    missed = db.execute(order_lines(select(*[func.round(func.coalesce(func.sum(x), 0), 2) for x in (
        gap, gap * price, gap * (price - func.coalesce(I.unit_cost, Product.purchase_cost)))]).select_from(S).join(I, I.order_id == S.id), I.product_id)
        .where(sold)).one()
    purchased = db.scalar(select(func.round(func.coalesce(func.sum(T.quantity * T.unit_cost), 0), 2)).join(Product, Product.id == T.product_id)
                          .join(Warehouse, Warehouse.id == T.warehouse_id)
                          .where(T.company_id == company, T.txn_type == "PURCHASE_RECEIPT", T.txn_date.between(date_from, date_to), *of_product))
    placed = None if product_id or category_id or retailer_id else db.scalar(select(func.count()).select_from(PurchaseOrder).where(
        PurchaseOrder.company_id == company, PurchaseOrder.status.in_(("placed", "partially_received", "received")),
        PurchaseOrder.order_date.between(date_from, date_to), *given((warehouse_id, lambda v: PurchaseOrder.warehouse_id == v))))
    each = user.company.order_cost
    for r in (*found, totals):
        for n in names:
            setattr(r, n, round(Decimal(getattr(r, n)), 2))
        r.gross_profit = r.revenue - r.goods_cost
        r.profit = r.gross_profit - r.delivery_cost - r.losses
        r.margin = float(r.profit / r.revenue) if r.revenue > 0 else None
        if not with_losses:
            r.losses = None
    if group == "day":
        found = [rows.get(d) or ProfitRow(key=d, label=d, losses=ZERO if with_losses else None)
                 for d in (str(date_from + timedelta(days=n)) for n in range((date_to - date_from).days + 1))]
    elif group == "month":
        found.sort(key=lambda r: r.key)
    else:
        found.sort(key=lambda r: (r.profit if worst else -r.profit, -r.all_revenue, r.label))
    cut = found if group in ("day", "month") else found[:LIMIT]
    return ProfitReport(date_from=date_from, date_to=date_to, totals=totals, rows=cut, more=len(cut) < len(found),
                        purchased=purchased, orders_placed=placed, ordering_cost=None if placed is None or each is None else placed * each,
                        missed_units=missed[0], missed_sales=missed[1], missed_profit=missed[2], delivered_without_route=delivered_without_route)


class StockValue(BaseModel):
    warehouse_id: int
    warehouse_name: str
    value: Decimal                           # sellable stock at today's purchase cost
    damaged_value: Decimal
    holding_rate_annual: Decimal | None
    holding_month: Decimal | None            # cost of keeping this stock for a month; not known without a rate


@router.get("/stock")
def stock_value(db: Db, user: User = require("analytics:read")) -> list[StockValue]:
    B, W = WarehouseInventory, Warehouse
    value, damaged = (func.round(func.coalesce(func.sum(c * Product.purchase_cost), 0), 2) for c in (B.on_hand, B.damaged))
    rows = db.execute(select(W.id, W.name, W.holding_rate_annual, value, damaged).select_from(W).outerjoin(B, B.warehouse_id == W.id)
                      .outerjoin(Product, Product.id == B.product_id).where(W.company_id == user.company_id, W.is_active)
                      .group_by(W.id).order_by(W.name)).all()
    return [StockValue(warehouse_id=i, warehouse_name=name, value=v, damaged_value=d, holding_rate_annual=rate,
                       holding_month=None if rate is None else round((v + d) * rate / 12, 2)) for i, name, rate, v, d in rows]


class CostCheck(BaseModel):
    product_id: int
    sku: str
    product_name: str
    recorded: Decimal
    last_paid: Decimal
    last_date: date


@router.get("/cost-check")
def cost_check(db: Db, user: User = require("analytics:read")) -> list[CostCheck]:
    """Products last bought at another cost than the recorded one, which is what goods cost is calculated with."""
    T = InventoryTransaction
    last = (select(T.product_id, T.unit_cost, T.txn_date).where(T.company_id == user.company_id, T.txn_type == "PURCHASE_RECEIPT", T.unit_cost.is_not(None))
            .distinct(T.product_id).order_by(T.product_id, T.id.desc()).subquery())
    gap = func.abs(last.c.unit_cost - Product.purchase_cost)
    rows = db.execute(select(Product.id, Product.sku, Product.name, Product.purchase_cost, last.c.unit_cost, last.c.txn_date)
                      .join(last, last.c.product_id == Product.id).where(gap > 0, Product.is_active)
                      .order_by((gap / func.nullif(Product.purchase_cost, 0)).desc().nulls_first(), Product.id).limit(LIMIT)).all()
    return [CostCheck(product_id=i, sku=sku, product_name=name, recorded=a, last_paid=b, last_date=d) for i, sku, name, a, b, d in rows]
