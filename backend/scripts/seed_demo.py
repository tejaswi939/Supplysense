"""Load SYNTHETIC records, closing stock and a year of past sales into a demo company (data_class = synthetic). Safe to repeat: it does nothing twice.

    python scripts/generate_synthetic_data.py --name app_demo --set period.start=<a year ago, YYYY-MM-DD>
    python backend/scripts/seed_demo.py [app_demo]
The owner password is random and stored in ~/.supplysense/demo_login, or taken from SUPPLYSENSE_DEMO_PASSWORD.
"""
import csv
import io
import os
import secrets
import sys
from datetime import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

import pandas as pd  # noqa: E402
from sqlalchemy import insert, select, text  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.models import (Batch, Category, Company, DocumentCounter, Driver, InventoryTransaction, Product,  # noqa: E402
                        Retailer, SalesOrder, Supplier, SupplierProduct, Vehicle, Warehouse)
from app.services.accounts import create_company  # noqa: E402
from app.services.importing import refresh_statistics  # noqa: E402
from app.services.stock import opening_key  # noqa: E402
from supplysense.common import SYNTHETIC, read_parquet  # noqa: E402

EMAIL = "owner@demo.supplysense.example"
NAME = "Demo Distributor"
EARLIER = "SYNTHETIC Demo Distributor"              # its name before 2027, so that it is not loaded a second time
FOLDER = SYNTHETIC / (sys.argv[1] if len(sys.argv) > 1 else "app_demo")


def table(name: str) -> pd.DataFrame:
    return read_parquet(FOLDER / f"{name}.parquet")


def rows(name: str) -> list[dict]:
    df = table(name).astype(object)
    return df.where(pd.notna(df), None).to_dict("records")


def copy(db, name: str, df: pd.DataFrame) -> None:
    """PostgreSQL COPY: 140,000 order lines in seconds instead of minutes."""
    text = io.StringIO(df.to_csv(index=False, header=False, quoting=csv.QUOTE_MINIMAL))
    db.connection().connection.cursor().execute(f"COPY {name} ({', '.join(df.columns)}) FROM STDIN WITH (FORMAT csv)",
                                                stream=text)


def history(db, company: int, wh: dict, prod: dict, shops: dict) -> None:
    """Closing stock as an opening balance, and past orders as imported history that does not move that stock."""
    moves = table("inventory_transactions")
    left = moves.groupby(["warehouse_id", "product_id", "batch_id"], dropna=False)["qty"].sum().reset_index()
    left = left[left["qty"] > 0]
    made = table("batches").drop_duplicates("batch_id").set_index("batch_id")
    used = [b for b in left["batch_id"].dropna().unique()]
    batches = {k: i for i, k in db.execute(insert(Batch).returning(Batch.id, Batch.code), [
        {"company_id": company, "code": b, "product_id": prod[made.at[b, "product_id"]],
         **{c: None if pd.isna(made.at[b, c]) else pd.Timestamp(made.at[b, c]).date() for c in ("manufacture_date", "expiry_date")}}
        for b in used])}
    last = pd.Timestamp(moves["txn_date"].max()).date()
    keys = [(wh[r.warehouse_id], prod[r.product_id], None if pd.isna(r.batch_id) else batches[r.batch_id], int(r.qty))
            for r in left.itertuples()]
    db.execute(insert(InventoryTransaction).returning(InventoryTransaction.id), [
        {"company_id": company, "txn_date": last, "warehouse_id": w, "product_id": p, "batch_id": b, "txn_type": "OPENING",
         "quantity": q, "idempotency_key": opening_key(w, p, b), "note": "SYNTHETIC closing stock"} for w, p, b, q in keys]).all()

    orders = table("sales_orders")
    ids = {k: i for i, k in db.execute(insert(SalesOrder).returning(SalesOrder.id, SalesOrder.external_ref), [
        {"company_id": company, "number": f"IM-{n:06d}", "external_ref": r.so_id, "retailer_id": shops[r.retailer_id],
         "warehouse_id": wh[r.warehouse_id], "order_date": pd.Timestamp(r.order_date).date(), "status": r.status,
         "source": "import"} for n, r in enumerate(orders.itertuples(), 1)])}
    db.add(DocumentCounter(company_id=company, kind="IM", value=len(ids)))
    db.flush()
    lines = table("sales_order_lines")
    copy(db, "sales_order_items", pd.DataFrame({
        "company_id": company, "order_id": lines["so_id"].map(ids), "product_id": lines["product_id"].map(prod),
        "qty_ordered": lines["qty_ordered"], "qty_fulfilled": lines["qty_fulfilled"], "unit_price": lines["unit_price"],
        "discount_rate": lines["discount_pct"], "gst_rate": lines["gst_rate"]}))
    line_ids = {(o, p): i for i, o, p in db.execute(text("SELECT id, order_id, product_id FROM sales_order_items "
                                                         "WHERE company_id = :c"), {"c": company})}
    by_line = lines.set_index("so_line_id")["so_id"]
    back = table("stock_returns")
    copy(db, "sales_returns", pd.DataFrame({
        "company_id": company,
        "order_item_id": [line_ids[ids[by_line[r.so_line_id]], prod[r.product_id]] for r in back.itertuples()],
        "return_date": back["return_date"], "quantity": back["qty"], "reason": back["reason"],
        "disposition": back["disposition"].map({"restock": "restock", "scrap": "damaged"})}))
    refresh_statistics(db)
    print(f"{len(ids):,} past orders, {len(lines):,} lines, {len(back):,} returns, {len(keys):,} stock balances, up to {last}")


def main() -> None:
    if not (FOLDER / "products.parquet").exists():
        sys.exit(f"{FOLDER} has no data. See the top of this file.")
    with SessionLocal.begin() as db:
        if db.scalar(select(Company.id).where(Company.name.in_((NAME, EARLIER)), Company.data_class == "synthetic")):
            print("The demo company is already there.")
            return
        password = os.environ.get("SUPPLYSENSE_DEMO_PASSWORD") or secrets.token_urlsafe(12)
        company = create_company(db, NAME, "Demo Owner", EMAIL, password, "synthetic").company_id

        def load(model, records: list[dict], key: str) -> dict:
            got = db.execute(insert(model).returning(model.id, getattr(model, key)),
                             [{"company_id": company, **r} for r in records]).all()
            return {k: i for i, k in got}

        place = lambda r: {k: r[k] for k in ("city", "state", "latitude", "longitude")}
        clock = lambda s: time.fromisoformat(s) if s else None
        rate = {r["warehouse_id"]: r["annual_rate"] for r in rows("holding_costs")}
        wh = load(Warehouse, [{"code": r["warehouse_id"], "name": r["name"], "capacity_m3": r["capacity_m3"],
                               "holding_rate_annual": rate[r["warehouse_id"]], **place(r)} for r in rows("warehouses")], "code")
        products = rows("products")
        cat = load(Category, [{"name": c} for c in sorted({r["category"] for r in products})], "name")
        prod = load(Product, [{"sku": r["product_id"], "name": r["name"], "category_id": cat[r["category"]],
                               **{k: r[k] for k in ("gst_rate", "purchase_cost", "selling_price", "weight_kg", "volume_m3",
                                                    "shelf_life_days")}} for r in products], "sku")
        sup = load(Supplier, [{"code": r["supplier_id"], "name": r["name"], "city": r["city"], "state": r["state"]}
                              for r in rows("suppliers")], "code")
        load(SupplierProduct, [{"supplier_id": sup[r["supplier_id"]], "product_id": prod[r["product_id"]],
                                **{k: r[k] for k in ("unit_cost", "min_order_qty", "lead_time_mean_days",
                                                     "lead_time_std_days")}} for r in rows("supplier_contracts")], "id")
        shops = load(Retailer, [{"code": r["retailer_id"], "name": r["name"], "segment": r["segment"],
                         "warehouse_id": wh[r["warehouse_id"]], "window_open": clock(r["window_open"]),
                         "window_close": clock(r["window_close"]), **place(r)} for r in rows("retailers")], "code")
        load(Vehicle, [{"code": r["vehicle_id"], "warehouse_id": wh[r["warehouse_id"]],
                        **{k: r[k] for k in ("vehicle_type", "capacity_kg", "capacity_m3", "km_per_litre", "fuel_type",
                                             "fixed_cost_per_trip")}} for r in rows("vehicles")], "code")
        load(Driver, [{"code": r["driver_id"], "name": r["name"], "warehouse_id": wh[r["warehouse_id"]],
                       "cost_per_trip": r["cost_per_trip"]} for r in rows("drivers")], "code")
        history(db, company, wh, prod, shops)
        note = Path.home() / ".supplysense" / "demo_login"
        note.parent.mkdir(exist_ok=True)
        note.write_text(f"{EMAIL}\n{password}\n")
    print(f"Demo company created. Sign-in details: {note}")


if __name__ == "__main__":
    main()
