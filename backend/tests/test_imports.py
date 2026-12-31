import io
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from openpyxl import Workbook

SALES = "order_number,order_date,retailer_code,sku,quantity,quantity_ordered,unit_price,discount_rate\n"


def send(shop, kind, text, dry=False, name="f.csv", headers=None):
    data = text if isinstance(text, bytes) else text.encode()
    return shop.client.post(f"/api/v1/imports/{kind}?dry_run={str(dry).lower()}", headers=headers or shop.h,
                            files={"file": (name, data)})


def messages(r):
    return [(e["row"], e["column"], e["message"]) for e in r.json()["errors"]]


def test_products_preview_then_save_then_update(shop):
    text = "\ufeffSKU;Name;Category;GST rate;Purchase cost;Selling price;Colour\nA1;Tea;Drinks;5%;1,080.50;1200;red\nP1;;;;;105;\n"
    r = send(shop, "products", text, dry=True).json()
    assert (r["saved"], r["created"], r["updated"], r["errors"]) == (False, 1, 1, [])
    assert "Ignored columns: colour" in r["notes"] and "New categories: Drinks" in r["notes"]
    assert shop.ok("GET", "/products")["total"] == 1 and shop.ok("GET", "/categories")["total"] == 1
    assert send(shop, "products", text).json()["saved"]
    a, p = (shop.ok("GET", f"/products?q={s}")["items"][0] for s in ("A1", "P1"))
    assert (a["gst_rate"], a["purchase_cost"]) == ("0.0500", "1080.50")
    assert (p["name"], p["selling_price"]) == ("Product P1", "105.00")            # empty cells change nothing
    assert send(shop, "products", text).json()["skipped"] == 2


def test_one_bad_row_saves_nothing(shop):
    r = send(shop, "products", "sku,name,category,gst_rate,purchase_cost,selling_price\nA1,Tea,Snacks,0.05,1,2\n"
                               "A2,Oil,Snacks,5,x,2\nA1,Tea,Snacks,0.05,1,2\nA3,Oil,,0.05,1,2\n")
    assert not r.json()["saved"] and shop.ok("GET", "/products")["total"] == 1
    assert {(row, c) for row, c, _ in messages(r)} == {(3, "gst_rate"), (3, "purchase_cost"), (4, "sku"), (5, "category")}


def test_database_rules_name_the_row_in_a_group(shop):
    rows = "".join(f"N{n},Thing,Snacks,0.05,1,2,{9 if n == 7 else 1},5\n" for n in range(20))
    r = send(shop, "products", "sku,name,category,gst_rate,purchase_cost,selling_price,min_stock,max_stock\n" + rows)
    assert messages(r) == [(9, "max_stock", "The maximum cannot be below the minimum")]
    assert not r.json()["saved"] and shop.ok("GET", "/products")["total"] == 1
    r = send(shop, "products", "sku,min_stock,max_stock,name,category,gst_rate,purchase_cost,selling_price\nP1,4,2\n")
    assert messages(r) == [(2, "max_stock", "The maximum cannot be below the minimum")]


def test_excel(shop):
    book = Workbook()
    for row in (["code", "name", "warehouse_code", "window_open", "window_close"], [1001, "Shop", "W1", "09:30", "18:00"],
                [None] * 5, ["R9", "Bad", "W9"]):
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    r = send(shop, "retailers", out.getvalue(), name="Shops.XLSX")
    assert messages(r) == [(4, "warehouse_code", "Not found")] and r.json()["created"] == 1


def test_unreadable_files(shop):
    for name, data in (("a.pdf", b"x"), ("a.xlsx", b"not a zip"), ("a.csv", b""), ("a.csv", b"code,name\n"),
                       ("a.csv", b"code,code\n1,2\n"), ("a.csv", b"name\nx\n"), ("a.csv", b"code,name\n\0,1\n")):
        assert send(shop, "retailers", data, name=name).status_code == 422, (name, data)


def test_opening_stock_is_repeatable(shop):
    text = "warehouse_code,sku,quantity\nW1,P1,25\n"
    assert send(shop, "stock", text).json()["created"] == 1
    assert send(shop, "stock", text).json()["skipped"] == 1
    assert shop.stock()["on_hand"] == 25
    shop.add_product("MILK", shelf_life_days=9)
    r = send(shop, "stock", "warehouse_code,sku,quantity\nW1,MILK,1\nW1,NOPE,1\nW1,P1,-3\n")
    assert [m[:2] for m in messages(r)] == [(2, "batch_code"), (3, "sku"), (4, "quantity")]


def test_opening_stock_with_batches(shop):
    shop.add_product("MILK", shelf_life_days=9)
    head = "warehouse_code,sku,quantity,batch_code,expiry_date\n"
    good = head + "W1,MILK,5,A,01-01-2090\nW1,MILK,6,B,02-01-2090\n"
    assert send(shop, "stock", good).json()["created"] == 2
    r = send(shop, "stock", good + "W1,MILK,1,C,03-01-2090\n").json()
    assert (r["created"], r["skipped"]) == (1, 2)
    r = send(shop, "stock", head + "W1,MILK,1,D,01-01-2090\nW1,MILK,1,D,01-01-2090\nW1,MILK,1,E,01-01-2020\nW1,MILK,1,F,\n")
    assert [m[:2] for m in messages(r)] == [(3, "sku"), (4, "expiry_date"), (5, "expiry_date")]
    assert shop.ok("GET", "/inventory?q=MILK")["items"][0]["on_hand"] == "12.000"


def test_opening_stock_respects_capacity(shop):
    r = send(shop, "stock", "warehouse_code,sku,quantity,batch_code\nW1,P1,600,A\nW1,P1,600,B\n")
    assert messages(r)[0][0] == 3 and "Not enough space" in messages(r)[0][2]      # rows add up
    r = send(shop, "stock", "warehouse_code,sku,quantity\nW1,P1,1001\n")
    assert "Not enough space" in messages(r)[0][2]


def test_sales_history(shop):
    shop.add_product("P2")
    text = SALES + "77,05-01-2026,R1,P1,3,5,100,10%\n77,05/01/2026,R1,P2,1,,50,\n78,2026-01-07,R1,P1,2,,100,\n"
    r = send(shop, "sales", text).json()
    assert (r["saved"], r["created"], r["errors"]) == (True, 2, [])
    again = send(shop, "sales", text + "79,2026-01-08,R1,P1,1,,100,\n").json()
    assert (again["created"], again["skipped"]) == (1, 2)
    t = shop.ok("GET", "/sales/analysis?date_from=2026-01-05&date_to=2026-01-05")["totals"]
    assert (t["orders"], float(t["units_short"]), t["revenue"]) == (1, 2, "320.00")
    assert shop.ok("GET", "/inventory/movements")["total"] == 0                    # history does not move stock
    o = shop.ok("GET", "/sales/orders?q=77")["items"][0]
    assert (o["source"], o["external_ref"], o["status"], o["lines"]) == ("import", "77", "delivered", 2)
    line = shop.ok("GET", f"/sales/orders/{o['id']}")["items"][0]["id"]
    assert shop.step(o, "returns", order_item_id=line, quantity="1", reason="x", disposition="restock").status_code == 201
    assert shop.ok("GET", "/inventory/movements")["total"] == 0


def test_bad_sales_rows(shop):
    future = datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=3)
    r = send(shop, "sales", SALES + f"1,13-25-2026,R1,P1,1,,1,\n2,{future},R1,P1,1,,1,\n3,2026-01-01,R1,P1,1,,1,\n"
             "3,2026-01-02,R1,P1,1,,1,\n4,2026-01-01,R1,P1,1,,1,\n4,2026-01-01,R1,P1,1,,1,\n5,2026-01-01,R1,P1,9,2,1,\n"
             "6,2026-01-01,RX,P1,1,,1,\n7,2026-01-01,R1,P1,1,,,\n")
    assert [m[:2] for m in messages(r)] == [(2, "order_date"), (3, "order_date"), (5, "order_number"), (7, "sku"), (8, None),
                                            (9, "retailer_code"), (10, "unit_price")]


def test_roles_see_only_their_imports(shop):
    h = shop.sign_in("Sales")
    assert [k["kind"] for k in shop.call("GET", "/imports", h).json()] == ["sales"]
    assert send(shop, "products", "sku\nx\n", headers=h).status_code == 403
