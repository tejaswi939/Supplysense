"""Raw -> typed, privacy-safe Parquet in data/processed/<dataset>/clean. Every operation is recorded.

    python scripts/clean_datasets.py [m5 favorita dataco olist online_retail]
"""
from __future__ import annotations

import sys

import _bootstrap  # noqa: F401

from supplysense.common import PROCESSED, RAW, connect, ident, lit, now_iso, registry, write_metadata
from supplysense.quality import BRAZIL, load_olist
from supplysense.readers import DATACO_PII, load_csv, load_dataco, load_online_retail


def save(con, sql: str, path, extra: str = "") -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    con.execute(f"COPY ({sql}) TO {lit(tmp)} (FORMAT parquet, COMPRESSION zstd{extra})")
    tmp.replace(path)
    return con.execute(f"SELECT count(*) FROM read_parquet({lit(path)})").fetchone()[0]


def clean_m5(con, raw, out) -> list[dict]:
    load_csv(con, raw / "sales_train_evaluation.csv", "w")
    load_csv(con, raw / "calendar.csv", "c")
    load_csv(con, raw / "sell_prices.csv", "p")
    # stays wide here; preprocessing unpivots one store at a time
    n = save(con, "SELECT item_id, dept_id, cat_id, store_id, state_id, CAST(COLUMNS('^d_[0-9]+$') AS SMALLINT) FROM w "
                  "ORDER BY store_id, item_id", out / "sales_wide.parquet", ", ROW_GROUP_SIZE 4096")
    save(con, "SELECT * REPLACE (CAST(date AS DATE) AS date) FROM c ORDER BY date", out / "calendar.parquet")
    save(con, "SELECT store_id, item_id, wm_yr_wk, CAST(sell_price AS FLOAT) AS sell_price FROM p "
              "ORDER BY store_id, item_id, wm_yr_wk", out / "sell_prices.parquet")
    return [{"operation": "stored units as 16-bit integers and prices as 32-bit floats", "rows": n},
            {"operation": "skipped sales_train_validation.csv: its days are the first 1,913 of the evaluation file",
             "rows": 0}]


def clean_favorita(con, raw, out) -> list[dict]:
    for f in ("train", "test", "stores", "holidays_events", "transactions", "oil"):
        load_csv(con, raw / f"{f}.csv", f)
        order = "store_nbr" if f == "stores" else "date"
        save(con, f"SELECT * FROM {f} ORDER BY {order}", out / f"{f}.parquet")
    return [{"operation": "typed columns and converted to Parquet; no rows removed or changed", "rows": 0}]


def clean_dataco(con, raw, out) -> list[dict]:
    load_dataco(con, raw / "DataCoSupplyChainDataset.csv")
    drop = DATACO_PII + ["Customer Id", "Order Customer Id", "Product Description", "Product Image", "Product Status",
                         "Order Zipcode", "Benefit per order", "Sales per customer", "Product Card Id",
                         "Product Category Id", "Product Price", "order date (DateOrders)", "shipping date (DateOrders)"]
    keep = [r[0] for r in con.execute("DESCRIBE dataco_raw").fetchall() if r[0] not in drop]
    snake = lambda c: "".join(ch if ch.isalnum() else "_" for ch in c.lower()).replace("__", "_").strip("_")
    cols = []
    for c in keep:
        expr = "CASE WHEN regexp_matches(\"Customer State\", '^[A-Z]{2}$') THEN \"Customer State\" END" \
            if c == "Customer State" else ident(c)
        cols.append(f"{expr} AS {ident(snake(c))}")
    bad_state = con.execute("SELECT count(*) FROM dataco_raw WHERE NOT regexp_matches(\"Customer State\", '^[A-Z]{2}$')"
                            ).fetchone()[0]
    n = save(con, f"""SELECT {', '.join(cols)},
            strptime("order date (DateOrders)", '%m/%d/%Y %H:%M') AS order_ts,
            strptime("shipping date (DateOrders)", '%m/%d/%Y %H:%M') AS shipping_ts,
            dense_rank() OVER (ORDER BY md5("Customer Id"::VARCHAR)) AS customer_key
        FROM dataco_raw ORDER BY order_ts, "Order Item Id" """, out / "order_items.parquet")
    return [
        {"operation": "decoded as Windows-1252", "rows": n},
        {"operation": "removed personal data: " + ", ".join(DATACO_PII), "rows": n},
        {"operation": "replaced Customer Id with customer_key (pseudonymous, not anonymous)", "rows": n},
        {"operation": "removed empty, constant or exactly duplicated columns: Product Description, Product Image, "
                      "Product Status, Order Zipcode (86% empty), Benefit per order, Sales per customer, "
                      "Product Card Id, Product Category Id, Product Price", "rows": n},
        {"operation": "set a misaligned Customer State to missing", "rows": bad_state},
        {"operation": "no rows removed", "rows": 0}]


def clean_olist(con, raw, out) -> list[dict]:
    load_olist(con, raw)
    for t in ("orders", "order_items", "order_payments", "sellers", "customers"):
        save(con, f"SELECT * FROM ol_{t} ORDER BY ALL", out / f"{t}.parquet")
    save(con, """SELECT p.product_id, coalesce(t.product_category_name_english, p.product_category_name) AS category,
        nullif(product_weight_g, 0) AS weight_g, product_length_cm AS length_cm, product_width_cm AS width_cm,
        product_height_cm AS height_cm FROM ol_products p LEFT JOIN ol_translation t USING (product_category_name)
        ORDER BY 1""", out / "products.parquet")
    n = save(con, f"""SELECT geolocation_zip_code_prefix AS zip_prefix, median(geolocation_lat) AS latitude,
        median(geolocation_lng) AS longitude, count(*) AS points FROM ol_geolocation WHERE {BRAZIL}
        GROUP BY 1 ORDER BY 1""", out / "zip_centres.parquet")
    count = lambda t, w: con.execute(f"SELECT count(*) FROM ol_{t} WHERE {w}").fetchone()[0]
    return [{"operation": "left the free-text reviews file out: it can contain personal data", "rows": 0},
            {"operation": "reduced map points to one median centre per postcode prefix", "rows": n},
            {"operation": "ignored map points outside Brazil", "rows": count("geolocation", f"NOT ({BRAZIL})")},
            {"operation": "set zero product weight to missing", "rows": count("products", "product_weight_g = 0")}]


def clean_online_retail(con, raw, out) -> list[dict]:
    load_online_retail(con, raw / "online_retail_II.xlsx", out.parent / "typed.parquet")
    total = con.execute("SELECT count(*) FROM retail_raw").fetchone()[0]
    n = save(con, """
        WITH last AS (SELECT invoice, max(sheet) AS keep FROM retail_raw GROUP BY 1)
        SELECT r.* EXCLUDE (sheet), quantity * price AS amount,
               CASE WHEN invoice LIKE 'C%' THEN 'return' WHEN quantity <= 0 OR price < 0 OR invoice LIKE 'A%' THEN 'adjustment'
                    WHEN NOT regexp_matches(stock_code, '^[0-9]{5}') THEN 'non_product'
                    WHEN price = 0 THEN 'free' ELSE 'sale' END AS line_type
        FROM retail_raw r JOIN last USING (invoice) WHERE r.sheet = last.keep ORDER BY invoice_ts, invoice, stock_code""",
             out / "transactions.parquet")
    return [{"operation": "removed the second copy of invoices that appear on both sheets", "rows": total - n},
            {"operation": "labelled each line as sale, return, adjustment, free or non_product; none deleted", "rows": n}]


CLEANERS = {"m5": clean_m5, "favorita": clean_favorita, "dataco": clean_dataco, "olist": clean_olist,
            "online_retail": clean_online_retail}


def main() -> int:
    for name in sys.argv[1:] or CLEANERS:
        missing = [f for f in registry()["datasets"][name]["files"] if not (RAW / name / f).exists()]
        if missing:
            print(f"[{name}] SKIPPED: not downloaded")
            continue
        con = connect()
        history = CLEANERS[name](con, RAW / name, PROCESSED / name / "clean")
        con.close()
        write_metadata(name, cleaned_at=now_iso(), cleaning_history=history)
        print(f"[{name}] cleaned")
        for h in history:
            print(f"  - {h['operation']} ({h['rows']:,} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
