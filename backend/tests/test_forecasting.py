"""The methods themselves, without a database."""
from datetime import date

import numpy as np
import pytest

from app.services import forecast_runs as runs
from app.services import forecasting as fc

DAY = fc.GRAINS["day"]


def shops(n=30, t=200, seed=1):
    """Weekly pattern: busy on two days, nothing on the others."""
    rng = np.random.default_rng(seed)
    pattern = np.array([0, 6, 0, 0, 12, 0, 0])[np.arange(t) % 7]
    y = rng.poisson(pattern * rng.uniform(0.5, 2, n)[:, None]).astype(float)
    return y, np.zeros((n, 2)), runs.calendar(date(2026, 1, 5), t + 28, "day")


def test_tests_do_not_overlap_and_need_enough_history():
    assert fc.folds(200, DAY) == [88, 116, 144, 172]
    need = fc.periods_needed(DAY)
    assert fc.folds(need, DAY) == [56, 84] and fc.folds(need - 1, DAY) == []


def test_days_before_the_first_sale_are_not_zero_demand():
    y = np.full((1, 100), 5.0)
    y[0, :70] = np.nan
    means = fc.simple_means(y, 100, DAY)
    assert {k: round(float(v[0, 0]), 2) for k, v in means.items() if k != "croston"} == {
        "seasonal_naive": 5, "recent_average": 5, "exponential_smoothing": 5, "tsb": 5}
    assert (fc.simple_bands(y, 100, DAY)["recent_range"] == 5).all()


def test_croston_and_tsb():
    y = np.zeros((2, 200))
    y[0, 3::4] = 8                                      # 8 units every 4 days: 2 a day
    y[1, :100:2] = 4                                    # no longer sold since day 100
    means = fc.simple_means(y, 200, DAY)
    assert means["croston"][0, 0] == pytest.approx(2 * (1 - DAY.alpha / 2), rel=0.02)
    assert means["tsb"][0, 0] == pytest.approx(2, rel=0.25)
    assert means["tsb"][1, 0] < 0.01 < 1 < means["croston"][1, 0]       # why both are offered


def test_no_method_can_see_the_future():
    y, groups, days = shops()
    changed = y.copy()
    changed[:, 172:] = 999
    for a, b in zip(fc.forecasts(y, groups, days, 172, DAY), fc.forecasts(changed, groups, days, 172, DAY)):
        assert "lightgbm" in a
        for name in a:
            assert np.array_equal(a[name], b[name]), name


def test_the_newest_test_does_not_choose_the_method():
    y, groups, days = shops()
    changed = y.copy()
    changed[:, 172:] = np.random.default_rng(2).poisson(50, (30, 28))
    a, b = fc.compare(y, groups, days, DAY), fc.compare(changed, groups, days, DAY)
    for kind in ("mean", "band"):
        assert [(r["method"], r["choice"]) for r in a[kind]] == [(r["method"], r["choice"]) for r in b[kind]]
        assert a[kind][0]["check"] != b[kind][0]["check"]


def test_a_weekly_pattern_is_learned():
    y, groups, days = shops()
    found = fc.compare(y, groups, days, DAY)
    score = {r["method"]: r["check"]["rmse"] for r in found["mean"]}
    assert score["lightgbm"] < 0.6 * score["recent_average"]
    mean, band = fc.lightgbm_forecasts(y, groups, days, 200, DAY)
    assert (band >= 0).all() and (np.diff(band, axis=0) >= 0).all() and (mean >= 0).all()
    assert abs(found["mean"][0]["check"]["bias"]) < 0.1


def test_a_small_history_does_without_lightgbm():
    y, groups, days = shops(n=1, t=120)
    assert "lightgbm" not in fc.forecasts(y, groups, days, 60, DAY)[0]


def test_scores():
    y, f = np.array([0.0, 0, 4, 0]), np.array([1.0, 1, 1, 1])
    assert fc.mean_scores(y, f) == {"rmse": pytest.approx(3 ** 0.5), "wape": 1.5, "bias": 0.0}
    s = fc.band_scores(y, np.array([[0.0] * 4, [0] * 4, [2] * 4]))
    assert s == {"pinball": pytest.approx((0.4 + 2 + 1.8 + 0.6) / 3 / 4), "below_p10": 0, "within_p90": 0.75}


def test_periods():
    assert runs.add(date(2026, 11, 1), 3, "month") == date(2027, 2, 1)
    assert runs.add(date(2026, 1, 1), -1, "month") == date(2025, 12, 1)
    assert runs.start_of(date(2026, 12, 31), "week") == date(2026, 12, 28)
    assert runs.between(date(2025, 11, 1), date(2026, 2, 1), "month") == 3
