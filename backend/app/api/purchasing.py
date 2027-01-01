from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select, true

from ..core.errors import ApiError
from ..models import Product, PurchaseOrder as PO, PurchaseOrderItem as I, Supplier, User, Warehouse
from ..services import purchasing
from ..services.audit import record
from .catalog import hide_costs
from .deps import Db, Paging, PathId, given, require
from .fields import Code, Id, Limit, Money, Quantity
from .schemas import Input, PageOut

router = APIRouter(prefix="/purchase-orders", tags=["purchasing"])
Status = Literal["draft", "placed", "partially_received", "received", "cancelled"]
Key = Annotated[str, Field(min_length=8, max_length=60, pattern=r"^[\w-]+$")]


class LineIn(Input):
    product_id: Id
    quantity: Quantity
    unit_cost: Money | None = None           # empty: the supplier's price


class PurchaseIn(Input):
    supplier_id: Id
    warehouse_id: Id
    expected_date: date | None = None        # empty: from the lead time, when the order is placed
    items: Annotated[list[LineIn], Field(min_length=1, max_length=500)]


class ReceiptLine(Input):
    order_item_id: Id
    quantity: Limit = Decimal(0)             # good units
    damaged: Limit = Decimal(0)
    batch_code: Code | None = None
    manufacture_date: date | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def something(self):
        if not self.quantity + self.damaged:
            raise ValueError("Enter a quantity above zero")
        return self


class ReceiptIn(Input):
    lines: Annotated[list[ReceiptLine], Field(min_length=1, max_length=500)]
    idempotency_key: Key


class PurchaseRow(BaseModel):
    id: int
    number: str
    status: Status
    order_date: date
    expected_date: date | None
    promised_date: date | None               # what the supplier confirmed
    confirmed_at: datetime | None
    received_date: date | None
    is_late: bool
    supplier_id: int
    supplier_name: str
    warehouse_id: int
    warehouse_name: str
    lines: int
    net: Decimal | None                      # empty for roles that may not see costs
    gst: Decimal | None
    total: Decimal | None


class PurchaseLine(BaseModel):
    id: int
    product_id: int
    sku: str
    product_name: str
    unit: str
    shelf_life_days: int | None
    qty_ordered: Decimal
    qty_received: Decimal
    qty_damaged: Decimal
    unit_cost: Decimal | None
    gst_rate: Decimal


class PurchaseOut(PurchaseRow):
    items: list[PurchaseLine]


def _rows(user: User):
    net = func.round(I.qty_ordered * I.unit_cost, 2)
    t = (select(func.count().label("lines"), func.coalesce(func.sum(net), 0).label("net"),
                func.coalesce(func.sum(func.round(net * I.gst_rate, 2)), 0).label("gst"))
         .where(I.order_id == PO.id).correlate(PO).lateral())
    late = PO.status.in_(("placed", "partially_received")) & (func.coalesce(PO.expected_date, date.max) < purchasing.today(user.company))
    return (select(PO.id, PO.number, PO.status, PO.order_date, PO.expected_date, PO.promised_date, PO.confirmed_at, PO.received_date, late.label("is_late"),
                   PO.supplier_id, Supplier.name.label("supplier_name"), PO.warehouse_id, Warehouse.name.label("warehouse_name"),
                   t.c.lines, t.c.net, t.c.gst, (t.c.net + t.c.gst).label("total"))
            .join(Supplier, Supplier.id == PO.supplier_id).join(Warehouse, Warehouse.id == PO.warehouse_id).join(t, true())
            .where(PO.company_id == user.company_id))


def _detail(db, user: User, order_id: int) -> PurchaseOut:
    head = db.execute(_rows(user).where(PO.id == order_id)).mappings().first()
    if head is None:
        raise ApiError(404, "not_found", "This purchase order does not exist.")
    lines = db.execute(select(I.id, I.product_id, Product.sku, Product.name.label("product_name"), Product.unit,
                              Product.shelf_life_days, I.qty_ordered, I.qty_received, I.qty_damaged, I.unit_cost, I.gst_rate)
                       .join(Product, Product.id == I.product_id).where(I.order_id == order_id).order_by(I.id)).mappings()
    return PurchaseOut(**hide_costs(dict(head), user), items=[PurchaseLine(**hide_costs(dict(r), user)) for r in lines])


@router.get("")
def index(db: Db, paging: Paging, q: Annotated[str, Query(max_length=100)] = "", status: Status | None = None,
          supplier_id: int | None = None, warehouse_id: int | None = None,
          user: User = require("purchasing:read")) -> PageOut[PurchaseRow]:
    where = given((status, lambda v: PO.status == v), (supplier_id, lambda v: PO.supplier_id == v),
                  (warehouse_id, lambda v: PO.warehouse_id == v))
    if q.strip():
        where.append(or_(*[c.icontains(q.strip(), autoescape=True) for c in (PO.number, Supplier.name)]))
    total = db.scalar(select(func.count()).select_from(PO).join(Supplier, Supplier.id == PO.supplier_id)
                      .where(PO.company_id == user.company_id, *where))
    rows = db.execute(_rows(user).where(*where).order_by(PO.id.desc()).offset(paging.offset).limit(paging.size)).mappings()
    return PageOut(items=[PurchaseRow(**hide_costs(dict(r), user)) for r in rows], total=total, page=paging.page, size=paging.size)


@router.get("/{order_id}")
def get(order_id: PathId, db: Db, user: User = require("purchasing:read")) -> PurchaseOut:
    return _detail(db, user, order_id)


def _done(db, request, user, action: str, order: PO, changes: dict | None = None) -> PurchaseOut:
    record(db, request, user, f"purchase_order.{action}", "purchase_order", order.id, changes)
    db.flush()
    return _detail(db, user, order.id)


@router.post("", status_code=201)
def add(body: PurchaseIn, request: Request, db: Db, user: User = require("purchasing:write")) -> PurchaseOut:
    order = purchasing.save(db, user, None, **{k: getattr(body, k) for k in type(body).model_fields})
    return _done(db, request, user, "created", order)


@router.put("/{order_id}")
def change(order_id: PathId, body: PurchaseIn, request: Request, db: Db, user: User = require("purchasing:write")) -> PurchaseOut:
    order = purchasing.get(db, user, order_id, "draft")
    purchasing.save(db, user, order, **{k: getattr(body, k) for k in type(body).model_fields})
    return _done(db, request, user, "updated", order)


@router.post("/{order_id}/place")
def place(order_id: PathId, request: Request, db: Db, user: User = require("purchasing:write")) -> PurchaseOut:
    return _done(db, request, user, "placed", purchasing.place(db, user, order_id))


@router.post("/{order_id}/cancel")
def cancel(order_id: PathId, request: Request, db: Db, user: User = require("purchasing:write")) -> PurchaseOut:
    return _done(db, request, user, "cancelled", purchasing.cancel(db, user, order_id))


@router.post("/{order_id}/close")
def close(order_id: PathId, request: Request, db: Db, user: User = require("purchasing:write")) -> PurchaseOut:
    return _done(db, request, user, "closed", purchasing.close(db, user, order_id))


@router.post("/{order_id}/receive")
def receive(order_id: PathId, body: ReceiptIn, request: Request, db: Db, user: User = require("inventory:write")) -> PurchaseOut:
    return _done(db, request, user, "goods_received", purchasing.receive(db, user, order_id, body.lines, body.idempotency_key))
