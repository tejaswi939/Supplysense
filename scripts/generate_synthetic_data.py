"""Generate SYNTHETIC operational data. See config/synthetic.yaml.

    python scripts/generate_synthetic_data.py --set counts.retailers=200 --set counts.vehicles=30 --set seed=7
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

import _bootstrap  # noqa: F401
import yaml

from supplysense.common import (CONFIG, RAW, SYNTHETIC, connect, load_yaml, now_iso, sha256, write_metadata,
                                write_parquet)
from supplysense.schema import columns
from supplysense.synthetic import ConfigError, generate


def override(cfg: dict, item: str) -> None:
    key, _, value = item.partition("=")
    node, parts = cfg, key.split(".")
    for part in parts[:-1]:
        node = node[part]
    if parts[-1] not in node:
        raise ConfigError(f"unknown setting {key}")
    node[parts[-1]] = yaml.safe_load(value)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=CONFIG / "synthetic.yaml")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--name", default="demo", help="output folder under data/synthetic")
    a = ap.parse_args()
    if not a.name.replace("_", "").replace("-", "").isalnum():
        ap.error("--name may use only letters, digits, - and _")
    cfg = load_yaml(a.config)
    try:
        for item in a.set:
            override(cfg, item)
        t0 = time.time()
        tables, cal, stats = generate(cfg)
    except (ConfigError, KeyError) as e:
        print("Configuration error:", e)
        return 2
    out, tmp = SYNTHETIC / a.name, SYNTHETIC / f".{a.name}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    con = connect()
    for name, df in tables.items():
        write_parquet(con, df, tmp / f"{name}.parquet", [c.name for c in columns(name) if c.type == "date"])
    con.close()
    (tmp / "SYNTHETIC_DATA_NOTICE.txt").write_text(
        "Everything in this folder is SYNTHETIC, produced by scripts/generate_synthetic_data.py.\n"
        "It does not describe any real company, shop, supplier, person or price.\n", encoding="utf-8")
    (tmp / "config_used.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    if out.exists():
        if not (out / "SYNTHETIC_DATA_NOTICE.txt").exists():
            print(f"{out} exists and was not made by this generator; choose another --name")
            return 2
        shutil.rmtree(out)
    tmp.replace(out)

    hol = RAW / "holidays"
    hol.mkdir(parents=True, exist_ok=True)
    cal.to_csv(hol / "india_festivals.csv", index=False)
    write_metadata("holidays", dataset="holidays", title="Indian festival calendar", source="python `holidays` library",
                   license="MIT (library)", classification="inferred", download_date=now_iso(),
                   intended_use="Seasonal features", known_limitations=[
                       "Lunar festival dates can shift by a day; verify against state gazettes.",
                       "Ramadan start is approximated as 30 days before Eid al-Fitr."],
                   files={"india_festivals.csv": {"sha256": sha256(hol / "india_festivals.csv"),
                                                  "bytes": (hol / "india_festivals.csv").stat().st_size}})
    write_metadata(f"synthetic_{a.name}", dataset=f"synthetic_{a.name}", title="SYNTHETIC distributor operations",
                   source="scripts/generate_synthetic_data.py", license="Project-owned", classification="synthetic",
                   download_date=now_iso(), seed=cfg["seed"], counts=cfg["counts"], period=cfg["period"], stats=stats,
                   intended_use="Demonstration and testing of the application",
                   known_limitations=["Demand, prices, costs and lead times are assumptions, not observations.",
                                      "Do not report model or business results on this data as real performance."],
                   rows={k: len(v) for k, v in tables.items()},
                   files={p.name: {"bytes": p.stat().st_size, "sha256": sha256(p)} for p in sorted(out.iterdir())})
    lines = tables["sales_order_lines"]
    print(f"SYNTHETIC data written to {out} in {time.time() - t0:.1f}s")
    for k, v in tables.items():
        print(f"  {k:24}{len(v):>9,}")
    print(f"  unit fill rate {lines.qty_fulfilled.sum() / max(lines.qty_ordered.sum(), 1):.3f}; {stats}")
    if waiting := stats.get("orders_waiting_for_a_vehicle_at_end"):
        print(f"  WARNING: {waiting} orders were still waiting for a vehicle at the end. "
              "Raise counts.vehicles and counts.drivers if this is not intended.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
