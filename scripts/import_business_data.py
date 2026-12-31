"""Load company data (or the synthetic demo) into the application database.

  python scripts/import_business_data.py --synthetic demo
  python scripts/import_business_data.py --workspace acme --table products --csv products.csv
  python scripts/import_business_data.py --workspace acme --profile pos --excel bills.xlsx --default warehouse_id=W1
  python scripts/import_business_data.py --workspace acme --profile wms_movements --rest https://host/api/moves \\
         --records-path data --next-path next --token-env WMS_TOKEN
  python scripts/import_business_data.py --workspace acme --table companies --row company_id=ACME --row "name=Acme"
"""
from __future__ import annotations

import argparse
import sys

import _bootstrap  # noqa: F401

from supplysense.database import Database, WorkspaceError
from supplysense.ingestion import CsvSource, ExcelSource, RecordSource, RestSource, ingest, load_synthetic
from supplysense.ingestion.pipeline import ProfileError, load_profile
from supplysense.ingestion.sources import SourceError
from supplysense.schema import TABLES


def pairs(items: list[str]) -> dict:
    return dict(i.split("=", 1) for i in items)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--synthetic", metavar="RUN")
    src.add_argument("--csv")
    src.add_argument("--excel")
    src.add_argument("--rest", metavar="URL")
    src.add_argument("--row", action="append", metavar="FIELD=VALUE", help="manual entry of one row")
    ap.add_argument("--workspace")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--profile", help="column mapping in config/import_profiles")
    what.add_argument("--table", choices=list(TABLES), help="file already uses the canonical column names")
    ap.add_argument("--default", action="append", default=[], metavar="FIELD=VALUE")
    ap.add_argument("--on-conflict", choices=["reject", "update"], default="reject")
    ap.add_argument("--sheet", default=0)
    ap.add_argument("--records-path", default="")
    ap.add_argument("--next-path", default="")
    ap.add_argument("--token-env")
    a = ap.parse_args()
    if not a.synthetic and not (a.workspace and (a.profile or a.table)):
        ap.error("company data needs --workspace and either --profile or --table")
    try:
        with Database() as db:
            if a.synthetic:
                ws = a.workspace or f"synthetic_{a.synthetic}"
                result = load_synthetic(db, a.synthetic, ws)
            else:
                ws = a.workspace
                source = (CsvSource(a.csv) if a.csv else ExcelSource(a.excel, a.sheet) if a.excel else
                          RestSource(a.rest, a.records_path, a.next_path, a.token_env) if a.rest else
                          RecordSource([pairs(a.row)]))
                profile = load_profile(a.profile) if a.profile else {"targets": [{"table": a.table}]}
                result = ingest(db, ws, source, profile, pairs(a.default), a.on_conflict)
            print(f"Workspace {ws} ({db.data_class(ws)}), import {result['import_id']}")
            for t, r in result["tables"].items():
                print(f"  {t:24}", "  ".join(f"{k}={v:,}" for k, v in r.items()))
            bad = sum(r["rejected"] for r in result["tables"].values())
            if bad:
                print(f"\n{bad:,} rows were rejected; most common reasons:")
                for reason, n in db.con.execute(
                        f"SELECT unnest(reasons) r, count(*) n FROM {ws}._rejected WHERE import_id = ? "
                        "GROUP BY 1 ORDER BY 2 DESC LIMIT 10", [result["import_id"]]).fetchall():
                    print(f"  {n:>7,}  {reason}")
    except (WorkspaceError, ProfileError, SourceError, OSError) as e:
        print("Import failed, nothing was loaded:", e)
        return 2
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
