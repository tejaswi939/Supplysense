from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from ..core.errors import ApiError
from ..models import Batch, Product, StockTransfer as T, StockTransferItem as I, User, Warehouse
from ..services import transfers
from ..services.audit import record
from .deps import Db, Paging, PathId, given, require
from .fields import Id, Quantity
from .schemas import Input, PageOut

router = APIRouter(prefix="/transfers", tags=["transfers"])
Status = Literal["draft", "in_transit", "received", "cancelled"]
From, To = aliased(Warehouse), aliased(Warehouse)


class LineIn(Input):
    product_id: Id
    quantity: Quantity


class TransferIn(Input):
    from_warehouse_id: Id
    to_warehouse_id: Id
    items: Annotated[list[LineIn], Field(min_length=1, max_length=500)]


class TransferRow(BaseModel):
    id: int
    number: str
    status: Status
    from_warehouse_id: int
    from_name: str
    to_warehouse_id: int
    to_name: str
    created_at: datetime
    shipped_at: datetime | None
    received_at: datetime | None
    lines: int


class TransferLine(BaseModel):
    id: int
    product_id: int
    sku: str
    product_name: str
    unit: str
    batch_code: str | None                   # chosen when the goods leave
    quantity: Decimal


class TransferOut(TransferRow):
    items: list[TransferLine]


def _rows(user: User):
    lines = select(func.count()).where(I.transfer_id == T.id).correlate(T).scalar_subquery()
    return (select(T.id, T.number, T.status, T.from_warehouse_id, From.name.label("from_name"), T.to_warehouse_id,
                   To.name.label("to_name"), T.created_at, T.shipped_at, T.received_at, lines.label("lines"))
            .join(From, From.id == T.from_warehouse_id).join(To, To.id == T.to_warehouse_id).where(T.company_id == user.company_id))


def _detail(db, user: User, transfer_id: int) -> TransferOut:
    head = db.execute(_rows(user).where(T.id == transfer_id)).mappings().first()
    if head is None:
        raise ApiError(404, "not_found", "This transfer does not exist.")
    lines = db.execute(select(I.id, I.product_id, Product.sku, Product.name.label("product_name"), Product.unit,
                              Batch.code.label("batch_code"), I.quantity).join(Product, Product.id == I.product_id)
                       .outerjoin(Batch, Batch.id == I.batch_id).where(I.transfer_id == transfer_id).order_by(I.id)).mappings()
    return TransferOut(**head, items=[TransferLine(**r) for r in lines])


@router.get("")
def index(db: Db, paging: Paging, q: Annotated[str, Query(max_length=100)] = "", status: Status | None = None,
          warehouse_id: int | None = None, user: User = require("inventory:read")) -> PageOut[TransferRow]:
    where = given((status, lambda v: T.status == v),
                  (warehouse_id, lambda v: or_(T.from_warehouse_id == v, T.to_warehouse_id == v)))
    if q.strip():
        where.append(T.number.icontains(q.strip(), autoescape=True))
    total = db.scalar(select(func.count()).select_from(T).where(T.company_id == user.company_id, *where))
    rows = db.execute(_rows(user).where(*where).order_by(T.id.desc()).offset(paging.offset).limit(paging.size)).mappings()
    return PageOut(items=[TransferRow(**r) for r in rows], total=total, page=paging.page, size=paging.size)


@router.get("/{transfer_id}")
def get(transfer_id: PathId, db: Db, user: User = require("inventory:read")) -> TransferOut:
    return _detail(db, user, transfer_id)


def _done(db, request, user, action: str, transfer: T) -> TransferOut:
    record(db, request, user, f"stock_transfer.{action}", "stock_transfer", transfer.id)
    db.flush()
    return _detail(db, user, transfer.id)


@router.post("", status_code=201)
def add(body: TransferIn, request: Request, db: Db, user: User = require("inventory:write")) -> TransferOut:
    return _done(db, request, user, "created", transfers.save(db, user, None, **{k: getattr(body, k) for k in type(body).model_fields}))


@router.put("/{transfer_id}")
def change(transfer_id: PathId, body: TransferIn, request: Request, db: Db, user: User = require("inventory:write")) -> TransferOut:
    transfer = transfers.get(db, user, transfer_id, "draft")
    transfers.save(db, user, transfer, **{k: getattr(body, k) for k in type(body).model_fields})
    return _done(db, request, user, "updated", transfer)


@router.post("/{transfer_id}/ship")
def ship(transfer_id: PathId, request: Request, db: Db, user: User = require("inventory:write")) -> TransferOut:
    return _done(db, request, user, "shipped", transfers.ship(db, user, transfer_id))


@router.post("/{transfer_id}/receive")
def receive(transfer_id: PathId, request: Request, db: Db, user: User = require("inventory:write")) -> TransferOut:
    return _done(db, request, user, "received", transfers.receive(db, user, transfer_id))


@router.post("/{transfer_id}/cancel")
def cancel(transfer_id: PathId, request: Request, db: Db, user: User = require("inventory:write")) -> TransferOut:
    return _done(db, request, user, "cancelled", transfers.cancel(db, user, transfer_id))
