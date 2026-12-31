"""The guarantees that PostgreSQL itself must give."""
import threading
from datetime import date

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from conftest import alembic_config

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.api.deps import Db
from app.core.db import get_db
from app.main import app
from app.models import (AuditLog, Base, Category, Company, InventoryTransaction, Product, Retailer, Warehouse,
                        WarehouseInventory)


def setup(db, name="A"):
    c = Company(name=name)
    db.add(c)
    db.flush()
    w = Warehouse(company_id=c.id, code="W", name="W", capacity_m3=10)
    k = Category(company_id=c.id, name="K")
    db.add_all([w, k])
    db.flush()
    p = Product(company_id=c.id, sku="P", name="P", category_id=k.id, gst_rate=0.05, purchase_cost=1, selling_price=2)
    db.add(p)
    db.flush()
    return c.id, w.id, p.id


def move(ids, qty, kind="ADJUSTMENT", **kw):
    return InventoryTransaction(company_id=ids[0], warehouse_id=ids[1], product_id=ids[2], txn_date=date(2026, 1, 1),
                                txn_type=kind, quantity=qty, **kw)


def refused(db, action, kind=IntegrityError):
    with pytest.raises(kind), db.begin_nested():
        action()
        db.flush()


def test_models_and_migration_agree(engine):
    with engine.connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []


def test_ledger_builds_the_balance(db):
    ids = setup(db)
    db.add_all([move(ids, 10, "OPENING"), move(ids, -3, "SALE"), move(ids, -2, "DAMAGE", damaged_quantity=2)])
    db.flush()
    row = db.execute(select(WarehouseInventory.on_hand, WarehouseInventory.damaged)).one()
    assert row == (5, 2)


def test_stock_cannot_go_negative(db):
    ids = setup(db)
    refused(db, lambda: db.add(move(ids, -1, "SALE")))
    db.add(move(ids, 5, "OPENING"))
    db.flush()
    refused(db, lambda: db.add(move(ids, -6, "SALE")))
    assert db.scalar(select(WarehouseInventory.on_hand)) == 5
    assert db.scalar(select(func.count()).select_from(InventoryTransaction)) == 1


def test_balance_cannot_be_edited_without_a_movement(db):
    ids = setup(db)
    db.add(move(ids, 5, "OPENING"))
    db.flush()
    for sql in ("UPDATE warehouse_inventory SET on_hand = 9", "DELETE FROM warehouse_inventory"):
        refused(db, lambda: db.execute(text(sql)), DBAPIError)
    db.execute(text("UPDATE warehouse_inventory SET reserved = 5"))
    refused(db, lambda: db.execute(text("UPDATE warehouse_inventory SET reserved = 6")))


@pytest.mark.parametrize("sql", ["UPDATE {} SET created_at = now()", "DELETE FROM {}", "TRUNCATE {} CASCADE"])
@pytest.mark.parametrize("table", ["inventory_transactions", "audit_logs"])
def test_history_is_append_only(db, sql, table):
    ids = setup(db)
    db.add_all([move(ids, 5, "OPENING"), AuditLog(company_id=ids[0], action="x", entity_type="x")])
    db.flush()
    refused(db, lambda: db.execute(text(sql.format(table))), DBAPIError)


def test_same_movement_is_not_booked_twice(db):
    ids = setup(db)
    db.add(move(ids, 5, "OPENING", idempotency_key="k1"))
    db.flush()
    refused(db, lambda: db.add(move(ids, 5, "OPENING", idempotency_key="k1")))
    assert db.scalar(select(WarehouseInventory.on_hand)) == 5


def test_a_row_cannot_point_at_another_company(db):
    a, b = setup(db), setup(db, "B")
    refused(db, lambda: db.add(move((a[0], b[1], a[2]), 5)))
    refused(db, lambda: db.add(Retailer(company_id=a[0], code="R", name="R", warehouse_id=b[1])))


def test_broken_data_rule_is_a_409_for_the_user(client, db):
    ids = setup(db)

    @app.post("/test/oversell")
    def oversell(s: Db):
        s.add(move(ids, -1, "SALE"))

    try:
        r = client.post("/test/oversell")
    finally:
        app.router.routes.pop()
    assert (r.status_code, r.json()["error"]["code"]) == (409, "constraint_violation")


def test_every_business_foreign_key_is_company_safe():
    for t in Base.metadata.tables.values():
        for fk in t.foreign_key_constraints:
            target = fk.referred_table
            if "company_id" in t.c and "company_id" in target.c:
                assert "company_id" in fk.column_keys, f"{t.name} -> {target.name}"


def test_concurrent_sales_cannot_oversell(engine):
    with Session(engine) as s:
        ids = setup(s, "race")
        s.add(move(ids, 5, "OPENING"))
        s.commit()
    results = []

    def sell():
        with Session(engine) as s:
            s.add(move(ids, -1, "SALE"))
            try:
                s.commit()
                results.append(True)
            except IntegrityError:
                results.append(False)

    threads = [threading.Thread(target=sell) for _ in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    with Session(engine) as s:
        assert results.count(True) == 5
        assert s.scalar(select(WarehouseInventory.on_hand).where(WarehouseInventory.company_id == ids[0])) == 0


def test_database_failure_gives_503_without_details(client):
    def broken():
        raise OperationalError("SELECT secret", {}, Exception("host=10.0.0.1 password=x"))
        yield

    app.dependency_overrides[get_db] = broken
    r = client.get("/api/v1/health/ready")
    assert (r.status_code, r.json()["error"]["code"]) == (503, "database_unavailable")
    assert "secret" not in r.text and "password" not in r.text


def test_queries_may_take_longer_than_connecting():
    from app.core.db import QUERY_SECONDS, engine as app_engine
    with app_engine.connect() as c:
        assert c.execute(text("SHOW statement_timeout")).scalar() == f"{QUERY_SECONDS // 60}min"
        c.execute(text("SELECT pg_sleep(5.5)"))


def test_zz_migration_can_be_undone_and_redone(engine):
    """Runs last: it empties the test database."""
    engine.dispose()
    command.downgrade(alembic_config(), "base")
    with engine.connect() as c:
        left = c.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")).scalars().all()
    assert left == ["alembic_version"]
    command.upgrade(alembic_config(), "head")
