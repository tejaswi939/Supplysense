"""What a supplier sees after signing in: the orders placed with them, and nothing else of the company.

Drafts are left out, because they were not sent yet. A cancelled order is shown only if the supplier had confirmed it."""
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from ..core.errors import ApiError
from ..models import Product, PurchaseOrder as PO, PurchaseOrderItem as I, User
from ..services import purchasing
from ..services.audit import record
from .deps import Db, Paging, PathId, given, require
from .purchasing import _rows
from .schemas import Input, PageOut

router = APIRouter(prefix="/supplier", tags=["supplier"])
Status = Literal["placed", "partially_received", "received", "cancelled"]


class OrderRow(BaseModel):
    id: int
    number: str
    status: Status
    order_date: date
    expected_date: date | None               # when the company wants the goods
    promised_date: date | None               # when the supplier says they will come
    confirmed_at: datetime | None
    received_date: date | None
    warehouse_name: str
    lines: int
    net: Decimal
    gst: Decimal
    total: Decimal


class OrderLine(BaseModel):
    id: int
    sku: str
    product_name: str
    unit: str
    qty_ordered: Decimal
    qty_received: Decimal
    qty_damaged: Decimal
    unit_cost: Decimal
    gst_rate: Decimal


class OrderOut(OrderRow):
    items: list[OrderLine]


class ConfirmIn(Input):
    promised_date: date


def _supplier(user: User) -> int:
    if user.supplier is None or not user.supplier.is_active:
        raise ApiError(403, "no_supplier", "This account is not linked to an active supplier. Ask the company you deliver to.")
    return user.supplier.id


def _mine(user: User) -> tuple:
    return (PO.company_id == user.company_id, PO.supplier_id == _supplier(user),
            or_(PO.status.in_(("placed", "partially_received", "received")), (PO.status == "cancelled") & PO.confirmed_at.is_not(None)))


def _detail(db, user: User, order_id: int) -> OrderOut:
    head = db.execute(_rows(user).where(PO.id == order_id, *_mine(user))).mappings().first()
    if head is None:
        raise ApiError(404, "not_found", "This order does not exist.")
    lines = db.execute(select(I.id, Product.sku, Product.name.label("product_name"), Product.unit, I.qty_ordered, I.qty_received,
                              I.qty_damaged, I.unit_cost, I.gst_rate)
                       .join(Product, Product.id == I.product_id).where(I.order_id == order_id).order_by(I.id)).mappings()
    return OrderOut(**head, items=[OrderLine(**r) for r in lines])


@router.get("/orders")
def index(db: Db, paging: Paging, status: Status | None = None, user: User = require("supplier:portal")) -> PageOut[OrderRow]:
    where = [*_mine(user), *given((status, lambda v: PO.status == v))]
    total = db.scalar(select(func.count()).select_from(PO).where(*where))
    rows = db.execute(_rows(user).where(*where).order_by(PO.id.desc()).offset(paging.offset).limit(paging.size)).mappings()
    return PageOut(items=[OrderRow(**r) for r in rows], total=total, page=paging.page, size=paging.size)


@router.get("/orders/{order_id}")
def get(order_id: PathId, db: Db, user: User = require("supplier:portal")) -> OrderOut:
    return _detail(db, user, order_id)


@router.post("/orders/{order_id}/confirm")
def confirm(order_id: PathId, body: ConfirmIn, request: Request, db: Db, user: User = require("supplier:portal")) -> OrderOut:
    before = _detail(db, user, order_id).promised_date
    purchasing.confirm(db, user, order_id, body.promised_date)
    record(db, request, user, "purchase_order.confirmed_by_supplier", "purchase_order", order_id,
           {"promised_date": [before and str(before), str(body.promised_date)]})
    return _detail(db, user, order_id)
