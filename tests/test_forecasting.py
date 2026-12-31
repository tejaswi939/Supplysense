import numpy as np
import pandas as pd
import pytest

from supplysense import forecasting as fc

H, T = 28, 500


@pytest.fixture
def data():
    r = np.random.default_rng(0)
    n = 6
    return {"units": r.poisson(2, (n, T)).astype("float32"), "price": np.full((n, T), 2.0, "float32"),
            "listed": np.ones((n, T), bool), "snap": np.zeros(T, "float32"), "event": np.zeros(T, "float32"),
            "dates": pd.Series(pd.date_range("2015-01-01", periods=T)), "dept": np.zeros(n), "cat": np.zeros(n)}


def test_features_ignore_everything_from_the_forecast_window_on(data):
    days = np.arange(T - H, T)
    before = fc.build_features(data, days, H)
    data["units"][:, T - H:] = 999
    np.testing.assert_array_equal(before, fc.build_features(data, days, H))


def test_lags_point_at_the_right_day(data):
    data["units"][:] = np.arange(T)
    f = fc.build_features(data, np.array([400]), H)[0]
    at = lambda k: f[fc.FEATURES.index(k)]
    assert (at("lag_0"), at("lag_7"), at("mean_7")) == (372, 365, 369)
    assert at("same_weekday_mean_8") == 372 - 24.5


def test_simple_methods_use_only_the_past(data):
    s = T - H
    a = fc.simple_forecasts(data["units"], s, H, 0.1, [0.1, 0.5, 0.9])
    last_week = data["units"][:, s - 7:s].copy()
    data["units"][:, s:] = 999
    b = fc.simple_forecasts(data["units"], s, H, 0.1, [0.1, 0.5, 0.9])
    for k in a:
        np.testing.assert_array_equal(a[k], b[k])
    np.testing.assert_array_equal(a["seasonal_naive"][:, 7:14], last_week)
    assert abs(a["tsb"].mean() - 2) < 0.6 and abs(a["exponential_smoothing"].mean() - 2) < 0.6


def test_calibration_reaches_the_target_on_new_data():
    r = np.random.default_rng(1)
    qs, scale, groups = [0.1, 0.5, 0.9], np.ones(400), np.repeat(["a", "b"], 200)
    y1, y2 = (r.normal(10, 2, (400, 28)) for _ in range(2))
    narrow = np.stack([np.full((400, 28), v) for v in (9.5, 10, 10.5)])
    q = fc.apply_calibration(narrow, fc.calibrate(y1, narrow, scale, groups, qs), scale, groups)
    s = fc.quantile_scores(y2, q, qs)
    assert abs(s["coverage_p10_p90"] - 0.8) < 0.02 and abs(s["share_at_or_below_p90"] - 0.9) < 0.02


def test_scores_by_hand():
    y, f = np.array([[0.0, 4.0]]), np.array([[1.0, 2.0]])
    assert fc.point_scores(y, f) == {"wape": 0.75, "bias": -0.25}
    assert fc.pinball(y, f, 0.9).tolist() == [[pytest.approx(0.1), pytest.approx(1.8)]]
