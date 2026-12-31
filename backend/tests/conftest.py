"""Tests run on the separate supplysense_test database, rebuilt from the migrations at the start of every run."""
import os
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest

os.environ["SUPPLYSENSE_ALERT_MINUTES"] = "0"         # the timer uses the real database
os.environ["SUPPLYSENSE_OSRM_URL"] = ""
BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.core.config import settings  # noqa: E402

if not settings.test_database_url:
    pytest.exit("SUPPLYSENSE_TEST_DATABASE_URL is not set", 2)
URL = settings.test_database_url.get_secret_value()
if not URL.endswith("_test"):
    pytest.exit("refusing to run: the test database name must end in _test", 2)

if worker := os.environ.get("PYTEST_XDIST_WORKER"):
    URL += f"_{worker}"                     # created by scripts/dev_db.py start

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.db import get_db, session_factory  # noqa: E402
from app.main import app  # noqa: E402

PASSWORD = "correct horse battery"


def alembic_config() -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.attributes["url"] = URL
    return cfg


@pytest.fixture(scope="session")
def engine():
    e = create_engine(URL)
    with e.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    yield e
    e.dispose()


@pytest.fixture
def db(engine):
    """Everything a test writes, even what the code commits, is rolled back afterwards."""
    with engine.connect() as con:
        outer = con.begin()
        with Session(con, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
            yield s
        outer.rollback()


@pytest.fixture
def client(db):
    def override():
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise

    # background work must see the same rolled-back transaction, never the real database
    app.dependency_overrides[session_factory] = lambda: lambda: nullcontext(db)
    app.dependency_overrides[get_db] = override
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def register(client):
    def make(name="Acme", email="owner@acme.example"):
        r = client.post("/api/v1/auth/register", json={"company_name": name, "full_name": "Olive Owner", "email": email,
                                                       "password": PASSWORD})
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    return make


class Shop:
    """A small company with one of everything, driven through the API."""

    def __init__(self, client, headers):
        self.client, self.h = client, headers
        self.cat = self.ok("POST", "/categories", name="Snacks")["id"]
        self.wh = self.ok("POST", "/warehouses", code="W1", name="Main", capacity_m3="10")["id"]
        self.product = self.add_product("P1")
        self.retailer = self.ok("POST", "/retailers", code="R1", name="Corner Shop", warehouse_id=self.wh)["id"]

    def call(self, method, path, headers=None, **body):
        return self.client.request(method, "/api/v1" + path, headers=headers or self.h,
                                   json=body if method in ("POST", "PATCH", "PUT") else None)

    def ok(self, method, path, **body):
        r = self.call(method, path, **body)
        assert r.status_code < 300, (r.status_code, r.text)
        return r.json() if r.content else None

    def add_product(self, sku, **more):
        return self.ok("POST", "/products", **{"sku": sku, "name": f"Product {sku}", "category_id": self.cat, "gst_rate": "0.05",
                                               "purchase_cost": "80", "selling_price": "100", "volume_m3": "0.01"} | more)["id"]

    def move(self, kind="receipt", quantity="10", headers=None, **more):
        import uuid
        return self.call("POST", "/inventory/movements", headers, **{
            "kind": kind, "warehouse_id": self.wh, "product_id": self.product, "quantity": quantity,
            "idempotency_key": uuid.uuid4().hex} | more)

    def stock(self, product=None):
        rows = self.ok("GET", f"/inventory?warehouse_id={self.wh}")["items"]
        row = next(r for r in rows if r["product_id"] == (product or self.product))
        return {k: float(row[k]) for k in ("on_hand", "reserved", "available", "damaged", "expired")}

    def order(self, quantity="4", **more):
        return self.ok("POST", "/sales/orders", **{"retailer_id": self.retailer, "items": [
            {"product_id": self.product, "quantity": quantity}]} | more)

    def step(self, order, name, **body):
        return self.call("POST", f"/sales/orders/{order['id']}/{name}", **body)

    def sign_in(self, role, email="u@acme.example"):
        role_id = {r["name"]: r["id"] for r in self.ok("GET", "/roles")}[role]
        self.ok("POST", "/users", full_name=role, email=email, password=PASSWORD, role_id=role_id)
        t = self.client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
        return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def shop(client, register):
    return Shop(client, register())
