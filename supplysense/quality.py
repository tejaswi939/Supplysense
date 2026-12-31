"""Dataset profiling and rule checks. Nothing here changes data."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .common import PROCESSED, RAW, ident
from .readers import DATACO_PII, load_csv, load_dataco, load_online_retail

NUMERIC = ("BIGINT", "INTEGER", "SMALLINT", "TINYINT", "DOUBLE", "FLOAT", "HUGEINT", "DECIMAL")


def profile(con, rel: str, path: Path, key: list[str] | None = None, hide: list[str] = ()) -> dict:
    """Rows, types, missing values, duplicates, ranges, negatives and outliers (outside 3 x IQR)."""
    cols = [(r[0], r[1]) for r in con.execute(f"DESCRIBE SELECT * FROM {rel}").fetchall()]
    rows = con.execute(f"SELECT count(*) FROM {rel}").fetchone()[0]
    out = {"file": path.name, "bytes": path.stat().st_size, "rows": rows, "columns": len(cols), "fields": {}}
    for name, typ in cols:
        c = ident(name)
        is_num, is_date = typ.startswith(NUMERIC), typ in ("DATE", "TIMESTAMP")
        parts = [f"count(*) - count({c})"]
        parts += [f"min({c})", f"max({c})"] if is_num or is_date else ["NULL", "NULL"]
        parts += [f"count(*) FILTER ({c} < 0)", f"approx_quantile({c}, 0.25)", f"approx_quantile({c}, 0.75)"] \
            if is_num else ["NULL"] * 3
        miss, lo, hi, neg, q1, q3 = con.execute(f"SELECT {', '.join(parts)} FROM {rel}").fetchone()
        f = {"type": typ, "missing": miss}
        if name not in hide and lo is not None:
            f |= {"min": lo, "max": hi}
        if is_num and q3 is not None:
            f["negative"] = neg
            band = 3 * (float(q3) - float(q1))
            if band > 0:
                f["outliers"] = con.execute(f"SELECT count(*) FROM {rel} WHERE {c} < {float(q1) - band} "
                                            f"OR {c} > {float(q3) + band}").fetchone()[0]
        out["fields"][name] = f
    out["missing_cells"] = sum(f["missing"] for f in out["fields"].values())
    if key:
        k = ", ".join(ident(x) for x in key)
        out["key"] = key
        out["duplicate_keys"] = rows - con.execute(f"SELECT count(*) FROM (SELECT DISTINCT {k} FROM {rel})").fetchone()[0]
    dates = [f for f in out["fields"].values() if f["type"] in ("DATE", "TIMESTAMP") and "min" in f]
    if dates:
        out["date_range"] = [str(min(f["min"] for f in dates)), str(max(f["max"] for f in dates))]
    return out


def rule(name: str, bad: int, note: str = "", severity: str = "error") -> dict:
    """severity: error = pipeline must not continue; warn = known quirk that is handled or documented."""
    return {"rule": name, "bad": int(bad or 0), "severity": severity, "note": note}


def check_dataco(con, folder: Path = RAW / "dataco") -> dict:
    path = folder / "DataCoSupplyChainDataset.csv"
    load_dataco(con, path)
    con.execute("""CREATE OR REPLACE VIEW dc AS SELECT * REPLACE (
        try_strptime("order date (DateOrders)", '%m/%d/%Y %H:%M') AS "order date (DateOrders)",
        try_strptime("shipping date (DateOrders)", '%m/%d/%Y %H:%M') AS "shipping date (DateOrders)") FROM dataco_raw""")
    one = lambda where: con.execute(f"SELECT count(*) FROM dc WHERE {where}").fetchone()[0]
    p = profile(con, "dc", path, ["Order Item Id"], DATACO_PII + ["Customer Id", "Order Customer Id"])
    real, plan = '"Days for shipping (real)"', '"Days for shipment (scheduled)"'
    rules = [
        rule("dates parse", one('"order date (DateOrders)" IS NULL OR "shipping date (DateOrders)" IS NULL')),
        rule("ship date is not before order date", one('"shipping date (DateOrders)" < "order date (DateOrders)"')),
        rule("shipping days equal the two dates", one(
            f'date_diff(\'day\', "order date (DateOrders)", "shipping date (DateOrders)") <> {real}')),
        rule("sales = quantity x price", one('abs(Sales - "Order Item Quantity" * "Order Item Product Price") > 0.02')),
        rule("total = sales - discount", one('abs(Sales - "Order Item Discount" - "Order Item Total") > 0.02')),
        rule("quantity and price above zero", one('"Order Item Quantity" <= 0 OR "Order Item Product Price" <= 0')),
        rule("late flag matches real > scheduled days, except cancelled shipments", one(
            f'"Delivery Status" <> \'Shipping canceled\' AND (Late_delivery_risk = 1) <> ({real} > {plan})')),
        rule("cancelled shipments have no delivery outcome", one("\"Delivery Status\" = 'Shipping canceled'"),
             "Excluded from the delay model, kept in the clean file.", "warn"),
        rule("orders with a loss", one('"Order Profit Per Order" < 0'), "Legitimate: discounts and losses. Kept.",
             "warn"),
        rule("customer state is a two-letter code", one("NOT regexp_matches(\"Customer State\", '^[A-Z]{2}$')"),
             "Address fields shifted by one column; state set to missing.", "warn"),
    ]
    monthly = con.execute("""SELECT date_trunc('month', "order date (DateOrders)")::DATE AS m, count(*) AS lines,
        count(DISTINCT "Order Id") AS orders, count(DISTINCT "Product Name") AS products
        FROM dc GROUP BY 1 ORDER BY 1""").df()
    lines = monthly.lines / monthly.orders
    before, after = lines[monthly.m < "2017-10-01"], lines[monthly.m >= "2017-10-01"]
    if len(after) and len(before) and after.mean() < 0.6 * before.mean():
        rules.append(rule("order mix is stable over time", len(after),
                          f"From 2017-10 orders average {after.mean():.2f} lines instead of {before.mean():.2f} and the "
                          "product range changes. A chronological test split falls in this period, so scores will "
                          "partly reflect the shift.", "warn"))
    d = folder / "DescriptionDataCoSupplyChain.csv"
    desc = pd.read_csv(d, encoding="cp1252")
    return {"files": [p, {"file": d.name, "bytes": d.stat().st_size, "rows": len(desc), "columns": desc.shape[1],
                          "fields": {}, "missing_cells": int(desc.isna().sum().sum())}], "rules": rules}


def check_favorita(con, folder: Path = RAW / "favorita") -> dict:
    keys = {"train": ["date", "store_nbr", "family"], "test": ["date", "store_nbr", "family"], "stores": ["store_nbr"],
            "holidays_events": None, "transactions": ["date", "store_nbr"], "oil": ["date"]}
    files = []
    for name, key in keys.items():
        load_csv(con, folder / f"{name}.csv", f"fv_{name}")
        files.append(profile(con, f"fv_{name}", folder / f"{name}.csv", key))
    one = lambda sql: con.execute(sql).fetchone()[0]
    gap = lambda t: one(f"SELECT date_diff('day', min(date), max(date)) + 1 - count(DISTINCT date) FROM {t}")
    return {"files": files, "rules": [
        rule("sales are not negative", one("SELECT count(*) FROM fv_train WHERE sales < 0")),
        rule("promotion counts are not negative", one("SELECT count(*) FROM fv_train WHERE onpromotion < 0")),
        rule("one row per date, store and family", files[0]["duplicate_keys"]),
        rule("every store is described", one("SELECT count(DISTINCT store_nbr) FROM fv_train "
                                             "WHERE store_nbr NOT IN (SELECT store_nbr FROM fv_stores)")),
        rule("test starts after train ends", one("SELECT (SELECT min(date) FROM fv_test) <= "
                                                 "(SELECT max(date) FROM fv_train)")),
        rule("calendar days missing from train", gap("fv_train"), "Left missing, not filled with zero.", "warn"),
        rule("calendar days missing from oil", gap("fv_oil"), "Last known price carried forward only.", "warn"),
        rule("transferred holidays", one("SELECT count(*) FROM fv_holidays_events WHERE transferred"),
             "The original date is an ordinary day; the 'Transfer' row marks the real holiday.", "warn")]}


def check_m5(con, folder: Path = RAW / "m5") -> dict:
    files, rules, wide = [], [], {}
    for name in ("sales_train_evaluation", "sales_train_validation"):     # 1,900+ columns: read in chunks
        path = folder / f"{name}.csv"
        n = missing = negative = zeros = cells = unreadable = top = 0
        ids, sums = [], []
        with open(path, encoding="utf-8", newline="") as f:
            width = len(f.readline().rstrip("\r\n").split(",")) - 6
            for line in f:                       # far faster than a CSV parser on 1,900 numeric columns
                *text, units = line.rstrip("\r\n").split(",", 6)
                n += 1
                ids.append(f"{text[1]}|{text[4]}")
                missing += sum(not t for t in text)
                try:
                    v = np.array(list(map(int, units.split(","))), dtype=np.int64)
                    ok = v.size == width
                except ValueError:
                    ok = False
                if not ok:                       # a blank, a fraction, text or the wrong number of days
                    unreadable += 1
                    missing += sum(not u.strip() for u in units.split(","))
                    sums.append(-1)
                    continue
                negative += int((v < 0).sum())
                zeros += int((v == 0).sum())
                cells += v.size
                top = max(top, int(v.max()))
                sums.append(int(v[:1913].sum()))
        wide[name] = pd.Series(sums, index=ids)
        files.append({"file": path.name, "bytes": path.stat().st_size, "rows": n, "columns": width + 6,
                      "fields": {}, "missing_cells": missing, "key": ["item_id", "store_id"],
                      "duplicate_keys": n - len(set(ids)), "max_daily_units": top, "zero_share": zeros / max(cells, 1)})
        rules += [rule(f"{name}: units are whole and not negative", negative + unreadable),
                  rule(f"{name}: one row per item and store", n - len(set(ids))),
                  rule(f"{name}: zero-sales cells", zeros,
                       "No demand, no stock and not-yet-listed look the same. Not treated as stockouts.", "warn")]
    for name, key in (("calendar", ["d"]), ("sell_prices", ["store_id", "item_id", "wm_yr_wk"])):
        load_csv(con, folder / f"{name}.csv", f"m5_{name}")
        files.append(profile(con, f"m5_{name}", folder / f"{name}.csv", key))
    one = lambda sql: con.execute(sql).fetchone()[0]
    a, b = wide["sales_train_evaluation"], wide["sales_train_validation"]
    rules += [
        rule("validation file equals the first 1,913 days of evaluation",
             0 if a.index.is_unique and a.reindex(b.index).equals(b) and len(a) == len(b) else 1),
        rule("prices are above zero", one("SELECT count(*) FROM m5_sell_prices WHERE sell_price <= 0")),
        rule("one price per store, item and week", files[-1]["duplicate_keys"]),
        rule("calendar has no gaps", one("SELECT date_diff('day', min(date), max(date)) + 1 - count(*) FROM m5_calendar"))]
    return {"files": files, "rules": rules}


OLIST = {"orders": ["order_id"], "order_items": ["order_id", "order_item_id"], "products": ["product_id"],
         "sellers": ["seller_id"], "customers": ["customer_id"], "order_payments": ["order_id", "payment_sequential"],
         "geolocation": None}
OLIST_ZIP = {"sellers": "{'seller_zip_code_prefix': 'VARCHAR'}", "customers": "{'customer_zip_code_prefix': 'VARCHAR'}",
             "geolocation": "{'geolocation_zip_code_prefix': 'VARCHAR'}"}
BRAZIL = "geolocation_lat BETWEEN -34 AND 6 AND geolocation_lng BETWEEN -74 AND -34"


def load_olist(con, folder: Path = RAW / "olist") -> None:
    for name in OLIST:
        load_csv(con, folder / f"olist_{name}_dataset.csv", f"ol_{name}", OLIST_ZIP.get(name, ""))
    load_csv(con, folder / "product_category_name_translation.csv", "ol_translation")


def check_olist(con, folder: Path = RAW / "olist") -> dict:
    load_olist(con, folder)
    files = [profile(con, f"ol_{n}", folder / f"olist_{n}_dataset.csv", k) for n, k in OLIST.items()]
    one = lambda sql: con.execute(sql).fetchone()[0]
    count = lambda t, where: one(f"SELECT count(*) FROM ol_{t} WHERE {where}")
    orphan = lambda t, c, p: count(t, f"{c} NOT IN (SELECT {c} FROM ol_{p})")
    return {"files": files, "rules": [
        *(rule(f"{n}: key is unique", f["duplicate_keys"]) for n, f in zip(OLIST, files) if "duplicate_keys" in f),
        rule("every item has an order, product and seller", orphan("order_items", "order_id", "orders")
             + orphan("order_items", "product_id", "products") + orphan("order_items", "seller_id", "sellers")),
        rule("every order has a customer", orphan("orders", "customer_id", "customers")),
        rule("item price is above zero", count("order_items", "price <= 0")),
        rule("nothing is delivered before it is bought", count(
            "orders", "order_delivered_customer_date < order_purchase_timestamp")),
        rule("orders without any item", count("orders", "order_id NOT IN (SELECT order_id FROM ol_order_items)"),
             "Mostly cancelled or unavailable orders. Kept.", "warn"),
        rule("orders marked delivered but without a delivery date", count(
            "orders", "order_status = 'delivered' AND order_delivered_customer_date IS NULL"),
             "Outcome unknown: left out of the delay table.", "warn"),
        rule("handed to the carrier after delivery", count(
            "orders", "order_delivered_carrier_date > order_delivered_customer_date"),
             "Timestamp errors. The delay label does not use the carrier date.", "warn"),
        rule("products without weight, or with zero weight", count("products", "coalesce(product_weight_g, 0) = 0"),
             "Weight set to missing.", "warn"),
        rule("map points outside Brazil", count("geolocation", f"NOT ({BRAZIL})"), "Dropped from the postcode centres.",
             "warn")]}


def check_online_retail(con, folder: Path = RAW / "online_retail",
                        cache: Path = PROCESSED / "online_retail" / "typed.parquet") -> dict:
    path = folder / "online_retail_II.xlsx"
    load_online_retail(con, path, cache)
    count = lambda where: con.execute(f"SELECT count(*) FROM retail_raw WHERE {where}").fetchone()[0]
    p = profile(con, "retail_raw", path, hide=["customer_id"])
    copies = con.execute("SELECT count(*) - (SELECT count(*) FROM (SELECT DISTINCT * EXCLUDE (sheet) FROM retail_raw)) "
                         "FROM retail_raw").fetchone()[0]
    return {"files": [p], "rules": [
        rule("dates and numbers parse", count("invoice_ts IS NULL OR quantity IS NULL OR price IS NULL")),
        rule("lines whose invoice is on both sheets", con.execute(
            "SELECT count(*) FROM retail_raw WHERE invoice IN (SELECT invoice FROM retail_raw GROUP BY 1 "
            "HAVING count(DISTINCT sheet) > 1)").fetchone()[0], "The sheets overlap; one copy is removed.", "warn"),
        rule("rows identical to another row", copies,
             "After the overlap is removed, the rest are kept: the same item can be scanned twice.", "warn"),
        rule("cancelled invoices", count("invoice LIKE 'C%'"), "Labelled as returns, not deleted.", "warn"),
        rule("negative quantity without a cancelled invoice", count("quantity < 0 AND invoice NOT LIKE 'C%'"),
             "Stock write-offs. Labelled as adjustments.", "warn"),
        rule("negative price", count("price < 0"), "Bad-debt entries. Labelled as adjustments.", "warn"),
        rule("lines without a customer", count("customer_id IS NULL"), "Usable for demand, not for customers.", "warn")]}


CHECKS = {"m5": check_m5, "favorita": check_favorita, "dataco": check_dataco, "olist": check_olist,
          "online_retail": check_online_retail}


def check_synthetic(con, ws: str) -> list[dict]:
    """Business-consistency rules on a loaded workspace."""
    one = lambda sql: con.execute(sql.replace("@", ws + ".")).fetchone()[0]
    ledger = "(SELECT warehouse_id, product_id, batch_id, txn_date, sum(qty) q FROM @inventory_transactions GROUP BY ALL)"
    return [
        rule("stock per warehouse, product and batch never goes below zero", one(
            f"SELECT count(*) FROM (SELECT sum(q) OVER (PARTITION BY warehouse_id, product_id, batch_id ORDER BY txn_date)"
            f" b FROM {ledger}) WHERE b < 0")),
        rule("sales ledger equals fulfilled quantity", one(
            "SELECT count(*) FROM (SELECT ref_id, -sum(qty) q FROM @inventory_transactions WHERE txn_type='SALE' GROUP BY 1)"
            " t FULL JOIN (SELECT * FROM @sales_order_lines WHERE qty_fulfilled > 0) l ON l.so_line_id = t.ref_id "
            "WHERE t.q IS DISTINCT FROM l.qty_fulfilled")),
        rule("receipt ledger equals received quantity", one(
            "SELECT count(*) FROM (SELECT ref_id, sum(qty) q FROM @inventory_transactions WHERE txn_type="
            "'PURCHASE_RECEIPT' GROUP BY 1) t FULL JOIN (SELECT * FROM @purchase_order_lines WHERE qty_received > 0) l "
            "ON l.po_line_id = t.ref_id WHERE t.q IS DISTINCT FROM l.qty_received")),
        rule("nothing is sold after expiry", one(
            "SELECT count(*) FROM @inventory_transactions t JOIN @batches b USING (batch_id) "
            "WHERE t.txn_type='SALE' AND b.expiry_date <= t.txn_date")),
        rule("returns do not exceed the units sold", one(
            "SELECT count(*) FROM (SELECT so_line_id, sum(qty) q FROM @stock_returns GROUP BY 1) r "
            "JOIN @sales_order_lines l USING (so_line_id) WHERE r.q > l.qty_fulfilled")),
        rule("no trip exceeds vehicle weight or volume", one(
            "SELECT count(*) FROM @delivery_orders d JOIN @vehicles v USING (vehicle_id) "
            "WHERE d.weight_kg > v.capacity_kg + 0.01 OR d.volume_m3 > v.capacity_m3 + 0.0001")),
        rule("trip totals equal their stops", one(
            "SELECT count(*) FROM @delivery_orders d JOIN (SELECT delivery_id, sum(weight_kg) w, count(*) n FROM "
            "@delivery_stops GROUP BY 1) s USING (delivery_id) WHERE abs(s.w - d.weight_kg) > 0.05 OR s.n <> d.stops")),
        rule("stock volume stays within warehouse capacity", one(
            "SELECT count(*) FROM (SELECT warehouse_id, sum(v) OVER (PARTITION BY warehouse_id ORDER BY txn_date) used "
            "FROM (SELECT t.warehouse_id, t.txn_date, sum(t.qty * p.volume_m3) v FROM @inventory_transactions t "
            "JOIN @products p USING (product_id) GROUP BY ALL)) JOIN @warehouses w USING (warehouse_id) "
            "WHERE used > w.capacity_m3 + 0.001")),
        rule("transfers out equal transfers in or in transit", one(
            "SELECT count(*) FROM @stock_transfers s LEFT JOIN (SELECT ref_id, sum(qty) FILTER (txn_type='TRANSFER_OUT') o,"
            " sum(qty) FILTER (txn_type='TRANSFER_IN') i FROM @inventory_transactions GROUP BY 1) t "
            "ON t.ref_id = s.transfer_id WHERE t.o IS DISTINCT FROM -s.qty OR "
            "(s.receive_date IS NOT NULL AND t.i IS DISTINCT FROM s.qty)")),
    ]
