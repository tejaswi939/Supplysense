"""Raw-file readers that hide encoding quirks."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb
import pandas as pd

from .common import ident, lit, write_parquet

# DataCo personal data. Customer Id becomes a surrogate key in clean_datasets.py.
DATACO_PII = ["Customer Email", "Customer Password", "Customer Fname", "Customer Lname", "Customer Street",
              "Customer Zipcode", "Latitude", "Longitude"]


def load_dataco(con, path: Path, table: str = "dataco_raw") -> None:
    """The file is Windows-1252 (byte 0x8A is a letter), which DuckDB cannot read directly. Loaded in chunks."""
    first = True
    with pd.read_csv(path, encoding="cp1252", chunksize=50_000) as reader:
        for chunk in reader:
            chunk.columns = [c.strip() for c in chunk.columns]
            for c in chunk.columns:                     # all-empty columns stay text in every chunk
                if chunk[c].isna().all():
                    chunk[c] = chunk[c].astype("string")
            con.register("_chunk", chunk)
            if first:
                con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM _chunk")
            else:
                con.execute(f"INSERT INTO {table} BY NAME SELECT * FROM _chunk")
            con.unregister("_chunk")
            first = False


def load_csv(con, path: Path, table: str, types: str = "") -> None:
    """Read a CSV once into a temporary table. Views would re-read the file for every query."""
    read = lambda extra: f"read_csv({lit(path)}, header=true{', types=' + types if types else ''}{extra})"
    try:
        con.execute(f"CREATE OR REPLACE TEMP TABLE {ident(table)} AS SELECT * FROM {read('')}")
    except (duckdb.ConversionException, duckdb.InvalidInputException):   # types guessed from too few rows
        con.execute(f"CREATE OR REPLACE TEMP TABLE {ident(table)} AS SELECT * FROM {read(', sample_size=-1')}")


RETAIL_COLUMNS = ["invoice", "stock_code", "description", "quantity", "invoice_ts", "price", "customer_id", "country"]


def _sheet(job: tuple[str, str]) -> pd.DataFrame:
    import openpyxl
    path, sheet = job
    book = openpyxl.load_workbook(path, read_only=True)
    rows = book[sheet].iter_rows(min_row=2, max_col=8, values_only=True)
    df = pd.DataFrame(rows, columns=RETAIL_COLUMNS).dropna(how="all")
    book.close()
    for c in ("invoice", "stock_code", "description", "customer_id", "country"):
        df[c] = df[c].map(lambda x: None if pd.isna(x) else str(int(x)) if isinstance(x, float) else str(x).strip())
    for c in ("quantity", "price"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["invoice_ts"] = pd.to_datetime(df["invoice_ts"], errors="coerce")
    return df.assign(sheet=sheet)


def load_online_retail(con, path: Path, cache: Path, table: str = "retail_raw") -> None:
    """The workbook has over a million rows: both sheets are parsed side by side once, then cached as Parquet."""
    if not cache.exists() or cache.stat().st_mtime < path.stat().st_mtime:
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True)
        jobs = [(str(path), s) for s in book.sheetnames]
        book.close()
        with ProcessPoolExecutor(2) as pool:
            df = pd.concat(pool.map(_sheet, jobs), ignore_index=True)
        cache.parent.mkdir(parents=True, exist_ok=True)
        write_parquet(con, df, cache)
    con.execute(f"CREATE OR REPLACE TEMP TABLE {table} AS SELECT * REPLACE (invoice_ts::TIMESTAMP AS invoice_ts) "
                f"FROM read_parquet({lit(cache)})")
