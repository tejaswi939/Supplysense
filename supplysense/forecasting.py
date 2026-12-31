"""Baseline daily forecasts for one M5 store: features, simple methods, calibration and scores.

Arrays are [series, day]. A window of `h` days starting at day `s` may use sales from days before `s` only.
Every sales feature is at least `h` days old, so one model serves all days of the horizon.
"""
from __future__ import annotations

import numpy as np

from .common import PROCESSED, connect, lit


def load_store(store: str) -> dict:
    con = connect()
    src = f"read_parquet({lit(PROCESSED / 'm5/model/daily' / (store + '.parquet'))})"
    df = con.execute(f"""SELECT item_id, dept_id, cat_id, date, units, sell_price, is_listed, snap, event_type_1,
                         event_type_2, split FROM {src} ORDER BY item_id, date""").df()
    classes = con.execute(f"SELECT item_id, demand_class FROM read_parquet("
                          f"{lit(PROCESSED / 'm5/model/demand_classes.parquet')}) WHERE store_id = {lit(store)} "
                          "ORDER BY item_id").df()
    con.close()
    n = df.item_id.nunique()
    t = len(df) // n
    grid = lambda c, kind: df[c].to_numpy(dtype=kind).reshape(n, t)
    first = df.iloc[:t]
    items = df.iloc[::t]
    if list(items.item_id) != list(classes.item_id):
        raise ValueError("series and demand classes do not line up")
    event = first.event_type_1.fillna("none").astype("category")
    return {"units": grid("units", "float32"), "price": grid("sell_price", "float32"), "listed": grid("is_listed", bool),
            "snap": first.snap.to_numpy("float32"), "event": event.cat.codes.to_numpy("float32"),
            "dates": first.date.reset_index(drop=True), "split": first.split.to_numpy(str),
            "item": items.item_id.to_numpy(str), "dept": items.dept_id.astype("category").cat.codes.to_numpy("float32"),
            "cat": items.cat_id.astype("category").cat.codes.to_numpy("float32"),
            "demand_class": classes.demand_class.to_numpy(str)}


def rolling_mean(x: np.ndarray, w: int) -> np.ndarray:
    """Mean of the w days ending at each day; missing until w days exist."""
    c = np.cumsum(np.pad(x.astype("float64"), ((0, 0), (1, 0))), axis=1)
    out = np.full(x.shape, np.nan, "float32")
    out[:, w - 1:] = (c[:, w:] - c[:, :-w]) / w
    return out


FEATURES = ["item", "dept", "cat", "weekday", "month", "day_of_month", "snap", "event", "event_tomorrow", "price",
            "price_vs_usual", "price_vs_last_week", "days_listed", "lag_0", "lag_7", "lag_14", "lag_21", "mean_7",
            "mean_28", "mean_56", "mean_182", "zero_share_28", "std_28", "same_weekday_mean_8"]
CATEGORICAL = ["item", "dept", "cat", "weekday", "event"]


def build_features(d: dict, days: np.ndarray, h: int) -> np.ndarray:
    """[series * len(days), features]. Prices, events and SNAP days are planned ahead, so same-day values are known."""
    u, p = d["units"], d["price"]
    n, t = u.shape
    out = np.empty((n, len(days), len(FEATURES)), "float32")
    put = lambda name, v: out.__setitem__((slice(None), slice(None), FEATURES.index(name)), v)

    def aged(x):                        # value as known h days before each requested day
        src = days - h
        return np.where(src >= 0, x[:, np.maximum(src, 0)], np.nan)

    put("item", np.arange(n)[:, None])
    put("dept", d["dept"][:, None])
    put("cat", d["cat"][:, None])
    dt = d["dates"].dt
    put("weekday", dt.day_of_week.to_numpy()[days])
    put("month", dt.month.to_numpy()[days])
    put("day_of_month", dt.day.to_numpy()[days])
    put("snap", d["snap"][days])
    put("event", d["event"][days])
    put("event_tomorrow", (d["event"] != d["event"][0])[np.minimum(days + 1, t - 1)])
    filled = np.nan_to_num(p)
    have = rolling_mean((~np.isnan(p)).astype("float32"), 182)
    usual = rolling_mean(filled, 182) / np.where(have > 0, have, np.nan)
    put("price", p[:, days])
    put("price_vs_usual", p[:, days] / usual[:, days])
    put("price_vs_last_week", p[:, days] / p[:, np.maximum(days - 7, 0)])
    put("days_listed", np.cumsum(d["listed"], axis=1)[:, days])
    for k in (0, 7, 14, 21):
        put(f"lag_{k}", np.where(days - h - k >= 0, u[:, np.maximum(days - h - k, 0)], np.nan))
    for w in (7, 28, 56, 182):
        put(f"mean_{w}", aged(rolling_mean(u, w)))
    put("zero_share_28", aged(rolling_mean((u == 0).astype("float32"), 28)))
    m = rolling_mean(u, 28)
    put("std_28", aged(np.sqrt(np.maximum(rolling_mean(u ** 2, 28) - m ** 2, 0))))
    # h is a multiple of 7, so h, h+7, ... days earlier fall on the same weekday
    put("same_weekday_mean_8", np.mean([np.where(days - h - 7 * k >= 0, u[:, np.maximum(days - h - 7 * k, 0)], np.nan)
                                        for k in range(8)], axis=0))
    return out.reshape(-1, len(FEATURES))


def simple_forecasts(units: np.ndarray, s: int, h: int, alpha: float, quantiles) -> dict[str, np.ndarray]:
    """Point methods [series, h] and quantile methods [quantile, series, h], from days before s."""
    past = units[:, :s].astype("float64")
    weekday = np.stack([past[:, s - 7 * k + np.arange(7)] for k in range(1, 9)])            # last 8 weeks [8, n, 7]
    cols = np.arange(h) % 7
    recent = past[:, -365:]
    level = recent[:, :28].mean(axis=1)
    prob = np.maximum((recent[:, :28] > 0).mean(axis=1), 0.01)
    size = np.where(level > 0, level / prob, 1.0)
    for y in recent[:, 28:].T:
        level += alpha * (y - level)
        prob += alpha * ((y > 0) - prob)
        size = np.where(y > 0, size + alpha * (y - size), size)
    flat = lambda v: np.repeat(v[:, None], h, axis=1)
    return {"seasonal_naive": weekday[0][:, cols], "exponential_smoothing": flat(level), "tsb": flat(prob * size),
            "weekday_quantiles": np.quantile(weekday, quantiles, axis=0)[:, :, cols],
            "recent_56_quantiles": np.repeat(np.quantile(past[:, -56:], quantiles, axis=1)[:, :, None], h, axis=2)}


def calibrate(y: np.ndarray, q: np.ndarray, scale: np.ndarray, groups: np.ndarray, quantiles) -> dict:
    """One-sided conformal shift per demand class, in units of `scale` (recent sales level). P50 is not moved."""
    shift = {}
    for g in np.unique(groups):
        m = groups == g
        for i, a in enumerate(quantiles):
            if a == 0.5:
                continue
            score = ((y[m] - q[i][m]) / scale[m][:, None]).ravel()
            k = min(np.ceil((len(score) + 1) * a) / len(score), 1.0)
            shift[g, i] = float(np.quantile(score, k, method="higher"))
    return shift


def apply_calibration(q: np.ndarray, shift: dict, scale: np.ndarray, groups: np.ndarray) -> np.ndarray:
    out = q.copy()
    for (g, i), v in shift.items():
        m = groups == g
        out[i][m] += v * scale[m][:, None]
    return np.sort(np.maximum(out, 0), axis=0)


def pinball(y, q, a) -> np.ndarray:
    return np.maximum(a * (y - q), (a - 1) * (y - q))


def point_scores(y, f) -> dict:
    return {"wape": float(np.abs(y - f).sum() / y.sum()), "bias": float((f - y).sum() / y.sum())}


def quantile_scores(y, q, quantiles) -> dict:
    losses = [float(pinball(y, q[i], a).mean()) for i, a in enumerate(quantiles)]
    return {**{f"pinball_p{int(a * 100)}": v for a, v in zip(quantiles, losses)}, "pinball_mean": float(np.mean(losses)),
            "coverage_p10_p90": float(((y >= q[0]) & (y <= q[-1])).mean()),
            "share_below_p10": float((y < q[0]).mean()), "share_at_or_below_p90": float((y <= q[-1]).mean()),
            "mean_width": float((q[-1] - q[0]).mean())}


def improvement_interval(loss_new, loss_old, seed: int, draws: int = 2000) -> list[float]:
    """95% interval of the relative loss reduction, resampling whole items."""
    a, b = loss_new.sum(axis=1), loss_old.sum(axis=1)
    rng = np.random.default_rng(seed)
    r = [1 - a[i].sum() / b[i].sum() for i in (rng.integers(0, len(a), len(a)) for _ in range(draws))]
    return [float(x) for x in np.quantile(r, [0.025, 0.975])]
