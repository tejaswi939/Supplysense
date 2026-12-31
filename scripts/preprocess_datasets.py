"""Clean Parquet -> model-ready tables with chronological splits.

    python scripts/preprocess_datasets.py [m5 favorita dataco olist online_retail] [--m5-stores CA_1] [--m5-max-items 200]
Anything learned from data (demand classes, split dates) uses the training period only.
"""
from __future__ import annotations

import argparse
import sys

import _bootstrap  # noqa: F401
from clean_datasets import save

from supplysense.common import CONFIG, PROCESSED, connect, lit, load_yaml, now_iso, write_metadata


def m5(con, clean, out, cfg) -> dict:
    src = lambda f: f"read_parquet({lit(clean / (f + '.parquet'))})"
    h = int(cfg["horizon_days"])
    stores = [r[0] for r in con.execute(f"SELECT DISTINCT store_id FROM {src('sales_wide')} ORDER BY 1").fetchall()]
    if cfg["stores"]:
        unknown = set(cfg["stores"]) - set(stores)
        if unknown:
            raise SystemExit(f"unknown M5 stores: {sorted(unknown)}")
        stores = cfg["stores"]
    last = max(int(r[0][2:]) for r in con.execute(f"DESCRIBE SELECT * FROM {src('sales_wide')}").fetchall()
               if r[0].startswith("d_"))
    end = con.execute(f"SELECT date FROM {src('calendar')} WHERE d = 'd_{last}'").fetchone()[0]
    limit = f"AND item_id IN (SELECT DISTINCT item_id FROM {src('sales_wide')} ORDER BY 1 LIMIT {int(cfg['max_items'])})" \
        if cfg["max_items"] else ""
    rows, wanted = 0, set()
    for s in stores:                                      # one store at a time keeps memory bounded
        path = out / "daily" / f"{s}.parquet"
        wanted.add(path.name)
        rows += save(con, f"""
            WITH u AS (UNPIVOT (SELECT * FROM {src('sales_wide')} WHERE store_id = {lit(s)} {limit})
                       ON COLUMNS('^d_[0-9]+$') INTO NAME d VALUE units)
            SELECT u.item_id, u.dept_id, u.cat_id, u.store_id, u.state_id, c.date, u.units, p.sell_price,
                   p.sell_price IS NOT NULL AS is_listed,
                   c.event_name_1, c.event_type_1, c.event_name_2, c.event_type_2,
                   CASE u.state_id WHEN 'CA' THEN c.snap_CA WHEN 'TX' THEN c.snap_TX ELSE c.snap_WI END AS snap,
                   CASE WHEN c.date > {lit(end)}::DATE - {h} THEN 'test'
                        WHEN c.date > {lit(end)}::DATE - {2 * h} THEN 'valid' ELSE 'train' END AS split
            FROM u JOIN {src('calendar')} c USING (d)
            LEFT JOIN {src('sell_prices')} p USING (store_id, item_id, wm_yr_wk)
            ORDER BY u.item_id, c.date""", path)
        print(f"    {s} done")
    for old in (out / "daily").glob("*.parquet"):         # stores from an earlier, wider run
        if old.name not in wanted:
            old.unlink()
    a, v = float(cfg["adi_cutoff"]), float(cfg["cv2_cutoff"])
    save(con, f"""
        WITH s AS (SELECT store_id, item_id, count(*) AS listed_days, count(*) FILTER (units > 0) AS selling_days,
                          avg(units) AS mean_units, avg(units) FILTER (units > 0) AS m,
                          stddev_pop(units) FILTER (units > 0) AS sd
                   FROM read_parquet({lit(out / 'daily' / '*.parquet')}) WHERE split = 'train' AND is_listed GROUP BY ALL),
             x AS (SELECT *, listed_days / nullif(selling_days, 0) AS adi, (sd / m) ** 2 AS cv2 FROM s)
        SELECT store_id, item_id, listed_days, selling_days, mean_units, adi, cv2,
               CASE WHEN selling_days = 0 THEN 'no_sales' WHEN adi < {a} AND cv2 < {v} THEN 'smooth'
                    WHEN adi < {a} THEN 'erratic' WHEN cv2 < {v} THEN 'intermittent' ELSE 'lumpy' END AS demand_class
        FROM x ORDER BY ALL""", out / "demand_classes.parquet")
    return {"rows": rows, "stores": stores, "last_date": str(end), "split": f"last {h} days test, previous {h} valid",
            "transformations": ["unpivoted per store", "joined calendar and weekly price",
                                "is_listed = a price exists that week", "demand classes from training days only"]}


def favorita(con, clean, out, cfg) -> dict:
    src = lambda f: f"read_parquet({lit(clean / (f + '.parquet'))})"
    h = int(cfg["horizon_days"])
    end = con.execute(f"SELECT max(date) FROM {src('train')}").fetchone()[0]
    promo_start = con.execute(f"SELECT min(date) FROM {src('train')} WHERE onpromotion > 0").fetchone()[0]
    recorded = f"t.date >= {lit(promo_start)}::DATE" if promo_start else "FALSE"
    holiday = lambda locale, key: f"""EXISTS (SELECT 1 FROM {src('holidays_events')} e WHERE e.date = t.date
        AND NOT e.transferred AND e.type <> 'Work Day' AND e.locale = '{locale}' {key})"""
    n = save(con, f"""
        SELECT t.id, t.date, t.store_nbr, t.family, t.sales, t.onpromotion, {recorded} AS promotion_recorded,
               s.city, s.state, s.type AS store_type, s.cluster,
               {holiday('National', '')} AS national_holiday,
               {holiday('Regional', 'AND e.locale_name = s.state')} AS regional_holiday,
               {holiday('Local', 'AND e.locale_name = s.city')} AS local_holiday,
               x.transactions AS transactions_lag{h}, o.dcoilwtico AS oil_lag{h}, t.split
        FROM (SELECT *, CASE WHEN date > {lit(end)}::DATE - {h} THEN 'test' WHEN date > {lit(end)}::DATE - {2 * h}
                        THEN 'valid' ELSE 'train' END AS split FROM {src('train')}
              UNION ALL BY NAME SELECT *, 'kaggle_test' AS split FROM {src('test')}) t
        JOIN {src('stores')} s USING (store_nbr)
        LEFT JOIN {src('transactions')} x ON x.store_nbr = t.store_nbr AND x.date = t.date - {h}
        ASOF LEFT JOIN (SELECT date + {h} AS usable_from, dcoilwtico FROM {src('oil')} WHERE dcoilwtico IS NOT NULL) o
             ON t.date >= o.usable_from
        ORDER BY t.store_nbr, t.family, t.date""", out / "daily.parquet")
    return {"rows": n, "last_date": str(end), "split": f"last {h} labelled days test, previous {h} valid",
            "transformations": ["joined store details", f"promotion_recorded is false before {promo_start}: zero promotions there means not recorded",
                                "holiday flags by national, regional and local scope",
                                f"transactions and oil only as known {h} days earlier (future values would leak)"]}


# Known only after dispatch, or derived from the outcome
DATACO_LEAKS = ["days_for_shipping_real", "delivery_status", "shipping_ts", "order_status", "order_profit_per_order"]


def split_by_date(con, cfg, path) -> tuple:
    """Save temp table `o` with a split on whole days of order_ts."""
    a, b = float(cfg["train_share"]), float(cfg["train_share"]) + float(cfg["valid_share"])
    d1, d2 = con.execute(f"SELECT quantile_disc(order_ts::DATE, {a}), quantile_disc(order_ts::DATE, {b}) FROM o").fetchone()
    n = save(con, f"""SELECT *, CASE WHEN order_ts::DATE <= {lit(d1)}::DATE THEN 'train'
                      WHEN order_ts::DATE <= {lit(d2)}::DATE THEN 'valid' ELSE 'test' END AS split
                      FROM o ORDER BY order_ts, order_id""", path)
    return d1, d2, n


def dataco(con, clean, out, cfg) -> dict:
    con.execute(f"""CREATE OR REPLACE TEMP TABLE o AS
        SELECT order_id, min(order_ts) AS order_ts, any_value(shipping_mode) AS shipping_mode,
               any_value(days_for_shipment_scheduled) AS scheduled_days, any_value(type) AS payment_type,
               any_value(customer_segment) AS customer_segment, any_value(market) AS market,
               any_value(order_region) AS order_region, any_value(order_country) AS order_country,
               count(*) AS lines, sum(order_item_quantity) AS units, sum(order_item_total) AS order_value,
               avg(order_item_discount_rate) AS avg_discount_rate, count(DISTINCT category_name) AS categories,
               month(min(order_ts)) AS order_month, isodow(min(order_ts)) AS order_weekday,
               hour(min(order_ts)) AS order_hour, max(late_delivery_risk)::TINYINT AS is_late
        FROM read_parquet({lit(clean / 'order_items.parquet')})
        WHERE delivery_status <> 'Shipping canceled' GROUP BY order_id""")
    d1, d2, n = split_by_date(con, cfg, out / "delay_features.parquet")
    return {"rows": n, "split": f"train to {d1}, valid to {d2}, then test",
            "transformations": ["one row per order", "cancelled shipments excluded (no outcome)",
                                "left out as leakage: " + ", ".join(DATACO_LEAKS)]}


def olist(con, clean, out, cfg) -> dict:
    """Order-level delay table: only facts known at purchase, plus the outcome."""
    src = lambda f: f"read_parquet({lit(clean / (f + '.parquet'))})"
    con.execute(f"""CREATE OR REPLACE TEMP TABLE o AS
        WITH i AS (SELECT order_id, count(*) AS items, count(DISTINCT seller_id) AS sellers, sum(price) AS value,
                          sum(freight_value) AS freight, sum(weight_g) / 1000 AS weight_kg,
                          sum(length_cm * width_cm * height_cm) / 1e6 AS volume_m3,
                          arg_min(category, order_item_id) AS category, arg_min(seller_id, order_item_id) AS seller_id
                   FROM {src('order_items')} JOIN {src('products')} USING (product_id) GROUP BY 1)
        SELECT o.order_id, o.order_purchase_timestamp AS order_ts, i.* EXCLUDE (order_id), c.customer_state, s.seller_state,
               round(2 * 6371 * asin(sqrt(sin(radians(b.latitude - a.latitude) / 2) ** 2 + cos(radians(a.latitude))
                   * cos(radians(b.latitude)) * sin(radians(b.longitude - a.longitude) / 2) ** 2)), 1) AS straight_line_km,
               date_diff('day', o.order_purchase_timestamp, o.order_estimated_delivery_date) AS promised_days,
               date_diff('day', o.order_purchase_timestamp, o.order_delivered_customer_date) AS outcome_actual_days,
               (o.order_delivered_customer_date::DATE > o.order_estimated_delivery_date::DATE)::TINYINT AS is_late
        FROM {src('orders')} o JOIN i USING (order_id) JOIN {src('customers')} c USING (customer_id)
        JOIN {src('sellers')} s USING (seller_id)
        LEFT JOIN {src('zip_centres')} a ON a.zip_prefix = s.seller_zip_code_prefix
        LEFT JOIN {src('zip_centres')} b ON b.zip_prefix = c.customer_zip_code_prefix
        WHERE o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL""")
    d1, d2, n = split_by_date(con, cfg, out / "delay_features.parquet")
    return {"rows": n, "split": f"train to {d1}, valid to {d2}, then test",
            "transformations": ["one row per delivered order", "straight-line seller-to-customer distance",
                                "outcome_actual_days is an outcome, never a feature"]}


def online_retail(con, clean, out, cfg) -> dict:
    src = f"read_parquet({lit(clean / 'transactions.parquet')})"
    end = con.execute(f"SELECT max(invoice_ts)::DATE FROM {src}").fetchone()[0]
    h = int(cfg["holdout_days"])
    n = save(con, f"""SELECT stock_code, invoice_ts::DATE AS date, sum(quantity)::BIGINT AS units, sum(amount) AS revenue,
        count(DISTINCT invoice) AS invoices, CASE WHEN invoice_ts::DATE > {lit(end)}::DATE - {h} THEN 'test'
        WHEN invoice_ts::DATE > {lit(end)}::DATE - {2 * h} THEN 'valid' ELSE 'train' END AS split
        FROM {src} WHERE line_type = 'sale' GROUP BY ALL ORDER BY ALL""", out / "daily_sales.parquet")
    save(con, f"""WITH r AS (SELECT stock_code, sum(revenue) AS revenue FROM read_parquet({lit(out / 'daily_sales.parquet')})
            WHERE split = 'train' GROUP BY 1),
        c AS (SELECT *, (sum(revenue) OVER (ORDER BY revenue DESC, stock_code) - revenue) / sum(revenue) OVER () AS before FROM r)
        SELECT stock_code, revenue, CASE WHEN before < 0.80 THEN 'A' WHEN before < 0.95 THEN 'B' ELSE 'C' END AS abc_class
        FROM c ORDER BY revenue DESC, stock_code""", out / "abc_classes.parquet")
    return {"rows": n, "split": f"last {h} days test, previous {h} valid",
            "transformations": ["daily units per product, sales only", "ABC classes from training revenue (80/95%)"]}


STEPS = {"m5": m5, "favorita": favorita, "dataco": dataco, "olist": olist, "online_retail": online_retail}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", metavar="DATASET", help=", ".join(STEPS))
    ap.add_argument("--m5-stores", nargs="+")
    ap.add_argument("--m5-max-items", type=int)
    a = ap.parse_args()
    if set(a.names) - set(STEPS):
        ap.error(f"datasets are {', '.join(STEPS)}")
    cfg = load_yaml(CONFIG / "pipeline.yaml")
    cfg["m5"]["stores"] = a.m5_stores or cfg["m5"]["stores"]
    cfg["m5"]["max_items"] = a.m5_max_items or cfg["m5"]["max_items"]
    for name in a.names or STEPS:
        clean = PROCESSED / name / "clean"
        if not list(clean.glob("*.parquet")):
            print(f"[{name}] SKIPPED: run clean_datasets.py first")
            continue
        con = connect()
        result = STEPS[name](con, clean, PROCESSED / name / "model", cfg[name])
        con.close()
        write_metadata(name, preprocessed_at=now_iso(), transformation_history=result)
        print(f"[{name}] {result['rows']:,} rows; {result['split']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
