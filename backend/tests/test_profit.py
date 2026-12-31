from datetime import timedelta
from decimal import Decimal

import pytest
from test_imports import send
from test_routes import DAY, act, code, for_today, hub, order, plan, ready  # noqa: F401


def profit(shop, query="", headers=None):
    r = shop.call("GET", "/profit" + query, headers)
    assert r.status_code == 200, r.text
    return r.json()


def money(row, *names):
    return tuple(None if row[n] is None else float(row[n]) for n in names)


def sell(shop, quantity="4", **more):
    o = shop.order(quantity, **more)
    for s, b in (("confirm", {"allow_partial": False}), ("dispatch", {}), ("deliver", {})):
        assert shop.step(o, s, **b).status_code == 200
    return o


def test_returns_and_the_cost_of_the_day_of_sale(shop):
    shop.move(quantity="20")
    o = sell(shop, "10")                                                          # 10 x 100, cost 80
    shop.ok("PATCH", f"/products/{shop.product}", purchase_cost="90")             # later changes do not rewrite the past
    line = o["items"][0]["id"]
    for q, how in (("2", "restock"), ("1", "damaged")):
        shop.step(o, "returns", order_item_id=line, quantity=q, reason="x", disposition=how)
    r = profit(shop)
    # 7 kept x 100; good returns are no cost, the damaged one is
    assert money(r["totals"], "revenue", "goods_cost", "gross_profit", "delivery_cost", "losses", "profit") == (700, 640, 60, 0, 0, 60)
    assert r["totals"]["margin"] == pytest.approx(60 / 700) and r["delivered_without_route"] == 1


def test_stock_losses(shop):
    shop.move(quantity="20")
    book = lambda kind, q: shop.ok("POST", "/inventory/movements", kind=kind, warehouse_id=shop.wh, product_id=shop.product,  # noqa: E731
                                   quantity=q, note="count", idempotency_key=f"{kind}{q}-key")
    book("damage", "2")
    book("adjustment", "-1")
    book("dispose", "1")                                                      # was already lost as damage
    r = profit(shop, "?group=product")
    row, = r["rows"]
    assert money(row, "revenue", "losses", "profit") == (0, 240, -240) and row["margin"] is None and row["orders"] == 0
    book("adjustment", "1")                                                       # found again
    for group in ("day", "month", "category", "warehouse"):
        assert sum(float(x["losses"]) for x in profit(shop, f"?group={group}")["rows"]) == 160
    by_shop = profit(shop, "?group=retailer")
    assert by_shop["rows"] == [] and by_shop["totals"]["losses"] is None and float(by_shop["totals"]["profit"]) == 0
    assert profit(shop, f"?retailer_id={shop.retailer}")["totals"]["losses"] is None


def test_unknown_costs_stay_outside_unless_asked(shop):
    head = "order_number,order_date,retailer_code,sku,quantity,unit_price,unit_cost\n"
    r = send(shop, "sales", head + f"1,{DAY},R1,P1,10,100,\n2,{DAY},R1,P1,10,100,60\n")
    assert r.json()["saved"], r.text
    t = profit(shop)["totals"]
    assert money(t, "all_revenue", "revenue", "estimated_revenue", "goods_cost", "profit") == (2000, 1000, 0, 600, 400)
    t = profit(shop, "?estimate=true")["totals"]
    assert money(t, "all_revenue", "revenue", "estimated_revenue", "goods_cost", "profit") == (2000, 2000, 1000, 1400, 600)
    assert t["orders"] == 2


def test_delivery_cost_is_shared_by_weight(hub, db):                              # noqa: F811
    light = hub.add_product("P2", weight_kg="5")
    hub.move(product_id=light)
    near = hub.ok("POST", "/retailers", code="R2", name="Near Shop", warehouse_id=hub.wh, latitude="17.5", longitude="78.4")["id"]
    a = ready(hub, "3", retailer_id=near)                                         # 30 kg
    b = hub.ok("POST", "/sales/orders", retailer_id=hub.retailer, items=[{"product_id": hub.product, "quantity": "1"}, {"product_id": light, "quantity": "2"}])
    assert hub.step(b, "confirm", allow_partial=False).status_code == 200         # 10 + 10 kg
    route, = plan(hub, a, b["id"]).json()["routes"]
    assert float(profit(hub)["totals"]["delivery_cost"]) == 0                     # nothing was driven yet
    for_today(db, hub)
    act(hub, route["id"], "dispatch")
    total = float(route["total_cost"])
    by = lambda group: {r["label"]: float(r["delivery_cost"]) for r in profit(hub, f"?group={group}")["rows"]}  # noqa: E731
    assert by("retailer") == pytest.approx({"Near Shop": total * 0.6, "Corner Shop": total * 0.4}, abs=0.01)
    assert by("product") == pytest.approx({"Product P1": total * 0.8, "Product P2": total * 0.2}, abs=0.01)
    r = profit(hub)
    assert float(r["totals"]["delivery_cost"]) == total and r["delivered_without_route"] == 0
    assert float(r["totals"]["profit"]) == pytest.approx(600 - 480 - total)


def test_failed_attempts_cost_money_too(hub, db):                                 # noqa: F811
    i, spent = ready(hub), 0
    for result in ("failed", "delivered"):
        route, = plan(hub, i).json()["routes"]
        spent += float(route["total_cost"])
        for_today(db, hub)
        stop, = act(hub, route["id"], "dispatch").json()["deliveries"]
        act(hub, route["id"], "outcome", delivery_ids=[stop["id"]], outcome=result)
        t = profit(hub)["totals"]
        assert float(t["delivery_cost"]) == pytest.approx(spent, abs=0.01)
        assert money(t, "revenue", "goods_cost") == ((0, 0) if result == "failed" else (400, 320))


def test_a_part_that_never_left_bears_no_trip_cost(hub, db):                      # noqa: F811
    other = ready(hub, "2")
    i = ready(hub, "15")
    routes = plan(hub, i, other).json()["routes"]
    for_today(db, hub)
    shared = next(r for r in routes if r["stops"] == 2)
    alone = next(r for r in routes if r["stops"] == 1)
    act(hub, alone["id"], "dispatch")
    stops = hub.ok("GET", f"/routes/{shared['id']}")["deliveries"]
    act(hub, shared["id"], "take-off", delivery_ids=[next(s["id"] for s in stops if s["order_id"] == i)])
    done = hub.ok("GET", f"/routes/{alone['id']}")
    act(hub, alone["id"], "outcome", delivery_ids=[s["id"] for s in done["deliveries"]], outcome="delivered")
    cost = float(act(hub, shared["id"], "dispatch").json()["total_cost"])
    rows = profit(hub, "?group=product")["totals"]
    assert float(rows["delivery_cost"]) == pytest.approx(cost + float(alone["total_cost"]), abs=0.01)
    assert order(hub, i)["status"] == "delivered"


def test_filters_order_and_range(shop):
    shop.move(quantity="50")
    cheap = shop.add_product("P2", purchase_cost="150")                           # sold below cost
    shop.move(quantity="50", product_id=cheap)
    sell(shop, "2")
    sell(shop, items=[{"product_id": cheap, "quantity": "1"}])
    names = lambda q: [(r["label"], float(r["profit"])) for r in profit(shop, "?group=product" + q)["rows"]]  # noqa: E731
    assert names("") == [("Product P1", 40), ("Product P2", -50)] and names("&worst=true")[0] == ("Product P2", -50)
    assert names(f"&product_id={cheap}") == [("Product P2", -50)] and names(f"&date_to={DAY - timedelta(days=1)}") == []
    assert len(profit(shop, f"?group=day&date_from={DAY - timedelta(days=6)}")["rows"]) == 7
    assert code(shop.call("GET", f"/profit?date_from={DAY}&date_to=2020-01-01")) == (422, "invalid_range")


def test_stock_value_and_holding_cost(shop):
    shop.move(quantity="10")
    shop.move("damage", "1")
    row, = shop.ok("GET", "/profit/stock")
    assert money(row, "value", "damaged_value", "holding_month") == (720, 80, None)
    shop.ok("PATCH", f"/warehouses/{shop.wh}", holding_rate_annual="0.24")
    assert Decimal(shop.ok("GET", "/profit/stock")[0]["holding_month"]) == 16


def test_cost_check_uses_the_last_receipt(shop):
    shop.move(quantity="1", unit_cost="95")
    shop.move(quantity="1", unit_cost="80")
    assert shop.ok("GET", "/profit/cost-check") == []
    shop.move(quantity="1", unit_cost="88")
    shop.move(quantity="1")                                                       # no cost given
    row, = shop.ok("GET", "/profit/cost-check")
    assert (row["sku"], row["recorded"], row["last_paid"]) == ("P1", "80.00", "88.00")


def test_only_for_roles_that_may_see_profit(shop, register):
    shop.move(quantity="10")
    sell(shop)
    for path in ("/profit", "/profit/stock", "/profit/cost-check"):
        for role, mail in (("Sales", "s"), ("Viewer", "v"), ("Warehouse", "w")):
            h = shop.__dict__.setdefault("seen", {}).get(role) or shop.sign_in(role, f"{mail}@acme.example")
            shop.seen[role] = h
            assert shop.call("GET", path, h).status_code == 403
    other = register("Other", "o@other.example")
    assert profit(shop, headers=other)["totals"]["orders"] == 0 and shop.call("GET", "/profit/stock", other).json() == []


def test_costs_shown_beside_the_profit(shop):
    supplier = shop.ok("POST", "/suppliers", code="S1", name="Estate")["id"]
    o = shop.ok("POST", "/purchase-orders", supplier_id=supplier, warehouse_id=shop.wh, items=[{"product_id": shop.product, "quantity": "10", "unit_cost": "70"}])
    shop.ok("POST", f"/purchase-orders/{o['id']}/place")
    line = shop.ok("GET", f"/purchase-orders/{o['id']}")["items"][0]["id"]
    shop.ok("POST", f"/purchase-orders/{o['id']}/receive", idempotency_key="k-000001", lines=[{"order_item_id": line, "quantity": "6"}])
    sale = shop.order("8")
    assert shop.step(sale, "confirm", allow_partial=True).status_code == 200
    assert shop.step(sale, "dispatch").status_code == 200
    r = profit(shop)
    assert (r["purchased"], r["orders_placed"], r["ordering_cost"]) == ("420.00", 1, None)
    # 2 of 8 could not be supplied: 100 each, and 80 is what they would have cost
    assert (r["missed_units"], r["missed_sales"], r["missed_profit"]) == ("2.00", "200.00", "40.00")
    shop.ok("PATCH", "/company", order_cost="150")
    assert profit(shop)["ordering_cost"] == "150.00"
    by_product = profit(shop, f"?product_id={shop.product}")
    assert (by_product["orders_placed"], by_product["ordering_cost"], by_product["purchased"]) == (None, None, "420.00")
