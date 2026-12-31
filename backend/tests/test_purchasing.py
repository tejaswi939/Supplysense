import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

DAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()


def code(r):
    return r.status_code, r.json()["error"]["code"]


@pytest.fixture
def buyer(shop):
    shop.supplier = shop.ok("POST", "/suppliers", code="S1", name="Tea Estate")["id"]
    shop.ok("POST", "/supplier-products", supplier_id=shop.supplier, product_id=shop.product, unit_cost="70",
            min_order_qty="5", lead_time_mean_days="3.5")
    return shop


def purchase(shop, quantity="10", **more):
    return shop.ok("POST", "/purchase-orders", **{"supplier_id": shop.supplier, "warehouse_id": shop.wh, "items": [
        {"product_id": shop.product, "quantity": quantity}]} | more)


def step(shop, order, name, **body):
    return shop.call("POST", f"/purchase-orders/{order['id']}/{name}", **body)


def receive(shop, order, *lines, key=None, headers=None):
    return shop.call("POST", f"/purchase-orders/{order['id']}/receive", headers, idempotency_key=key or uuid.uuid4().hex,
                     lines=[{"order_item_id": order["items"][0]["id"]} | line for line in lines])


def test_from_draft_to_received_in_two_deliveries(buyer):
    o = purchase(buyer)
    assert (o["number"], o["status"], o["net"], o["gst"], o["total"]) == ("PO-000001", "draft", "700.00", "35.00", "735.00")
    assert code(receive(buyer, o, {"quantity": "1"})) == (409, "wrong_status")
    o = step(buyer, o, "place").json()
    assert (o["status"], o["expected_date"], o["is_late"]) == ("placed", str(DAY + timedelta(days=4)), False)
    o = receive(buyer, o, {"quantity": "6", "damaged": "1"}).json()
    assert o["status"] == "partially_received" and o["received_date"] is None
    assert (buyer.stock()["on_hand"], buyer.stock()["damaged"]) == (6, 1)
    move = buyer.ok("GET", "/inventory/movements?txn_type=PURCHASE_RECEIPT")["items"][0]
    assert (move["quantity"], move["damaged_quantity"], move["unit_cost"], move["reference_type"]) == ("6.000", "1.000", "70.00", "purchase_order")
    r = receive(buyer, o, {"quantity": "4"})
    assert code(r) == (409, "too_many_received") and r.json()["error"]["fields"] == {"lines.0.quantity": "At most 3"}
    o = receive(buyer, o, {"quantity": "3"}).json()
    assert (o["status"], o["received_date"]) == ("received", str(DAY))
    assert buyer.stock()["on_hand"] == 9


def test_the_same_delivery_sent_twice_is_booked_once(buyer):
    o = step(buyer, purchase(buyer), "place").json()
    for _ in range(2):
        assert receive(buyer, o, {"quantity": "10"}, key="same-key-1").json()["status"] == "received"
    assert buyer.stock()["on_hand"] == 10


def test_rest_that_will_not_come(buyer):
    o = step(buyer, purchase(buyer), "place").json()
    assert code(step(buyer, o, "close")) == (409, "wrong_status")
    receive(buyer, o, {"quantity": "2"})
    assert code(step(buyer, o, "cancel")) == (409, "wrong_status")
    assert step(buyer, o, "close").json()["status"] == "received"


def test_draft_can_be_changed_and_a_placed_order_only_cancelled(buyer):
    o = purchase(buyer)
    body = {"supplier_id": buyer.supplier, "warehouse_id": buyer.wh, "items": [{"product_id": buyer.product, "quantity": "2", "unit_cost": "65"}]}
    assert buyer.ok("PUT", f"/purchase-orders/{o['id']}", **body)["net"] == "130.00"
    step(buyer, o, "place")
    assert code(buyer.call("PUT", f"/purchase-orders/{o['id']}", **body)) == (409, "wrong_status")
    assert step(buyer, o, "cancel").json()["status"] == "cancelled"


def test_checks_on_input(buyer):
    other = buyer.add_product("P2")
    r = buyer.call("POST", "/purchase-orders", supplier_id=buyer.supplier, warehouse_id=buyer.wh, items=[{"product_id": other, "quantity": "1"}])
    assert code(r) == (422, "cost_needed") and "items.0.unit_cost" in r.json()["error"]["fields"]
    twice = [{"product_id": buyer.product, "quantity": "1"}] * 2
    assert code(buyer.call("POST", "/purchase-orders", supplier_id=buyer.supplier, warehouse_id=buyer.wh, items=twice)) == (422, "duplicate_product")
    r = buyer.call("POST", "/purchase-orders", supplier_id=buyer.supplier, warehouse_id=buyer.wh, expected_date=str(DAY - timedelta(days=1)), items=twice[:1])
    assert code(r) == (422, "past_date")


def test_batches_and_space(buyer):
    milk = buyer.add_product("MILK", shelf_life_days=30)
    o = purchase(buyer, items=[{"product_id": milk, "quantity": "2000", "unit_cost": "1"}])
    o = step(buyer, o, "place").json()
    r = receive(buyer, o, {"quantity": "5"})
    assert code(r) == (422, "batch_needed") and "lines.0.batch_code" in r.json()["error"]["fields"]
    late, soon = ({"batch_code": c, "expiry_date": str(DAY + timedelta(days=d))} for c, d in (("L", 20), ("S", 5)))
    assert code(receive(buyer, o, {"quantity": "600"} | late, {"quantity": "600"} | soon)) == (409, "warehouse_full")
    assert buyer.ok("GET", "/inventory")["total"] == 0              # nothing of the refused delivery was booked
    assert receive(buyer, o, {"quantity": "5"} | late, {"quantity": "7"} | soon).status_code == 200
    assert {b["batch_code"]: b["on_hand"] for b in buyer.ok("GET", f"/inventory/batches?warehouse_id={buyer.wh}&product_id={milk}")} == {"S": "7.000", "L": "5.000"}


def test_roles_and_companies(buyer, register):
    o = step(buyer, purchase(buyer), "place").json()
    store = buyer.sign_in("Warehouse")
    seen = buyer.call("GET", f"/purchase-orders/{o['id']}", store).json()
    assert (seen["total"], seen["items"][0]["unit_cost"]) == (None, None)
    assert buyer.call("POST", f"/purchase-orders/{o['id']}/cancel", store).status_code == 403
    assert receive(buyer, o, {"quantity": "10"}, headers=store).json()["status"] == "received"
    assert buyer.call("GET", "/purchase-orders", buyer.sign_in("Sales", "s@acme.example")).status_code == 403
    other = register("Other", "other@other.example")
    assert buyer.call("GET", f"/purchase-orders/{o['id']}", other).status_code == 404
    assert buyer.call("GET", "/purchase-orders", other).json()["total"] == 0
    r = buyer.call("POST", "/purchase-orders", other, supplier_id=buyer.supplier, warehouse_id=buyer.wh, items=[{"product_id": buyer.product, "quantity": "1"}])
    assert code(r) == (422, "unknown_reference")


# --- transfers

@pytest.fixture
def two(shop):
    shop.second = shop.ok("POST", "/warehouses", code="W2", name="Second", capacity_m3="1")["id"]
    return shop


def transfer(shop, quantity="4", product=None):
    return shop.ok("POST", "/transfers", from_warehouse_id=shop.wh, to_warehouse_id=shop.second,
                   items=[{"product_id": product or shop.product, "quantity": quantity}])


def move(shop, t, name, headers=None):
    return shop.call("POST", f"/transfers/{t['id']}/{name}", headers)


def on_hand(shop):
    return {r["warehouse_id"]: float(r["on_hand"]) for r in shop.ok("GET", "/inventory")["items"]}


def test_transfer_moves_stock_by_batch_earliest_expiry_first(two):
    milk = two.add_product("MILK", shelf_life_days=30)
    for c, d in (("L", 20), ("S", 5)):
        two.move(product_id=milk, quantity="3", batch_code=c, expiry_date=str(DAY + timedelta(days=d)))
    t = transfer(two, "4", milk)
    assert t["number"] == "TR-000001" and on_hand(two) == {two.wh: 6}
    t = move(two, t, "ship").json()
    assert [(i["batch_code"], i["quantity"]) for i in t["items"]] == [("S", "3.000"), ("L", "1.000")]
    assert on_hand(two) == {two.wh: 2}
    t = move(two, t, "receive").json()
    assert t["status"] == "received" and on_hand(two) == {two.wh: 2, two.second: 4}
    assert code(move(two, t, "cancel")) == (409, "wrong_status")


def test_transfer_leaves_reserved_stock_alone(two):
    two.move(quantity="10")
    two.step(two.order("8"), "confirm", allow_partial=False)
    r = move(two, transfer(two, "3"), "ship")
    assert code(r) == (409, "insufficient_stock") and "3 wanted, 2 available" in r.json()["error"]["message"]
    assert move(two, transfer(two, "2"), "ship").status_code == 200


def test_cancelled_transfer_comes_back_and_a_full_warehouse_refuses(two):
    two.move(quantity="200")
    t = transfer(two, "150")
    move(two, t, "ship")
    assert code(move(two, t, "receive")) == (409, "warehouse_full")
    assert move(two, t, "cancel").json()["status"] == "cancelled"
    assert on_hand(two) == {two.wh: 200}


def test_transfer_rules(two, register):
    r = two.call("POST", "/transfers", from_warehouse_id=two.wh, to_warehouse_id=two.wh, items=[{"product_id": two.product, "quantity": "1"}])
    assert code(r) == (422, "same_warehouse")
    t = transfer(two)
    body = {"from_warehouse_id": two.wh, "to_warehouse_id": two.second, "items": [{"product_id": two.product, "quantity": "9"}]}
    assert two.ok("PUT", f"/transfers/{t['id']}", **body)["items"][0]["quantity"] == "9.000"
    assert move(two, t, "ship", two.sign_in("Viewer")).status_code == 403
    assert move(two, t, "cancel", register("Other", "o@other.example")).status_code == 404
