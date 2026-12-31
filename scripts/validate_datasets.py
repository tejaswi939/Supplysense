"""Validate raw datasets (and the synthetic demo, once loaded); save results for the quality report.

    python scripts/validate_datasets.py [m5 favorita dataco synthetic_demo ...]
Exit code 1 when a dataset breaks a rule of severity "error".
"""
from __future__ import annotations

import sys

import _bootstrap  # noqa: F401

from supplysense.common import METADATA, RAW, connect, now_iso, read_metadata, registry, write_metadata
from supplysense.database import DB_PATH, Database
from supplysense.docs_gen import write_quality_report
from supplysense.quality import CHECKS, check_synthetic


def main() -> int:
    specs = registry()["datasets"]
    names = sys.argv[1:]
    if not names:
        names = [n for n in CHECKS if specs[n]["mandatory"] or read_metadata(n).get("files")] + [p.stem for p in METADATA.glob("synthetic_*.json")]
    failed = False
    for name in names:
        if name.startswith("synthetic_"):
            if not DB_PATH.exists():
                print(f"[{name}] SKIPPED: not loaded; run import_business_data.py --synthetic")
                continue
            with Database(read_only=True) as db:
                if db.data_class(name) != "synthetic":
                    print(f"[{name}] SKIPPED: not loaded")
                    continue
                result = {"files": [], "rules": check_synthetic(db.con, name)}
        elif name in CHECKS:
            missing = [f for f in specs[name]["files"] if not (RAW / name / f).exists()]
            if missing:
                print(f"[{name}] SKIPPED: not downloaded ({', '.join(missing)})")
                continue
            con = connect()
            result = CHECKS[name](con)
            con.close()
        else:
            print(f"unknown dataset {name}")
            return 2
        write_metadata(name, quality={"checked_at": now_iso(), **result})
        print(f"[{name}]")
        for r in result["rules"]:
            mark = "ok  " if not r["bad"] else "FAIL" if r["severity"] == "error" else "note"
            failed |= mark == "FAIL"
            print(f"  {mark} {r['rule']}: {r['bad']:,}")
    write_quality_report()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
