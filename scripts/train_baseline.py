"""Train and score the P10/P50/P90 baseline on one M5 store; writes docs/FORECAST_BASELINE.md.

    python scripts/train_baseline.py [--store CA_1]
Periods, oldest first: fit -> 28 days to stop training -> 28 days (valid) to calibrate -> 28 days test, scored once.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

import _bootstrap  # noqa: F401
import lightgbm as lgb
import numpy as np
import pandas as pd

from supplysense import forecasting as fc
from supplysense.common import CONFIG, DOCS, PROCESSED, connect, load_yaml, now_iso, write_parquet
from supplysense.docs_gen import table


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    conf = load_yaml(CONFIG / "pipeline.yaml")
    cfg, h = conf["forecast"], int(conf["m5"]["horizon_days"])
    ap.add_argument("--store", default=cfg["store"])
    store = ap.parse_args().store
    if not (PROCESSED / "m5/model/daily" / f"{store}.parquet").exists():
        print(f"no processed data for store {store}")
        return 2
    t0 = time.time()
    d = fc.load_store(store)
    y, qs, groups = d["units"], cfg["quantiles"], d["demand_class"]
    test, valid = (np.flatnonzero(d["split"] == s) for s in ("test", "valid"))
    stop = np.arange(valid[0] - h, valid[0])
    fit = np.arange(stop[0] - int(cfg["fit_days"]), stop[0])

    def rows(days):
        keep = d["listed"][:, days].ravel()              # unlisted days say nothing about demand
        return fc.build_features(d, days, h)[keep], y[:, days].ravel()[keep]

    X, target = rows(fit)
    kw = dict(feature_name=fc.FEATURES, categorical_feature=fc.CATEGORICAL, free_raw_data=True)
    base = {**cfg["params"], "num_threads": cfg["num_threads"], "seed": cfg["seed"], "deterministic": True,
            "force_row_wise": True, "verbose": -1}
    data = lgb.Dataset(X, target, params=base, **kw).construct()
    Xs, ys = rows(stop)
    watch = lgb.Dataset(Xs, ys, reference=data, **kw).construct()
    n_fit = len(target)
    del X
    print(f"{n_fit:,} rows ready, {time.time() - t0:.0f}s", flush=True)
    out = PROCESSED / "forecast" / store
    out.mkdir(parents=True, exist_ok=True)
    models = []
    for a in qs:
        m = lgb.train({**base, "objective": "quantile", "alpha": a, "metric": "quantile"}, data, int(cfg["max_trees"]),
                      valid_sets=[watch], callbacks=[lgb.early_stopping(int(cfg["early_stopping"]), verbose=False)])
        m.save_model(out / f"p{int(a * 100)}.txt")
        models.append(m)
        print(f"P{int(a * 100)}: {m.best_iteration} trees, {time.time() - t0:.0f}s", flush=True)

    def predict(days):
        F = fc.build_features(d, days, h)
        q = np.stack([m.predict(F).reshape(len(y), len(days)) for m in models])
        return np.sort(np.maximum(q, 0), axis=0)

    # recent sales level before each window, used to size the calibration shift
    scale = lambda s: 0.5 + y[:, s - 28:s].mean(axis=1)
    shift = fc.calibrate(y[:, valid], predict(valid), scale(valid[0]), groups, qs)
    raw = predict(test)
    cal = fc.apply_calibration(raw, shift, scale(test[0]), groups)
    truth = y[:, test].astype("float64")
    simple = fc.simple_forecasts(y, test[0], h, float(cfg["smoothing"]), qs)

    mid = qs.index(0.5)
    points = {k: simple[k] for k in ("seasonal_naive", "exponential_smoothing", "tsb")}
    bands = {k: simple[k] for k in ("weekday_quantiles", "recent_56_quantiles")} | {
        "lightgbm_raw": raw, "lightgbm_calibrated": cal}
    points |= {k + " (P50)": v[mid] for k, v in bands.items()}
    P = {k: fc.point_scores(truth, v) for k, v in points.items()}
    Q = {k: fc.quantile_scores(truth, v, qs) for k, v in bands.items()}
    loss = lambda q: sum(fc.pinball(truth, q[i], a) for i, a in enumerate(qs))
    gains = {k: {"reduction": 1 - loss(cal).sum() / loss(bands[k]).sum(),
                 "interval": fc.improvement_interval(loss(cal), loss(bands[k]), cfg["seed"])}
             for k in ("weekday_quantiles", "recent_56_quantiles")}
    by_class = {g: {"series": int((groups == g).sum()), "units_per_day": float(truth[groups == g].mean()),
                    **fc.quantile_scores(truth[groups == g], cal[:, groups == g], qs),
                    "best_simple_pinball": min(fc.quantile_scores(truth[groups == g], bands[k][:, groups == g], qs)
                                               ["pinball_mean"] for k in gains)} for g in np.unique(groups)}
    gain = models[mid].feature_importance("gain")
    top = [(fc.FEATURES[i], float(gain[i] / gain.sum())) for i in np.argsort(-gain)[:8]]
    day = lambda i: str(d["dates"][int(i)].date())
    result = {"dataset": "M5 (observed, Walmart US)", "store": store, "run_at": now_iso(), "series": len(y),
              "fit_rows": n_fit, "periods": {k: [day(v[0]), day(v[-1])] for k, v in
                                           dict(fit=fit, stop=stop, calibrate=valid, test=test).items()},
              "trees": [m.best_iteration for m in models], "zero_share_test": float((truth == 0).mean()),
              "point": P, "quantile": Q, "gain_vs_simple": gains, "by_class": by_class, "top_features_p50": top,
              "seconds": round(time.time() - t0)}
    (out / "metrics.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    n = len(y)
    frame = pd.DataFrame({"item_id": np.repeat(d["item"], h), "date": np.tile(d["dates"][test].to_numpy(), n),
                          "units": truth.ravel(), **{f"p{int(a * 100)}": cal[i].ravel() for i, a in enumerate(qs)}})
    con = connect()
    write_parquet(con, frame, out / "test_forecasts.parquet", ["date"])
    con.close()
    report(result)
    print(json.dumps({k: result[k] for k in ("periods", "trees", "zero_share_test", "point", "quantile",
                                             "gain_vs_simple", "by_class", "top_features_p50", "seconds")}, indent=1))
    return 0


def report(r: dict) -> None:
    pct = lambda v: f"{100 * v:.1f}%"
    p = r["periods"]
    text = ["<!-- Generated by scripts/train_baseline.py -->\n", f"# Forecast baseline: M5 store {r['store']}\n",
            f"{r['series']:,} items, observed US data, run {r['run_at'][:10]}. Fit {p['fit'][0]} to {p['fit'][1]}, stopping "
            f"period {p['stop'][0]} to {p['stop'][1]}, calibration {p['calibrate'][0]} to {p['calibrate'][1]}. "
            f"**Test {p['test'][0]} to {p['test'][1]}, not used for any choice.** {pct(r['zero_share_test'])} of test "
            "item-days have zero sales.\n", "## P10/P50/P90\n",
            table(["Method", "Mean pinball loss", "P10 loss", "P50 loss", "P90 loss", "Inside P10-P90 (target 80%)", "Below P10", "At or below P90 (target 90%)",
                   "Mean width"], [[k, *(f"{v[c]:.4f}" for c in ("pinball_mean", "pinball_p10", "pinball_p50", "pinball_p90")),
                                    pct(v["coverage_p10_p90"]), pct(v["share_below_p10"]),
                                    pct(v["share_at_or_below_p90"]), f"{v['mean_width']:.2f}"]
                                   for k, v in r["quantile"].items()]),
            *(f"- **{q.upper()}: a simple method beats LightGBM** on this test.\n" for q in ("p10", "p50", "p90")
              if min(v[f"pinball_{q}"] for k, v in r["quantile"].items() if not k.startswith("lightgbm"))
              < r["quantile"]["lightgbm_calibrated"][f"pinball_{q}"]),
            "Lower pinball loss is better. When P10 is zero nothing can fall below it, so coverage above 80% is expected "
            "for slow items; judge the band by the P90 column.\n",
            *(f"- Calibrated LightGBM against {k}: loss {pct(v['reduction'])} lower (95% interval {pct(v['interval'][0])} to "
              f"{pct(v['interval'][1])}, resampling items).\n" for k, v in r["gain_vs_simple"].items()),
            "## Single-number forecasts\n",
            table(["Method", "WAPE", "Bias"], [[k, pct(v["wape"]), f"{100 * v['bias']:+.1f}%"] for k, v in r["point"].items()]),
            "A median is lower than the average when many days are zero, so P50 methods show negative bias. Use P50 as a "
            "typical day, never as expected demand for ordering.\n", "## By demand class (calibrated)\n",
            table(["Class", "Items", "Units per day", "Pinball", "Best simple", "At or below P90"], [
                [g, v["series"], f"{v['units_per_day']:.2f}", f"{v['pinball_mean']:.4f}", f"{v['best_simple_pinball']:.4f}",
                 pct(v["share_at_or_below_p90"])] for g, v in r["by_class"].items()]),
            "## Limits\n\n- One store and one 28-day test period; other periods can differ.\n"
            "- Prices, events and SNAP days are treated as known in advance.\n"
            "- Sales, not true demand: stockouts are not visible in M5.\n"
            "- US data. This says nothing about accuracy for Indian shops.\n"]
    (DOCS / "FORECAST_BASELINE.md").write_text("\n".join(text), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
