"""Delivery routes: planned -> dispatched (stock leaves) -> completed, or cancelled.

A route is one trip of one vehicle, and a delivery is one order on it. An order too large for one trip is split into
parts; its result is booked when all parts are back:
  all delivered      the order is delivered
  none delivered     the goods return to stock, still reserved, and the order waits for the next plan
  some delivered     the order is delivered, and the rest is booked as a return

All changes to the routes of one warehouse queue behind one lock. After it, orders are locked by id, then stock by id.
"""
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, select, update
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import (Company, DeliveryItem, DeliveryOrder, DeliveryRoute, Driver, Product, Retailer, SalesOrder, SalesOrderItem,
                      User, Vehicle, Warehouse)
from . import orders, roads, routing
from .stock import lock_rows, owned, today

ACTIVE = ("planned", "dispatched")
MAX_ORDERS = 200


@dataclass(frozen=True)
class Settings:
    depart: time
    back_by: time
    speed_kmh: Decimal
    service_min: int
    trips: int
    fuel_prices: dict[str, Decimal]


@dataclass(frozen=True)
class Waiting:
    """A confirmed order that is not on a route yet."""
    id: int
    number: str
    retailer_name: str
    city: str | None
    priority: int
    order_date: date
    place: tuple[float, float] | None
    open: time | None
    close: time | None
    lines: tuple[tuple, ...]                    # product, quantity, kg per unit, m3 per unit, name

    @property
    def problem(self) -> str | None:
        if self.place is None:
            return "The retailer has no latitude and longitude"
        unknown = [name for *_, kg, m3, name in self.lines if kg is None or m3 is None]
        return f"Weight or volume missing: {', '.join(unknown[:3])}{' and more' if len(unknown) > 3 else ''}" if unknown else None

    def total(self, n: int) -> float | None:
        return None if any(line[n] is None for line in self.lines) else sum(float(line[1]) * line[n] for line in self.lines)


def _seconds(t: time) -> int:
    return t.hour * 3600 + t.minute * 60 + t.second


def _moment(day: date, seconds: int, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), zone) + timedelta(seconds=seconds)


def _lock(db: Session, warehouse_id: int) -> None:
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"routes:{warehouse_id}", 0))))


def _on_route():
    return exists().where(DeliveryOrder.sales_order_id == SalesOrder.id, DeliveryOrder.status.in_(ACTIVE))


def not_on_route(db: Session, user: User, order_id: int) -> int:
    """Steps on the order page would contradict a route that carries the order. Locks the order."""
    orders.get(db, user, order_id)
    number = db.scalar(select(DeliveryRoute.number).join(DeliveryOrder, DeliveryOrder.route_id == DeliveryRoute.id)
                       .where(DeliveryOrder.sales_order_id == order_id, DeliveryOrder.status.in_(ACTIVE)).limit(1))
    if number:
        raise ApiError(409, "on_route", f"This order is on delivery route {number}. Take it off the route or record its delivery there.")
    return order_id


def waiting(db: Session, company_id: int, warehouse_id: int, ids: list[int] | None = None) -> list[Waiting]:
    """Most urgent and oldest first."""
    S, R = SalesOrder, Retailer
    where = [S.company_id == company_id, S.warehouse_id == warehouse_id, S.status == "confirmed", ~_on_route()]
    if ids is not None:
        where.append(S.id.in_(ids))
    heads = db.execute(select(S.id, S.number, R.name, R.city, S.priority, S.order_date, R.latitude, R.longitude, R.window_open,
                              R.window_close).join(R, R.id == S.retailer_id).where(*where)
                       .order_by(S.priority.desc(), S.order_date, S.id).limit(MAX_ORDERS)).all()
    lines = defaultdict(list)
    I, P = SalesOrderItem, Product
    for order, product, quantity, kg, m3, name in db.execute(
            select(I.order_id, I.product_id, I.qty_fulfilled, P.weight_kg, P.volume_m3, P.name).join(P, P.id == I.product_id)
            .where(I.order_id.in_([h.id for h in heads]), I.qty_fulfilled > 0).order_by(I.id)):
        lines[order].append((product, quantity, kg and float(kg), m3 and float(m3), name))
    return [Waiting(h.id, h.number, h.name, h.city, h.priority, h.order_date,
                    None if h.latitude is None or h.longitude is None else (float(h.latitude), float(h.longitude)),
                    h.window_open, h.window_close, tuple(lines[h.id])) for h in heads]


def free(db: Session, company_id: int, warehouse_id: int, day: date) -> tuple[list, list]:
    """(vehicles, drivers) of a warehouse without a route on this day, and not still out from another day."""
    out = []
    for model, used, cost in ((Vehicle, DeliveryRoute.vehicle_id, Vehicle.fixed_cost_per_trip), (Driver, DeliveryRoute.driver_id, Driver.cost_per_trip)):
        busy = exists().where(used == model.id, (DeliveryRoute.status == "dispatched")
                              | ((DeliveryRoute.status == "planned") & (DeliveryRoute.route_date == day)))
        columns = ([model.capacity_kg, model.capacity_m3, model.km_per_litre, model.fuel_type] if model is Vehicle else []) + [cost]
        out.append(db.execute(select(model.id, *columns).where(model.company_id == company_id, model.warehouse_id == warehouse_id,
                                                               model.is_active, ~busy).order_by(cost, model.id)).all())
    return out[0], out[1]


def plan(db: Session, user: User, warehouse_id: int, day: date, ids: list[int], s: Settings) -> tuple[list[int], list[tuple]]:
    """(ids of the new routes, [(order, reason it could not be planned)])"""
    company, zone = user.company_id, ZoneInfo(user.company.timezone)
    warehouse = owned(db, Warehouse, company, warehouse_id, "warehouse_id", active=True)
    if warehouse.latitude is None or warehouse.longitude is None:
        raise ApiError(422, "place_needed", "This warehouse has no latitude and longitude. Add them under Warehouses.")
    now = datetime.now(zone)
    if day < now.date():
        raise ApiError(422, "past_date", "The day is in the past.", fields={"day": "In the past"})
    first, last = _seconds(s.depart), _seconds(s.back_by)
    if day == now.date():
        first = max(first, math.ceil(_seconds(now.time()) / 300) * 300)
    if first >= last:
        raise ApiError(422, "too_late", "There is no time left on this day." if first > _seconds(s.depart)
                       else "Vehicles must leave before they are back.", fields={"back_by": "Too early"})
    ids = sorted(set(ids))
    inputs = lambda: (waiting(db, company, warehouse_id, ids), free(db, company, warehouse_id, day))  # noqa: E731
    before = inputs()
    todo, (vehicles, drivers) = before
    if len(todo) != len(ids):
        raise _changed()
    if not vehicles or not drivers:
        raise ApiError(409, "none_free", f"No {'driver' if vehicles else 'vehicle'} of this warehouse is free on this day.")
    if missing := sorted({v.fuel_type for v in vehicles} - set(s.fuel_prices)):
        raise ApiError(422, "fuel_price_needed", f"Enter the price of {' and '.join(missing)}.",
                       fields={f"fuel_prices.{f}": "Needed" for f in missing})
    pay = sum(d.cost_per_trip for d in drivers) / len(drivers)
    trucks = [routing.Truck(float(v.capacity_kg), float(v.capacity_m3), float(s.fuel_prices[v.fuel_type] / v.km_per_litre),
                            float(v.fixed_cost_per_trip + pay)) for v in vehicles]
    jobs, parts, left = [], [], []
    for o in todo:
        if o.problem:
            left.append((o, o.problem))
            continue
        pieces = routing.split([line[:4] for line in o.lines], trucks)
        if pieces is None:
            left.append((o, "One unit is too large for every free vehicle"))
            continue
        size = {p: (kg, m3) for p, _, kg, m3, _ in o.lines}
        for piece in pieces:
            kg, m3 = (sum(float(q) * size[p][i] for p, q in piece) for i in (0, 1))
            jobs.append(routing.Job(o.id, kg, m3, *o.place, _seconds(o.open) if o.open else 0,
                                    _seconds(o.close) if o.close else 86_400, 1 + o.priority))
            parts.append((o, piece))
    depot, speed, service = (float(warehouse.latitude), float(warehouse.longitude)), float(s.speed_kmh), s.service_min * 60
    db.commit()                                 # nothing was written: free the connection while the planner works
    dist, method = roads.distances([depot, *((j.lat, j.lon) for j in jobs)])
    trips, dropped = routing.solve(depot, jobs, trucks, s.trips, first, last, speed, service, len(drivers), dist)
    for o in {parts[n][0].id: parts[n][0] for n in dropped}.values():
        _, (arrives,), back = routing.timetable(depot, [(*o.place, _seconds(o.open) if o.open else 0)], first, speed, service, dist)
        late = arrives > (_seconds(o.close) if o.close else 86_400) or back > last
        left.append((o, "Cannot be reached in its delivery window on this day" if late else "No room or time left in the free vehicles"))

    _lock(db, warehouse_id)
    db.execute(select(SalesOrder.id).where(SalesOrder.company_id == company, SalesOrder.id.in_(ids)).order_by(SalesOrder.id).with_for_update())
    if inputs() != before:
        raise _changed()
    count = defaultdict(int)
    for t in trips:
        count[t.truck] += 1
    who = dict(zip(sorted(count, key=lambda t: -count[t]), drivers))       # the cheapest driver where most trips are
    made = []
    for t in sorted(trips, key=lambda t: (t.start, t.truck)):
        v = vehicles[t.truck]
        route = DeliveryRoute(company_id=company, number=orders.next_number(db, company, "DR"), route_date=day, warehouse_id=warehouse_id,
                              vehicle_id=v.id, driver_id=who[t.truck].id, distance_method=method, speed_kmh=s.speed_kmh,
                              service_min=s.service_min, fuel_price=s.fuel_prices[v.fuel_type], start_at=_moment(day, t.start, zone),
                              return_at=_moment(day, t.start, zone), distance_km=0, duration_min=0, load_kg=0, load_m3=0)
        db.add(route)
        db.flush()
        for n, j in enumerate(t.jobs, 1):
            stop = DeliveryOrder(company_id=company, route_id=route.id, sales_order_id=jobs[j].order, stop_sequence=n, status="planned",
                                 weight_kg=round(Decimal(jobs[j].kg), 6), volume_m3=round(Decimal(jobs[j].m3), 6), due_date=day)
            db.add(stop)
            db.flush()
            db.add_all(DeliveryItem(company_id=company, delivery_id=stop.id, product_id=p, quantity=q) for p, q in parts[j][1])
        db.flush()
        _recalculate(db, route, zone, (dist, method))
        made.append(route.id)
    db.execute(update(Company).where(Company.id == company).values(routing={
        "depart": f"{s.depart:%H:%M}", "back_by": f"{s.back_by:%H:%M}", "speed_kmh": str(s.speed_kmh), "service_min": s.service_min,
        "trips": s.trips, "fuel_prices": (user.company.routing or {}).get("fuel_prices", {}) | {k: str(v) for k, v in s.fuel_prices.items()}}))
    db.flush()
    return made, left


def _changed() -> ApiError:
    return ApiError(409, "changed", "Orders, vehicles or drivers have changed in the meantime. Reload and plan again.")


def _recalculate(db: Session, route: DeliveryRoute, zone: ZoneInfo, measured: tuple | None = None) -> None:
    """Times, distance, load and cost from the stops that are still on the route."""
    rows = db.execute(select(DeliveryOrder, Retailer.latitude, Retailer.longitude, Retailer.window_open)
                      .join(SalesOrder, SalesOrder.id == DeliveryOrder.sales_order_id).join(Retailer, Retailer.id == SalesOrder.retailer_id)
                      .where(DeliveryOrder.route_id == route.id, DeliveryOrder.status == "planned").order_by(DeliveryOrder.stop_sequence)).all()
    warehouse, vehicle = db.get(Warehouse, route.warehouse_id), db.get(Vehicle, route.vehicle_id)
    driver = db.get(Driver, route.driver_id)
    if any(None in (r.latitude, r.longitude) for r in rows) or warehouse.latitude is None or warehouse.longitude is None:
        raise ApiError(409, "place_needed", "A location of this route was removed. Cancel the route and plan again.")
    start = _seconds(route.start_at.astimezone(zone).time())
    depot = (float(warehouse.latitude), float(warehouse.longitude))
    dist, route.distance_method = measured or roads.distances([depot, *((float(r.latitude), float(r.longitude)) for r in rows)])
    km, arrivals, back = routing.timetable(depot,
                                           [(float(r.latitude), float(r.longitude), _seconds(r.window_open) if r.window_open else 0) for r in rows],
                                           start, float(route.speed_kmh), route.service_min * 60, dist)
    for r, at in zip(rows, arrivals):
        r[0].planned_arrival = _moment(route.route_date, at, zone)
    route.return_at, route.duration_min = _moment(route.route_date, back, zone), round(Decimal(back - start) / 60, 2)
    route.distance_km = round(Decimal(km), 2)
    route.load_kg, route.load_m3 = sum(r[0].weight_kg for r in rows), sum(r[0].volume_m3 for r in rows)
    route.fuel_cost = round(route.distance_km / vehicle.km_per_litre * route.fuel_price, 2)
    route.total_cost = route.fuel_cost + vehicle.fixed_cost_per_trip + driver.cost_per_trip
    db.flush()


def get(db: Session, user: User, route_id: int, *allowed: str) -> DeliveryRoute:
    """Locks the routes of the warehouse, then reads the route."""
    mine = (DeliveryRoute.id == route_id, DeliveryRoute.company_id == user.company_id)
    warehouse_id = db.scalar(select(DeliveryRoute.warehouse_id).where(*mine))
    if warehouse_id is None:
        raise ApiError(404, "not_found", "This route does not exist.")
    _lock(db, warehouse_id)
    route = db.scalar(select(DeliveryRoute).where(*mine).execution_options(populate_existing=True))
    if route.status not in allowed:
        raise ApiError(409, "wrong_status", f"This route is {route.status}. Reload the page to see its current state.")
    return route


def _stops(db: Session, *where) -> list[DeliveryOrder]:
    return list(db.scalars(select(DeliveryOrder).where(*where).order_by(DeliveryOrder.id).execution_options(populate_existing=True)))


def _lock_orders(db: Session, user: User, route: DeliveryRoute, ids) -> dict[int, SalesOrder]:
    """Orders by id, then all their stock by id, so that several orders in one step cannot deadlock with other users."""
    found = {i: orders.get(db, user, i) for i in sorted(set(ids))}
    lock_rows(db, route.warehouse_id, db.scalars(select(SalesOrderItem.product_id).where(SalesOrderItem.order_id.in_(found))).all())
    return found


def assign(db: Session, user: User, route_id: int, driver_id: int) -> DeliveryRoute:
    route = get(db, user, route_id, "planned")
    driver = owned(db, Driver, user.company_id, driver_id, "driver_id", active=True)
    if driver.warehouse_id != route.warehouse_id:
        raise ApiError(422, "other_warehouse", "This driver belongs to another warehouse.", fields={"driver_id": "Other warehouse"})
    R = DeliveryRoute
    if number := db.scalar(select(R.number).where(R.driver_id == driver.id, R.id != route.id, R.status.in_(ACTIVE),
                                                  R.start_at < route.return_at, R.return_at > route.start_at).limit(1)):
        raise ApiError(409, "driver_busy", f"This driver is on route {number} at that time.", fields={"driver_id": "Busy at that time"})
    route.driver_id = driver.id
    db.flush()
    _recalculate(db, route, ZoneInfo(user.company.timezone))
    return route


def load_now(db: Session, route: DeliveryRoute) -> tuple[Decimal, Decimal, Vehicle]:
    """(kg, m3, vehicle) with today's product sizes and vehicle limits, which may have been corrected since planning."""
    total = lambda size, planned: func.coalesce(func.sum(DeliveryItem.quantity * size), planned)  # noqa: E731
    kg, m3 = db.execute(select(total(Product.weight_kg, route.load_kg), total(Product.volume_m3, route.load_m3))
                        .select_from(DeliveryItem).join(Product, Product.id == DeliveryItem.product_id)
                        .join(DeliveryOrder, DeliveryOrder.id == DeliveryItem.delivery_id)
                        .where(DeliveryOrder.route_id == route.id, DeliveryOrder.status == "planned")).one()
    vehicle = db.scalar(select(Vehicle).where(Vehicle.id == route.vehicle_id).execution_options(populate_existing=True))
    return kg, m3, vehicle


def dispatch(db: Session, user: User, route_id: int) -> DeliveryRoute:
    route = get(db, user, route_id, "planned")
    if route.route_date > today(user.company):
        raise ApiError(409, "not_today", f"This route is planned for {route.route_date:%d %b %Y}.")
    R = DeliveryRoute
    if number := db.scalar(select(R.number).where(R.status == "dispatched", (R.vehicle_id == route.vehicle_id) | (R.driver_id == route.driver_id)).limit(1)):
        raise ApiError(409, "still_out", f"The vehicle or driver is still out on route {number}. Record its deliveries first.")
    kg, m3, vehicle = load_now(db, route)
    if kg > vehicle.capacity_kg or m3 > vehicle.capacity_m3:
        raise ApiError(409, "overloaded", f"Vehicle {vehicle.code} would be overloaded: {kg:.0f} of {vehicle.capacity_kg:.0f} kg, "
                       f"{m3:.2f} of {vehicle.capacity_m3:.2f} m³. Take an order off the route.")
    stops = _stops(db, DeliveryOrder.route_id == route.id, DeliveryOrder.status == "planned")
    for i, order in _lock_orders(db, user, route, [d.sales_order_id for d in stops]).items():
        if order.status == "confirmed":         # otherwise another part of it has already left, and its stock with it
            orders.dispatch(db, user, i)
    for d in stops:
        d.status = "dispatched"
    route.status = "dispatched"
    db.flush()
    return route


def _settle(db: Session, user: User, order_id: int) -> None:
    """Book the result on the order once no part of it is planned or on the road."""
    parts = _stops(db, DeliveryOrder.sales_order_id == order_id, DeliveryOrder.status != "cancelled", ~DeliveryOrder.settled)
    if any(d.status in ACTIVE for d in parts):
        return
    failed = [d.id for d in parts if d.status == "failed"]
    if len(failed) == len(parts):
        orders.undo_dispatch(db, user, order_id)
    else:
        orders.deliver(db, user, order_id)
        for item, quantity in db.execute(
                select(SalesOrderItem.id, func.sum(DeliveryItem.quantity)).join(DeliveryItem, DeliveryItem.product_id == SalesOrderItem.product_id)
                .where(SalesOrderItem.order_id == order_id, DeliveryItem.delivery_id.in_(failed)).group_by(SalesOrderItem.id)
                .order_by(SalesOrderItem.id)).all():
            orders.add_return(db, user, order_id, item, quantity, "Not delivered", "restock")
    for d in parts:
        d.settled = True
    db.flush()


def outcome(db: Session, user: User, route_id: int, ids: list[int], delivered: bool) -> DeliveryRoute:
    route = get(db, user, route_id, "dispatched")
    stops = _stops(db, DeliveryOrder.route_id == route.id, DeliveryOrder.status == "dispatched")
    chosen = [d for d in stops if d.id in set(ids)]
    if len(chosen) != len(set(ids)):
        raise ApiError(409, "wrong_status", "A result was already recorded. Reload the page to see the current state.")
    _lock_orders(db, user, route, [d.sales_order_id for d in chosen])
    for d in chosen:
        d.status, d.delivered_at = ("delivered", datetime.now(timezone.utc)) if delivered else ("failed", None)
    if len(chosen) == len(stops):
        route.status = "completed"
    db.flush()
    for i in sorted({d.sales_order_id for d in chosen}):
        _settle(db, user, i)
    return route


def take_off(db: Session, user: User, route_id: int, ids: list[int] | None = None) -> DeliveryRoute:
    """Remove deliveries (None: all, which cancels the route). An order that has not left yet leaves all its routes and
    waits for the next plan. If a part has already left, only this part stays behind."""
    route = get(db, user, route_id, "planned")
    chosen = _stops(db, DeliveryOrder.route_id == route.id, DeliveryOrder.status == "planned", *([DeliveryOrder.id.in_(ids)] if ids else []))
    if ids and len(chosen) != len(set(ids)):
        raise ApiError(409, "wrong_status", "This delivery is no longer on the route. Reload the page.")
    touched = {route.id}
    for i, order in _lock_orders(db, user, route, [d.sales_order_id for d in chosen]).items():
        if order.status == "confirmed":
            for d in _stops(db, DeliveryOrder.sales_order_id == i, DeliveryOrder.status == "planned"):
                d.status = "cancelled"
                touched.add(d.route_id)
            db.flush()
        else:
            for d in chosen:
                if d.sales_order_id == i:
                    d.status, d.stop_sequence = "failed", None      # it was never on the vehicle, so it bears no trip cost
            db.flush()
            _settle(db, user, i)
    for r in db.scalars(select(DeliveryRoute).where(DeliveryRoute.id.in_(touched)).order_by(DeliveryRoute.id)
                        .execution_options(populate_existing=True)).all():
        if _stops(db, DeliveryOrder.route_id == r.id, DeliveryOrder.status == "planned"):
            _recalculate(db, r, ZoneInfo(user.company.timezone))
        else:
            r.status = "cancelled"
    db.flush()
    return route
