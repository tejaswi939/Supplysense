"""User-supplied archives, Olist (real processed files) and Online Retail (a MADE-UP workbook)."""
import datetime as dt
import zipfile

import download_datasets as dd
import duckdb
import openpyxl
import pytest
from test_public_pipeline import run

from supplysense.common import PROCESSED


def test_archive_is_recognised_by_content_and_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(dd, "write_metadata", lambda *a, **k: k)
    z = tmp_path / "archive (7).zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("some-folder/a.csv", "x\n1\n")
    (tmp_path / "broken.zip").write_bytes(b"PK\x03\x04 cut off")
    spec = {**dd.registry()["datasets"]["dataco"], "files": {"a.csv": ["x"]}}
    assert dd.find_archive(tmp_path, spec) == z
    assert dd.find_archive(tmp_path, {"files": {"other.csv": []}}) is None
    out = tmp_path / "out"
    assert "extracted from" in dd.process("dataco", spec, out, 0, z)
    assert z.exists() and (out / "a.csv").exists()


OLIST = PROCESSED / "olist/model/delay_features.parquet"


@pytest.mark.skipif(not OLIST.exists(), reason="Olist is not processed")
def test_olist_delay_table():
    one = lambda s: duckdb.sql(s.replace("@", f"read_parquet('{OLIST.as_posix()}')")).fetchall()[0]
    assert one("SELECT count(*) = count(DISTINCT order_id) FROM @")[0]
    a, b, c, d = one("SELECT max(order_ts) FILTER (split='train'), min(order_ts) FILTER (split='valid'), "
                     "max(order_ts) FILTER (split='valid'), min(order_ts) FILTER (split='test') FROM @")
    assert a.date() < b.date() <= c.date() < d.date()
    missing, far = one("SELECT avg((straight_line_km IS NULL)::INT), max(straight_line_km) FROM @")
    assert missing < 0.02 and far < 4500


def test_online_retail(tmp_path):
    folder = tmp_path / "raw" / "online_retail"
    folder.mkdir(parents=True)
    head = ["Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country"]
    at = lambda d: dt.datetime(2010, 1, 1, 9) + dt.timedelta(days=d)
    both = [["500", 85048, "MUG", 2, at(300), 2.5, 13085.0, "UK"]]              # on both sheets
    first = [["1", 85048, "MUG", 10, at(0), 2.0, 13085.0, "UK"], ["1", 85048, "MUG", 10, at(0), 2.0, 13085.0, "UK"],
             ["C2", 85048, "MUG", -1, at(1), 2.0, 13085.0, "UK"], ["3", "79323W", None, -5, at(2), 0.0, None, "UK"],
             ["4", "POST", "POSTAGE", 1, at(3), 18.0, 1.0, "UK"], ["A5", "B", "Bad debt", 1, at(4), -900.0, None, "UK"]]
    book = openpyxl.Workbook()
    book.active.title = "Year 2009-2010"
    for r in [head, *first, *both]:
        book.active.append(r)
    second = book.create_sheet("Year 2010-2011")
    for r in [head, *both, ["600", 22423, "STAND", 1, at(400), 10.0, 5.0, "UK"]]:
        second.append(r)
    book.save(folder / "online_retail_II.xlsx")
    for script in ("clean_datasets.py", "preprocess_datasets.py"):
        r = run(script, tmp_path, "online_retail")
        assert r.returncode == 0, r.stderr
    t = lambda rel, s: duckdb.sql(s.replace("@", f"read_parquet('{(tmp_path / 'processed/online_retail' / rel).as_posix()}')")).fetchall()
    kinds = dict(t("clean/transactions.parquet", "SELECT line_type, count(*) FROM @ GROUP BY 1"))
    assert kinds == {"sale": 4, "return": 1, "adjustment": 2, "non_product": 1}
    assert t("clean/transactions.parquet", "SELECT DISTINCT stock_code FROM @ WHERE invoice = '1'") == [("85048",)]
    assert t("model/daily_sales.parquet", "SELECT units, split FROM @ ORDER BY date") == [
        (20, "train"), (2, "valid"), (1, "test")]
    assert t("model/abc_classes.parquet", "SELECT stock_code, abc_class FROM @") == [("85048", "A")]
