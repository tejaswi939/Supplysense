import re

import pytest
from conftest import PASSWORD
from sqlalchemy import text

from app.api.schemas import gstin_check_digit
from app.core.permissions import PERMISSIONS, ROLES

V = "/api/v1"


def roles(client, h):
    return {r["name"]: r["id"] for r in client.get(f"{V}/roles", headers=h).json()}


def add(client, h, role, email):
    r = client.post(f"{V}/users", headers=h, json={"full_name": role, "email": email, "password": PASSWORD,
                                                   "role_id": roles(client, h)[role]})
    assert r.status_code == 201, r.text
    t = client.post(f"{V}/auth/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
    return r.json()["id"], {"Authorization": f"Bearer {t}"}


def test_health(client, engine):
    assert client.get(f"{V}/health/live").json() == {"status": "ok"}
    assert client.get(f"{V}/health/ready").json()["status"] == "ok"


def test_every_other_endpoint_needs_sign_in(client):
    open_paths = {f"{V}/health/live", f"{V}/health/ready", *(f"{V}/auth/{p}" for p in ("login", "register", "refresh", "logout"))}
    checked = 0
    for path, methods in client.get("/api/openapi.json").json()["paths"].items():
        for method in methods:
            if path not in open_paths:
                r = client.request(method, re.sub(r"{\w+}", "1", path).replace("imports/1", "imports/sales"), json={})
                assert r.status_code == 401, (method, path, r.status_code)
                checked += 1
    assert checked >= 9


@pytest.mark.parametrize("role", [r for r in ROLES if r not in ("Owner", "Supplier")])
def test_roles_limit_access(client, register, role):
    owner = register()
    _, h = add(client, owner, role, "u@acme.example")
    assert set(client.get(f"{V}/auth/me", headers=h).json()["permissions"]) == ROLES[role]
    assert client.get(f"{V}/overview", headers=h).status_code == 200
    for method, path in (("GET", "/users"), ("GET", "/audit-logs"), ("PATCH", "/company"), ("GET", "/roles")):
        assert client.request(method, V + path, headers=h, json={"name": "x"}).status_code == 403


def test_companies_cannot_see_or_change_each_other(client, register):
    a, b = register(), register("Beta", "owner@beta.example")
    uid, _ = add(client, a, "Viewer", "v@acme.example")
    assert client.patch(f"{V}/users/{uid}", headers=b, json={"full_name": "x"}).status_code == 404
    assert [u["email"] for u in client.get(f"{V}/users", headers=b).json()["items"]] == ["owner@beta.example"]
    r = client.post(f"{V}/users", headers=b, json={"full_name": "x", "email": "x@x.example", "password": PASSWORD,
                                                   "role_id": roles(client, a)["Viewer"]})
    assert r.json()["error"]["code"] == "unknown_role"
    assert all(i["user_name"] == "Olive Owner" and i["entity_type"] in ("company", "user")
               for i in client.get(f"{V}/audit-logs", headers=b).json()["items"])


def test_disabling_or_changing_a_role_ends_the_session(client, register):
    owner = register()
    uid, h = add(client, owner, "Viewer", "v@acme.example")
    assert client.patch(f"{V}/users/{uid}", headers=owner, json={"role_id": roles(client, owner)["Planner"]}).json()["role"]["name"] == "Planner"
    assert client.get(f"{V}/auth/me", headers=h).status_code == 401
    assert client.patch(f"{V}/users/{uid}", headers=owner, json={"is_active": False}).status_code == 200
    r = client.post(f"{V}/auth/login", json={"email": "v@acme.example", "password": PASSWORD})
    assert r.status_code == 403


def test_owner_cannot_lock_the_company_out(client, register):
    owner = register()
    me = client.get(f"{V}/auth/me", headers=owner).json()["id"]
    assert client.patch(f"{V}/users/{me}", headers=owner, json={"is_active": False}).status_code == 409


def test_company_profile_and_audit(client, register):
    h = register()
    first = "27AAPFU0939F1Z"
    gstin = first + gstin_check_digit(first)
    assert gstin == "27AAPFU0939F1ZV"
    assert client.patch(f"{V}/company", headers=h, json={"gstin": gstin.lower(), "phone": "+91 98765 43210"}).json()["gstin"] == gstin
    for bad in ({"gstin": first + "A"}, {"timezone": "Mars/Base"}, {"name": None}, {"name": "  "}, {"data_class": "synthetic"}):
        assert client.patch(f"{V}/company", headers=h, json=bad).status_code == 422, bad
    top = client.get(f"{V}/audit-logs?size=1", headers=h).json()["items"][0]
    assert top["action"] == "company.updated" and top["changes"]["gstin"] == [None, gstin]


def test_page_limits(client, register):
    h = register()
    assert client.get(f"{V}/users?size=201", headers=h).status_code == 422
    assert client.get(f"{V}/users?page=2", headers=h).json()["items"] == []


def test_migration_permissions_match_the_code(db):
    assert {r[0] for r in db.execute(text("SELECT code FROM permissions"))} == set(PERMISSIONS)
