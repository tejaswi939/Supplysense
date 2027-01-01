import re
from datetime import timedelta

import pytest
from conftest import PASSWORD
from test_purchasing import DAY, buyer, code, purchase, receive, step  # noqa: F401 (buyer is a fixture)

V = "/api/v1"


def login(shop, supplier, email="s@tea.example"):
    role = {r["name"]: r["id"] for r in shop.ok("GET", "/roles")}["Supplier"]
    user = shop.ok("POST", "/users", full_name="Tea Seller", email=email, password=PASSWORD, role_id=role, supplier_id=supplier)
    return user, enter(shop, email)


def enter(shop, email="s@tea.example"):
    t = shop.client.post(f"{V}/auth/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def seller(buyer):  # noqa: F811
    buyer.user, buyer.s = login(buyer, buyer.supplier)
    return buyer


def numbers(shop, h):
    return [o["number"] for o in shop.call("GET", "/supplier/orders", h).json()["items"]]


def test_a_supplier_sees_only_own_orders_that_were_placed(seller):
    other = seller.ok("POST", "/suppliers", code="S2", name="Rival")["id"]
    draft, placed = purchase(seller), step(seller, purchase(seller), "place").json()
    foreign = purchase(seller, supplier_id=other, items=[{"product_id": seller.product, "quantity": "1", "unit_cost": "55"}])
    step(seller, foreign, "place")
    assert numbers(seller, seller.s) == [placed["number"]]
    o = seller.call("GET", f"/supplier/orders/{placed['id']}", seller.s).json()
    assert (o["net"], o["items"][0]["unit_cost"], o["items"][0]["qty_ordered"]) == ("700.00", "70.00", "10.000")
    for hidden in (draft, foreign):
        assert code(seller.call("GET", f"/supplier/orders/{hidden['id']}", seller.s)) == (404, "not_found")
        assert code(seller.call("POST", f"/supplier/orders/{hidden['id']}/confirm", seller.s, promised_date=str(DAY))) == (404, "not_found")


def test_everything_else_is_closed_to_a_supplier(seller):
    checked = 0
    for path, methods in seller.client.get("/api/openapi.json").json()["paths"].items():
        if path.startswith((f"{V}/health", f"{V}/auth", f"{V}/supplier/", f"{V}/imports")):
            continue
        for method in methods:
            r = seller.client.request(method, re.sub(r"{\w+}", "1", path), json={}, headers=seller.s)
            assert r.status_code == 403, (method, path, r.status_code)
            checked += 1
    assert checked > 60
    assert seller.call("GET", "/imports", seller.s).json() == []               # the kinds of files this user may import
    for kind in (k["kind"] for k in seller.ok("GET", "/imports")):
        r = seller.client.post(f"{V}/imports/{kind}", headers=seller.s, files={"file": ("a.csv", b"sku\n1\n")})
        assert r.status_code == 403, (kind, r.status_code)


def test_staff_cannot_use_the_supplier_pages(seller):
    assert seller.call("GET", "/supplier/orders").status_code == 403


def test_confirming_a_date_does_not_change_what_was_asked_for(seller):
    o = step(seller, purchase(seller), "place").json()
    path, late = f"/supplier/orders/{o['id']}/confirm", str(DAY + timedelta(days=9))
    assert code(seller.call("POST", path, seller.s, promised_date=str(DAY - timedelta(days=1)))) == (422, "past_date")
    r = seller.call("POST", path, seller.s, promised_date=late).json()
    assert (r["promised_date"], r["expected_date"]) == (late, o["expected_date"]) and r["confirmed_at"]
    seen = seller.ok("GET", f"/purchase-orders/{o['id']}")
    assert (seen["promised_date"], seen["expected_date"]) == (late, o["expected_date"])
    log = seller.ok("GET", "/audit-logs?size=1")["items"][0]
    assert (log["action"], log["user_name"], log["changes"]) == ("purchase_order.confirmed_by_supplier", "Tea Seller", {"promised_date": [None, late]})
    assert seller.call("POST", path, seller.s, promised_date=str(DAY)).json()["promised_date"] == str(DAY)      # dates may change


def test_finished_orders_cannot_be_confirmed(seller):
    done, gone, unseen = (step(seller, purchase(seller), "place").json() for _ in range(3))
    seller.call("POST", f"/supplier/orders/{gone['id']}/confirm", seller.s, promised_date=str(DAY))
    receive(seller, done, {"quantity": "10"})
    for o in (gone, unseen):
        step(seller, o, "cancel")
    assert numbers(seller, seller.s) == [gone["number"], done["number"]]       # a cancelled order only if it was confirmed
    for o in (done, gone):
        assert code(seller.call("POST", f"/supplier/orders/{o['id']}/confirm", seller.s, promised_date=str(DAY))) == (409, "wrong_status")


def test_the_role_and_the_supplier_belong_together(seller, register):
    role = {r["name"]: r["id"] for r in seller.ok("GET", "/roles")}
    new = {"full_name": "X", "email": "x@x.example", "password": PASSWORD}
    assert code(seller.call("POST", "/users", **new, role_id=role["Supplier"])) == (422, "supplier_needed")
    assert code(seller.call("POST", "/users", **new, role_id=role["Viewer"], supplier_id=seller.supplier)) == (422, "supplier_not_allowed")
    beta = register("Beta", "owner@beta.example")
    theirs = seller.call("POST", "/suppliers", beta, code="S1", name="Beta's")
    assert seller.call("POST", "/users", **new, role_id=role["Supplier"], supplier_id=theirs.json()["id"]).status_code == 422
    path = f"/users/{seller.user['id']}"
    assert seller.ok("PATCH", path, full_name="Renamed")["supplier"]["id"] == seller.supplier
    assert seller.ok("PATCH", path, role_id=role["Viewer"])["supplier"] is None
    assert code(seller.call("PATCH", path, role_id=role["Supplier"])) == (422, "supplier_needed")
    assert seller.ok("PATCH", path, role_id=role["Supplier"], supplier_id=seller.supplier)["supplier"]["name"] == "Tea Estate"


def test_moving_a_login_to_another_supplier_ends_the_session(seller):
    other = seller.ok("POST", "/suppliers", code="S2", name="Rival")["id"]
    step(seller, purchase(seller), "place")
    seller.ok("PATCH", f"/users/{seller.user['id']}", supplier_id=other)
    assert seller.call("GET", "/supplier/orders", seller.s).status_code == 401
    assert numbers(seller, enter(seller)) == []


def test_a_supplier_that_is_switched_off_sees_nothing(seller):
    seller.ok("PATCH", f"/suppliers/{seller.supplier}", is_active=False)
    assert code(seller.call("GET", "/supplier/orders", seller.s)) == (403, "no_supplier")


def test_internal_company_figures_are_hidden(seller):
    seller.ok("PATCH", "/company", order_cost="250", address="Secret lane")
    me = seller.call("GET", "/auth/me", seller.s).json()
    assert (me["company"]["order_cost"], me["company"]["address"], me["supplier"]["name"]) == (None, None, "Tea Estate")
    assert me["permissions"] == ["supplier:portal"]
    assert seller.ok("GET", "/auth/me")["company"]["order_cost"] == "250.00"
