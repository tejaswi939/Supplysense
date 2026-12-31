from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, literal_column, or_, select, true

from ..core.errors import ApiError
from ..models import (Batch, Category, DeliveryOrder, DeliveryRoute, Product, Retailer, SalesOrder, SalesOrderAllocation, SalesOrderItem, SalesReturn,
                      User, Warehouse)
from ..services import delivery, orders
from ..services.audit import record
from ..services.stock import today
from .deps import Db, Paging, PathId, given, require
from .fields import Code, Id, Money, Quantity, Rate, Text
from .schemas import Input, PageOut

router = APIRouter(prefix="/sales", tags=["sales"])
Status = Literal["draft", "confirmed", "dispatched", "delivered", "cancelled"]


class ItemIn(Input):
    product_id: Id
    quantity: Quantity
    unit_price: Money | None = None          # empty: the product's current selling price
    discount_rate: Rate = Decimal(0)


class OrderIn(Input):
    retailer_id: Id
    warehouse_id: Id | None = None           # empty: the retailer's warehouse
    order_date: date | None = None
    priority: Annotated[int, Field(ge=0, le=9)] = 0
    external_ref: Code | None = None
    items: Annotated[list[ItemIn], Field(min_length=1, max_length=500)]


class ConfirmIn(Input):
    allow_partial: bool = False


class ReturnIn(Input):
    order_item_id: Id
    quantity: Quantity
    reason: Text(200)
    disposition: Literal["restock", "damaged"]


class OrderRow(BaseModel):
    id: int
    number: str
    external_ref: str | None
    order_date: date
    status: Status
    source: str
    priority: int
    retailer_id: int
    retailer_name: str
    warehouse_id: int
    warehouse_name: str
    lines: int
    net: Decimal
    gst: Decimal
    total: Decimal


class ItemOut(BaseModel):
    id: int
    product_id: int
    sku: str
    product_name: str
    unit: str
    qty_ordered: Decimal
    qty_fulfilled: Decimal
    qty_returned: Decimal
    unit_price: Decimal
    discount_rate: Decimal
    gst_rate: Decimal
    net: Decimal
    gst: Decimal
    batches: list[str]


class ReturnOut(BaseModel):
    id: int
    return_date: date
    product_name: str
    quantity: Decimal
    reason: str
    disposition: str


class DeliveryOut(BaseModel):
    route_id: int
    route_number: str
    status: str
    planned_arrival: datetime | None
    delivered_at: datetime | None


class OrderOut(OrderRow):
    created_at: datetime
    items: list[ItemOut]
    returns: list[ReturnOut]
    deliveries: list[DeliveryOut]


def _orders(user: User):
    I = SalesOrderItem
    # totals per order in a lateral subquery, so only the orders on the page are added up
    t = (select(func.count().label("lines"), func.coalesce(func.sum(orders.NET), 0).label("net"),
                func.coalesce(func.sum(orders.GST), 0).label("gst"))
         .where(I.order_id == SalesOrder.id).correlate(SalesOrder).lateral())
    return (select(SalesOrder.id, SalesOrder.number, SalesOrder.external_ref, SalesOrder.order_date, SalesOrder.status,
                   SalesOrder.source, SalesOrder.priority, SalesOrder.retailer_id, Retailer.name.label("retailer_name"),
                   SalesOrder.warehouse_id, Warehouse.name.label("warehouse_name"), SalesOrder.created_at, t.c.lines,
                   t.c.net, t.c.gst, (t.c.net + t.c.gst).label("total"))
            .join(Retailer, Retailer.id == SalesOrder.retailer_id)
            .join(Warehouse, Warehouse.id == SalesOrder.warehouse_id).join(t, true())
            .where(SalesOrder.company_id == user.company_id))


def _detail(db, user: User, order_id: int) -> OrderOut:
    head = db.execute(_orders(user).where(SalesOrder.id == order_id)).mappings().first()
    if head is None:
        raise ApiError(404, "not_found", "This order does not exist.")
    I = SalesOrderItem
    returned = select(func.coalesce(func.sum(SalesReturn.quantity), 0)).where(SalesReturn.order_item_id == I.id).scalar_subquery()
    rows = db.execute(select(I.id, I.product_id, Product.sku, Product.name.label("product_name"), Product.unit, I.qty_ordered,
                             I.qty_fulfilled, returned.label("qty_returned"), I.unit_price, I.discount_rate, I.gst_rate,
                             orders.NET.label("net"), orders.GST.label("gst"))
                      .join(SalesOrder, SalesOrder.id == I.order_id).join(Product, Product.id == I.product_id)
                      .where(I.order_id == order_id).order_by(I.id)).mappings().all()
    batches: dict[int, list[str]] = {}
    for item, code, qty in db.execute(select(SalesOrderAllocation.order_item_id, Batch.code, SalesOrderAllocation.quantity)
                                      .join(Batch, Batch.id == SalesOrderAllocation.batch_id)
                                      .where(SalesOrderAllocation.order_item_id.in_([r["id"] for r in rows]))
                                      .order_by(SalesOrderAllocation.id)):
        batches.setdefault(item, []).append(f"{code} ({qty.normalize():f})")
    back = db.execute(select(SalesReturn.id, SalesReturn.return_date, Product.name.label("product_name"), SalesReturn.quantity,
                             SalesReturn.reason, SalesReturn.disposition)
                      .join(I, I.id == SalesReturn.order_item_id).join(Product, Product.id == I.product_id)
                      .where(I.order_id == order_id).order_by(SalesReturn.id)).mappings()
    trips = db.execute(select(DeliveryRoute.id.label("route_id"), DeliveryRoute.number.label("route_number"), DeliveryOrder.status,
                              DeliveryOrder.planned_arrival, DeliveryOrder.delivered_at)
                       .join(DeliveryRoute, DeliveryRoute.id == DeliveryOrder.route_id)
                       .where(DeliveryOrder.sales_order_id == order_id, DeliveryOrder.status != "cancelled")
                       .order_by(DeliveryOrder.id)).mappings()
    return OrderOut(**head, deliveries=[DeliveryOut(**r) for r in trips], items=[ItemOut(**r, batches=batches.get(r["id"], [])) for r in rows],
                    returns=[ReturnOut(**r) for r in back])


def _range(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_from > date_to:
        raise ApiError(422, "invalid_range", "The start date is after the end date.")


@router.get("/orders")
def list_orders(db: Db, paging: Paging, q: Annotated[str, Query(max_length=100)] = "", status: Status | None = None,
                retailer_id: int | None = None, warehouse_id: int | None = None, date_from: date | None = None,
                date_to: date | None = None, user: User = require("sales:read")) -> PageOut[OrderRow]:
    _range(date_from, date_to)
    S = SalesOrder
    where = given((status, lambda v: S.status == v), (retailer_id, lambda v: S.retailer_id == v),
                            (warehouse_id, lambda v: S.warehouse_id == v), (date_from, lambda v: S.order_date >= v),
                            (date_to, lambda v: S.order_date <= v))
    if q.strip():
        where.append(or_(*[c.icontains(q.strip(), autoescape=True) for c in (S.number, S.external_ref, Retailer.name)]))
    total = db.scalar(select(func.count()).select_from(S).join(Retailer, Retailer.id == S.retailer_id)
                      .where(S.company_id == user.company_id, *where))
    rows = db.execute(_orders(user).where(*where).order_by(S.order_date.desc(), S.id.desc())
                      .offset(paging.offset).limit(paging.size)).mappings()
    return PageOut(items=[OrderRow(**r) for r in rows], total=total, page=paging.page, size=paging.size)


@router.get("/orders/{order_id}")
def get_order(order_id: PathId, db: Db, user: User = require("sales:read")) -> OrderOut:
    return _detail(db, user, order_id)


@router.post("/orders", status_code=201)
def add_order(body: OrderIn, request: Request, db: Db, user: User = require("sales:write")) -> OrderOut:
    order = orders.save(db, user, None, **{k: getattr(body, k) for k in type(body).model_fields})
    record(db, request, user, "sales_order.created", "sales_order", order.id)
    db.flush()
    return _detail(db, user, order.id)


@router.put("/orders/{order_id}")
def change_order(order_id: PathId, body: OrderIn, request: Request, db: Db, user: User = require("sales:write")) -> OrderOut:
    order = orders.get(db, user, order_id, "draft")
    orders.save(db, user, order, **{k: getattr(body, k) for k in type(body).model_fields})
    record(db, request, user, "sales_order.updated", "sales_order", order.id)
    db.flush()
    return _detail(db, user, order.id)


def _step(db, request, user, action: str, order) -> OrderOut:
    record(db, request, user, f"sales_order.{action}", "sales_order", order.id)
    db.flush()
    return _detail(db, user, order.id)


@router.post("/orders/{order_id}/confirm")
def confirm(order_id: PathId, body: ConfirmIn, request: Request, db: Db, user: User = require("sales:write")) -> OrderOut:
    return _step(db, request, user, "confirmed", orders.confirm(db, user, order_id, body.allow_partial))


@router.post("/orders/{order_id}/reopen")
def reopen(order_id: PathId, request: Request, db: Db, user: User = require("sales:write")) -> OrderOut:
    return _step(db, request, user, "reopened", orders.reopen(db, user, delivery.not_on_route(db, user, order_id)))


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: PathId, request: Request, db: Db, user: User = require("sales:write")) -> OrderOut:
    return _step(db, request, user, "cancelled", orders.cancel(db, user, delivery.not_on_route(db, user, order_id)))


@router.post("/orders/{order_id}/dispatch")
def dispatch(order_id: PathId, request: Request, db: Db, user: User = require("inventory:write")) -> OrderOut:
    return _step(db, request, user, "dispatched", orders.dispatch(db, user, delivery.not_on_route(db, user, order_id)))


@router.post("/orders/{order_id}/deliver")
def deliver(order_id: PathId, request: Request, db: Db, user: User = require("inventory:write")) -> OrderOut:
    return _step(db, request, user, "delivered", orders.deliver(db, user, delivery.not_on_route(db, user, order_id)))


@router.post("/orders/{order_id}/returns", status_code=201)
def add_return(order_id: PathId, body: ReturnIn, request: Request, db: Db, user: User = require("sales:write")) -> OrderOut:
    row = orders.add_return(db, user, order_id, body.order_item_id, body.quantity, body.reason, body.disposition)
    record(db, request, user, "sales_return.created", "sales_return", row.id)
    db.flush()
    return _detail(db, user, order_id)


class SalesRow(BaseModel):
    key: str
    label: str
    orders: int
    units_ordered: Decimal
    units_supplied: Decimal
    units_short: Decimal                     # demand that could not be met
    units_returned: Decimal
    revenue: Decimal                         # supplied, after discount, before GST
    returned_value: Decimal
    net_revenue: Decimal


class SalesReport(BaseModel):
    date_from: date
    date_to: date
    totals: SalesRow
    rows: list[SalesRow]
    more: bool                               # true when smaller groups were left out


@router.get("/analysis")
def analysis(db: Db, group: Literal["day", "month", "product", "category", "retailer", "warehouse"] = "day",
             date_from: date | None = None, date_to: date | None = None, product_id: int | None = None,
             category_id: int | None = None, retailer_id: int | None = None, warehouse_id: int | None = None,
             user: User = require("sales:read")) -> SalesReport:
    """Dispatched and delivered orders by order date. Returns are counted against the day of the original order."""
    date_to = date_to or today(user.company)
    date_from = date_from or date_to - timedelta(days=29)
    _range(date_from, date_to)
    if (date_to - date_from).days > 1100:
        raise ApiError(422, "invalid_range", "Choose at most three years.")
    S, I = SalesOrder, SalesOrderItem
    back = (select(SalesReturn.order_item_id, func.sum(SalesReturn.quantity).label("qty"))
            .where(SalesReturn.company_id == user.company_id).group_by(SalesReturn.order_item_id).subquery())
    returned = func.coalesce(back.c.qty, 0)
    value = func.round(returned * I.unit_price * (1 - I.discount_rate), 2)
    sums = [func.count(S.id.distinct()).label("orders"), func.coalesce(func.sum(I.qty_ordered), 0).label("units_ordered"),
            func.coalesce(func.sum(I.qty_fulfilled), 0).label("units_supplied"),
            func.coalesce(func.sum(I.qty_ordered - I.qty_fulfilled), 0).label("units_short"),
            func.coalesce(func.sum(returned), 0).label("units_returned"),
            func.coalesce(func.sum(orders.NET), 0).label("revenue"),
            func.coalesce(func.sum(value), 0).label("returned_value"),
            func.coalesce(func.sum(orders.NET - value), 0).label("net_revenue")]
    month = func.to_char(S.order_date, literal_column("'YYYY-MM'"))
    key, label = {"day": (S.order_date, S.order_date), "month": (month, month), "product": (Product.id, Product.name),
                  "category": (Category.id, Category.name), "retailer": (Retailer.id, Retailer.name),
                  "warehouse": (Warehouse.id, Warehouse.name)}[group]
    where = [S.company_id == user.company_id, S.status.in_(("dispatched", "delivered")),
             S.order_date.between(date_from, date_to)]
    where += given((product_id, lambda v: I.product_id == v), (category_id, lambda v: Product.category_id == v),
                             (retailer_id, lambda v: S.retailer_id == v), (warehouse_id, lambda v: S.warehouse_id == v))

    def query(*columns):
        return (select(*columns, *sums).select_from(S).join(I, I.order_id == S.id).join(Product, Product.id == I.product_id)
                .join(Category, Category.id == Product.category_id).join(Retailer, Retailer.id == S.retailer_id)
                .join(Warehouse, Warehouse.id == S.warehouse_id).outerjoin(back, back.c.order_item_id == I.id).where(*where))

    make = lambda r, k, name: SalesRow(key=str(k), label=str(name), **{c.name: r[c.name] for c in sums})  # noqa: E731
    stmt = query(key.label("k"), label.label("l")).group_by(key, label)
    by_time = group in ("day", "month")
    found = db.execute(stmt.order_by(key) if by_time else stmt.order_by(sums[-1].desc(), key).limit(201)).mappings().all()
    rows = [make(r, r["k"], r["l"]) for r in found[:None if by_time else 200]]
    if by_time:                              # an order has one date, so the periods add up to the total
        totals = SalesRow(key="total", label="Total", **{c.name: sum(getattr(r, c.name) for r in rows) for c in sums})
    else:
        totals = make(db.execute(query()).mappings().one(), "total", "Total")
    if group == "day":                       # a day without sales is a real zero, not a gap
        have, zero = {r.key: r for r in rows}, {c.name: 0 for c in sums}
        days = [str(date_from + timedelta(days=n)) for n in range((date_to - date_from).days + 1)]
        rows = [have.get(d) or SalesRow(key=d, label=d, **zero) for d in days]
    return SalesReport(date_from=date_from, date_to=date_to, totals=totals, rows=rows, more=not by_time and len(found) > 200)
