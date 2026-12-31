from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, exists, func, or_, select
from sqlalchemy.orm import aliased

from ..core.errors import ApiError
from ..models import (ForecastResult, Product, ReplenishmentRecommendation as R, Supplier, SupplierProduct, User, Warehouse)
from ..services import forecast_runs, replenishment
from ..services.audit import record
from .catalog import hide_costs
from .deps import Db, Paging, given, permissions_of, require
from .fields import Id
from .schemas import Input, PageOut

router = APIRouter(prefix="/replenishment", tags=["replenishment"])
Source = aliased(Warehouse)


class CalculateIn(Input):
    review_days: Annotated[int, Field(ge=1, le=60)] = 7
    service_level: Annotated[float, Field(ge=0.5, le=0.999)] = 0.95


class Chosen(Input):
    ids: Annotated[list[Id], Field(min_length=1, max_length=500)]


class Status(BaseModel):
    forecast_until: date | None              # last day of sales the daily forecast knows
    calculated_at: datetime | None
    review_days: int | None                  # settings of the last calculation that found something
    service_level: float | None
    open: int
    urgent: int
    no_supplier: int                         # forecast products that nobody supplies with a known lead time


class RecommendationOut(BaseModel):
    id: int
    warehouse_id: int
    warehouse_name: str
    product_id: int
    sku: str
    product_name: str
    unit: str
    source: Literal["supplier", "transfer"]
    source_name: str
    quantity: Decimal
    expected_date: date | None
    expected_cost: Decimal | None
    explanation: dict


class Counted(BaseModel):
    created: int


class Document(BaseModel):
    id: int
    number: str


class Accepted(BaseModel):
    purchase_orders: list[Document]
    transfers: list[Document]


URGENT = R.explanation["urgent"].astext.cast(Boolean)


@router.get("/status")
def status(db: Db, user: User = require("purchasing:read")) -> Status:
    run = forecast_runs.latest(db, user.company_id, "day")
    last = db.execute(select(R.created_at, R.explanation).where(R.company_id == user.company_id).order_by(R.id.desc()).limit(1)).first()
    n, urgent = db.execute(select(func.count(), func.count().filter(URGENT)).where(R.company_id == user.company_id, R.status == "open")).one()
    P = SupplierProduct
    offered = exists(select(P.id).join(Supplier, Supplier.id == P.supplier_id).where(
        P.product_id == ForecastResult.product_id, P.is_active, Supplier.is_active, P.lead_time_mean_days.is_not(None)))
    missing = db.scalar(select(func.count(ForecastResult.product_id.distinct())).join(Product, Product.id == ForecastResult.product_id)
                        .where(ForecastResult.company_id == user.company_id, ForecastResult.run_id == run.id, Product.is_active,
                               ~offered)) if run else 0
    why = last.explanation if last else {}
    return Status(forecast_until=run and run.trained_until, calculated_at=last and last.created_at, open=n, urgent=urgent,
                  review_days=why.get("review_days"), service_level=why.get("service_level"), no_supplier=missing)


@router.get("")
def index(db: Db, paging: Paging, q: Annotated[str, Query(max_length=100)] = "", warehouse_id: int | None = None,
          source: Literal["supplier", "transfer"] | None = None, urgent: bool | None = None,
          user: User = require("purchasing:read")) -> PageOut[RecommendationOut]:
    where = [R.company_id == user.company_id, R.status == "open"]
    where += given((warehouse_id, lambda v: R.warehouse_id == v), (source, lambda v: R.source == v), (urgent, lambda v: URGENT == v))
    if q.strip():
        where.append(or_(*[c.icontains(q.strip(), autoescape=True) for c in (Product.sku, Product.name, Supplier.name)]))
    stmt = (select(R.id, R.warehouse_id, Warehouse.name.label("warehouse_name"), R.product_id, Product.sku,
                   Product.name.label("product_name"), Product.unit, R.source,
                   func.coalesce(Supplier.name, Source.name).label("source_name"), R.quantity, R.expected_date, R.expected_cost,
                   R.explanation)
            .join(Warehouse, Warehouse.id == R.warehouse_id).join(Product, Product.id == R.product_id)
            .outerjoin(Supplier, Supplier.id == R.supplier_id).outerjoin(Source, Source.id == R.from_warehouse_id).where(*where))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    # they were stored with the most urgent first
    rows = db.execute(stmt.order_by(URGENT.desc(), R.id).offset(paging.offset).limit(paging.size)).mappings()
    return PageOut(items=[RecommendationOut(**hide_costs(dict(r), user)) for r in rows], total=total, page=paging.page, size=paging.size)


@router.post("/calculate")
def calculate(body: CalculateIn, request: Request, db: Db, user: User = require("purchasing:write")) -> Counted:
    n = replenishment.calculate(db, user, body.review_days, body.service_level)
    record(db, request, user, "replenishment.calculated", "replenishment", None,
           {"review_days": [None, body.review_days], "service_level": [None, body.service_level], "created": [None, n]})
    return Counted(created=n)


@router.post("/accept")
def accept(body: Chosen, request: Request, db: Db, user: User = require("purchasing:write")) -> Accepted:
    bought, moved = replenishment.accept(db, user, body.ids)
    if moved and "inventory:write" not in permissions_of(user):
        raise ApiError(403, "forbidden", "Your role does not allow transfers between warehouses.")
    for kind, rows in (("purchase_order", bought), ("stock_transfer", moved)):
        for r in rows:
            record(db, request, user, f"{kind}.created", kind, r.id, {"from": [None, "recommendation"]})
    return Accepted(**{k: [Document(id=r.id, number=r.number) for r in rows]
                       for k, rows in (("purchase_orders", bought), ("transfers", moved))})


@router.post("/reject", status_code=204)
def reject(body: Chosen, request: Request, db: Db, user: User = require("purchasing:write")) -> None:
    replenishment.reject(db, user, body.ids)
    record(db, request, user, "replenishment.rejected", "replenishment", None, {"count": [None, len(body.ids)]})
