import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models import (Batch, InventoryTransaction, SalesOrder, SalesOrderItem, User, WarehouseInventory)
from app.services import accounts, orders

DAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()


def code(r):
    return r.json()["error"]["code"]


def test_order_from_draft_to_delivered(shop):
    shop.move()
    o = shop.order("4")
    assert o["number"] == "SO-000001" and o["status"] == "draft"
    assert (o["net"], o["gst"], o["total"]) == ("400.00", "20.00", "420.00")
    assert shop.stock()["reserved"] == 0
    assert shop.step(o, "confirm", allow_partial=False).json()["status"] == "confirmed"
    assert shop.stock() == {"on_hand": 10, "reserved": 4, "available": 6, "damaged": 0, "expired": 0}
    assert shop.step(o, "dispatch").json()["status"] == "dispatched"
    assert shop.stock()["on_hand"] == 6 and shop.stock()["reserved"] == 0
    assert shop.step(o, "deliver").json()["status"] == "delivered"
    sale = shop.ok("GET", "/inventory/movements?txn_type=SALE")["items"][0]
    assert (sale["quantity"], sale["reference_id"], sale["unit_cost"]) == ("-4.000", o["id"], "80.00")


def test_steps_only_in_order(shop):
    shop.move()
    o = shop.order()
    for step in ("dispatch", "deliver", "reopen"):
        assert code(shop.step(o, step)) == "wrong_status"
    shop.step(o, "confirm", allow_partial=False)
    assert code(shop.step(o, "confirm", allow_partial=False)) == "wrong_status"
    assert code(shop.call("PUT", f"/sales/orders/{o['id']}", retailer_id=shop.retailer,
                          items=[{"product_id": shop.product, "quantity": "1"}])) == "wrong_status"


def test_shortage_is_reported_and_unmet_demand_kept(shop):
    shop.move(quantity="3")
    o = shop.order("5")
    r = shop.step(o, "confirm", allow_partial=False)
    assert code(r) == "insufficient_stock" and "5 ordered, 3 available" in r.json()["error"]["message"]
    assert shop.stock()["reserved"] == 0
    o = shop.step(o, "confirm", allow_partial=True).json()
    assert (o["items"][0]["qty_ordered"], o["items"][0]["qty_fulfilled"], o["net"]) == ("5.000", "3.000", "300.00")
    assert code(shop.step(shop.order("1"), "confirm", allow_partial=True)) == "nothing_available"


def test_cancel_gives_stock_back_at_every_stage(shop):
    shop.move()
    for steps in ([], ["confirm"], ["confirm", "dispatch"]):
        o = shop.order()
        for s in steps:
            shop.step(o, s, **({"allow_partial": False} if s == "confirm" else {}))
        assert shop.step(o, "cancel").json()["status"] == "cancelled"
        assert shop.stock() == {"on_hand": 10, "reserved": 0, "available": 10, "damaged": 0, "expired": 0}
    assert code(shop.step(o, "cancel")) == "wrong_status"


def test_reopen_edit_and_confirm_again(shop):
    shop.move()
    o = shop.order()
    shop.step(o, "confirm", allow_partial=False)
    assert shop.step(o, "reopen").json()["status"] == "draft"
    o = shop.ok("PUT", f"/sales/orders/{o['id']}", retailer_id=shop.retailer, items=[
        {"product_id": shop.product, "quantity": "7", "unit_price": "90", "discount_rate": "0.1"}])
    assert o["net"] == "567.00"
    shop.step(o, "confirm", allow_partial=False)
    assert shop.stock()["reserved"] == 7


def test_earliest_expiry_first_and_expired_never(shop, db):
    shop.product = shop.add_product("MILK", shelf_life_days=60)
    for n, days in (("LATE", 50), ("SOON", 5), ("OLD", 9)):
        shop.move(quantity="4", batch_code=n, expiry_date=str(DAY + timedelta(days=days)))
    db.execute(update(Batch).where(Batch.code == "OLD").values(expiry_date=DAY - timedelta(days=1)))
    assert shop.stock()["available"] == 8 and shop.stock()["expired"] == 4
    o = shop.step(shop.order("6"), "confirm", allow_partial=False).json()
    assert o["items"][0]["batches"] == ["SOON (4)", "LATE (2)"]
    db.execute(update(Batch).where(Batch.code == "SOON").values(expiry_date=DAY - timedelta(days=1)))
    assert code(shop.step(o, "dispatch")) == "batch_expired"
    assert shop.stock()["reserved"] == 6
    old = next(b for b in shop.ok("GET", f"/inventory/batches?warehouse_id={shop.wh}&product_id={shop.product}")
               if b["batch_code"] == "OLD")
    assert old["is_expired"] and shop.move("expiry", "4", batch_id=old["batch_id"]).status_code == 201


def test_returns(shop):
    shop.move()
    o = shop.order("4")
    for s, b in (("confirm", {"allow_partial": False}), ("dispatch", {}), ("deliver", {})):
        shop.step(o, s, **b)
    line = o["items"][0]["id"]
    back = lambda q, d: shop.step(o, "returns", order_item_id=line, quantity=q, reason="Not needed", disposition=d)  # noqa: E731
    assert back("1", "restock").status_code == 201
    assert back("2", "damaged").json()["items"][0]["qty_returned"] == "3.000"
    assert shop.stock() == {"on_hand": 7, "reserved": 0, "available": 7, "damaged": 2, "expired": 0}
    assert code(back("2", "restock")) == "too_many_returned"
    t = shop.ok("GET", "/sales/analysis")["totals"]
    assert (t["revenue"], t["returned_value"], t["net_revenue"]) == ("400.00", "300.00", "100.00")


@pytest.mark.parametrize("change", [
    {"items": []}, {"items": [{"product_id": 999999, "quantity": "1"}]}, {"retailer_id": 999999}, {"warehouse_id": 999999},
    {"order_date": str(DAY + timedelta(days=2))}, {"order_date": "31-31-2026"}])
def test_invalid_orders(shop, change):
    body = {"retailer_id": shop.retailer, "items": [{"product_id": shop.product, "quantity": "1"}]} | change
    assert shop.call("POST", "/sales/orders", **body).status_code == 422


def test_duplicates_are_refused(shop):
    line = {"product_id": shop.product, "quantity": "1"}
    assert code(shop.call("POST", "/sales/orders", retailer_id=shop.retailer, items=[line, line])) == "duplicate_product"
    shop.order(external_ref="PO-7")
    r = shop.call("POST", "/sales/orders", retailer_id=shop.retailer, external_ref="PO-7", items=[line])
    assert r.status_code == 409 and "external_ref" in r.json()["error"]["fields"]


def test_switched_off_product_cannot_be_ordered(shop):
    shop.ok("PATCH", f"/products/{shop.product}", is_active=False)
    r = shop.call("POST", "/sales/orders", retailer_id=shop.retailer, items=[{"product_id": shop.product, "quantity": "1"}])
    assert r.status_code == 422


def test_roles_and_companies(shop, register):
    shop.move()
    o = shop.order()
    sales, store = shop.sign_in("Sales"), shop.sign_in("Warehouse", "w@acme.example")
    path = f"/sales/orders/{o['id']}"
    assert shop.call("POST", path + "/confirm", store, allow_partial=False).status_code == 403
    assert shop.call("POST", path + "/confirm", sales, allow_partial=False).status_code == 200
    assert shop.call("POST", path + "/dispatch", sales).status_code == 403
    assert shop.call("POST", path + "/dispatch", store).status_code == 200
    other = register("Beta", "owner@beta.example")
    assert shop.call("GET", path, other).status_code == 404 and shop.call("POST", path + "/cancel", other).status_code == 404
    assert shop.call("GET", "/sales/orders", other).json()["total"] == 0
    assert shop.call("GET", "/sales/analysis", other).json()["totals"]["orders"] == 0


def test_analysis_groups_and_empty_days(shop):
    shop.move(quantity="5")
    for q in ("2", "5"):
        o = shop.order(q)
        shop.step(o, "confirm", allow_partial=True)
        shop.step(o, "dispatch")
    r = shop.ok("GET", f"/sales/analysis?date_from={DAY - timedelta(days=6)}&date_to={DAY}")
    assert len(r["rows"]) == 7 and float(r["rows"][0]["revenue"]) == 0
    assert (r["totals"]["orders"], float(r["totals"]["units_short"]), r["totals"]["revenue"]) == (2, 2, "500.00")
    for group in ("month", "product", "category", "retailer", "warehouse"):
        rows = shop.ok("GET", f"/sales/analysis?group={group}")["rows"]
        assert len(rows) == 1 and rows[0]["revenue"] == "500.00", group
    assert code(shop.call("GET", f"/sales/analysis?date_from={DAY}&date_to=2020-01-01")) == "invalid_range"


def test_simultaneous_confirmations_never_oversell(engine):
    """Real parallel transactions: 8 orders of 2 for a stock of 10."""
    from test_database import move, setup
    from app.models import Retailer
    with Session(engine) as s:
        uid = accounts.create_company(s, "parallel", "P", "p@parallel.example", "correct horse battery").id
        user = s.get(User, uid)
        _, w, p = ids = _stocked(s, user.company_id)
        s.add(move((user.company_id, w, p), 10, "OPENING"))
        shop = Retailer(company_id=user.company_id, code="R", name="R", warehouse_id=w)
        s.add(shop)
        s.flush()
        made = []
        for n in range(8):
            o = SalesOrder(company_id=user.company_id, number=str(n), retailer_id=shop.id, warehouse_id=w, order_date=DAY)
            s.add(o)
            s.flush()
            s.add(SalesOrderItem(company_id=user.company_id, order_id=o.id, product_id=p, qty_ordered=2, unit_price=1, gst_rate=0))
            made.append(o.id)
        s.commit()
    results = []

    def work(order_id):
        with Session(engine) as s:
            try:
                orders.confirm(s, s.get(User, uid), order_id, False)
                orders.dispatch(s, s.get(User, uid), order_id)
                s.commit()
                results.append("ok")
            except ApiError as e:
                s.rollback()
                results.append(e.code)

    threads = [threading.Thread(target=work, args=(i,)) for i in made]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["nothing_available"] * 3 + ["ok"] * 5
    with Session(engine) as s:
        assert s.execute(select(WarehouseInventory.on_hand, WarehouseInventory.reserved).where(
            WarehouseInventory.product_id == p)).one() == (0, 0)
        assert s.scalar(select(func.sum(InventoryTransaction.quantity)).where(InventoryTransaction.product_id == p)) == Decimal(0)


def _stocked(s, company):
    from app.models import Category, Product, Warehouse
    w, k = Warehouse(company_id=company, code="W", name="W", capacity_m3=10), Category(company_id=company, name="K")
    s.add_all([w, k])
    s.flush()
    p = Product(company_id=company, sku="P", name="P", category_id=k.id, gst_rate=0, purchase_cost=1, selling_price=2)
    s.add(p)
    s.flush()
    return company, w.id, p.id
