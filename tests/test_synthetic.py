import copy

import pandas as pd
import pytest

from supplysense.common import CONFIG, connect, load_yaml
from supplysense.database import Database
from supplysense.quality import check_synthetic
from supplysense.schema import TABLES
from supplysense.synthetic import ConfigError, generate


def config(**counts):
    cfg = copy.deepcopy(load_yaml(CONFIG / "synthetic.yaml"))
    cfg["period"]["days"] = 90
    cfg["counts"] = {"companies": 1, "warehouses": 2, "retailers": 8, "products": 25, "suppliers": 3, "vehicles": 4,
                     "drivers": 4} | counts
    return cfg


def failures(tables):
    with Database(":memory:") as db:
        db.ensure_workspace("w", "synthetic")
        for name, df in tables.items():
            db.con.register("_t", df)
            db.con.execute(f"INSERT INTO w.{name} BY NAME SELECT * EXCLUDE (data_origin) FROM _t")
        fk = [f"{t}.{c}" for t, s in TABLES.items() for c, p in s["fk"].items() if db.con.execute(
            f"SELECT count(*) FROM w.{t} WHERE {c} NOT IN (SELECT {TABLES[p]['pk']} FROM w.{p})").fetchone()[0]]
        dup = [t for t, s in TABLES.items() if db.con.execute(
            f"SELECT count(*) <> count(DISTINCT {s['pk']}) FROM w.{t}").fetchone()[0]]
        return [r for r in check_synthetic(db.con, "w") if r["bad"]], fk, dup


@pytest.mark.parametrize("counts", [
    {}, {"companies": 2}, {"warehouses": 1, "retailers": 1, "products": 1, "suppliers": 1, "vehicles": 1, "drivers": 1},
    {"warehouses": 5, "vehicles": 5, "drivers": 7, "retailers": 30}, {"suppliers": 40}])
def test_any_size_is_consistent(counts):
    tables, _, _ = generate(config(**counts))
    want = config(**counts)["counts"]
    for t in ("warehouses", "retailers", "products", "suppliers", "vehicles", "drivers"):
        assert len(tables[t]) == want[t] * want["companies"]
    assert failures(tables) == ([], [], [])
    assert all((df.data_origin == "SYNTHETIC").all() for df in tables.values())


def test_stress_rare_events_stay_consistent():
    cfg = config(vehicles=2, drivers=2)
    cfg["warehouse"]["capacity_m3"] = 6
    cfg["supply"] |= {"damage_rate_daily": 0.05, "damage_rate_receipt": 0.1}
    cfg["returns"]["rate"] = 0.3
    for c in cfg["categories"].values():
        c["shelf_days"] = [25, 40]
    tables, _, _ = generate(cfg)
    assert {"EXPIRY", "DAMAGE", "RETURN_IN"} <= set(tables["inventory_transactions"].txn_type)
    lines = tables["sales_order_lines"]
    assert (lines.qty_fulfilled < lines.qty_ordered).any()
    assert failures(tables) == ([], [], [])


def test_same_seed_same_data_and_other_seed_differs():
    a, b, c = (generate(config() | {"seed": s})[0] for s in (1, 1, 2))
    for t in TABLES:
        pd.testing.assert_frame_equal(a[t], b[t])
    assert not a["sales_order_lines"].equals(c["sales_order_lines"])


def test_festival_raises_demand():
    tables, cal, _ = generate(config())
    s = tables["sales_orders"].merge(tables["sales_order_lines"], on="so_id").groupby("order_date").qty_ordered.sum()
    assert str(cal[(cal.festival == "diwali")].date.iloc[1])[:4] in ("2025", "2026")
    assert s["2025-10-10":"2025-10-20"].mean() > 1.2 * s["2025-11-01":"2025-11-30"].mean()


def test_impossible_settings_are_refused():
    with pytest.raises(ConfigError):
        generate(config(vehicles=1))
    with pytest.raises(ConfigError):
        generate(config(products=0))


@pytest.mark.parametrize("counts", [{"products": 400, "retailers": 200, "suppliers": 40, "drivers": 45, "warehouses": 7, "vehicles": 7}, {"products": 120}])
def test_names_look_real_and_are_unique(counts):
    """The assistant finds records by name, so two records with one name would be a problem."""
    tables, _, _ = generate(config(**counts) | {"period": config()["period"] | {"days": 2}})
    for t in ("companies", "warehouses", "retailers", "products", "suppliers", "drivers"):
        names = tables[t]["name"]
        assert names.is_unique, t
        assert not names.str.contains("SYNTHETIC").any(), t
    assert list(tables["warehouses"]["name"][:2]) == ["Hyderabad Hub", "Secunderabad Depot"]
