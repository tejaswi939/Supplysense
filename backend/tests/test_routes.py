import threading
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models import Company, DeliveryRoute
from app.services import delivery, roads, routing
from app.services.routing import Job, Truck, km, solve, split, timetable

DAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()
NEXT = str(DAY + timedelta(days=1))
HUB = (17.40, 78.40)
H = 3600
VAN = Truck(100, 10, 8, 500)


def code(r):
    return r.status_code, r.json()["error"]["code"]


def job(order, lat=0.0, lon=0.0, kg=10, m3=1, open=0, close=24 * H, **more):
    return Job(order, kg, m3, HUB[0] + lat, HUB[1] + lon, open, close, **more)


# --- the optimiser ---

def test_distance_is_an_estimate_from_coordinates():
    assert km(HUB, HUB) == 0
    assert km((17.0, 78.0), (18.0, 78.0)) == pytest.approx(111.2 * 1.3, rel=0.01)


def test_waits_for_the_opening_time():
    total, arrivals, back = timetable(HUB, [(17.5, 78.4, 10 * H)], 9 * H, 30, 600)
    one = km(HUB, (17.5, 78.4))
    assert total == pytest.approx(2 * one) and arrivals == [10 * H]
    assert back == 10 * H + 600 + round(one / 30 * H)


def test_neighbours_share_a_vehicle_and_limits_hold():
    jobs = [job(1, 0.1), job(2, 0.11), job(3, -0.1), job(4, -0.11, kg=95)]
    trips, left = solve(HUB, jobs, [VAN], 3, 8 * H, 20 * H, 30, 600, 1)
    assert left == [] and sorted(sorted(jobs[j].order for j in t.jobs) for t in trips) in ([[1, 2], [3], [4]], [[1, 2, 3], [4]])
    assert all(sum(jobs[j].kg for j in t.jobs) <= VAN.kg for t in trips)


def test_second_trip_starts_after_the_first_is_back():
    jobs = [job(1, 0.1, kg=90), job(2, 0.1, kg=90)]
    trips, left = solve(HUB, jobs, [VAN], 2, 8 * H, 20 * H, 30, 600, 1)
    a, b = sorted(trips, key=lambda t: t.start)
    back = timetable(HUB, [(jobs[j].lat, jobs[j].lon, 0) for j in a.jobs], a.start, 30, 600)[2]
    assert left == [] and b.start >= back + routing.RELOAD - 2
    assert len(solve(HUB, jobs, [VAN], 1, 8 * H, 20 * H, 30, 600, 1)[1]) == 1


def test_delivery_windows_and_priority():
    late, early = job(1, 0.1, open=15 * H, close=16 * H), job(2, 0.1, open=8 * H, close=10 * H)
    trips, left = solve(HUB, [late, early], [VAN], 1, 8 * H, 20 * H, 30, 600, 1)
    assert left == [] and [t.jobs for t in trips] == [[1, 0]]
    assert solve(HUB, [job(1, 0.1, close=8 * H)], [VAN], 1, 8 * H, 20 * H, 30, 600, 1) == ([], [0])
    assert solve(HUB, [job(1, 0.1, kg=90), job(2, 0.1, kg=90, weight=5)], [VAN], 1, 8 * H, 20 * H, 30, 600, 1)[1] == [0]


def test_leaves_early_but_does_not_wait_at_a_closed_door():
    one = round(km(HUB, (HUB[0] + 0.1, HUB[1])) / 30 * H)
    start = lambda *jobs: solve(HUB, list(jobs), [VAN], 1, 8 * H, 20 * H, 30, 600, 1)[0][0].start  # noqa: E731
    assert start(job(1, 0.1)) == 8 * H
    assert start(job(1, 0.1, open=11 * H)) == 11 * H - one
    assert start(job(1, 0.1, close=9 * H), job(2, 0.1, open=12 * H)) == 9 * H - one          # the first shop closes early


def test_drivers_limit_the_vehicles_on_the_road():
    jobs = [job(i, 0.1, kg=90) for i in range(3)]
    trips, left = solve(HUB, jobs, [VAN] * 3, 1, 8 * H, 20 * H, 30, 600, 2)
    assert len(trips) == 2 and len(left) == 1


def test_parts_of_an_order_go_together_or_not_at_all():
    jobs = [job(1, 0.1, kg=90), job(1, 0.1, kg=90)]
    assert solve(HUB, jobs, [VAN], 1, 8 * H, 20 * H, 30, 600, 1) == ([], [0, 1])
    assert solve(HUB, jobs, [VAN], 2, 8 * H, 20 * H, 30, 600, 1)[1] == []


def test_an_order_in_parts_finds_its_place_next_to_others():
    big, small = Truck(1500, 8, 8, 1200), Truck(750, 4, 6, 900)
    jobs = [job(1, 0.2, kg=1200), job(2, 0.2, kg=300), job(3, 0.1, kg=500), job(4, 0.05, kg=1499), job(4, 0.05, kg=20)]
    trips, left = solve(HUB, jobs, [big, small, small], 2, 8 * H, 19 * H, 25, 900, 3)
    assert left == [] and sorted(j for t in trips for j in t.jobs) == [0, 1, 2, 3, 4]
    # only one of two large orders fits: the more urgent one goes, complete
    twice = [job(o, 0.1, kg=kg, weight=w) for o, w in ((1, 1), (2, 5)) for kg in (100, 100)]
    trips, left = solve(HUB, twice, [VAN], 3, 8 * H, 20 * H, 30, 600, 1)
    assert left == [0, 1] and len(trips) == 2


def test_split_only_when_needed():
    lines = [(1, Decimal(15), 10.0, 0.1), (2, Decimal(4), 5.0, 0.1)]
    assert split(lines, [VAN, Truck(200, 10, 8, 0)]) == [[(1, 15), (2, 4)]]
    assert split(lines, [VAN]) == [[(1, 10)], [(1, 5), (2, 4)]]
    assert split([(1, Decimal(2), 101.0, 0.1)], [VAN]) is None
    parts = split([(1, Decimal("2.5"), 60.0, 0.1)], [VAN])
    assert sum(q for p in parts for _, q in p) == Decimal("2.5") and all(float(q) * 60 <= 100 for p in parts for _, q in p)


# --- through the API ---

@pytest.fixture
def hub(shop):
    shop.ok("PATCH", f"/warehouses/{shop.wh}", latitude="17.4", longitude="78.4", capacity_m3="1000")
    shop.ok("PATCH", f"/products/{shop.product}", weight_kg="10")
    shop.ok("PATCH", f"/retailers/{shop.retailer}", latitude="17.5", longitude="78.4")
    shop.van = shop.ok("POST", "/vehicles", code="V1", warehouse_id=shop.wh, vehicle_type="van", capacity_kg="100", capacity_m3="5",
                       fuel_type="diesel", km_per_litre="10", fixed_cost_per_trip="200")["id"]
    shop.driver = shop.ok("POST", "/drivers", code="D1", name="Dev", warehouse_id=shop.wh, cost_per_trip="300", phone="9876543210")["id"]
    shop.move(quantity="100")
    return shop


def ready(shop, quantity="4", **more):
    o = shop.order(quantity, **more)
    assert shop.step(o, "confirm", allow_partial=False).status_code == 200
    return o["id"]


def plan(shop, *ids, day=NEXT, headers=None, **more):
    return shop.call("POST", "/routes/plan", headers, **{"warehouse_id": shop.wh, "day": day, "order_ids": list(ids), "depart": "00:00",
                                                         "back_by": "23:59", "fuel_prices": {"diesel": "90"}} | more)


def for_today(db, shop):
    """Planned for tomorrow, so that the time of day the test runs at does not matter; then moved to today."""
    for r in db.scalars(select(DeliveryRoute)):
        r.route_date = DAY
    db.commit()


def act(shop, route_id, name, **body):
    return shop.call("POST", f"/routes/{route_id}/{name}", **body)


def order(shop, i):
    return shop.ok("GET", f"/sales/orders/{i}")


def test_plan_shows_time_cost_and_load(hub):
    i = ready(hub)
    before = hub.ok("GET", f"/routes/planning?warehouse_id={hub.wh}&day={NEXT}")
    assert (before["vehicles"], before["drivers"], before["fuels"], before["total"]) == (1, 1, ["diesel"], 1)
    assert (before["orders"][0]["weight_kg"], before["orders"][0]["problem"]) == (40, None)
    r = plan(hub, i, speed_kmh="30", service_min=20)
    assert r.status_code == 201, r.text
    row, = r.json()["routes"]
    distance = 2 * km((17.4, 78.4), (17.5, 78.4))
    assert (row["number"], row["status"], row["driver_name"], row["stops"], row["load_kg"]) == ("DR-000001", "planned", "Dev", 1, "40.000000")
    assert float(row["distance_km"]) == pytest.approx(distance, abs=0.01)
    assert float(row["fuel_cost"]) == pytest.approx(distance / 10 * 90, abs=0.06)
    assert float(row["total_cost"]) == pytest.approx(float(row["fuel_cost"]) + 500)
    d = hub.ok("GET", f"/routes/{row['id']}")
    took = datetime.fromisoformat(d["return_at"]) - datetime.fromisoformat(d["start_at"])
    assert took.total_seconds() == pytest.approx(distance / 30 * 3600 + 1200, abs=3)
    stop, = d["deliveries"]
    assert (stop["order_id"], stop["is_part"], stop["items"][0]["quantity"]) == (i, False, "4.000")
    after = hub.ok("GET", f"/routes/planning?warehouse_id={hub.wh}&day={NEXT}")
    assert (after["orders"], after["vehicles"], after["drivers"]) == ([], 0, 0)
    assert after["settings"]["speed_kmh"] == "30" and after["settings"]["fuel_prices"] == {"diesel": "90"}
    assert order(hub, i)["deliveries"][0]["route_number"] == "DR-000001"


def test_from_plan_to_delivered(hub, db):
    i = ready(hub)
    route = plan(hub, i).json()["routes"][0]["id"]
    assert code(act(hub, route, "dispatch")) == (409, "not_today")
    for name in ("dispatch", "reopen", "cancel"):
        assert code(hub.step({"id": i}, name)) == (409, "on_route")
    for_today(db, hub)
    d = act(hub, route, "dispatch").json()
    assert d["status"] == "dispatched" and order(hub, i)["status"] == "dispatched" and hub.stock()["on_hand"] == 96
    assert code(act(hub, route, "cancel")) == (409, "wrong_status") and code(hub.step({"id": i}, "deliver")) == (409, "on_route")
    ids = [s["id"] for s in d["deliveries"]]
    d = act(hub, route, "outcome", delivery_ids=ids, outcome="delivered").json()
    assert (d["status"], d["delivered"], order(hub, i)["status"]) == ("completed", 1, "delivered")
    assert code(act(hub, route, "outcome", delivery_ids=ids, outcome="failed")) == (409, "wrong_status")


def test_failed_delivery_returns_to_stock_and_can_be_planned_again(hub, db):
    i = ready(hub)
    for attempt in ("failed", "failed", "delivered"):
        route = plan(hub, i).json()["routes"][0]["id"]
        for_today(db, hub)
        stops = act(hub, route, "dispatch").json()["deliveries"]
        act(hub, route, "outcome", delivery_ids=[stops[0]["id"]], outcome=attempt)
        s = hub.stock()
        assert (order(hub, i)["status"], s["on_hand"], s["reserved"]) == (("confirmed", 100, 4) if attempt == "failed" else ("delivered", 96, 0))
    assert [d["status"] for d in order(hub, i)["deliveries"]] == ["failed", "failed", "delivered"]


def test_large_order_is_split_and_partly_delivered(hub, db):
    i = ready(hub, "15")
    r = plan(hub, i).json()
    a, b = r["routes"]
    assert r["left"] == [] and sorted(float(x["load_kg"]) for x in (a, b)) == [50, 100]
    for_today(db, hub)
    d = act(hub, a["id"], "dispatch").json()
    assert d["deliveries"][0]["is_part"] and hub.stock()["on_hand"] == 85
    assert code(act(hub, b["id"], "dispatch")) == (409, "still_out")
    act(hub, a["id"], "outcome", delivery_ids=[d["deliveries"][0]["id"]], outcome="delivered")
    assert order(hub, i)["status"] == "dispatched"
    d = act(hub, b["id"], "dispatch").json()
    act(hub, b["id"], "outcome", delivery_ids=[d["deliveries"][0]["id"]], outcome="failed")
    o, back = order(hub, i), float(b["load_kg"]) / 10
    assert o["status"] == "delivered" and float(o["items"][0]["qty_returned"]) == back and o["returns"][0]["reason"] == "Not delivered"
    assert hub.stock()["on_hand"] == 85 + back


def test_cancelling_one_part(hub, db):
    i = ready(hub, "15")
    a, b = plan(hub, i).json()["routes"]
    assert act(hub, a["id"], "cancel").json()["status"] == "cancelled"
    assert hub.ok("GET", f"/routes/{b['id']}")["status"] == "cancelled"            # no part of the order has left
    a, b = plan(hub, i).json()["routes"]
    for_today(db, hub)
    d = act(hub, a["id"], "dispatch").json()
    assert act(hub, b["id"], "cancel").json()["status"] == "cancelled"
    act(hub, a["id"], "outcome", delivery_ids=[d["deliveries"][0]["id"]], outcome="delivered")
    o = order(hub, i)
    assert o["status"] == "delivered" and float(o["items"][0]["qty_returned"]) == float(b["load_kg"]) / 10


def test_take_one_order_off(hub):
    far = hub.ok("POST", "/retailers", code="R2", name="Far Shop", warehouse_id=hub.wh, latitude="17.9", longitude="78.4")["id"]
    i, j = ready(hub, "2"), ready(hub, "2", retailer_id=far)
    r = plan(hub, i, j)
    assert r.status_code == 201, r.text
    row, = r.json()["routes"]
    stop = next(s for s in hub.ok("GET", f"/routes/{row['id']}")["deliveries"] if s["order_id"] == j)
    d = act(hub, row["id"], "take-off", delivery_ids=[stop["id"]]).json()
    assert (d["stops"], d["load_kg"], d["status"]) == (1, "20.000000", "planned") and float(d["distance_km"]) < float(row["distance_km"]) / 2
    assert hub.ok("GET", f"/routes/planning?warehouse_id={hub.wh}&day={NEXT}")["orders"][0]["id"] == j
    assert hub.step({"id": j}, "reopen").status_code == 200 and hub.stock()["reserved"] == 2
    # the draft can still be edited, although a cancelled delivery remembers its products
    hub.ok("PUT", f"/sales/orders/{j}", retailer_id=far, items=[{"product_id": hub.product, "quantity": "1"}])


def test_orders_that_cannot_be_planned_say_why(hub):
    bare = hub.ok("POST", "/retailers", code="R2", name="No Place", warehouse_id=hub.wh)["id"]
    closed = hub.ok("POST", "/retailers", code="R3", name="Closed", warehouse_id=hub.wh, latitude="17.5", longitude="78.4",
                    window_open="00:01", window_close="00:02")["id"]
    light = hub.add_product("P2")
    heavy = hub.add_product("P3", weight_kg="101")
    for p in (light, heavy):
        hub.move(product_id=p)
    line = lambda p: {"items": [{"product_id": p, "quantity": "1"}]}  # noqa: E731
    ids = [ready(hub, retailer_id=bare), ready(hub, **line(light)), ready(hub, **line(heavy)), ready(hub, retailer_id=closed)]
    full = [ready(hub, "9") for _ in range(2)]
    r = plan(hub, *ids, *full, trips=1).json()
    why = {x["order_id"]: x["reason"] for x in r["left"]}
    assert "latitude" in why[ids[0]] and "Product P2" in why[ids[1]] and "too large" in why[ids[2]] and "window" in why[ids[3]]
    assert len(r["routes"]) == 1 and [w for k, w in why.items() if k in full] == ["No room or time left in the free vehicles"]


def test_checks_on_input(hub):
    i = ready(hub)
    r = plan(hub, i, fuel_prices={})
    assert code(r) == (422, "fuel_price_needed") and "fuel_prices.diesel" in r.json()["error"]["fields"]
    assert code(plan(hub, i, day=str(DAY - timedelta(days=1)))) == (422, "past_date")
    assert code(plan(hub, i, depart="10:00", back_by="09:00")) == (422, "too_late")
    assert code(plan(hub, i, 999999)) == (409, "changed")
    plan(hub, i)
    assert code(plan(hub, i)) == (409, "changed")
    assert code(plan(hub, ready(hub))) == (409, "none_free")
    assert code(hub.call("PATCH", f"/vehicles/{hub.van}", is_active=False)) == (409, "on_route")


def test_driver_can_be_changed(hub):
    route = plan(hub, ready(hub)).json()["routes"][0]
    other = hub.ok("POST", "/drivers", code="D2", name="Esha", warehouse_id=hub.wh, cost_per_trip="100")["id"]
    d = hub.ok("PUT", f"/routes/{route['id']}/driver", driver_id=other)
    assert d["driver_name"] == "Esha" and float(d["total_cost"]) == pytest.approx(float(route["total_cost"]) - 200)


def test_who_may_do_and_see_what(hub, register):
    i = ready(hub)
    viewer, sales = hub.sign_in("Viewer"), hub.sign_in("Sales", "s@acme.example")
    assert plan(hub, i, headers=viewer).status_code == 403
    route = plan(hub, i, headers=hub.sign_in("Warehouse", "w@acme.example")).json()["routes"][0]
    assert route["total_cost"] is not None
    seen = hub.call("GET", f"/routes/{route['id']}", viewer).json()
    assert seen["total_cost"] is None and seen["fuel_cost"] is None
    assert hub.call("GET", "/vehicles", viewer).json()["items"][0]["fixed_cost_per_trip"] is None
    assert hub.call("GET", "/routes", sales).status_code == 403
    other = register("Other", "o@other.example")
    assert hub.call("GET", f"/routes/{route['id']}", other).status_code == 404
    assert hub.call("POST", f"/routes/{route['id']}/cancel", other).status_code == 404
    assert hub.call("GET", "/routes", other).json()["total"] == 0
    assert hub.call("GET", f"/routes/planning?warehouse_id={hub.wh}&day={NEXT}", other).status_code == 422


def test_changes_while_the_plan_is_computed_are_noticed(hub, db, monkeypatch):
    i = ready(hub)
    real = routing.solve

    def slow(*args):
        hub.step({"id": i}, "reopen")
        return real(*args)
    monkeypatch.setattr(delivery.routing, "solve", slow)
    assert code(plan(hub, i)) == (409, "changed")
    assert db.scalar(select(func.count()).select_from(DeliveryRoute)) == 0


def test_two_plans_at_the_same_moment(engine, monkeypatch):
    """The same order and vehicle, planned by two people at once: one plan is saved, the other person is told."""
    from app.models import Category, Driver, Product, Retailer, SalesOrder, SalesOrderItem, Vehicle, Warehouse
    with Session(engine) as s:
        c = Company(name="route race")
        s.add(c)
        s.flush()
        w = Warehouse(company_id=c.id, code="W", name="W", capacity_m3=10, latitude=17.4, longitude=78.4)
        k = Category(company_id=c.id, name="K")
        s.add_all([w, k])
        s.flush()
        p = Product(company_id=c.id, sku="P", name="P", category_id=k.id, gst_rate=0, purchase_cost=1, selling_price=2, weight_kg=1, volume_m3=0.01)
        r = Retailer(company_id=c.id, code="R", name="R", warehouse_id=w.id, latitude=17.5, longitude=78.4)
        s.add_all([p, r, Vehicle(company_id=c.id, code="V", warehouse_id=w.id, vehicle_type="van", capacity_kg=10, capacity_m3=1, km_per_litre=10, fuel_type="diesel"),
                   Driver(company_id=c.id, code="D", name="D", warehouse_id=w.id)])
        s.flush()
        o = SalesOrder(company_id=c.id, number="SO-1", retailer_id=r.id, warehouse_id=w.id, order_date=DAY, status="confirmed")
        s.add(o)
        s.flush()
        s.add(SalesOrderItem(company_id=c.id, order_id=o.id, product_id=p.id, qty_ordered=1, qty_fulfilled=1, unit_price=2, gst_rate=0))
        s.commit()
        company, warehouse, order_id = c.id, w.id, o.id
    both, real, results = threading.Barrier(2), routing.solve, []

    def together(*args):
        out = real(*args)
        both.wait(20)
        return out
    monkeypatch.setattr(delivery.routing, "solve", together)
    s_ = delivery.Settings(datetime.min.time(), datetime.max.time(), Decimal(30), 10, 1, {"diesel": Decimal(90)})
    user = SimpleNamespace(company_id=company, company=SimpleNamespace(timezone="Asia/Kolkata", routing=None))

    def work():
        with Session(engine) as s:
            try:
                made, _ = delivery.plan(s, user, warehouse, DAY + timedelta(days=1), [order_id], s_)
                s.commit()
                results.append(len(made))
            except ApiError as e:
                results.append(e.code)
    threads = [threading.Thread(target=work) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results, key=str) == [1, "changed"]
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(DeliveryRoute).where(DeliveryRoute.company_id == company)) == 1


# --- road distances ---

class Osrm:
    """Answers like an OSRM server: every way is twice as long as the straight line, and 1 km longer going north."""

    def __init__(self, monkeypatch, **more):
        self.asked, self.more = [], more
        monkeypatch.setattr(roads.settings, "osrm_url", "http://osrm.test/")
        monkeypatch.setattr(roads.httpx, "get", self)

    def __call__(self, url, params, timeout):
        self.asked.append(url)
        if self.more.get("down"):
            raise roads.httpx.ConnectError("no")
        places = [tuple(map(float, reversed(p.split(",")))) for p in url.split("/driving/")[1].split(";")]
        way = lambda a, b: None if a != b and self.more.get("island") else 1000 * (2 * km(a, b) / 1.3 + (b[0] > a[0]))  # noqa: E731
        return roads.httpx.Response(200, request=roads.httpx.Request("GET", url), json={
            "code": "Ok", "distances": [[way(a, b) for b in places] for a in places], "sources": [{"distance": self.more.get("off", 3)} for _ in places]})


def test_road_distances_are_used_and_labelled(hub, monkeypatch):
    osrm = Osrm(monkeypatch)
    row, = plan(hub, ready(hub)).json()["routes"]
    straight = km((17.4, 78.4), (17.5, 78.4)) / 1.3
    assert float(row["distance_km"]) == pytest.approx(4 * straight + 1, abs=0.01)
    assert len(osrm.asked) == 1 and osrm.asked[0] == "http://osrm.test/table/v1/driving/78.400000,17.400000;78.400000,17.500000"
    d = hub.ok("GET", f"/routes/{row['id']}")
    assert d["on_roads"] and (d["latitude"], d["deliveries"][0]["latitude"]) == (17.4, 17.5)


@pytest.mark.parametrize("problem", [{"down": True}, {"island": True}, {"off": 9000}])
def test_without_a_complete_answer_the_estimate_is_used(hub, monkeypatch, problem):
    Osrm(monkeypatch, **problem)
    row, = plan(hub, ready(hub)).json()["routes"]
    assert float(row["distance_km"]) == pytest.approx(2 * km((17.4, 78.4), (17.5, 78.4)), abs=0.01)
    assert not hub.ok("GET", f"/routes/{row['id']}")["on_roads"]


def test_nothing_is_sent_without_a_server(hub, monkeypatch):
    monkeypatch.setattr(roads.httpx, "get", lambda *a, **k: pytest.fail("a location was sent"))
    assert plan(hub, ready(hub)).status_code == 201


def test_the_optimiser_follows_the_given_distances():
    a, b, c = job(1, 0.1), job(2, 0.2), job(3, 0.3)
    # a river: from the hub only c is near, then b, then a
    order = {HUB: 0, (c.lat, c.lon): 1, (b.lat, b.lon): 2, (a.lat, a.lon): 3}
    dist = lambda x, y: 0.0 if x == y else 5.0 if order[y] == (order[x] + 1) % 4 else 60.0  # noqa: E731
    trips, left = solve(HUB, [a, b, c], [VAN], 1, 8 * H, 20 * H, 30, 600, 1, dist)
    assert left == [] and [t.jobs for t in trips] == [[2, 1, 0]]
