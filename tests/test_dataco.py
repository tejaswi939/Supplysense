"""Checks on the real, processed DataCo files. Skipped when they are not present."""
import duckdb
import pytest

from supplysense.common import PROCESSED
from supplysense.readers import DATACO_PII

ITEMS, FEATURES = PROCESSED / "dataco/clean/order_items.parquet", PROCESSED / "dataco/model/delay_features.parquet"
pytestmark = pytest.mark.skipif(not (ITEMS.exists() and FEATURES.exists()), reason="DataCo is not processed")


def cols(p):
    return {r[0] for r in duckdb.sql(f"DESCRIBE SELECT * FROM read_parquet('{p.as_posix()}')").fetchall()}


def one(p, sql):
    return duckdb.sql(sql.replace("@", f"read_parquet('{p.as_posix()}')")).fetchall()[0]


def test_personal_data_is_gone():
    names = cols(ITEMS) | cols(FEATURES)
    assert not names & {c.lower().replace(" ", "_") for c in DATACO_PII + ["Customer Id", "Order Customer Id"]}


def test_no_rows_lost_and_accents_decoded():
    assert one(ITEMS, "SELECT count(*), count(DISTINCT order_item_id) FROM @") == (180519, 180519)
    assert one(ITEMS, "SELECT count(*) FROM @ WHERE regexp_matches(order_city, '[\\x80-\\x9f\\x{FFFD}]')")[0] == 0
    assert one(ITEMS, "SELECT count(*) FROM @ WHERE order_city LIKE '%Š%' OR order_state LIKE '%Š%'")[0] > 0


def test_features_hold_no_outcome_columns():
    from preprocess_datasets import DATACO_LEAKS
    assert not cols(FEATURES) & set(DATACO_LEAKS)


def test_one_row_per_order_and_split_by_date():
    assert one(FEATURES, "SELECT count(*) = count(DISTINCT order_id) FROM @")[0]
    a, b, c, d = one(FEATURES, "SELECT max(order_ts) FILTER (split='train'), min(order_ts) FILTER (split='valid'), "
                               "max(order_ts) FILTER (split='valid'), min(order_ts) FILTER (split='test') FROM @")
    assert a.date() < b.date() <= c.date() < d.date()
