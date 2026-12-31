import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from supplysense.database import Database, WorkspaceError
from supplysense.ingestion import CsvSource, ExcelSource, RecordSource, RestSource, ingest
from supplysense.ingestion.pipeline import ProfileError, load_profile
from supplysense.ingestion.sources import SourceError

COMPANY = {"company_id": "ACME", "name": "Acme"}
WAREHOUSE = {"warehouse_id": "W1", "company_id": "ACME", "name": "Main", "city": "Pune", "state": "MH", "capacity_m3": "500"}
SHOP = {"retailer_id": "R1", "company_id": "ACME", "warehouse_id": "W1", "name": "Shop", "city": "Pune", "state": "MH"}
PRODUCT = {"product_id": "P1", "company_id": "ACME", "name": "Rice", "category": "Staples", "gst_rate": "0.05",
           "purchase_cost": "₹1,050.50", "selling_price": "1200"}
to = lambda table: {"targets": [{"table": table}]}


@pytest.fixture
def db():
    with Database(":memory:") as d:
        for table, row in (("companies", COMPANY), ("warehouses", WAREHOUSE), ("retailers", SHOP), ("products", PRODUCT)):
            assert put(d, table, row)["rejected"] == 0
        yield d


def put(db, table, *rows, **kw):
    return ingest(db, "acme", RecordSource(list(rows)), to(table), **kw)["tables"][table]


def reasons(db):
    return [r for (rs,) in db.con.execute("SELECT reasons FROM acme._rejected").fetchall() for r in rs]


def test_manual_entry_parses_indian_number_format(db):
    assert db.con.execute("SELECT purchase_cost FROM acme.products").fetchone()[0] == 1050.5


POS = ("BillNo,LineNo,StoreCode,WarehouseCode,BillDate,ItemCode,Qty,Rate,GstPct\n"
       "B1,1,R1,W1,05-11-2026,P1,2,1200,5\nB1,2,R1,W1,05-11-2026,P1,1,1150,5\n"
       "B2,1,R1,W1,31-02-2026,P1,1,1200,5\nB3,1,R1,W1,06-11-2026,NOPE,1.5,1200,5\n")


def test_pos_csv_splits_into_orders_and_lines_and_is_repeatable(db, tmp_path):
    f = tmp_path / "pos.csv"
    f.write_text(POS, encoding="utf-8")
    first = ingest(db, "acme", CsvSource(f), load_profile("pos"))["tables"]
    assert (first["sales_orders"]["inserted"], first["sales_orders"]["rejected"]) == (2, 1)
    assert (first["sales_order_lines"]["inserted"], first["sales_order_lines"]["rejected"]) == (2, 2)
    assert {"order_date is not a valid date", "unknown so_id", "unknown product_id", "qty_ordered is not a valid int"} <= set(reasons(db))
    assert str(db.con.execute("SELECT min(order_date) FROM acme.sales_orders").fetchone()[0]) == "2026-11-05"
    again = ingest(db, "acme", CsvSource(f, chunk_rows=1), load_profile("pos"))["tables"]
    assert again["sales_order_lines"]["inserted"] == 0 and again["sales_order_lines"]["already_loaded"] == 2


def test_excel(db, tmp_path):
    import pandas as pd
    pd.DataFrame([PRODUCT | {"product_id": "P2"}]).to_excel(tmp_path / "p.xlsx", index=False)
    assert ingest(db, "acme", ExcelSource(tmp_path / "p.xlsx"), to("products"))["tables"]["products"]["inserted"] == 1


def test_erp_and_wms_profiles(db):
    db_put = lambda p, r: ingest(db, "acme", RecordSource([r]), load_profile(p))["tables"]
    put(db, "suppliers", {"supplier_id": "S1", "company_id": "ACME", "name": "Mill"})
    erp = db_put("erp_purchases", {"PONumber": "PO1", "POLine": "10", "VendorCode": "S1", "Plant": "W1", "PODate": "2026-11-01",
                                   "DeliveryDate": "2026-11-05", "GRNDate": "", "Status": "open", "Material": "P1",
                                   "OrderQty": "10", "ReceivedQty": "0", "RejectedQty": "0", "NetPrice": "1000", "GstPct": "5"})
    assert erp["purchase_orders"]["inserted"] == erp["purchase_order_lines"]["inserted"] == 1
    wms = db_put("wms_movements", {"MovementId": "M1", "MovementDate": "2026-11-05", "Site": "W1", "Sku": "P1", "Lot": "",
                                   "MovementType": "ADJUSTMENT", "SignedQty": "-3", "Reference": ""})
    assert wms["inventory_transactions"]["inserted"] == 1


@pytest.mark.parametrize("change,reason", [
    ({"selling_price": "-1"}, "selling_price breaks the rule >=0"), ({"gst_rate": "18"}, "gst_rate breaks the rule 0..1"),
    ({"name": " "}, "name is missing"), ({"purchase_cost": "nan"}, "purchase_cost breaks the rule >=0"),
    ({"company_id": "X"}, "unknown company_id")])
def test_bad_rows_are_kept_with_reasons(db, change, reason):
    assert put(db, "products", PRODUCT | {"product_id": "BAD"} | change)["rejected"] == 1
    assert reasons(db) == [reason]


def test_changed_row_needs_explicit_update(db):
    new = PRODUCT | {"selling_price": "1300"}
    assert put(db, "products", new)["rejected"] == 1
    assert put(db, "products", new, on_conflict="update")["updated"] == 1
    assert db.con.execute("SELECT count(*), max(selling_price) FROM acme.products").fetchone() == (1, 1300)


def test_missing_column_loads_nothing(db):
    with pytest.raises(ProfileError):
        ingest(db, "acme", RecordSource([{"BillNo": "1"}]), load_profile("pos"))
    assert db.count("acme", "sales_orders") == 0


def test_synthetic_and_company_data_cannot_share_a_workspace(db):
    db.ensure_workspace("synthetic_demo", "synthetic")
    with pytest.raises(WorkspaceError):
        ingest(db, "synthetic_demo", RecordSource([COMPANY]), to("companies"))
    assert db.count("synthetic_demo", "companies") == 0


@pytest.fixture
def api():
    pages = {"/a": {"data": [PRODUCT | {"product_id": "P8"}], "next": "/b"}, "/b": {"data": [PRODUCT | {"product_id": "P9"}]},
             "/evil": {"data": [], "next": "http://other.invalid/x"}}
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(pages[self.path]).encode())

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", seen
    s.shutdown()


def test_rest_follows_pages_with_token(db, api, monkeypatch):
    monkeypatch.setenv("T", "secret")
    r = ingest(db, "acme", RestSource(api[0] + "/a", "data", "next", "T"), to("products"))
    assert r["tables"]["products"]["inserted"] == 2 and api[1] == ["Bearer secret"] * 2
    assert db.con.execute("SELECT count(*) FROM acme._imports WHERE source LIKE '%secret%'").fetchone()[0] == 0


def test_rest_refuses_http_and_other_hosts(api):
    with pytest.raises(SourceError):
        RestSource("http://example.com/x")
    with pytest.raises(SourceError):
        list(RestSource(api[0] + "/evil", "data", "next").frames())
