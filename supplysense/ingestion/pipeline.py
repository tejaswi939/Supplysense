"""Map -> type -> validate -> load. Bad rows go to <workspace>._rejected with reasons; nothing vanishes silently.

One import is one transaction. Repeating an import is safe: identical rows count as already_loaded.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from ..common import CONFIG, SYNTHETIC, lit, load_yaml
from ..database import Database, WorkspaceError
from ..schema import ROW_RULES, TABLES, columns

PROFILE_DIR = CONFIG / "import_profiles"


class ProfileError(ValueError):
    pass


def load_profile(name: str) -> dict:
    path = PROFILE_DIR / f"{name}.yaml"
    if not path.exists():
        raise ProfileError(f"no import profile '{name}'; available: {[p.stem for p in PROFILE_DIR.glob('*.yaml')]}")
    return load_yaml(path)


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _raw_expr(col, mapping: dict, defaults: dict, available: set[str]) -> str:
    """Text expression for one canonical column."""
    rule = mapping.get(col.name, col.name if col.name in available else None)
    default = f"{lit(defaults[col.name])}" if col.name in defaults else "NULL"
    if rule is None:
        return default
    if isinstance(rule, str):
        rule = {"column": rule}
    sources = rule.get("concat") or [rule["column"]]
    absent = [s for s in sources if s not in available]
    if absent:
        if col.nullable or col.name in defaults:
            return default
        raise ProfileError(f"the file has no column {absent} (needed for {col.name}); it has {sorted(available)}")
    parts = [f"nullif(trim({_quoted(s)}::VARCHAR), '')" for s in sources]
    text = parts[0] if len(parts) == 1 else "(" + " || '-' || ".join(parts) + ")"
    if col.type in ("int", "float"):
        text = f"regexp_replace({text}, '[,₹\\s]', '', 'g')"      # 1,234.50 and Rs symbol
        if "scale" in rule:
            text = f"(TRY_CAST({text} AS DOUBLE) * {float(rule['scale'])})::VARCHAR"
    return f"coalesce({text}, {default})"


def _typed_expr(col, date_format: str | None) -> str:
    r = _quoted("r_" + col.name)
    if col.type == "str":
        return r
    if col.type == "int":                                            # 2.0 is fine, 2.5 is not
        return f"CASE WHEN TRY_CAST({r} AS DOUBLE) = round(TRY_CAST({r} AS DOUBLE)) " \
               f"THEN TRY_CAST(TRY_CAST({r} AS DOUBLE) AS BIGINT) END"
    if col.type == "float":
        return f"TRY_CAST({r} AS DOUBLE)"
    if date_format:
        return f"TRY_CAST(try_strptime({r}, {lit(date_format)}) AS DATE)"
    return f"TRY_CAST({r} AS DATE)"


def _load_target(db: Database, ws: str, table: str, relation: str, target: dict, on_conflict: str, import_id: str,
                 source: str) -> dict:
    con, cols = db.con, columns(table)
    pk = _quoted(TABLES[table]["pk"])
    available = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {relation}").fetchall()}
    raw = ", ".join(f"{_raw_expr(c, target.get('columns', {}), target.get('defaults', {}), available)} "
                    f"AS {_quoted('r_' + c.name)}" for c in cols)
    typed = ", ".join(f"{_typed_expr(c, target.get('date_format'))} AS {_quoted(c.name)}" for c in cols)
    reasons = []
    for c in cols:
        n, r = _quoted(c.name), _quoted("r_" + c.name)
        if not c.nullable:
            reasons.append((f"{r} IS NULL", f"{c.name} is missing"))
        reasons.append((f"{r} IS NOT NULL AND {n} IS NULL", f"{c.name} is not a valid {c.type}"))
        if v := c.violation_sql():
            reasons.append((v, f"{c.name} breaks the rule {c.check or 'finite number'}"))
    for fk, parent in TABLES[table]["fk"].items():
        reasons.append((f"{_quoted(fk)} IS NOT NULL AND {_quoted(fk)} NOT IN "
                        f"(SELECT {_quoted(TABLES[parent]['pk'])} FROM {ws}.{parent})", f"unknown {fk}"))
    reasons += ROW_RULES.get(table, [])
    reasons.append(("_copy > 1", "same key appears more than once in this file"))
    checks = ", ".join(f"CASE WHEN {sql} THEN {lit(msg)} END" for sql, msg in reasons)
    distinct = "DISTINCT" if target.get("dedupe") else ""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE _stage AS
        WITH raw AS (SELECT {distinct} {raw} FROM {relation}),
             typed AS (SELECT *, {typed} FROM raw),
             numbered AS (SELECT *, row_number() OVER (PARTITION BY {pk}) AS _copy FROM typed)
        SELECT *, [x FOR x IN [{checks}] IF x IS NOT NULL] AS _reasons FROM numbered""")
    names = ", ".join(_quoted(c.name) for c in cols)
    same = " AND ".join(f"s.{_quoted(c.name)} IS NOT DISTINCT FROM t.{_quoted(c.name)}" for c in cols)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE _state AS
        SELECT s.*, CASE WHEN len(s._reasons) > 0 THEN 'rejected' WHEN t.{pk} IS NULL THEN 'new'
                         WHEN {same} THEN 'same' ELSE 'changed' END AS _state
        FROM _stage s LEFT JOIN {ws}.{table} t ON s.{pk} = t.{pk}""")
    if on_conflict == "reject":
        con.execute("UPDATE _state SET _state = 'rejected', "
                    "_reasons = ['a different row is already stored under this key'] WHERE _state = 'changed'")
    counts = dict(con.execute("SELECT _state, count(*) FROM _state GROUP BY 1").fetchall())
    con.execute(f"DELETE FROM {ws}.{table} WHERE {pk} IN (SELECT {pk} FROM _state WHERE _state = 'changed')")
    con.execute(f"INSERT INTO {ws}.{table} ({names}) SELECT {names} FROM _state WHERE _state IN ('new','changed')")
    as_struct = ", ".join(f"{lit(c.name)}: {_quoted('r_' + c.name)}" for c in cols)
    con.execute(f"INSERT INTO {ws}._rejected SELECT {lit(import_id)}, {lit(table)}, _reasons, "
                f"to_json({{{as_struct}}})::VARCHAR FROM _state WHERE _state = 'rejected'")
    result = {"read": sum(counts.values()), "inserted": counts.get("new", 0), "updated": counts.get("changed", 0),
              "already_loaded": counts.get("same", 0), "rejected": counts.get("rejected", 0)}
    con.execute(f"INSERT INTO {ws}._imports VALUES (?, now()::TIMESTAMP, ?, ?, ?, ?, ?, ?, ?)",
                [import_id, source, table, *result.values()])
    return result


def _merge(total: dict, table: str, part: dict) -> None:
    into = total.setdefault(table, dict.fromkeys(part, 0))
    for k, v in part.items():
        into[k] += v


def ingest(db: Database, workspace: str, source, profile: dict, defaults: dict | None = None,
           on_conflict: str = "reject", data_class: str = "actual") -> dict:
    """Load a source into a workspace. Returns counts per table."""
    if on_conflict not in ("reject", "update"):
        raise ValueError("on_conflict must be 'reject' or 'update'")
    for t in profile["targets"]:
        if t["table"] not in TABLES:
            raise ProfileError(f"unknown table {t['table']}")
    db.ensure_workspace(workspace, data_class)
    import_id, total = uuid.uuid4().hex[:12], {}
    db.con.execute("BEGIN")
    try:
        for frame in source.frames():
            frame.columns = [str(c).strip() for c in frame.columns]
            db.con.register("_incoming", frame)
            for t in profile["targets"]:
                applies = {k: v for k, v in (defaults or {}).items() if k in TABLES[t["table"]]["cols"]}
                target = {**t, "defaults": {**t.get("defaults", {}), **applies}}
                _merge(total, t["table"], _load_target(db, workspace, t["table"], "_incoming", target, on_conflict,
                                                       import_id, source.name))
            db.con.unregister("_incoming")
        db.con.execute("COMMIT")
    except BaseException:
        db.con.execute("ROLLBACK")
        raise
    return {"import_id": import_id, "tables": total}


def load_synthetic(db: Database, run: str = "demo", workspace: str | None = None) -> dict:
    """Load a generated run through the same validation as company data."""
    folder: Path = SYNTHETIC / run
    if not (folder / "SYNTHETIC_DATA_NOTICE.txt").exists():
        raise WorkspaceError(f"{folder} is not a generated synthetic dataset")
    workspace = workspace or f"synthetic_{run}"
    if db.data_class(workspace) == "synthetic":
        db.con.execute(f"DROP SCHEMA {workspace} CASCADE")          # a rerun replaces the old demo
        db.con.execute("DELETE FROM main.workspaces WHERE name = ?", [workspace])
    db.ensure_workspace(workspace, "synthetic")
    import_id, total = uuid.uuid4().hex[:12], {}
    db.con.execute("BEGIN")
    try:
        for table in TABLES:                                        # parents are listed before children
            rel = f"read_parquet({lit(folder / (table + '.parquet'))})"
            _merge(total, table, _load_target(db, workspace, table, rel, {}, "reject", import_id, f"synthetic:{run}"))
        db.con.execute("COMMIT")
    except BaseException:
        db.con.execute("ROLLBACK")
        raise
    return {"import_id": import_id, "tables": total}
