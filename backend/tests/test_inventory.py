from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

DAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()
SOON, LATER, PAST = (str(DAY + timedelta(days=n)) for n in (10, 90, -30))


def code(r):
    return r.json()["error"]["code"]


def test_movements_build_the_balance(shop):
    assert shop.move("opening", "20").status_code == 201
    assert shop.move("receipt", "10", unit_cost="79.50").status_code == 201
    assert shop.move("damage", "3").status_code == 201
    assert shop.move("dispose", "1").status_code == 201
    assert shop.move("adjustment", "-2", note="Count").status_code == 201
    assert shop.stock() == {"on_hand": 25, "reserved": 0, "available": 25, "damaged": 2, "expired": 0}
    rows = shop.ok("GET", "/inventory/movements")["items"]
    assert [r["txn_type"] for r in rows] == ["ADJUSTMENT", "ADJUSTMENT", "DAMAGE", "PURCHASE_RECEIPT", "OPENING"]
    assert rows[0]["user_name"] == "Olive Owner" and rows[3]["unit_cost"] == "79.50"


def test_same_request_twice_is_booked_once(shop):
    a, b = (shop.move(idempotency_key="same-key-1") for _ in range(2))
    assert a.json()["id"] == b.json()["id"] and shop.stock()["on_hand"] == 10
    assert code(shop.move("damage", "1", idempotency_key="same-key-1")) == "duplicate"


def test_opening_stock_only_once(shop):
    shop.move("opening", "5")
    assert code(shop.move("opening", "5")) == "opening_exists"


@pytest.mark.parametrize("kind, quantity", [("damage", "11"), ("adjustment", "-11"), ("dispose", "1")])
def test_cannot_take_more_than_there_is(shop, kind, quantity):
    shop.move()
    assert code(shop.move(kind, quantity, note="x")) == "insufficient_stock"
    assert shop.stock()["on_hand"] == 10


@pytest.mark.parametrize("body", [{"quantity": "0"}, {"quantity": "-1"}, {"kind": "adjustment"}, {"quantity": "1.2345"},
                                  {"product_id": 999999}, {"warehouse_id": 999999}, {"expiry_date": LATER}, {"kind": "x"}])
def test_invalid_movements(shop, body):
    assert shop.move(**body).status_code == 422


def test_warehouse_capacity(shop):
    assert shop.move(quantity="1000").status_code == 201          # exactly 10 m3
    assert code(shop.move(quantity="1")) == "warehouse_full"
    assert code(shop.move("adjustment", "1", note="x")) == "warehouse_full"


def test_expiring_product_needs_batch_and_date(shop):
    shop.product = shop.add_product("MILK", shelf_life_days=30)
    assert code(shop.move()) == "batch_needed"
    assert code(shop.move(batch_code="B1")) == "expiry_needed"
    assert code(shop.move(batch_code="B1", expiry_date=PAST)) == "already_expired"
    assert shop.move(batch_code="B1", expiry_date=SOON).status_code == 201
    assert code(shop.move(batch_code="B1", expiry_date=LATER)) == "batch_differs"
    batch = shop.ok("GET", f"/inventory/batches?warehouse_id={shop.wh}&product_id={shop.product}")[0]
    assert batch["expiry_date"] == SOON
    assert code(shop.move("expiry", "1", batch_id=batch["batch_id"])) == "not_expired"
    assert code(shop.move("damage", "1")) == "insufficient_stock"        # the batch must be named


def test_low_stock_filter(shop):
    shop.move(quantity="4")
    shop.ok("PATCH", f"/products/{shop.product}", min_stock="5")
    assert shop.ok("GET", "/inventory?show=low")["total"] == 1
    shop.move(quantity="1")
    assert shop.ok("GET", "/inventory?show=low")["total"] == 0


def test_date_range(shop):
    shop.move()
    assert shop.ok("GET", f"/inventory/movements?date_from={PAST}")["total"] == 1
    assert code(shop.call("GET", f"/inventory/movements?date_from={LATER}&date_to={PAST}")) == "invalid_range"


def test_roles(shop):
    assert shop.move(headers=shop.sign_in("Sales")).status_code == 403
    r = shop.move(headers=shop.sign_in("Warehouse", "w@acme.example"), unit_cost="5")
    assert r.status_code == 201 and r.json()["unit_cost"] is None
