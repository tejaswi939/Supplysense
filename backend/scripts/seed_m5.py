"""Load part of the M5 dataset (Walmart, USA) as a separate company. Safe to repeat: it does nothing twice.

    python scripts/preprocess_datasets.py m5          # first, if data/processed/m5 is missing
    python backend/scripts/seed_m5.py

REAL, from M5: products, stores, units sold per day, selling prices.
CHANGED: dates are moved by whole weeks so that the history ends last Sunday at the latest (the weekday stays, the season does
not); prices are converted at a fixed rate, because the application shows rupees. The original date is in the order reference.
SYNTHETIC, because M5 has none of it: purchase costs, suppliers, lead times, stock, warehouse capacity.
The company is therefore marked synthetic. Sign-in details: ~/.supplysense/m5_login
"""
import csv
import io
import secrets
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

import duckdb  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sqlalchemy import insert, select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.models import (Category, Company, DocumentCounter, InventoryTransaction, Product, Retailer, SalesOrder, Supplier,  # noqa: E402
                        SupplierProduct, User, Warehouse)
from app.services.accounts import create_company  # noqa: E402
from app.services.importing import refresh_statistics  # noqa: E402
from app.services.stock import opening_key  # noqa: E402

EMAIL = "owner@m5.supplysense.example"
NAME = "M5 Walmart: real sales, SYNTHETIC stock and suppliers"
STORES = ("CA_1", "TX_1", "WI_1")
PRODUCTS, DAYS, SEED = 200, 728, 42
LAST = date(2016, 5, 22)                # last day of M5
INR_PER_USD = 66                        # assumption: about the rate of 2015 and 2016
COST_SHARE = 0.75                       # assumption: purchase cost as a share of the selling price
SOURCE = ROOT / "data" / "processed" / "m5" / "model" / "daily"


def read() -> pd.DataFrame:
    """Sales of a random sample of products that all stores sold, with the same share of every department as in M5."""
    con = duckdb.connect()
    files = [str(SOURCE / f"{s}.parquet") for s in STORES]
    con.execute("CREATE TABLE sold AS SELECT item_id, dept_id, store_id, state_id, date, units, round(sell_price, 2) AS usd "
                "FROM read_parquet(?) WHERE units > 0 AND date > ? AND date <= ?", [files, LAST - timedelta(days=DAYS), LAST])
    items = con.execute("SELECT item_id, dept_id FROM sold GROUP BY ALL HAVING count(DISTINCT store_id) = ? ORDER BY item_id", [len(STORES)]).df()
    share = items["dept_id"].value_counts().sort_index() / len(items) * PRODUCTS
    n = np.floor(share).astype(int)
    n[(share - n).sort_values(ascending=False, kind="stable").index[:PRODUCTS - n.sum()]] += 1
    chosen = pd.concat([g.sample(n[d], random_state=SEED) for d, g in items.groupby("dept_id")])  # noqa: F841 (read by DuckDB)
    return con.execute("SELECT sold.* FROM sold JOIN chosen USING (item_id) ORDER BY date, store_id, item_id").df()


def main() -> None:
    if not all((SOURCE / f"{s}.parquet").exists() for s in STORES):
        sys.exit(f"The prepared M5 data is missing in {SOURCE}. See the top of this file.")
    with SessionLocal.begin() as db:
        if db.scalar(select(User.id).where(User.email == EMAIL)):
            print("The M5 company is already there.")
            return
        sold = read()
        yesterday = datetime.now(ZoneInfo("Asia/Kolkata")).date() - timedelta(days=1)
        shift = timedelta(weeks=(yesterday - LAST).days // 7)
        password = secrets.token_urlsafe(12)
        company = create_company(db, NAME, "M5 Owner", EMAIL, password, "synthetic").company_id
        rng = np.random.default_rng(SEED)

        def load(model, records: list[dict], key: str) -> dict:
            return {k: i for i, k in db.execute(insert(model).returning(model.id, getattr(model, key)),
                                                [{"company_id": company, **r} for r in records]).all()}

        state = dict(zip(sold["store_id"], sold["state_id"]))
        wh = load(Warehouse, [{"code": s, "name": f"Walmart store {s}", "state": state[s], "capacity_m3": 1000} for s in STORES], "code")
        shops = load(Retailer, [{"code": f"SHOPPERS-{s}", "name": f"Shoppers at {s}", "state": state[s], "warehouse_id": wh[s]} for s in STORES], "code")
        cat = load(Category, [{"name": d} for d in sorted(sold["dept_id"].unique())], "name")
        newest = sold.drop_duplicates("item_id", keep="last").sort_values("item_id")
        price = {r.item_id: round(r.usd * INR_PER_USD, 2) for r in newest.itertuples()}
        cost = {k: round(v * COST_SHARE, 2) for k, v in price.items()}
        prod = load(Product, [{"sku": r.item_id, "name": r.item_id.replace("_", " "), "category_id": cat[r.dept_id], "gst_rate": 0,
                               "purchase_cost": cost[r.item_id], "selling_price": price[r.item_id]} for r in newest.itertuples()], "sku")
        sup = list(load(Supplier, [{"code": f"SYN-{n}", "name": f"SYNTHETIC Supplier {n}"} for n in range(1, 6)], "code").values())
        load(SupplierProduct, [{"supplier_id": sup[int(rng.integers(len(sup)))], "product_id": p, "unit_cost": cost[k], "min_order_qty": 1,
                                "lead_time_mean_days": int(rng.integers(3, 11)), "lead_time_std_days": 1} for k, p in prod.items()], "id")

        # one order per store and day
        sold["ref"] = "M5-" + sold["store_id"] + "-" + sold["date"].dt.strftime("%Y-%m-%d")
        heads = sold.drop_duplicates("ref")
        orders = load(SalesOrder, [{"number": f"IM-{n:06d}", "external_ref": r.ref, "retailer_id": shops[f"SHOPPERS-{r.store_id}"],
                                    "warehouse_id": wh[r.store_id], "order_date": r.date.date() + shift, "status": "delivered",
                                    "source": "import"} for n, r in enumerate(heads.itertuples(), 1)], "external_ref")
        db.add(DocumentCounter(company_id=company, kind="IM", value=len(orders)))
        db.flush()
        lines = pd.DataFrame({"company_id": company, "order_id": sold["ref"].map(orders), "product_id": sold["item_id"].map(prod),
                              "qty_ordered": sold["units"], "qty_fulfilled": sold["units"],
                              "unit_price": (sold["usd"] * INR_PER_USD).round(2), "discount_rate": 0, "gst_rate": 0})
        db.connection().connection.cursor().execute(
            f"COPY sales_order_items ({', '.join(lines.columns)}) FROM STDIN WITH (FORMAT csv)",
            stream=io.StringIO(lines.to_csv(index=False, header=False, quoting=csv.QUOTE_MINIMAL)))

        # SYNTHETIC stock: between 2 and 45 days of the average sales of the last 8 weeks
        recent = sold[sold["date"] > pd.Timestamp(LAST - timedelta(days=56))].groupby(["store_id", "item_id"])["units"].sum() / 56
        stock = [(wh[s], prod[i], int(np.ceil(v * rng.uniform(2, 45)))) for (s, i), v in recent.items()]
        db.execute(insert(InventoryTransaction), [
            {"company_id": company, "txn_date": LAST + shift, "warehouse_id": w, "product_id": p, "txn_type": "OPENING", "quantity": q,
             "idempotency_key": opening_key(w, p, None), "note": "SYNTHETIC opening stock"} for w, p, q in stock])
        refresh_statistics(db)
        note = Path.home() / ".supplysense" / "m5_login"
        note.write_text(f"{EMAIL}\n{password}\n")
    print(f"{len(prod)} products, {len(orders):,} orders, {len(lines):,} lines, {int(sold['units'].sum()):,} units, {len(stock)} stock balances")
    print(f"M5 dates {heads['date'].min():%Y-%m-%d} to {LAST} moved by {shift.days // 7} weeks, now ending {LAST + shift}. Sign-in details: {note}")


if __name__ == "__main__":
    main()
