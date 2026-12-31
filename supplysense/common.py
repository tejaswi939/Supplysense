"""Paths, config, environment checks, hashing and provenance metadata."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import psutil
import yaml

ROOT = Path(__file__).resolve().parents[1]
# Set SUPPLYSENSE_DATA_DIR to keep large files off OneDrive.
DATA = Path(os.environ.get("SUPPLYSENSE_DATA_DIR", ROOT / "data")).resolve()
RAW, PROCESSED, SYNTHETIC, METADATA = (DATA / d for d in ("raw", "processed", "synthetic", "metadata"))
DOCS = ROOT / "docs"
CONFIG = ROOT / "config"


def load_yaml(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def registry() -> dict:
    return load_yaml(CONFIG / "datasets.yaml")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def free_gb(path: Path = DATA) -> float:
    path.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(path).free / 1e9


def environment() -> dict:
    vm = psutil.virtual_memory()
    return {
        "python": platform.python_version(),
        "os": platform.platform(),
        "cpu_threads": os.cpu_count(),
        "ram_total_gb": round(vm.total / 1e9, 1),
        "ram_free_gb": round(vm.available / 1e9, 1),
        "disk_free_gb": round(free_gb(), 1),
        "in_virtualenv": sys.prefix != sys.base_prefix,
        "data_on_onedrive": "onedrive" in str(DATA).lower(),
    }


def connect(path: str | Path = ":memory:", read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """DuckDB connection with laptop-friendly limits; spills to disk instead of exhausting RAM."""
    res = registry()["resources"]
    con = duckdb.connect(str(path), read_only=read_only)
    spill = PROCESSED / ".duckdb_tmp"
    spill.mkdir(parents=True, exist_ok=True)
    con.execute(f"SET memory_limit='{res['duckdb_memory_limit']}'")
    con.execute(f"SET threads={int(res['duckdb_threads'])}")
    con.execute(f"SET temp_directory={lit(spill)}")
    return con


def lit(value) -> str:
    """SQL string literal (paths use forward slashes)."""
    text = value.as_posix() if isinstance(value, Path) else str(value)
    return "'" + text.replace("'", "''") + "'"


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_metadata(name: str) -> dict:
    p = METADATA / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def write_metadata(name: str, **updates) -> dict:
    """Merge updates into data/metadata/<name>.json."""
    METADATA.mkdir(parents=True, exist_ok=True)
    meta = read_metadata(name)
    meta.update(updates)
    tmp = METADATA / f"{name}.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    tmp.replace(METADATA / f"{name}.json")
    return meta


def base_metadata(name: str) -> dict:
    spec = registry()["datasets"][name]
    return {
        "dataset": name,
        "title": spec["title"],
        "source": spec["source_url"],
        "license": spec["license"],
        "classification": spec["classification"],
        "intended_use": spec["intended_use"],
        "known_limitations": spec["limitations"],
    }


def write_parquet(con: duckdb.DuckDBPyConnection, df, path: Path, dates: list[str] = ()) -> None:
    """DataFrame to zstd Parquet through DuckDB (pyarrow is blocked by Application Control on some laptops)."""
    con.register("_out", df)
    try:
        replace = ", ".join(f"CAST({ident(d)} AS DATE) AS {ident(d)}" for d in dates)
        select = f"* REPLACE ({replace})" if dates else "*"
        con.execute(f"COPY (SELECT {select} FROM _out) TO {lit(path)} (FORMAT parquet, COMPRESSION zstd)")
    finally:
        con.unregister("_out")


def read_parquet(path: Path, columns: str = "*"):
    con = connect()
    try:
        return con.execute(f"SELECT {columns} FROM read_parquet({lit(path)})").df()
    finally:
        con.close()
