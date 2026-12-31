"""Runs validate, clean and preprocess on MADE-UP files with the real M5 and Favorita column layout.

This proves the code path, not the real data. It uses a temporary data folder.
"""
import json
import os
import subprocess
import sys

import duckdb
import numpy as np
import pandas as pd
import pytest
from conftest import ROOT

DAYS = 1941


def run(script, data, *args):
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], capture_output=True, text=True,
                       env={**os.environ, "SUPPLYSENSE_DATA_DIR": str(data), "PYTHONIOENCODING": "utf-8"}, timeout=120)
    return p


def make_m5(folder):
    folder.mkdir(parents=True)
    rng = np.random.default_rng(0)
    dates = pd.date_range("2011-01-29", periods=1969)
    week = 11101 + np.arange(1969) // 7
    cal = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "wm_yr_wk": week, "weekday": dates.day_name(), "wday": 1,
                        "month": dates.month, "year": dates.year, "d": [f"d_{i + 1}" for i in range(1969)],
                        "event_name_1": np.where(dates.day_of_year == 45, "ValentinesDay", None), "event_type_1": None,
                        "event_name_2": None, "event_type_2": None, "snap_CA": 1, "snap_TX": 0, "snap_WI": 0})
    cal.to_csv(folder / "calendar.csv", index=False)
    rows, prices = [], []
    for store in ("CA_1", "TX_1"):
        for i, rate in enumerate((5.0, 0.1, 1.0)):
            units = rng.poisson(rate, DAYS)
            first_week = 0
            if i == 2:                                   # launched late: no price and no sales before day 700
                units[:700], first_week = 0, 100
            rows.append([f"I{i}_{store}_evaluation", f"I{i}", "D1", "C1", store, store[:2], *units])
            prices += [(store, f"I{i}", w, 2.5) for w in np.unique(week)[first_week:]]
    cols = ["id", "item_id", "dept_id", "cat_id", "store_id", "state_id"] + [f"d_{d + 1}" for d in range(DAYS)]
    ev = pd.DataFrame(rows, columns=cols)
    ev.to_csv(folder / "sales_train_evaluation.csv", index=False)
    ev[cols[:6 + 1913]].to_csv(folder / "sales_train_validation.csv", index=False)
    pd.DataFrame(prices, columns=["store_id", "item_id", "wm_yr_wk", "sell_price"]).to_csv(
        folder / "sell_prices.csv", index=False)
    return ev


def make_favorita(folder):
    folder.mkdir(parents=True)
    d = [x for x in pd.date_range("2017-01-01", "2017-08-15").strftime("%Y-%m-%d") if x != "2017-03-01"]
    pd.DataFrame([(i, x, 1, "DAIRY", 10.0 + i % 7, 0) for i, x in enumerate(d)],
                 columns=["id", "date", "store_nbr", "family", "sales", "onpromotion"]).to_csv(folder / "train.csv", index=False)
    t = pd.date_range("2017-08-16", "2017-08-31").strftime("%Y-%m-%d")
    pd.DataFrame([(1000 + i, x, 1, "DAIRY", 0) for i, x in enumerate(t)],
                 columns=["id", "date", "store_nbr", "family", "onpromotion"]).to_csv(folder / "test.csv", index=False)
    (folder / "stores.csv").write_text("store_nbr,city,state,type,cluster\n1,Quito,Pichincha,D,13\n")
    (folder / "holidays_events.csv").write_text(
        "date,type,locale,locale_name,description,transferred\n"
        "2017-05-01,Holiday,National,Ecuador,Moved away,True\n2017-05-02,Transfer,National,Ecuador,Real day,False\n"
        "2017-05-03,Work Day,National,Ecuador,Work,False\n2017-05-04,Holiday,Local,Quito,Here,False\n"
        "2017-05-05,Holiday,Local,Guayaquil,Elsewhere,False\n")
    pd.DataFrame({"date": d, "store_nbr": 1, "transactions": range(len(d))}).to_csv(folder / "transactions.csv", index=False)
    pd.DataFrame({"date": d, "dcoilwtico": [None if i % 5 == 0 else 40 + i for i in range(len(d))]}).to_csv(
        folder / "oil.csv", index=False)


@pytest.fixture(scope="module")
def processed(tmp_path_factory):
    data = tmp_path_factory.mktemp("data")
    ev = make_m5(data / "raw" / "m5")
    make_favorita(data / "raw" / "favorita")
    # validation would rewrite docs/ in the repository, so call the checks without the report
    code = ("import sys; sys.path.insert(0, r'%s')\nfrom supplysense.quality import CHECKS\n"
            "from supplysense.common import connect\nimport json\n"
            "print(json.dumps({n: CHECKS[n](connect())['rules'] for n in ('m5', 'favorita')}))" % ROOT)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                       env={**os.environ, "SUPPLYSENSE_DATA_DIR": str(data)})
    assert p.returncode == 0, p.stderr
    for script in ("clean_datasets.py", "preprocess_datasets.py"):
        r = run(script, data, "m5", "favorita")
        assert r.returncode == 0, r.stderr
    return data, ev, json.loads(p.stdout)


def q(data, rel, sql):
    f = (data / "processed" / rel).as_posix()
    return duckdb.sql(sql.replace("@", f"read_parquet('{f}')")).df()


def test_no_rule_fails_on_good_files(processed):
    assert [r for rs in processed[2].values() for r in rs if r["bad"] and r["severity"] == "error"] == []


def test_m5_units_survive_the_unpivot(processed):
    data, ev, _ = processed
    got = q(data, "m5/model/daily/*.parquet", "SELECT store_id, item_id, count(*) n, sum(units) u FROM @ GROUP BY ALL ORDER BY ALL")
    want = ev.set_index(["store_id", "item_id"]).filter(like="d_").drop(columns="dept_id", errors="ignore").sum(axis=1)
    assert (got.n == DAYS).all()
    assert list(got.u) == list(want.sort_index())


def test_m5_split_is_chronological_with_equal_horizons(processed):
    s = q(processed[0], "m5/model/daily/*.parquet",
          "SELECT split, min(date) lo, max(date) hi, count(DISTINCT date) n FROM @ GROUP BY 1").set_index("split")
    assert s.hi["train"] < s.lo["valid"] <= s.hi["valid"] < s.lo["test"]
    assert s.n["valid"] == s.n["test"] == 28


def test_m5_unlisted_days_are_marked_and_excluded_from_classes(processed):
    data = processed[0]
    d = q(data, "m5/model/daily/CA_1.parquet", "SELECT count(*) n FROM @ WHERE item_id='I2' AND NOT is_listed AND date < '2012-12-29'")
    assert d.n[0] == 700
    c = q(data, "m5/model/demand_classes.parquet", "SELECT * FROM @ WHERE store_id='CA_1'").set_index("item_id")
    assert c.listed_days["I2"] == DAYS - 56 - 700
    assert c.demand_class["I0"] == "smooth"
    assert c.demand_class["I1"] in ("intermittent", "lumpy")


def test_favorita_holidays_respect_transfers_and_place(processed):
    d = q(processed[0], "favorita/model/daily.parquet", "SELECT date::VARCHAR d, national_holiday n, local_holiday l FROM @ "
          "WHERE date BETWEEN '2017-05-01' AND '2017-05-05' ORDER BY 1")
    assert list(d.n) == [False, True, False, False, False]
    assert list(d.l) == [False, False, False, True, False]


def test_favorita_uses_only_past_oil_and_transactions(processed):
    data = processed[0]
    model = q(data, "favorita/model/daily.parquet", "SELECT date, transactions_lag16 t, oil_lag16 o, split FROM @ ORDER BY date")
    raw_t = pd.read_csv(data / "raw/favorita/transactions.csv", parse_dates=["date"]).set_index("date").transactions
    raw_o = pd.read_csv(data / "raw/favorita/oil.csv", parse_dates=["date"]).set_index("date").dcoilwtico.dropna()
    for r in model.itertuples():
        cutoff = r.date - pd.Timedelta(days=16)
        assert (pd.isna(r.t) and cutoff not in raw_t.index) or r.t == raw_t[cutoff]
        past = raw_o[raw_o.index <= cutoff]
        assert (pd.isna(r.o) and past.empty) or r.o == past.iloc[-1]
    assert model[model.split == "kaggle_test"].t.notna().all()


def test_bad_m5_values_are_reported(tmp_path):
    from supplysense.common import connect
    from supplysense.quality import check_m5
    make_m5(tmp_path / "m5")
    f = tmp_path / "m5" / "sales_train_evaluation.csv"
    df = pd.read_csv(f)
    df.loc[0, "d_5"] = -3
    df.to_csv(f, index=False)
    bad = {r["rule"] for r in check_m5(connect(), tmp_path / "m5")["rules"] if r["bad"] and r["severity"] == "error"}
    assert "sales_train_evaluation: units are whole and not negative" in bad
    assert "validation file equals the first 1,913 days of evaluation" in bad
