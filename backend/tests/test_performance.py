import math
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.models import Alert, DeliveryRoute, InventoryTransaction, PurchaseOrder, SalesOrder
from app.services.alerts import unusual
from test_imports import send
from test_replenishment import forecast, store                                   # noqa: F401
from test_routes import DAY, act, code, for_today, hub, order, plan, ready       # noqa: F401


def history(shop, *rows):
    """(days ago, units)"""
    text = "order_number,order_date,retailer_code,sku,quantity,unit_price\n"
    r = send(shop, "sales", text + "".join(f"H{i},{DAY - timedelta(days=d)},R1,P1,{q},100\n" for i, (d, q) in enumerate(rows)))
    assert r.json()["saved"], r.text


def arrived(shop, db, days, quantity):
    """Goods that came in days ago. The ledger cannot be changed afterwards, so the row is written with its old date."""
    db.add(InventoryTransaction(company_id=shop.ok("GET", "/company")["id"], txn_date=DAY - timedelta(days=days), warehouse_id=shop.wh, product_id=shop.product,
                                txn_type="OPENING", quantity=quantity))
    db.commit()


def check(shop):
    result = shop.ok("POST", "/alerts/check")
    return result, {a["alert_type"]: a for a in shop.ok("GET", "/alerts?size=100")["items"]}


def test_stock_age_excess_and_best_order(shop, db):
    history(shop, (100, 5), (30, 90))                                             # 90 in 90 days: one a day
    arrived(shop, db, 95, 50)
    shop.move(quantity="100")
    shop.move("adjustment", "-20", note="count")                                    # first in, first out: 30 of the old ones are left
    r = shop.ok("GET", "/performance/stock")
    row, = r["rows"]
    assert (row["on_hand"], row["per_day"], row["days_left"], row["oldest"], row["excess"], row["dead"]) == (130, 1, 130, 95, 40, False)
    assert [a["units"] for a in r["ageing"]] == [100, 0, 0, 30] and r["excess_value"] == 40 * 80
    assert row["eoq"] is None and len(r["eoq_missing"]) == 2
    shop.ok("PATCH", "/company", order_cost="200")
    shop.ok("PATCH", f"/warehouses/{shop.wh}", holding_rate_annual="0.2")
    r = shop.ok("GET", "/performance/stock?show=excess")
    assert r["rows"][0]["eoq"] == pytest.approx(math.sqrt(2 * 365 * 200 / (0.2 * 80))) and r["eoq_missing"] == []
    assert shop.ok("GET", "/performance/stock?show=dead")["rows"] == []


def test_dead_stock_needs_a_long_history(shop, db):
    arrived(shop, db, 200, 10)
    assert not shop.ok("GET", "/performance/stock")["rows"][0]["dead"]                # nothing was ever sold: maybe not entered yet
    history(shop, (150, 1))
    r = shop.ok("GET", "/performance/stock?show=dead")
    assert r["rows"][0]["dead"] and r["excess_value"] == 800
    assert "dead_stock" in check(shop)[1]


def purchase(shop, quantity="10", expected=None):
    o = shop.ok("POST", "/purchase-orders", supplier_id=shop.supplier, warehouse_id=shop.wh, items=[{"product_id": shop.product, "quantity": quantity, "unit_cost": "70"}],
                expected_date=str(expected) if expected else None)
    assert shop.call("POST", f"/purchase-orders/{o['id']}/place").status_code == 200
    return o["id"]


def test_late_suppliers(store, db):                                               # noqa: F811
    assert store.ok("GET", "/performance/suppliers")[0]["delay_rate"] is None       # no orders, no judgement
    good, late, open_ = (purchase(store, expected=DAY + timedelta(days=1)) for _ in range(3))
    past = lambda i, **kw: db.execute(update(PurchaseOrder).where(PurchaseOrder.id == i).values(order_date=DAY - timedelta(days=20), **kw))  # noqa: E731
    past(good, status="received", expected_date=DAY - timedelta(days=5), received_date=DAY - timedelta(days=6))
    past(late, status="received", expected_date=DAY - timedelta(days=5), received_date=DAY - timedelta(days=2))
    past(open_, expected_date=DAY - timedelta(days=9))
    db.commit()
    s, = store.ok("GET", "/performance/suppliers")
    assert (s["orders"], s["completed"], s["on_time"], s["overdue"], s["worst_delay"], s["days_taken"]) == (3, 2, 1, 1, 9, 16)
    assert s["delay_rate"] == pytest.approx(2 / 3)
    a = check(store)[1]["supplier_delay"]
    assert a["severity"] == "critical" and "9 days late" in a["title"] and a["details"]["path"] == f"/purchase-orders/{open_}"


def test_warehouse_space(shop):
    shop.move(quantity="950")                                                     # 9.5 of 10 m3
    w, = shop.ok("GET", "/performance/warehouses")
    assert (w["used"], w["orders"], w["fill_rate"], w["turns"]) == (pytest.approx(0.95), 0, None, None)
    assert "95% full" in check(shop)[1]["space"]["title"]


def test_alert_life(store, db):                                                   # noqa: F811
    result, found = check(store)
    assert "stockout" in result["skipped"] and "demand" in result["skipped"] and found == {}
    forecast(db, store)
    a = check(store)[1]["stockout"]
    assert a["severity"] == "critical" and "out of stock" in a["title"]
    assert check(store)[0]["new"] == 0                                            # found again, not repeated
    store.ok("PATCH", f"/alerts/{a['id']}", status="acknowledged")
    assert check(store)[1] == {} and store.ok("GET", "/alerts?status=acknowledged")["total"] == 1
    store.move(quantity="500")
    assert check(store)[0]["resolved"] == 1
    assert code(store.call("PATCH", f"/alerts/{a['id']}", status="open")) == (409, "wrong_status")
    store.move("adjustment", "-480", note="count")                                  # back again, as a new alert
    r, found = check(store)
    assert found["stockout"]["id"] != a["id"] and found["stockout"]["severity"] == "critical" and "movement" in found


def test_a_noted_alert_reopens_when_it_gets_worse(store, db):                      # noqa: F811
    forecast(db, store)
    store.move(quantity="35")
    a = check(store)[1]["stockout"]
    assert a["severity"] == "warning" and "3.5 days" in a["title"]
    store.ok("PATCH", f"/alerts/{a['id']}", status="acknowledged")
    store.move("damage", "20", note="fell")
    found = check(store)[1]
    assert (found["stockout"]["id"], found["stockout"]["severity"]) == (a["id"], "critical")


def test_a_check_that_did_not_run_closes_nothing(store, db):                       # noqa: F811
    forecast(db, store)
    check(store)
    db.execute(update(DeliveryRoute).values(route_date=DAY))
    from app.models import ForecastResult, ForecastRun
    db.execute(ForecastResult.__table__.delete())
    db.execute(ForecastRun.__table__.delete())
    db.commit()
    r, found = check(store)
    assert "stockout" in r["skipped"] and "stockout" in found


def test_expiry(shop):
    shop.ok("PATCH", f"/products/{shop.product}", shelf_life_days=100)
    r = shop.move(quantity="10", batch_code="B1", expiry_date=str(DAY + timedelta(days=5)))
    assert r.status_code == 201, r.text
    assert check(shop)[1]["expiry"]["severity"] == "critical"


def test_unusual_demand(shop):
    assert unusual([10] * 8, 30) == "spike" and unusual([10] * 8, 2) == "drop"
    assert unusual([10] * 8, 14) is None and unusual([1] * 8, 4) is None            # small, or small in units
    assert unusual([2, 40, 5, 33, 0, 38, 4, 30], 45) is None                       # always uneven
    history(shop, *((d, 60 if d < 8 else 10) for d in range(1, 80, 7)))
    assert "jumped" in check(shop)[1]["demand_spike"]["title"]


def test_an_overloaded_vehicle_cannot_leave(hub, db):                             # noqa: F811
    i = ready(hub)                                                                # 40 kg planned
    route = plan(hub, i).json()["routes"][0]["id"]
    for_today(db, hub)
    hub.ok("PATCH", f"/products/{hub.product}", weight_kg="30")                    # the weight was wrong: 120 of 100 kg
    a = check(hub)[1]["overload"]
    assert a["severity"] == "critical" and "120 of 100 kg" in a["title"]
    r = act(hub, route, "dispatch")
    assert code(r) == (409, "overloaded") and hub.stock()["on_hand"] == 100 and order(hub, i)["status"] == "confirmed"
    hub.ok("PATCH", f"/products/{hub.product}", weight_kg="10")
    assert act(hub, route, "dispatch").status_code == 200
    assert "overload" not in check(hub)[1]


def test_dashboard(hub, db):                                                      # noqa: F811
    d = hub.ok("GET", "/dashboard")
    assert (d["sales"]["orders"], d["deliveries"]["utilisation"], d["deliveries"]["success_rate"], d["forecast"], d["alerts"]["checked_at"]) == (0, None, None, None, None)
    route = plan(hub, ready(hub)).json()["routes"][0]["id"]
    for_today(db, hub)
    stops = act(hub, route, "dispatch").json()["deliveries"]
    act(hub, route, "outcome", delivery_ids=[stops[0]["id"]], outcome="delivered")
    d = hub.ok("GET", "/dashboard")
    assert (float(d["sales"]["revenue"]), d["sales"]["orders"], d["sales"]["fill_rate"]) == (400, 1, 1)
    assert (d["deliveries"]["routes"], d["deliveries"]["utilisation"], d["deliveries"]["success_rate"]) == (1, pytest.approx(0.4), 1)
    assert d["stock"]["value"] == 96 * 80 and d["purchasing"]["pending"] == 0
    other = hub.ok("POST", "/warehouses", code="W9", name="Empty", capacity_m3="5")["id"]
    d = hub.ok("GET", f"/dashboard?warehouse_id={other}")
    assert (d["sales"]["orders"], d["stock"]["value"], d["deliveries"]["routes"]) == (0, 0, 0)
    assert code(hub.call("GET", "/dashboard?date_from=2026-02-01&date_to=2026-01-01"))[0] == 422


def test_who_sees_what(hub, register):                                            # noqa: F811
    hub.move("adjustment", "-90", note="count")
    a = check(hub)[1]["movement"]
    sales, stock = hub.sign_in("Sales", "s@acme.example"), hub.sign_in("Warehouse", "w@acme.example")
    d = hub.call("GET", "/dashboard", sales).json()
    assert d["stock"]["value"] is None and d["stock"]["excess_value"] is None and d["alerts"]["warning"] == 1
    assert hub.call("POST", "/alerts/check", sales).status_code == 403
    assert hub.call("GET", "/performance/stock", stock).json()["rows"][0]["value"] is None
    assert all(w["value"] is None for w in hub.call("GET", "/performance/warehouses", stock).json())
    other = register("Other", "o@other.example")
    assert hub.call("GET", "/alerts", other).json()["total"] == 0 and hub.call("GET", "/performance/stock", other).json()["rows"] == []
    assert hub.call("PATCH", f"/alerts/{a['id']}", other, status="acknowledged").status_code == 404
    assert hub.call("GET", f"/dashboard?warehouse_id={hub.wh}", other).status_code in (404, 422)
