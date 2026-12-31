"""Every number is compared with one worked out by hand from the few records the test itself creates."""
from datetime import timedelta

import pytest
from sqlalchemy import update

from app.models import PurchaseOrder
from app.services.assistant import TOPICS, inr
from test_performance import arrived, history, purchase
from test_replenishment import forecast, store                                   # noqa: F401
from test_routes import DAY, act, for_today, hub, plan, ready                    # noqa: F401


def ask(shop, question, headers=None):
    r = shop.call("POST", "/assistant/ask", headers, question=question)
    assert r.status_code == 200, r.text
    return r.json()


def test_every_example_finds_its_own_topic(shop):
    for t in TOPICS:
        if t.key != "stock":                                                     # needs the name of a product
            a = ask(shop, t.example)
            assert (a["topic"], a["ignored"]) == (t.key, []), a
    assert ask(shop, "How much Product P1 is in stock?")["topic"] == "stock"
    assert len(shop.ok("GET", "/assistant/examples")) == len(TOPICS)


def test_indian_numbers():
    assert [inr(x) for x in (0, 999, 1000, 123456.4, 12345678, -4500, -0.2)] == ["₹0", "₹999", "₹1,000", "₹1,23,456", "₹1,23,45,678", "-₹4,500", "₹0"]


def test_stock_questions(store, db):                                              # noqa: F811
    assert ask(store, "which products may run out next week")["status"] == "not_possible"
    forecast(db, store)                                                          # 10 a day
    store.move(quantity="50")
    a = ask(store, "Which products may run out in the next 5 days?")
    assert a["rows"] == [] and a["scope"].endswith("next 5 days")
    a = ask(store, "Which products may run out next week?")
    assert a["rows"] == [["Product P1", "Main", 50, 10, 5, 0]]
    a = ask(store, "what should I reorder today")
    assert a["rows"] == [["Product P1", "Main", 130, "Tea Estate", "No"]]          # the same as the page calculates
    store.ok("POST", "/replenishment/calculate")
    assert float(store.ok("GET", "/replenishment")["items"][0]["quantity"]) == a["rows"][0][2]
    assert ask(store, "forecast for Product P1 for the next 10 days")["rows"] == [["Product P1", 100]]
    assert ask(store, "forecast for the next 3 months")["status"] == "not_possible"
    assert ask(store, "which warehouse has the highest stock value")["rows"] == [["Main", 4000], ["Second", 0]]
    assert ask(store, "which warehouse has the lowest stock value")["rows"][0] == ["Second", 0]
    assert ask(store, "How full is Second?")["rows"] == [["Second", 0, 0, 100, 0]]


def test_excess_dead_and_trend(shop, db):
    assert ask(shop, "which products are not selling")["status"] == "not_possible"  # no history to judge by
    history(shop, (120, 5), (45, 60), (10, 30))
    arrived(shop, db, 100, 130)
    a = ask(shop, "how much money is tied up in excess stock")
    assert a["rows"] == [["Product P1", "Main", 130, 40, 3200]] and "₹3,200" in a["text"]    # one a day
    assert ask(shop, "which products are not selling")["rows"] == []
    assert ask(shop, "which products have declining demand")["rows"] == [["Product P1", 60, 30, -0.5]]
    assert ask(shop, "which products have growing demand")["rows"] == []


def test_a_fall_of_exactly_a_fifth_is_listed(shop):
    """20 / 25 - 1 is a little more than -0.2 for a computer."""
    history(shop, (120, 5), (45, 25), (10, 20))
    assert ask(shop, "which products have declining demand")["rows"][0][3] == -0.2


def test_sales_profit_and_periods(hub, db):                                       # noqa: F811
    o = {"id": ready(hub)}
    for s in ("dispatch", "deliver"):
        assert hub.step(o, s).status_code == 200
    history(hub, (1, 3))                                                         # 300 without a goods cost
    a = ask(hub, "sales today by retailer")
    assert (a["rows"], a["scope"]) == ([["Corner Shop", 1, 400]], f"whole company, {DAY.day} {DAY:%b %Y}")
    assert ask(hub, "sales in the last 2 days")["rows"] == [["Product P1", 2, 700]]
    assert ask(hub, "sales yesterday")["rows"] == [["Product P1", 1, 300]]
    a = ask(hub, "what is the profit")
    assert a["rows"] == [["Product P1", 2, 80]] and "₹80" in a["text"] and "₹300 are left out" in a["text"]
    a = ask(hub, "profit yesterday")
    assert "not known" in a["text"] and a["rows"] == []


def test_suppliers_and_purchase_orders(store, db):                                # noqa: F811
    assert "not known for any supplier" in ask(store, "which supplier has the highest delay rate")["text"]
    i = purchase(store, expected=DAY + timedelta(days=1))
    assert ask(store, "which purchase orders are late")["rows"] == []
    db.execute(update(PurchaseOrder).where(PurchaseOrder.id == i).values(order_date=DAY - timedelta(days=9), expected_date=DAY - timedelta(days=4)))
    db.commit()
    assert ask(store, "which purchase orders are late")["rows"] == [["PO-000001", "Tea Estate", "Main", str(DAY - timedelta(days=4)), 4]]
    assert ask(store, "Which suppliers have the highest delay rate?")["rows"] == [["Tea Estate", 1, 1, 1, 4]]


def test_routes_and_vehicles(hub, db):                                           # noqa: F811
    route = plan(hub, ready(hub)).json()["routes"][0]
    for_today(db, hub)
    a = ask(hub, "which route is the most expensive")
    assert a["rows"][0][0] == route["number"] and a["rows"][0][5] == float(route["total_cost"])
    assert ask(hub, "which vehicles are overloaded")["rows"][0][7] == pytest.approx(0.4)
    hub.ok("PATCH", f"/products/{hub.product}", weight_kg="30")
    a = ask(hub, "which vehicles are overloaded")
    assert a["text"].startswith("1 planned route is overloaded") and a["rows"][0][3:5] == [120, 100]


def test_expiring_batches(shop):
    shop.ok("PATCH", f"/products/{shop.product}", shelf_life_days=100)
    assert shop.move(quantity="10", batch_code="B1", expiry_date=str(DAY + timedelta(days=20))).status_code == 201
    assert ask(shop, "what expires next week")["rows"] == []
    assert ask(shop, "what expires in the next 30 days")["rows"] == [["Product P1", "Main", "B1", 10, str(DAY + timedelta(days=20))]]


def test_no_wrong_answer_to_a_question_that_was_not_understood(shop):
    history(shop, (1, 3))
    for q in ("what is the weather", "hello", "'; DELETE FROM users; --", "%%", "how much stock is there"):
        assert ask(shop, q)["status"] == "not_understood", q
    for q in ("sales not in Main", "sales except Product P1", "compare sales of Main and Second", "why did sales fall", "sales without Product P1", "products that didn't have sales yesterday"):
        a = ask(shop, q)
        assert a["status"] == "not_understood" or a["topic"] in ("dead", "declining"), (q, a)
        assert not a["rows"], (q, a)
    assert ask(shop, "sales in Delhi")["ignored"] == ["delhi"]
    assert ask(shop, "sales of Tea Estate")["ignored"] == ["tea", "estate"]
    assert shop.call("POST", "/assistant/ask", question=" ").status_code == 422


def test_names_are_found_whole_and_the_longest_wins(shop):
    longer = shop.add_product("P9", name="Product P1 Gold")
    shop.add_product("LOW", name="Low Stock")
    shop.move(quantity="7", product_id=longer)
    shop.move(quantity="2")
    assert ask(shop, "how much Product P1 Gold is in stock")["rows"][0][2] == 7
    assert ask(shop, "how much P1 is in stock")["rows"][0][2] == 2
    assert ask(shop, "how much Low Stock is available")["topic"] == "stock"
    shop.add_product("P8", name="Product P1")
    assert "Several product records" in ask(shop, "how much Product P1 is in stock")["text"]


def test_roles_and_companies_are_kept_apart(shop, register):
    shop.move(quantity="5")
    sales = shop.sign_in("Sales")
    for q in ("which warehouse has the highest inventory value", "what is the profit", "how much money is blocked in excess inventory", "which purchase orders are late"):
        a = ask(shop, q, sales)
        assert a["status"] == "not_allowed" and a["rows"] == []
    assert ask(shop, "how much P1 is in stock", sales)["rows"][0][2] == 5
    assert "What was the profit by retailer last month?" not in shop.call("GET", "/assistant/examples", sales).json()
    other = register("Other", "o@other.example")
    assert ask(shop, "how much P1 is in stock", other)["status"] == "not_understood"  # its product is not known there
    assert shop.client.post("/api/v1/assistant/ask", json={"question": "sales"}).status_code == 401
