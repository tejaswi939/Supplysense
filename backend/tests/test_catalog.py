import pytest


def err(r):
    return r.status_code, r.json()["error"]


def test_product_life(shop):
    p = shop.ok("GET", f"/products/{shop.product}")
    assert p["category_name"] == "Snacks" and p["purchase_cost"] == "80.00"
    p = shop.ok("PATCH", f"/products/{shop.product}", selling_price="110", is_active=False)
    assert p["selling_price"] == "110.00" and not p["is_active"]
    assert shop.ok("GET", "/products?is_active=true")["total"] == 0
    top = shop.ok("GET", "/audit-logs?size=1")["items"][0]
    assert top["action"] == "product.updated" and top["changes"]["is_active"] == [True, False]


@pytest.mark.parametrize("change, field", [
    ({"gst_rate": "5"}, "gst_rate"), ({"selling_price": "-1"}, "selling_price"), ({"weight_kg": "0"}, "weight_kg"),
    ({"name": None}, "name"), ({"name": " "}, "name"), ({"category_id": 999999}, "category_id"),
    ({"purchase_cost": "1e30"}, "purchase_cost"), ({"purchase_cost": "NaN"}, "purchase_cost"), ({"skuu": "x"}, "skuu"),
    ({"min_stock": "5", "max_stock": "2"}, "max_stock"), ({"category_id": 2**70}, "category_id")])
def test_bad_product_values_name_the_field(shop, change, field):
    status, e = err(shop.call("PATCH", f"/products/{shop.product}", **change))
    assert status in (409, 422) and (field in e.get("fields", {}) or field in str(e)), e


def test_codes_are_unique_per_company(shop, register):
    status, e = err(shop.call("POST", "/retailers", code="R1", name="Again"))
    assert (status, e["code"], e["fields"]) == (409, "duplicate", {"code": "This code is already in use"})
    other = register("Beta", "owner@beta.example")
    assert shop.call("POST", "/retailers", other, code="R1", name="Same code elsewhere").status_code == 201


def test_other_companies_records_are_invisible(shop, register):
    other = register("Beta", "owner@beta.example")
    for path, row in (("/products", shop.product), ("/warehouses", shop.wh), ("/retailers", shop.retailer)):
        assert shop.call("GET", path, other).json()["total"] == 0
        assert shop.call("GET", f"{path}/{row}", other).status_code == 404
        assert shop.call("PATCH", f"{path}/{row}", other, name="x").status_code == 404
    status, e = err(shop.call("POST", "/retailers", other, code="X", name="X", warehouse_id=shop.wh))
    assert status == 422 and "warehouse_id" in e["fields"]


def test_search_filter_and_paging(shop):
    for n in range(2, 7):
        shop.add_product(f"P{n}")
    shop.add_product("ODD", name="100%_pure")
    assert [p["sku"] for p in shop.ok("GET", "/products?q=pure")["items"]] == ["ODD"]
    assert shop.ok("GET", "/products?q=%25_")["total"] == 1                 # % and _ are plain characters
    page = shop.ok("GET", "/products?page=2&size=3")
    assert page["total"] == 7 and len(page["items"]) == 3
    assert shop.call("GET", "/products?colour=red").status_code == 422
    assert shop.ok("GET", f"/products?category_id={shop.cat}")["total"] == 7


def test_ids_beyond_the_range_are_not_a_crash(shop):
    assert shop.call("GET", f"/products/{2**70}").status_code == 422


def test_category_in_use_stays(shop):
    assert err(shop.call("DELETE", f"/categories/{shop.cat}"))[1]["code"] == "category_in_use"
    empty = shop.ok("POST", "/categories", name="Empty")["id"]
    assert shop.call("DELETE", f"/categories/{empty}").status_code == 204


def test_supplier_prices(shop):
    s = shop.ok("POST", "/suppliers", code="S1", name="Maker", email="a@b.example")["id"]
    body = dict(supplier_id=s, product_id=shop.product, unit_cost="75", min_order_qty="12")
    row = shop.ok("POST", "/supplier-products", **body)
    assert row["product_sku"] == "P1" and row["lead_time_mean_days"] is None       # unknown stays unknown
    assert shop.call("POST", "/supplier-products", **body).status_code == 409
    other = shop.add_product("P2")
    assert shop.call("PATCH", f"/supplier-products/{row['id']}", product_id=other).status_code == 422
    assert shop.ok("PATCH", f"/supplier-products/{row['id']}", lead_time_mean_days="4.5")["lead_time_mean_days"] == "4.5000"


def test_delivery_window(shop):
    status, e = err(shop.call("PATCH", f"/retailers/{shop.retailer}", window_open="18:00", window_close="09:00"))
    assert status == 409 and "window_close" in e["fields"]


def test_costs_are_hidden_from_roles_without_them(shop):
    h = shop.sign_in("Sales")
    assert shop.call("GET", f"/products/{shop.product}", h).json()["purchase_cost"] is None
    assert shop.call("PATCH", f"/products/{shop.product}", h, name="x").status_code == 403


def test_warehouse_with_stock_cannot_be_switched_off(shop):
    assert shop.move().status_code == 201
    assert err(shop.call("PATCH", f"/warehouses/{shop.wh}", is_active=False))[1]["code"] == "warehouse_has_stock"
    assert float(shop.ok("GET", f"/warehouses/{shop.wh}")["used_m3"]) == pytest.approx(0.1)
