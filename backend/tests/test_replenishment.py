import math
from dataclasses import replace
from datetime import datetime, timedelta
from statistics import NormalDist
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import insert, select

from app.models import ForecastResult, ForecastRun, PurchaseOrder, ReplenishmentRecommendation as R
from app.services.replenishment import Item, Offer, levels, plan, share

DAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()
OFFER = Offer(1, cost=2.0, minimum=1, lead=4, lead_sd=1)
ITEM = Item(1, 1, (10.0,) * 28, sigma=3, available=0, incoming=0, leaving=0, offer=OFFER)


def test_levels_follow_the_formula():
    lv = levels(ITEM, review=7, service=0.95)
    z = NormalDist().inv_cdf(0.95)
    assert lv.days == 11
    assert lv.safety == pytest.approx(z * math.sqrt(11 * 9 + 100))
    assert lv.order_at == pytest.approx(110 + lv.safety) and lv.up_to == pytest.approx(180 + lv.safety)
    assert levels(ITEM, 7, 0.99).safety > lv.safety
    assert levels(replace(ITEM, min_stock=500), 7, 0.95).safety == 500
    assert ITEM.demand(40) == 400                       # further than the forecast reaches


def test_order_only_below_the_level_and_count_what_is_coming():
    lv = levels(ITEM, 7, 0.95)
    assert plan([replace(ITEM, available=lv.order_at)], 7, 0.95) == []
    assert plan([replace(ITEM, available=lv.order_at / 2, incoming=lv.order_at / 2 + 1)], 7, 0.95) == []
    rec, = plan([replace(ITEM, available=lv.order_at - 1)], 7, 0.95)
    assert rec["quantity"] == math.ceil(70 + 1 - 1e-9) and rec["cost"] == rec["quantity"] * 2
    assert not rec["explanation"]["urgent"]
    assert plan([replace(ITEM, available=30)], 7, 0.95)[0]["explanation"]["urgent"]


def test_minimum_maximum_and_shelf_life():
    get = lambda **kw: plan([replace(ITEM, **kw)], 7, 0.95)  # noqa: E731
    r, = get(offer=replace(OFFER, minimum=1000))
    assert r["quantity"] == 1000 and "raised_to_minimum_order" in r["explanation"]["notes"]
    r, = get(max_stock=50.5)
    assert r["quantity"] == 50 and r["explanation"]["notes"] == ["limited_by_max_stock"]
    assert get(max_stock=20, available=20) == []
    assert "may_expire" in get(shelf_life=10)[0]["explanation"]["notes"]
    assert "lead_time_variation_unknown" in get(offer=replace(OFFER, lead_sd=None))[0]["explanation"]["notes"]


def test_nothing_is_guessed_or_ordered_without_need():
    assert plan([replace(ITEM, offer=None)], 7, 0.95) == []
    assert plan([replace(ITEM, daily=(0.0,) * 28, sigma=0)], 7, 0.95) == []


def test_spare_stock_elsewhere_is_used_first():
    rich = replace(ITEM, warehouse_id=9, available=500)
    full = levels(ITEM, 7, 0.95).up_to
    one, = plan([ITEM, rich], 7, 0.95)
    assert (one["source"], one["from_warehouse_id"], one["quantity"]) == ("transfer", 9, math.ceil(full))
    # stock that is only on its way cannot be sent
    assert all(r["source"] == "supplier" for r in plan([ITEM, replace(rich, available=0, incoming=500)], 7, 0.95))


def test_scarce_stock_is_shared_so_that_all_last_equally_long():
    assert share([(0, 10, 100), (0, 5, 50)], 200) == [100, 50]
    assert share([(0, 10, 100), (0, 5, 50)], 90) == [60, 30]            # 6 days each
    assert share([(20, 10, 100), (0, 10, 100)], 60) == [20, 40]         # 4 days each, with what is there
    assert share([(0, 10, 100), (0, 10, 100)], 10) == [0, 0]            # half a day each is not worth a trip
    needy = [replace(ITEM, warehouse_id=w) for w in (1, 2)]
    rich = replace(ITEM, warehouse_id=9, available=levels(ITEM, 7, 0.95).up_to + 100.5)
    found = plan([*needy, rich], 7, 0.95)
    sent = {r["warehouse_id"]: r["quantity"] for r in found if r["source"] == "transfer"}
    assert sent == {1: 50, 2: 50} and all("shared_fairly" in r["explanation"]["notes"] for r in found if r["source"] == "transfer")
    # the rest is bought
    bought = {r["warehouse_id"]: r["quantity"] for r in found if r["source"] == "supplier"}
    assert bought == {w: math.ceil(levels(ITEM, 7, 0.95).up_to) - 50 for w in (1, 2)}


def test_one_warehouse_can_be_supplied_by_two():
    full = levels(ITEM, 7, 0.95).up_to
    rich = [replace(ITEM, warehouse_id=w, available=full + 120.5) for w in (8, 9)]
    found = plan([ITEM, *rich], 7, 0.95)
    assert [r["from_warehouse_id"] for r in found] == [8, 9] and sum(r["quantity"] for r in found) == math.ceil(full)


def test_the_budget_goes_to_the_most_urgent_first():
    calm, urgent = replace(ITEM, available=60), replace(ITEM, product_id=2)
    whole = [r["quantity"] for r in plan([calm, urgent], 7, 0.95)]
    a, b = plan([calm, urgent], 7, 0.95, budget=whole[0] * 2 + 41)
    assert (a["product_id"], a["quantity"], a["postponed"]) == (2, whole[0], None)
    assert (b["product_id"], b["quantity"], b["postponed"]) == (1, 20, None) and "limited_by_budget" in b["explanation"]["notes"]
    a, b = plan([calm, replace(urgent, offer=replace(OFFER, minimum=50))], 7, 0.95, budget=99)
    assert (a["postponed"], b["postponed"], b["quantity"]) == ("budget", None, 49)     # below the minimum order: cannot be reduced
    assert all(r["postponed"] == "budget" for r in plan([calm, urgent], 7, 0.95, budget=0))


def test_goods_must_fit_when_they_arrive():
    big = replace(ITEM, volume=0.5)
    r, = plan([big], 7, 0.95, space={1: 30.0})
    assert (r["quantity"], r["postponed"]) == (60, None) and "limited_by_space" in r["explanation"]["notes"]
    # 40 units, 20 m3, are sold before the order arrives after 4 days
    r, = plan([replace(big, available=50)], 7, 0.95, space={1: 0.0})
    assert r["quantity"] == 40
    r, = plan([big], 7, 0.95, space={1: 0.2})
    assert r["postponed"] == "space"
    assert "size_unknown" in plan([ITEM], 7, 0.95, space={1: 0.0})[0]["explanation"]["notes"]
    # a second product gets only what the first one leaves
    a, b = plan([big, replace(big, product_id=2)], 7, 0.95, space={1: 150.0})
    assert b["postponed"] is None and (a["quantity"] + b["quantity"]) * 0.5 == 150


# --- through the API

@pytest.fixture
def store(db, shop):
    """Two warehouses; 10 a day expected of P1 in the first. Past demand is empty, so the variation is zero."""
    shop.company = shop.ok("GET", "/company")["id"]
    shop.second = shop.ok("POST", "/warehouses", code="W2", name="Second", capacity_m3="100")["id"]
    shop.supplier = shop.ok("POST", "/suppliers", code="S1", name="Tea Estate")["id"]
    shop.ok("POST", "/supplier-products", supplier_id=shop.supplier, product_id=shop.product, unit_cost="70",
            min_order_qty="5", lead_time_mean_days="4", lead_time_std_days="0")
    shop.forecast = lambda **kw: forecast(db, shop, **kw)
    return shop


def forecast(db, shop, until=DAY - timedelta(days=1), daily=None):
    run = ForecastRun(company_id=shop.company, model_name="test", grain="day", trained_until=until, horizon=28,
                      metrics={"history_from": str(until - timedelta(days=100))})
    db.add(run)
    db.flush()
    db.execute(insert(ForecastResult).returning(ForecastResult.id), [
        dict(company_id=shop.company, run_id=run.id, warehouse_id=w, product_id=p, forecast_date=until + timedelta(days=k + 1),
             p10=0, p50=0, p90=0, mean=m) for (w, p), m in (daily or {(shop.wh, shop.product): 10}).items() for k in range(28)]).all()
    db.commit()


def code(r):
    return r.status_code, r.json()["error"]["code"]


def recommend(shop, **body):
    shop.ok("POST", "/replenishment/calculate", **body)
    return shop.ok("GET", "/replenishment")["items"]


def test_a_current_forecast_is_needed(store):
    assert code(store.call("POST", "/replenishment/calculate")) == (409, "no_forecast")
    store.forecast(until=DAY - timedelta(days=25))
    assert code(store.call("POST", "/replenishment/calculate")) == (409, "forecast_too_old")


def test_from_recommendation_to_purchase_order(store):
    store.forecast()
    store.move(quantity="30")
    rec, = recommend(store)
    # 4 + 7 days = 110 needed, up to 180, 30 there
    assert (rec["quantity"], rec["source"], rec["source_name"], rec["expected_cost"]) == ("150.000", "supplier", "Tea Estate", "10500.00")
    assert rec["expected_date"] == str(DAY + timedelta(days=4))
    s = store.ok("GET", "/replenishment/status")
    assert (s["open"], s["urgent"], s["no_supplier"], s["review_days"], s["service_level"]) == (1, 1, 0, 7, 0.95)
    made = store.ok("POST", "/replenishment/accept", ids=[rec["id"]])
    order = store.ok("GET", f"/purchase-orders/{made['purchase_orders'][0]['id']}")
    assert (order["status"], order["items"][0]["qty_ordered"], order["net"]) == ("draft", "150.000", "10500.00")
    assert code(store.call("POST", "/replenishment/accept", ids=[rec["id"]])) == (409, "changed")
    assert recommend(store) == []                                   # the draft already covers it
    store.call("POST", f"/purchase-orders/{order['id']}/cancel")
    assert len(recommend(store)) == 1


def test_reserved_stock_is_not_available(store):
    store.forecast()
    store.move(quantity="120")
    assert recommend(store) == []
    store.step(store.order("50"), "confirm", allow_partial=False)
    assert recommend(store)[0]["explanation"]["available"] == 70


def test_transfer_from_the_other_warehouse(store, db):
    store.forecast(daily={(store.wh, store.product): 10, (store.second, store.product): 1})
    store.move(quantity="600", warehouse_id=store.second)
    rec, = recommend(store)
    assert (rec["source"], rec["source_name"], rec["expected_cost"], rec["expected_date"]) == ("transfer", "Second", None, None)
    made = store.ok("POST", "/replenishment/accept", ids=[rec["id"]])
    t = store.ok("GET", f"/transfers/{made['transfers'][0]['id']}")
    assert (t["from_warehouse_id"], t["to_warehouse_id"], t["items"][0]["quantity"]) == (store.second, store.wh, "180.000")
    assert recommend(store) == []


def test_products_without_supplier_are_counted_not_guessed(store):
    store.forecast(daily={(store.wh, store.add_product("LONELY")): 5})
    assert recommend(store) == []
    assert store.ok("GET", "/replenishment/status")["no_supplier"] == 1


def test_a_new_calculation_replaces_the_old_one_and_rejecting(store, db):
    store.forecast()
    old, = recommend(store)
    new, = recommend(store, review_days=14, service_level=0.99)
    assert new["id"] != old["id"] and float(new["quantity"]) == 320
    store.ok("POST", "/replenishment/reject", ids=[new["id"]])
    assert store.ok("GET", "/replenishment")["total"] == 0
    assert list(db.scalars(select(R.status).order_by(R.id))) == ["expired", "rejected"]


def test_what_does_not_fit_into_the_budget_is_shown_as_postponed(store, register):
    store.forecast()
    assert recommend(store, budget="350") and store.ok("GET", "/replenishment")["items"][0]["quantity"] == "5.000"
    assert recommend(store, budget="349") == []
    s = store.ok("GET", "/replenishment/status")
    assert (s["open"], s["postponed"], s["postponed_cost"], s["budget"]) == (0, 1, "12600.00", "349")
    late, = store.ok("GET", "/replenishment?postponed=true")["items"]
    assert late["explanation"]["postponed"] == "budget"
    assert code(store.call("POST", "/replenishment/accept", ids=[late["id"]])) == (409, "changed")
    viewer = store.call("GET", "/replenishment/status", store.sign_in("Viewer")).json()
    assert (viewer["postponed"], viewer["postponed_cost"], viewer["budget"], viewer["cost"]) == (1, None, None, None)
    recommend(store)
    assert store.ok("GET", "/replenishment?postponed=true")["total"] == 0


def test_space_already_promised_is_not_used_twice(store):
    store.forecast(daily={(store.wh, store.product): 10, (store.wh, store.add_product("P2", volume_m3="0.02")): 0.01})
    other = store.ok("POST", "/supplier-products", supplier_id=store.supplier, product_id=store.add_product("P3", volume_m3="0.1"), unit_cost="1",
                     min_order_qty="1", lead_time_mean_days="4")
    store.ok("POST", "/purchase-orders", supplier_id=store.supplier, warehouse_id=store.wh, items=[{"product_id": other["product_id"], "quantity": "95"}])
    rec, = recommend(store)                                         # 10 m3, of which 9.5 are on order
    assert rec["quantity"] == "50.000" and "limited_by_space" in rec["explanation"]["notes"]


def test_an_unreliable_supplier_must_be_much_cheaper(store, db):
    store.forecast()
    good = store.ok("POST", "/suppliers", code="S2", name="Punctual")["id"]
    store.ok("POST", "/supplier-products", supplier_id=good, product_id=store.product, unit_cost="72", min_order_qty="1", lead_time_mean_days="4", lead_time_std_days="0")
    assert recommend(store)[0]["source_name"] == "Tea Estate"       # nothing is known about either
    for n in range(5):
        db.add(PurchaseOrder(company_id=store.company, number=f"OLD-{n}", supplier_id=store.supplier, warehouse_id=store.wh, status="received",
                             order_date=DAY - timedelta(days=30), expected_date=DAY - timedelta(days=26), received_date=DAY - timedelta(days=20)))
    db.commit()
    rec, = recommend(store)                                         # always late: 70 counts as 77
    assert rec["source_name"] == "Punctual"
    assert rec["explanation"]["supplier"]["cheaper"] == {"name": "Tea Estate", "orders": 5, "late": 1.0, "damaged": 0.0}
    assert recommend(store, late_weight=0)[0]["source_name"] == "Tea Estate"


def test_roles_and_companies(store, register):
    store.forecast()
    rec, = recommend(store)
    viewer = store.sign_in("Viewer")
    assert store.call("GET", "/replenishment", viewer).json()["items"][0]["expected_cost"] is None
    assert store.call("POST", "/replenishment/calculate", viewer).status_code == 403
    other = register("Other", "o@other.example")
    assert store.call("GET", "/replenishment", other).json()["total"] == 0
    assert code(store.call("POST", "/replenishment/accept", other, ids=[rec["id"]])) == (409, "changed")
