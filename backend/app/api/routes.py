from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from ..core.errors import ApiError
from ..models import (DeliveryItem, DeliveryOrder as D, DeliveryRoute as R, Driver, Product, Retailer, SalesOrder, User, Vehicle,
                      Warehouse)
from ..services import delivery, roads
from ..services.audit import record
from ..services.stock import owned
from .catalog import hide_costs
from .deps import Db, Paging, PathId, given, require
from .fields import Id, Money
from .schemas import Input, PageOut

router = APIRouter(prefix="/routes", tags=["routes"])
Status = Literal["planned", "dispatched", "completed", "cancelled"]
Ids = Annotated[list[Id], Field(min_length=1, max_length=delivery.MAX_ORDERS)]


class SettingsIn(Input):
    depart: time = time(9)
    back_by: time = time(18)
    speed_kmh: Annotated[Decimal, Field(ge=5, le=90, max_digits=4, decimal_places=2)] = Decimal(25)
    service_min: Annotated[int, Field(ge=0, le=240)] = 15
    trips: Annotated[int, Field(ge=1, le=4)] = 2
    fuel_prices: dict[Literal["diesel", "petrol", "cng", "electric"], Money] = {}


class PlanIn(SettingsIn):
    warehouse_id: Id
    day: date
    order_ids: Ids


class WaitingOut(BaseModel):
    id: int
    number: str
    retailer_name: str
    city: str | None
    priority: int
    order_date: date
    window_open: time | None
    window_close: time | None
    weight_kg: float | None
    volume_m3: float | None
    problem: str | None


class PlanningOut(BaseModel):
    settings: SettingsIn
    fuels: list[str]                            # of the free vehicles
    vehicles: int
    drivers: int
    orders: list[WaitingOut]
    total: int


class RouteRow(BaseModel):
    id: int
    number: str
    status: Status
    route_date: date
    start_at: datetime
    return_at: datetime
    warehouse_id: int
    warehouse_name: str
    vehicle_id: int
    vehicle_code: str
    vehicle_type: str
    driver_id: int | None
    driver_name: str | None
    stops: int
    delivered: int
    failed: int
    distance_km: Decimal
    load_kg: Decimal
    load_m3: Decimal
    capacity_kg: Decimal
    capacity_m3: Decimal
    fuel_cost: Decimal | None
    total_cost: Decimal | None


class LoadOut(BaseModel):
    sku: str
    product_name: str
    unit: str
    quantity: Decimal


class StopOut(BaseModel):
    id: int
    order_id: int
    order_number: str
    retailer_name: str
    city: str | None
    phone: str | None
    window_open: time | None
    window_close: time | None
    status: Literal["planned", "dispatched", "delivered", "failed", "cancelled"]
    planned_arrival: datetime | None
    delivered_at: datetime | None
    weight_kg: Decimal
    is_part: bool
    latitude: float | None                   # where the retailer is now
    longitude: float | None
    items: list[LoadOut]


class RouteOut(RouteRow):
    driver_phone: str | None
    speed_kmh: Decimal
    service_min: int
    fuel_price: Decimal
    on_roads: bool                           # else the distance is an estimate from coordinates
    latitude: float | None                   # of the warehouse
    longitude: float | None
    deliveries: list[StopOut]


class LeftOut(BaseModel):
    order_id: int
    number: str
    retailer_name: str
    reason: str


class PlanOut(BaseModel):
    routes: list[RouteRow]
    left: list[LeftOut]


class DriverChange(Input):
    driver_id: Id


class OutcomeIn(Input):
    delivery_ids: Ids
    outcome: Literal["delivered", "failed"]


class TakeOffIn(Input):
    delivery_ids: Ids


def _rows(user: User, *more):
    c = (select(func.count().filter(D.status != "cancelled").label("stops"), func.count().filter(D.status == "delivered").label("delivered"),
                func.count().filter(D.status == "failed").label("failed")).where(D.route_id == R.id).correlate(R).lateral())
    return (select(R.id, R.number, R.status, R.route_date, R.start_at, R.return_at, R.warehouse_id, Warehouse.name.label("warehouse_name"),
                   R.vehicle_id, Vehicle.code.label("vehicle_code"), Vehicle.vehicle_type, R.driver_id, Driver.name.label("driver_name"),
                   c.c.stops, c.c.delivered, c.c.failed, R.distance_km, R.load_kg, R.load_m3, Vehicle.capacity_kg, Vehicle.capacity_m3,
                   R.fuel_cost, R.total_cost, *more)
            .join(Warehouse, Warehouse.id == R.warehouse_id).join(Vehicle, Vehicle.id == R.vehicle_id)
            .outerjoin(Driver, Driver.id == R.driver_id).join(c, c.c.stops >= 0).where(R.company_id == user.company_id))


def _detail(db, user: User, route_id: int) -> RouteOut:
    head = db.execute(_rows(user, Driver.phone.label("driver_phone"), R.speed_kmh, R.service_min, R.fuel_price, (R.distance_method == roads.METHOD).label("on_roads"),
                            Warehouse.latitude, Warehouse.longitude)
                      .where(R.id == route_id)).mappings().first()
    if head is None:
        raise ApiError(404, "not_found", "This route does not exist.")
    items: dict[int, list] = {}
    for r in db.execute(select(DeliveryItem.delivery_id, Product.sku, Product.name.label("product_name"), Product.unit, DeliveryItem.quantity)
                        .join(Product, Product.id == DeliveryItem.product_id).join(D, D.id == DeliveryItem.delivery_id)
                        .where(D.route_id == route_id).order_by(DeliveryItem.id)).mappings():
        items.setdefault(r["delivery_id"], []).append(LoadOut(**{k: r[k] for k in LoadOut.model_fields}))
    # a part: the rest of the order travels in another trip of the same plan. A plan is one transaction, so its rows share
    # their creation time; a later attempt to deliver the same order does not
    other = aliased(D)
    part = select(other.id).where(other.sales_order_id == D.sales_order_id, other.id != D.id, other.created_at == D.created_at,
                                  other.status != "cancelled").correlate(D).exists()
    stops = db.execute(select(D.id, D.sales_order_id.label("order_id"), SalesOrder.number.label("order_number"), Retailer.name.label("retailer_name"),
                              Retailer.city, Retailer.phone, Retailer.window_open, Retailer.window_close, D.status, D.planned_arrival,
                              D.delivered_at, D.weight_kg, part.label("is_part"), Retailer.latitude, Retailer.longitude)
                       .join(SalesOrder, SalesOrder.id == D.sales_order_id).join(Retailer, Retailer.id == SalesOrder.retailer_id)
                       .where(D.route_id == route_id).order_by(D.stop_sequence)).mappings().all()
    return RouteOut(**hide_costs(dict(head), user), deliveries=[StopOut(**s, items=items.get(s["id"], [])) for s in stops])


@router.get("/planning")
def planning(db: Db, warehouse_id: int, day: date, user: User = require("logistics:read")) -> PlanningOut:
    """Everything the planning form needs: orders that wait, what is free, and the settings used last."""
    owned(db, Warehouse, user.company_id, warehouse_id, "warehouse_id")
    vehicles, drivers = delivery.free(db, user.company_id, warehouse_id, day)
    orders = delivery.waiting(db, user.company_id, warehouse_id)
    total = db.scalar(select(func.count()).select_from(SalesOrder).where(
        SalesOrder.company_id == user.company_id, SalesOrder.warehouse_id == warehouse_id, SalesOrder.status == "confirmed", ~delivery._on_route()))
    return PlanningOut(settings=SettingsIn(**(user.company.routing or {})), fuels=sorted({v.fuel_type for v in vehicles}),
                       vehicles=len(vehicles), drivers=len(drivers), total=total, orders=[WaitingOut(
                           id=o.id, number=o.number, retailer_name=o.retailer_name, city=o.city, priority=o.priority, order_date=o.order_date,
                           window_open=o.open, window_close=o.close, weight_kg=o.total(2), volume_m3=o.total(3), problem=o.problem) for o in orders])


@router.post("/plan", status_code=201)
def plan(body: PlanIn, request: Request, db: Db, user: User = require("logistics:write")) -> PlanOut:
    settings = delivery.Settings(**{k: getattr(body, k) for k in SettingsIn.model_fields})
    made, left = delivery.plan(db, user, body.warehouse_id, body.day, body.order_ids, settings)
    for i in made:
        record(db, request, user, "delivery_route.planned", "delivery_route", i)
    db.flush()
    rows = db.execute(_rows(user).where(R.id.in_(made)).order_by(R.id)).mappings()
    return PlanOut(routes=[RouteRow(**hide_costs(dict(r), user)) for r in rows],
                   left=[LeftOut(order_id=o.id, number=o.number, retailer_name=o.retailer_name, reason=why) for o, why in left])


@router.get("")
def index(db: Db, paging: Paging, status: Status | None = None, warehouse_id: int | None = None, day: date | None = None,
          user: User = require("logistics:read")) -> PageOut[RouteRow]:
    where = given((status, lambda v: R.status == v), (warehouse_id, lambda v: R.warehouse_id == v), (day, lambda v: R.route_date == v))
    total = db.scalar(select(func.count()).select_from(R).where(R.company_id == user.company_id, *where))
    rows = db.execute(_rows(user).where(*where).order_by(R.route_date.desc(), R.start_at, R.id).offset(paging.offset).limit(paging.size)).mappings()
    return PageOut(items=[RouteRow(**hide_costs(dict(r), user)) for r in rows], total=total, page=paging.page, size=paging.size)


@router.get("/{route_id}")
def get(route_id: PathId, db: Db, user: User = require("logistics:read")) -> RouteOut:
    return _detail(db, user, route_id)


def _done(db, request, user, action: str, route: R, changes: dict | None = None) -> RouteOut:
    record(db, request, user, f"delivery_route.{action}", "delivery_route", route.id, changes)
    db.flush()
    return _detail(db, user, route.id)


@router.put("/{route_id}/driver")
def assign(route_id: PathId, body: DriverChange, request: Request, db: Db, user: User = require("logistics:write")) -> RouteOut:
    return _done(db, request, user, "driver_changed", delivery.assign(db, user, route_id, body.driver_id), {"driver_id": [None, body.driver_id]})


@router.post("/{route_id}/dispatch")
def dispatch(route_id: PathId, request: Request, db: Db, user: User = require("logistics:write"),
             _: User = require("inventory:write")) -> RouteOut:
    return _done(db, request, user, "dispatched", delivery.dispatch(db, user, route_id))


@router.post("/{route_id}/outcome")
def outcome(route_id: PathId, body: OutcomeIn, request: Request, db: Db, user: User = require("logistics:write"),
            _: User = require("inventory:write")) -> RouteOut:
    route = delivery.outcome(db, user, route_id, body.delivery_ids, body.outcome == "delivered")
    return _done(db, request, user, body.outcome, route, {"deliveries": [None, body.delivery_ids]})


@router.post("/{route_id}/take-off")
def take_off(route_id: PathId, body: TakeOffIn, request: Request, db: Db, user: User = require("logistics:write")) -> RouteOut:
    route = delivery.take_off(db, user, route_id, body.delivery_ids)
    return _done(db, request, user, "delivery_removed", route, {"deliveries": [body.delivery_ids, None]})


@router.post("/{route_id}/cancel")
def cancel(route_id: PathId, request: Request, db: Db, user: User = require("logistics:write")) -> RouteOut:
    return _done(db, request, user, "cancelled", delivery.take_off(db, user, route_id))
