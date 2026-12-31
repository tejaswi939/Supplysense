"""Festivals and promotions: measured effects, planned changes, seasons and trends."""
from datetime import date, timedelta

import numpy as np
import pytest
from sqlalchemy import text

from app.models import Company, DemandEvent
from app.services import events, forecasting as fc
from test_forecasts import TODAY, code, make, quick, sell  # noqa: F401


def ago(n):
    return str(TODAY - timedelta(days=n))


def festival(shop, first, last, **more):
    return shop.ok("POST", "/events", **{"kind": "festival", "name": "Diwali", "starts": first, "ends": last} | more)


def test_the_effect_is_measured_against_ordinary_days(db, shop):
    # 10 a day, but 20 a day on days 40 to 34 before today
    sell(db, shop, [(n, shop.product, 20 if 34 <= n <= 40 else 10, 5) for n in range(1, 120)])
    e = festival(shop, ago(40), ago(34))["effect"]
    assert (e["units"], e["usual_units"], e["change"], e["days_compared"], e["shared"]) == (140, 70, 1, 56, [])
    # an event in the days before must not count as ordinary
    sell(db, shop, [(n, shop.product, 90, 5) for n in range(50, 53)])
    assert shop.ok("GET", "/events")[0]["effect"]["change"] < 1
    festival(shop, ago(52), ago(50), kind="promotion", name="Offer")
    found = {r["name"]: r["effect"] for r in shop.ok("GET", "/events")}
    assert found["Diwali"]["change"] == 1 and found["Diwali"]["days_compared"] == 53
    # an event for another category touches one for all products, but not one for this product
    other = shop.ok("POST", "/categories", name="Tea")["id"]
    festival(shop, ago(33), ago(20), name="Tea week", category_id=other)
    row = next(r for r in shop.ok("GET", "/events") if r["name"] == "Diwali")
    assert row["effect"]["days_compared"] == 39
    own = {k: row[k] for k in ("kind", "name", "starts", "ends")} | {"product_id": shop.product}
    assert shop.ok("PUT", f"/events/{row['id']}", **own)["effect"]["days_compared"] == 53
    assert shop.ok("GET", "/events")[0]["effect"] is None                    # nothing of it was ever sold


def test_no_effect_is_claimed_without_enough_days(db, shop):
    sell(db, shop, [(n, shop.product, 10, 10) for n in range(1, 60)])
    assert festival(shop, ago(3), str(TODAY))["effect"] is None               # not over yet
    assert festival(shop, ago(100), ago(90))["effect"] is None                # before the first sale
    festival(shop, ago(59), ago(31), name="a")
    assert festival(shop, ago(30), ago(25), name="b")["effect"]["days_compared"] == 21      # 24 later days, without the event of the last 3


def test_promotions_show_the_value_of_sales_too(db, shop):
    sell(db, shop, [(n, shop.product, 10, 10) for n in range(1, 80)])
    db.execute(text("UPDATE sales_order_items i SET discount_rate = 0.5, qty_ordered = 15 FROM sales_orders o WHERE o.id = i.order_id "
                    "AND o.order_date BETWEEN :a AND :b"), {"a": TODAY - timedelta(days=36), "b": TODAY - timedelta(days=30)})
    e = festival(shop, ago(36), ago(30), kind="promotion", name="Half price")["effect"]
    assert (e["change"], e["sales_change"]) == (0.5, -0.25)


def test_planned_events_change_the_forecast(db, shop):
    sell(db, shop, [(n, shop.product, 10, 10) for n in range(1, 150)])
    plain = make(shop)
    assert plain["latest"]["metrics"]["events"] == [] and not plain["plans_changed"]
    day = lambda k: str(TODAY + timedelta(days=k))  # noqa: E731
    e = festival(shop, day(5), day(9), expected_change=0.5)
    festival(shop, day(9), day(9), name="Offer", kind="promotion", product_id=shop.product, expected_change=1)
    festival(shop, day(5), day(9), name="No number yet")
    festival(shop, ago(2), day(4), name="Already running", expected_change=3)
    assert shop.ok("GET", "/forecasts/summary")["plans_changed"]
    now = make(shop)
    assert [x["name"] for x in now["latest"]["metrics"]["events"]] == ["Diwali", "Offer"] and not now["plans_changed"]
    f = {x["start"]: x for x in shop.ok("GET", f"/forecasts/series?warehouse_id={shop.wh}&product_id={shop.product}")["forecast"]}
    base = f[day(4)]["mean"]
    assert [round(f[day(k)]["mean"] / base, 2) for k in (4, 5, 8, 9, 10)] == [1, 1.5, 1.5, 3, 1]
    assert f[day(5)]["p90"] >= f[day(5)]["mean"] * 0.9
    shop.ok("DELETE", f"/events/{e['id']}")
    assert shop.ok("GET", "/forecasts/summary")["plans_changed"]


def test_a_week_or_month_gets_its_share_of_the_event():
    e = [DemandEvent(starts=date(2026, 3, 2), ends=date(2026, 3, 8), expected_change=1, category_id=7)]
    of = lambda starts, grain: events.factors(e, np.array([1, 2]), {1: 7, 2: 8}, starts, grain).round(3).tolist()  # noqa: E731
    assert of([date(2026, 2, 23), date(2026, 3, 2)], "week") == [[1, 2], [1, 1]]
    assert of([date(2026, 2, 1), date(2026, 3, 1)], "month") == [[1, round(1 + 7 / 31, 3)], [1, 1]]


def test_rules_roles_and_companies(shop, register):
    body = {"kind": "festival", "name": "X", "starts": ago(5), "ends": ago(6)}
    assert shop.call("POST", "/events", **body).status_code == 422
    ok = body | {"ends": ago(1)}
    assert shop.call("POST", "/events", **ok, category_id=shop.cat, product_id=shop.product).status_code == 422
    e = shop.ok("POST", "/events", **ok, category_id=shop.cat)
    assert e["scope"] == "Snacks"
    changed = shop.ok("PUT", f"/events/{e['id']}", **ok, expected_change=0.25)
    assert (changed["scope"], changed["expected_change"]) == ("All products", 0.25)
    other = register("Other", "o@other.example")
    assert shop.call("GET", "/events", other).json() == []
    assert shop.call("DELETE", f"/events/{e['id']}", other).status_code == 404
    assert shop.call("POST", "/events", other, **ok, product_id=shop.product).status_code == 422
    assert shop.call("POST", "/events", shop.sign_in("Viewer"), **ok).status_code == 403


def test_festival_dates_for_the_states_of_the_company(shop, db):
    company = db.get(Company, shop.ok("GET", "/company")["id"])
    names = lambda: {(f["name"], str(f["day"])) for f in events.festivals(db, company, date(2026, 1, 1), date(2026, 12, 31))}  # noqa: E731
    assert {("Diwali", "2026-11-08"), ("Dussehra", "2026-10-20"), ("Holi", "2026-03-04"), ("Christmas", "2026-12-25")} <= names()
    shop.ok("PATCH", f"/warehouses/{shop.wh}", state="TG")                    # the older code TS is found too
    assert ("Ugadi", "2026-03-19") in names() and not any(n == "Onam" for n, _ in names())
    first = shop.ok("GET", "/events/festivals")[0]
    festival(shop, first["starts"], first["ends"], name=first["name"])
    assert first not in shop.ok("GET", "/events/festivals")


def test_seasons(db, shop):
    assert shop.ok("GET", "/events/seasons")["weekdays"] == []
    sell(db, shop, [(n, shop.product, 10, 10) for n in range(1, 100) if (TODAY - timedelta(days=n)).weekday() != 6])
    s = shop.ok("GET", "/events/seasons")
    index = {w["key"]: w["index"] for w in s["weekdays"]}
    assert index[6] == 0 and index[0] == pytest.approx(7 / 6, abs=0.03)
    assert 2 <= len(s["months"]) <= 3 and all(m["start"].endswith("-01") for m in s["months"])


def test_trend_and_pattern(db, shop):
    rng = np.random.default_rng(3)
    assert fc.trend(np.arange(10, 22.0))[0] == "rising" and fc.trend(np.arange(22, 10, -1.0))[0] == "falling"
    assert fc.trend(np.full(12, 5.0)) == ("steady", 0) and fc.trend(np.zeros(12)) is None and fc.trend(np.ones(7)) is None
    # noise without a trend is rarely called one
    assert np.mean([fc.trend(rng.poisson(50, 12).astype(float))[0] != "steady" for _ in range(1000)]) < 0.02
    x = np.full(60, 5.0)
    assert fc.demand_class(x) == "smooth" and fc.demand_class(np.where(np.arange(60) % 3, 0, x)) == "intermittent"
    big = np.where(np.arange(60) % 6, 1.0, 40.0)
    assert fc.demand_class(big) == "erratic" and fc.demand_class(np.where(np.arange(60) % 2, 0, big)) == "lumpy"
    assert fc.demand_class(np.zeros(60)) is None
    sell(db, shop, [(n, shop.product, 60 - 0.5 * (n // 7), 1) for n in range(1, 150)])
    make(shop)
    row, = shop.ok("GET", "/forecasts")["items"]
    assert (row["pattern"], row["trend"]) == ("smooth", "rising") and 0 < row["trend_per_week"] < 0.05


def test_events_touch_only_when_they_share_products():
    E = lambda **k: DemandEvent(**{"category_id": None, "product_id": None} | k)  # noqa: E731
    touch = lambda a, b: events._touch(a, b, {5: 1, 6: 2})  # noqa: E731
    assert touch(E(), E(product_id=5)) and touch(E(category_id=1), E(product_id=5))
    assert not touch(E(category_id=2), E(product_id=5)) and not touch(E(product_id=6), E(product_id=5)) and not touch(E(category_id=1), E(category_id=2))


def test_without_events_nothing_changes():
    assert (events.factors([], np.array([1]), {1: 1}, [date(2026, 1, 1), date(2026, 1, 2)], "day") == 1).all()
