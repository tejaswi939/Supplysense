"""DuckDB store with one schema per workspace, so synthetic, public and company data never mix.

The application is given a workspace name; switching from demo to company data is that one setting.
"""
from __future__ import annotations

import re

from .common import PROCESSED, connect, lit
from .schema import SQL_TYPES, TABLES, columns

DB_PATH = PROCESSED / "supplysense.duckdb"
CLASSES = ("synthetic", "actual")


class WorkspaceError(ValueError):
    pass


class Database:
    def __init__(self, path=DB_PATH, read_only: bool = False):
        if str(path) != ":memory:" and not read_only:
            path.parent.mkdir(parents=True, exist_ok=True)
        self.con = connect(path, read_only=read_only)
        if not read_only:
            self.con.execute("CREATE TABLE IF NOT EXISTS main.workspaces"
                             "(name VARCHAR PRIMARY KEY, data_class VARCHAR NOT NULL, created_at TIMESTAMP)")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.con.close()

    def data_class(self, workspace: str) -> str | None:
        row = self.con.execute("SELECT data_class FROM main.workspaces WHERE name = ?", [workspace]).fetchone()
        return row and row[0]

    def ensure_workspace(self, name: str, data_class: str) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", name) or name in ("main", "temp", "information_schema"):
            raise WorkspaceError("workspace names use lowercase letters, digits and _, starting with a letter")
        if data_class not in CLASSES:
            raise WorkspaceError(f"data class must be one of {CLASSES}")
        existing = self.data_class(name)
        if existing and existing != data_class:
            raise WorkspaceError(f"workspace '{name}' holds {existing} data; {data_class} data needs its own workspace")
        self.con.execute(f"CREATE SCHEMA IF NOT EXISTS {name}")
        for table in TABLES:
            cols = ", ".join(f'"{c.name}" {SQL_TYPES[c.type]}{"" if c.nullable else " NOT NULL"}'
                             for c in columns(table))
            self.con.execute(f"CREATE TABLE IF NOT EXISTS {name}.{table} ({cols})")
        self.con.execute(f"CREATE TABLE IF NOT EXISTS {name}._imports(import_id VARCHAR, imported_at TIMESTAMP, "
                         "source VARCHAR, table_name VARCHAR, rows_read BIGINT, inserted BIGINT, updated BIGINT, "
                         "already_loaded BIGINT, rejected BIGINT)")
        self.con.execute(f"CREATE TABLE IF NOT EXISTS {name}._rejected(import_id VARCHAR, table_name VARCHAR, "
                         "reasons VARCHAR[], row_json VARCHAR)")
        if not existing:
            self.con.execute(f"INSERT INTO main.workspaces VALUES ({lit(name)}, {lit(data_class)}, now()::TIMESTAMP)")

    def count(self, workspace: str, table: str) -> int:
        return self.con.execute(f"SELECT count(*) FROM {workspace}.{table}").fetchone()[0]
