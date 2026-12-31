"""Forecast methods and their rolling-origin comparison. No database here: arrays in, arrays out.

Demand is [series, period]. NaN means "not sold there yet" and is never treated as zero demand. A forecast made at origin
`s` may only use periods before `s`.

Two questions, scored separately: how much will be ordered on average (mean), and how far can it swing (P10, P50, P90).
The mean is judged by squared error. Judged by absolute error, the median would win, and it is far too low when many days
have no sales.
"""
from dataclasses import dataclass

import numpy as np

QUANTILES = (0.1, 0.5, 0.9)
MAX_ROWS = 300_000                  # training rows; larger companies are sampled
BAND_ROWS = 100_000                 # enough for P10 to P90: more rows took three times as long and scored the same
MIN_ROWS = 500                      # below this LightGBM has too little to learn from
PARAMS = {"learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 40, "feature_fraction": 0.8, "lambda_l2": 1.0,
          "max_bin": 127, "num_threads": 4, "seed": 7, "deterministic": True, "force_row_wise": True, "verbose": -1}
TREES = 150


@dataclass(frozen=True)
class Grain:
    horizon: int                    # periods to forecast, and the length of each test
    folds: int                      # tests at most; the newest one is never used to choose a method
    min_train: int                  # periods before the first test
    season: int                     # 7 days in a week; weeks and months have no shorter cycle
    young: int                      # a series needs this many periods before it is forecast
    recent: int                     # periods in the recent average
    spread: int                     # periods behind the simple P10 to P90 bands
    alpha: float                    # smoothing
    stride: int                     # distance between training origins
    windows: tuple[int, ...]        # averages offered to LightGBM
    year: int


GRAINS = {"day": Grain(28, 4, 56, 7, 28, 28, 56, 0.1, 7, (7, 28, 56, 182), 364),
          "week": Grain(8, 3, 12, 1, 4, 8, 26, 0.2, 1, (2, 4, 8, 26), 52),
          "month": Grain(3, 2, 4, 1, 2, 3, 12, 0.3, 1, (1, 2, 3, 6), 12)}


def folds(periods: int, g: Grain) -> list[int]:
    """Origins of the tests, oldest first. They do not overlap. Empty when the history is too short for two."""
    n = min(g.folds, (periods - g.min_train) // g.horizon)
    return [periods - g.horizon * k for k in range(n, 0, -1)] if n >= 2 else []


def periods_needed(g: Grain) -> int:
    return g.min_train + 2 * g.horizon


def _mean(x: np.ndarray, axis: int = 1) -> np.ndarray:
    """Mean of the known values; NaN when there are none."""
    n = (~np.isnan(x)).sum(axis=axis)
    return np.divide(np.nansum(x, axis=axis), n, out=np.full(n.shape, np.nan), where=n > 0)


def _quantiles(x: np.ndarray) -> np.ndarray:
    """[quantile, series] of [series, period]. NumPy's NaN-aware version is slow, so it only gets the rows that need it."""
    gaps = np.isnan(x).any(axis=1)
    out = np.empty((len(QUANTILES), len(x)))
    if (~gaps).any():
        out[:, ~gaps] = np.quantile(x[~gaps], QUANTILES, axis=1)
    if gaps.any():
        out[:, gaps] = np.nanquantile(x[gaps], QUANTILES, axis=1)
    return out


def simple_means(y: np.ndarray, s: int, g: Grain) -> dict[str, np.ndarray]:
    """Methods without training, each [series, horizon]."""
    past, steps = y[:, :s], np.arange(g.horizon)
    known = ~np.isnan(past)
    sold = known & (np.nan_to_num(past) > 0)
    size = np.nan_to_num(_mean(np.where(sold, past, np.nan)))
    share = sold.sum(axis=1) / np.maximum(known.sum(axis=1), 1)
    level = np.nan_to_num(_mean(past))
    gap = 1 / np.maximum(share, 1e-9)                   # Croston: periods between sales
    tsb_share, tsb_size, cr_size = share.copy(), size.copy(), size.copy()
    since = np.ones(len(y))
    a = g.alpha
    for t in range(s):
        k, hit, v = known[:, t], sold[:, t], np.nan_to_num(past[:, t])
        level = np.where(k, level + a * (v - level), level)
        tsb_share = np.where(k, tsb_share + a * (hit - tsb_share), tsb_share)
        tsb_size = np.where(hit, tsb_size + a * (v - tsb_size), tsb_size)
        cr_size = np.where(hit, cr_size + a * (v - cr_size), cr_size)
        gap = np.where(hit, gap + a * (since - gap), gap)
        since = np.where(hit, 1, since + k)
    flat = lambda v: np.repeat(v[:, None], g.horizon, axis=1)  # noqa: E731
    return {"seasonal_naive": past[:, s - g.season + steps % g.season], "recent_average": flat(_mean(past[:, -g.recent:])),
            "exponential_smoothing": flat(level), "tsb": flat(tsb_share * tsb_size),
            # the factor removes Croston's known upward bias (Syntetos and Boylan)
            "croston": flat(np.where(share > 0, (1 - a / 2) * cr_size / gap, 0))}


def simple_bands(y: np.ndarray, s: int, g: Grain) -> dict[str, np.ndarray]:
    """[quantile, series, horizon] from the series' own recent past."""
    past = y[:, max(0, s - g.spread):s]
    out = {"recent_range": np.repeat(_quantiles(past)[:, :, None], g.horizon, axis=2)}
    if g.season > 1:
        weeks = past.shape[1] // g.season
        by_day = past[:, -weeks * g.season:].reshape(len(y), weeks, g.season)
        q = np.stack([_quantiles(by_day[:, :, d]) for d in range(g.season)], axis=2)
        out["weekday_range"] = q[:, :, np.arange(g.horizon) % g.season]
    return out


def _features(y: np.ndarray, groups: np.ndarray, calendar: np.ndarray, s: int, g: Grain) -> np.ndarray:
    """[series, horizon, feature] as known at origin s. The first columns are the categories."""
    n, h = len(y), g.horizon
    past, steps = y[:, :s], np.arange(h)
    known = ~np.isnan(past)
    cols = [np.repeat(groups[:, j, None], h, axis=1) for j in range(groups.shape[1])]
    cols += [np.broadcast_to(calendar[s:s + h, j], (n, h)) for j in range(calendar.shape[1])]
    cols.append(np.broadcast_to(steps, (n, h)))
    weeks = min(8, s // g.season)
    same_day = _mean(past[:, s - weeks * g.season:].reshape(n, weeks, g.season))
    cols += [same_day[:, steps % g.season], past[:, s - g.season + steps % g.season]]
    last_year = s + steps - g.year
    cols.append(np.where(last_year >= 0, y[:, np.maximum(last_year, 0)], np.nan))
    window = past[:, -g.windows[1]:]
    sold = np.nan_to_num(past) > 0
    since = np.where(sold.any(axis=1), np.argmax(sold[:, ::-1], axis=1), s)
    level = _mean(window)
    flat = [_mean(past[:, -w:]) for w in g.windows]
    flat += [_mean(np.where(np.isnan(window), np.nan, window > 0)), np.sqrt(_mean((window - level[:, None]) ** 2)), since,
             known.sum(axis=1)]
    cols += [np.repeat(np.asarray(f, float)[:, None], h, axis=1) for f in flat]
    return np.stack(cols, axis=2).astype("float32")


def old_enough(y: np.ndarray, s: int, g: Grain) -> np.ndarray:
    return (~np.isnan(y[:, :s])).sum(axis=1) >= g.young


def lightgbm_forecasts(y, groups, calendar, s: int, g: Grain) -> tuple[np.ndarray, np.ndarray] | None:
    """(mean, bands) or None when the history is too small. One model for all series and steps ahead."""
    import lightgbm as lgb            # slow to import and only needed here

    origins = np.arange(s - 1, g.young - 1, -g.stride)
    origins = origins[origins >= g.season]
    if not len(origins):
        return None
    rng = np.random.default_rng(PARAMS["seed"])
    at_once = max(1, MAX_ROWS // (len(origins) * g.horizon))
    X, target = [], []
    for o in origins:
        rows = np.flatnonzero(old_enough(y, o, g))
        if len(rows) > at_once:
            rows = np.sort(rng.choice(rows, at_once, replace=False))
        if not len(rows):
            continue
        steps = min(g.horizon, s - o)                     # targets at or after s are the future: left out
        X.append(_features(y[rows, :s + g.horizon], groups[rows], calendar, o, g)[:, :steps].reshape(rows.size * steps, -1))
        target.append(y[rows, o:o + steps].ravel())
    if not X:
        return None
    X, target = np.concatenate(X), np.concatenate(target)
    if len(target) < MIN_ROWS or not target.sum() > 0:
        return None
    some = np.sort(rng.choice(len(target), BAND_ROWS, replace=False)) if len(target) > BAND_ROWS else slice(None)
    make = lambda rows: lgb.Dataset(X[rows], target[rows], categorical_feature=list(range(groups.shape[1])),  # noqa: E731
                                    params=PARAMS, free_raw_data=True).construct()
    every, sample = make(slice(None)), make(some)
    del X
    future = _features(y, groups, calendar, s, g)
    shape, flat = future.shape[:2], future.reshape(-1, future.shape[2])
    fit = lambda data, **kw: np.maximum(lgb.train({**PARAMS, **kw}, data, TREES).predict(flat).reshape(shape), 0)  # noqa: E731
    mean = fit(every, objective="tweedie", tweedie_variance_power=1.3)
    return mean, np.sort(np.stack([fit(sample, objective="quantile", alpha=q) for q in QUANTILES]), axis=0)


def forecasts(y, groups, calendar, s: int, g: Grain) -> tuple[dict, dict]:
    """Every method at origin s: ({name: mean}, {name: bands})."""
    means, bands = simple_means(y, s, g), simple_bands(y, s, g)
    if learned := lightgbm_forecasts(y, groups, calendar, s, g):
        means["lightgbm"], bands["lightgbm"] = learned
    return means, bands


def demand_class(daily: np.ndarray) -> str | None:
    """Syntetos and Boylan: how often something is sold, and how much the quantity varies. None: too few sales to tell."""
    size = daily[daily > 0]
    if len(size) < 5:
        return None
    rare, uneven = len(daily) / len(size) >= 1.32, (size.std() / size.mean()) ** 2 >= 0.49
    return {(False, False): "smooth", (True, False): "intermittent", (False, True): "erratic", (True, True): "lumpy"}[rare, uneven]


def trend(weekly: np.ndarray) -> tuple[str, float] | None:
    """(rising, falling or steady; change per week relative to the middle week). Mann-Kendall test: "steady" unless a pattern
    this clear would come up by chance in fewer than 1 of 100 products. Ties count as neither up nor down."""
    n = len(weekly)
    if n < 8 or not np.median(weekly) > 0:
        return None
    i, j = np.triu_indices(n, 1)
    s = np.sign(weekly[j] - weekly[i]).sum()
    ties = np.unique(weekly, return_counts=True)[1]
    var = (n * (n - 1) * (2 * n + 5) - (ties * (ties - 1) * (2 * ties + 5)).sum()) / 18
    z = (s - np.sign(s)) / np.sqrt(var) if var > 0 else 0.0
    slope = float(np.median((weekly[j] - weekly[i]) / (j - i)) / np.median(weekly))         # Theil-Sen
    return ("rising" if z > 0 else "falling") if abs(z) > 2.576 else "steady", slope


def mean_scores(y: np.ndarray, f: np.ndarray) -> dict[str, float]:
    """Relative to demand, so that companies and periods can be compared."""
    total = y.sum() or 1.0
    return {"rmse": float(np.sqrt(((y - f) ** 2).mean()) * y.size / total), "wape": float(np.abs(y - f).sum() / total),
            "bias": float((f - y).sum() / total)}


def band_scores(y: np.ndarray, q: np.ndarray) -> dict[str, float]:
    loss = sum(np.maximum(a * (y - f), (a - 1) * (y - f)).sum() for a, f in zip(QUANTILES, q)) / len(QUANTILES)
    return {"pinball": float(loss / (y.sum() or 1.0)), "below_p10": float((y < q[0]).mean()),
            "within_p90": float((y <= q[2]).mean())}


def compare(y, groups, calendar, g: Grain) -> dict:
    """Test every method on several past periods. The newest test only checks the winner; it does not choose it."""
    origins = folds(y.shape[1], g)
    kinds = {"mean": (mean_scores, "rmse"), "band": (band_scores, "pinball")}
    seen = {k: [] for k in kinds}
    for s in origins:
        rows = old_enough(y, s, g)
        truth = y[rows, s:s + g.horizon]
        # the methods never see the test period: it is blanked, not just ignored
        hidden = np.concatenate([y[rows, :s], np.full(truth.shape, np.nan)], axis=1)
        for kind, made in zip(kinds, forecasts(hidden, groups[rows], calendar, s, g)):
            seen[kind].append((truth, made))
    out = {}
    for kind, (score, key) in kinds.items():
        names = [m for m in seen[kind][0][1] if all(m in made for _, made in seen[kind])]
        cells = lambda part, m: (np.concatenate([t.ravel() for t, _ in part]),  # noqa: E731
                                 np.concatenate([made[m].reshape(*made[m].shape[:-2], -1) for _, made in part], axis=-1))
        rows = [{"method": m, "choice": score(*cells(seen[kind][:-1], m)), "check": score(*cells(seen[kind][-1:], m))}
                for m in names]
        rows.sort(key=lambda r: r["choice"][key])
        out[kind] = rows
    return {"origins": origins, **out}
