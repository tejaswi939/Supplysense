"""Forecast runs through the API, on orders in the database."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, insert, select, text

from app.models import ForecastResult, ForecastRun, SalesOrder, SalesOrderItem
from app.services import forecast_runs, forecasting

TODAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(forecasting, "TREES", 5)


def sell(db, shop, sales, status="delivered"):
    """sales: (days ago, product, ordered, supplied)"""
    company = shop.ok("GET", "/company")["id"]
    n = db.scalar(select(func.count()).select_from(SalesOrder))
    ids = db.scalars(insert(SalesOrder).returning(SalesOrder.id, sort_by_parameter_order=True), [
        dict(company_id=company, number=f"T-{n + i}", retailer_id=shop.retailer, warehouse_id=shop.wh, status=status,
             order_date=TODAY - timedelta(days=ago)) for i, (ago, *_) in enumerate(sales)]).all()
    db.execute(insert(SalesOrderItem).returning(SalesOrderItem.id), [
        dict(company_id=company, order_id=o, product_id=p, qty_ordered=q, qty_fulfilled=f, unit_price=1, gst_rate=0)
        for o, (_, p, q, f) in zip(ids, sales)]).all()


@pytest.fixture
def history(db, shop):
    """150 days: 6 ordered but only 4 supplied every second day."""
    sell(db, shop, [(ago, shop.product, 6, 4) for ago in range(1, 151, 2)])
    return shop


def make(shop, grain="day"):
    r = shop.call("POST", "/forecasts/runs", grain=grain)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "running"
    return shop.ok("GET", f"/forecasts/summary?grain={grain}")


def code(r):
    return r.status_code, r.json()["error"]["code"]


def test_too_little_history_is_explained(db, shop):
    assert shop.ok("GET", "/forecasts/summary") == {"latest": None, "newest": None, "plans_changed": False, "periods": 0, "periods_needed": 112}
    sell(db, shop, [(ago, shop.product, 1, 1) for ago in range(1, 51)])
    r = shop.call("POST", "/forecasts/runs", grain="day")
    assert code(r) == (422, "not_enough_history") and "There are 50." in r.json()["error"]["message"]
    assert db.scalar(select(func.count()).select_from(ForecastRun)) == 0
    assert code(shop.call("GET", "/forecasts")) == (404, "no_forecast")


def test_daily_forecast_counts_unmet_demand_and_empty_days(history, db):
    got = make(history)
    run = got["latest"]
    assert run["status"] == "done" and got["newest"]["id"] == run["id"] and run["horizon"] == 28
    assert run["trained_until"] == str(TODAY - timedelta(days=1))
    m = run["metrics"]
    assert (m["periods"], m["series"], m["too_new"], len(m["tests"])) == (149, 1, 0, 3)
    assert m["tests"][-1]["date_to"] == run["trained_until"]
    assert {r["method"] for r in m["mean"]} >= {"croston", "tsb", "recent_average", "seasonal_naive", "exponential_smoothing"}
    row, = history.ok("GET", "/forecasts")["items"]
    assert row["before"] == 84                                      # 14 orders of 6 in 28 days, supplied or not
    assert row["expected"] == pytest.approx(84, rel=0.25)           # 3 a day, not 6 and not 2
    s = history.ok("GET", f"/forecasts/series?warehouse_id={history.wh}&product_id={history.product}")
    assert len(s["history"]) == 90 and len(s["forecast"]) == 28
    assert s["history"][-1] == {"start": str(TODAY - timedelta(days=1)), "ordered": 6, "short": 2}
    assert s["history"][-2] == {"start": str(TODAY - timedelta(days=2)), "ordered": 0, "short": 0}
    assert s["forecast"][0]["start"] == str(TODAY)
    assert all(0 <= f["p10"] <= f["p50"] <= f["p90"] for f in s["forecast"])
    # percentiles of several series cannot be added up
    assert history.ok("GET", "/forecasts/series")["forecast"][0]["p90"] is None


@pytest.mark.parametrize("grain,days,horizon", [("week", 240, 8), ("month", 370, 3)])
def test_weeks_and_months_are_whole(db, shop, grain, days, horizon):
    sell(db, shop, [(ago, shop.product, 2, 2) for ago in range(1, days)])
    run = make(shop, grain)["latest"]
    end = TODAY - timedelta(days=TODAY.weekday()) if grain == "week" else TODAY.replace(day=1)
    assert (run["status"], run["horizon"], run["trained_until"]) == ("done", horizon, str(end - timedelta(days=1)))
    s = shop.ok("GET", f"/forecasts/series?grain={grain}")
    assert [f["start"] for f in s["forecast"]] == [str(forecast_runs.add(end, k, grain)) for k in range(horizon)]
    if grain == "week":
        assert {h["ordered"] for h in s["history"]} == {14}
        assert s["forecast"][0]["mean"] == pytest.approx(14, rel=0.05)


def test_what_is_not_demand(history, db):
    before = history.ok("GET", "/forecasts/summary")["periods"]
    sell(db, history, [(1, history.product, 900, 0)], "draft")
    sell(db, history, [(1, history.product, 900, 0)], "cancelled")
    sell(db, history, [(0, history.product, 900, 900)])             # today is not over
    make(history)
    assert history.ok("GET", "/forecasts/summary")["periods"] == before
    assert max(h["ordered"] for h in history.ok("GET", "/forecasts/series")["history"]) == 6


def test_new_and_switched_off_products(history, db):
    new, gone = history.add_product("NEW"), history.add_product("GONE")
    sell(db, history, [(ago, p, 5, 5) for p, first in ((new, 10), (gone, 140)) for ago in range(1, first)])
    history.ok("PATCH", f"/products/{gone}", is_active=False)
    m = make(history)["latest"]["metrics"]
    assert (m["series"], m["too_new"]) == (1, 1)
    assert [r["product_id"] for r in history.ok("GET", "/forecasts")["items"]] == [history.product]
    assert history.ok("GET", "/forecasts?q=nothing")["total"] == 0
    assert history.ok("GET", f"/forecasts?q=p1&warehouse_id={history.wh}&category_id={history.cat}")["total"] == 1


def test_one_run_at_a_time_and_a_stuck_run_is_given_up(history, db):
    company = history.ok("GET", "/company")["id"]
    run = ForecastRun(company_id=company, model_name="pending", grain="day", status="running", trained_until=TODAY, horizon=28)
    db.add(run)
    db.commit()                                     # the refused request below rolls back
    assert code(history.call("POST", "/forecasts/runs", grain="day")) == (409, "already_running")
    db.execute(text("UPDATE forecast_runs SET created_at = now() - interval '31 minutes'"))
    assert history.ok("GET", "/forecasts/summary")["newest"]["status"] == "failed"
    assert make(history)["latest"]["status"] == "done"


def test_a_failure_is_shown_and_keeps_the_last_forecast(history, db, monkeypatch):
    good = make(history)["latest"]["id"]
    monkeypatch.setattr(forecasting, "compare", lambda *a: 1 / 0)
    got = make(history)
    assert got["latest"]["id"] == good
    assert (got["newest"]["status"], got["newest"]["message"]) == ("failed", "Something went wrong on our side.")


def test_old_numbers_are_removed_but_scores_stay(history, db):
    ids = [make(history)["latest"]["id"] for _ in range(forecast_runs.KEEP + 1)]
    assert set(db.scalars(select(ForecastResult.run_id).distinct())) == set(ids[1:])
    assert db.scalar(select(func.count()).select_from(ForecastRun).where(ForecastRun.metrics.is_not(None))) == len(ids)


def test_roles_and_companies(history, register):
    make(history)
    viewer, sales = history.sign_in("Viewer"), history.sign_in("Sales", "s@acme.example")
    assert history.call("GET", "/forecasts", viewer).json()["total"] == 1
    assert history.call("POST", "/forecasts/runs", viewer, grain="day").status_code == 403
    assert history.call("GET", "/forecasts", sales).status_code == 403
    other = register("Other", "other@other.example")
    assert history.call("GET", "/forecasts/summary", other).json()["latest"] is None
    assert code(history.call("GET", f"/forecasts/series?product_id={history.product}&warehouse_id={history.wh}", other)) == (404, "no_forecast")
