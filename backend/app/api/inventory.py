from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import case, func, or_, select

from ..core.errors import ApiError
from ..models import Batch, InventoryTransaction, Product, User, Warehouse, WarehouseInventory as W
from ..models.operations import TXN_TYPES
from ..services import stock
from ..services.audit import record
from .catalog import hide_costs
from .deps import Db, Paging, given, require
from .fields import Code, Id, Money, Text
from .schemas import Input, PageOut

router = APIRouter(prefix="/inventory", tags=["inventory"])


class StockOut(BaseModel):
    warehouse_id: int
    warehouse_name: str
    product_id: int
    sku: str
    product_name: str
    unit: str
    on_hand: Decimal
    reserved: Decimal
    expired: Decimal
    available: Decimal          # on hand, not reserved, not expired
    damaged: Decimal
    next_expiry: date | None
    min_stock: Decimal | None


class BatchOut(BaseModel):
    batch_id: int | None
    batch_code: str | None
    expiry_date: date | None
    on_hand: Decimal
    reserved: Decimal
    damaged: Decimal
    is_expired: bool


class MovementOut(BaseModel):
    id: int
    created_at: datetime
    txn_date: date
    txn_type: str
    warehouse_name: str
    sku: str
    product_name: str
    batch_code: str | None
    quantity: Decimal
    damaged_quantity: Decimal
    unit_cost: Decimal | None
    reference_type: str | None
    reference_id: int | None
    note: str | None
    user_name: str | None


class MovementIn(Input):
    kind: Literal["opening", "receipt", "adjustment", "damage", "expiry", "dispose"]
    warehouse_id: Id
    product_id: Id
    quantity: Annotated[Decimal, Field(max_digits=11, decimal_places=3)]
    batch_id: Id | None = None
    batch_code: Code | None = None
    manufacture_date: date | None = None
    expiry_date: date | None = None
    unit_cost: Money | None = None
    note: Text(300) | None = None
    idempotency_key: Annotated[str, Field(min_length=8, max_length=60, pattern=r"^[\w-]+$")]

    @model_validator(mode="after")
    def sensible(self):
        if self.quantity == 0 or (self.quantity < 0 and self.kind != "adjustment"):
            raise ValueError("Enter a quantity above zero")
        if self.kind == "adjustment" and not self.note:
            raise ValueError("Explain the adjustment in the note")
        return self


@router.get("")
def balances(db: Db, paging: Paging, q: Annotated[str, Query(max_length=100)] = "", warehouse_id: int | None = None,
             category_id: int | None = None, show: Literal["all", "low", "expired", "damaged"] = "all",
             user: User = require("inventory:read")) -> PageOut[StockOut]:
    day = stock.today(user.company)
    old = Batch.expiry_date <= day
    total = lambda col, *when: func.sum(case((*when, col), else_=0)) if when else func.sum(col)  # noqa: E731
    available = func.sum(case((old, 0), else_=W.on_hand - W.reserved))
    stmt = (select(W.warehouse_id, Warehouse.name.label("warehouse_name"), W.product_id, Product.sku,
                   Product.name.label("product_name"), Product.unit, total(W.on_hand).label("on_hand"),
                   total(W.reserved).label("reserved"), total(W.on_hand, old).label("expired"),
                   available.label("available"), total(W.damaged).label("damaged"),
                   func.min(case(((W.on_hand > 0) & (Batch.expiry_date > day), Batch.expiry_date))).label("next_expiry"),
                   Product.min_stock)
            .join(Warehouse, Warehouse.id == W.warehouse_id).join(Product, Product.id == W.product_id)
            .outerjoin(Batch, Batch.id == W.batch_id).where(W.company_id == user.company_id)
            .group_by(W.warehouse_id, Warehouse.name, W.product_id, Product.id))
    if warehouse_id:
        stmt = stmt.where(W.warehouse_id == warehouse_id)
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    if q.strip():
        stmt = stmt.where(or_(*[c.icontains(q.strip(), autoescape=True) for c in (Product.sku, Product.name)]))
    having = {"low": available < Product.min_stock, "expired": total(W.on_hand, old) > 0, "damaged": total(W.damaged) > 0}
    if show != "all":
        stmt = stmt.having(having[show])
    count = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(stmt.order_by(Product.name, W.product_id, W.warehouse_id).offset(paging.offset).limit(paging.size))
    return PageOut(items=[StockOut(**r) for r in rows.mappings()], total=count, page=paging.page, size=paging.size)


@router.get("/batches")
def batches(db: Db, warehouse_id: int, product_id: int, user: User = require("inventory:read")) -> list[BatchOut]:
    day = stock.today(user.company)
    rows = db.execute(select(W.batch_id, Batch.code, Batch.expiry_date, W.on_hand, W.reserved, W.damaged)
                      .outerjoin(Batch, Batch.id == W.batch_id)
                      .where(W.company_id == user.company_id, W.warehouse_id == warehouse_id, W.product_id == product_id,
                             or_(W.on_hand > 0, W.damaged > 0)).order_by(Batch.expiry_date.nulls_last(), W.id)).all()
    return [BatchOut(batch_id=b, batch_code=c, expiry_date=e, on_hand=h, reserved=r, damaged=d,
                     is_expired=bool(e and e <= day)) for b, c, e, h, r, d in rows]


def _movements(db, user: User, *where):
    T = InventoryTransaction
    stmt = (select(T.id, T.created_at, T.txn_date, T.txn_type, Warehouse.name.label("warehouse_name"), Product.sku,
                   Product.name.label("product_name"), Batch.code.label("batch_code"), T.quantity, T.damaged_quantity,
                   T.unit_cost, T.reference_type, T.reference_id, T.note, User.full_name.label("user_name"))
            .join(Warehouse, Warehouse.id == T.warehouse_id).join(Product, Product.id == T.product_id)
            .outerjoin(Batch, Batch.id == T.batch_id).outerjoin(User, User.id == T.user_id)
            .where(T.company_id == user.company_id, *where))
    return stmt.order_by(T.id.desc())


@router.get("/movements")
def movements(db: Db, paging: Paging, q: Annotated[str, Query(max_length=100)] = "", warehouse_id: int | None = None,
              product_id: int | None = None, txn_type: Literal[TXN_TYPES] | None = None, date_from: date | None = None,
              date_to: date | None = None, user: User = require("inventory:read")) -> PageOut[MovementOut]:
    T = InventoryTransaction
    if date_from and date_to and date_from > date_to:
        raise ApiError(422, "invalid_range", "The start date is after the end date.")
    where = given((warehouse_id, lambda v: T.warehouse_id == v), (product_id, lambda v: T.product_id == v),
                            (txn_type, lambda v: T.txn_type == v), (date_from, lambda v: T.txn_date >= v),
                            (date_to, lambda v: T.txn_date <= v))
    if q.strip():
        where.append(or_(*[c.icontains(q.strip(), autoescape=True) for c in (Product.sku, Product.name)]))
    stmt = _movements(db, user, *where)
    count = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.execute(stmt.offset(paging.offset).limit(paging.size)).mappings()
    return PageOut(items=[MovementOut(**hide_costs(dict(r), user)) for r in rows], total=count, page=paging.page,
                   size=paging.size)


@router.post("/movements", status_code=201)
def add_movement(body: MovementIn, request: Request, db: Db, user: User = require("inventory:write")) -> MovementOut:
    values = body.model_dump(exclude={"idempotency_key", "kind", "warehouse_id", "product_id", "quantity"})
    txn = stock.move(db, user, body.kind, body.warehouse_id, body.product_id, body.quantity, key=body.idempotency_key,
                     **values)
    record(db, request, user, f"stock.{body.kind}", "inventory_transaction", txn.id)
    db.flush()
    row = db.execute(_movements(db, user, InventoryTransaction.id == txn.id)).mappings().one()
    return MovementOut(**hide_costs(dict(row), user))
