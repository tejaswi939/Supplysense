"""The simulation behind "Compare ordering rules"."""
from datetime import timedelta

import numpy as np
import pytest

from app.services import policy
from test_forecasts import code, sell
from test_replenishment import DAY, store                                         # noqa: F401


def run(y, at, up, every=1, minimum=0, lead=2, start=0, first=0, group=(0,)):
    y = np.atleast_2d(np.array(y, float))
    full = lambda v: np.broadcast_to(np.array(v, float).reshape(-1, 1), y.shape)  # noqa: E731
    return policy.simulate(y, full(at), full(up), every, np.full(len(y), minimum), np.full((1, *y.shape), lead), np.full(len(y), float(start)), first, np.array(group))


def test_a_small_example_by_hand():
    # 10 a day. Morning of day 0: 20 there, below 25, so 20 are ordered and arrive on day 2.
    # Evenings: 10, 0, then day 1 orders 40-(10+20)=10 for day 3, day 2: 20 there + 10 coming, orders 10 for day 4
    r = run([[10] * 5], at=35, up=40, start=20)
    assert r["lost"].tolist() == [[0]] and r["held"].tolist() == [[(10 + 0 + 10 + 10 + 10) / 5]]
    assert r["orders"].tolist() == [5]
    # nothing is ordered at all: 20 of 50 supplied
    r = run([[10] * 5], at=0, up=40, start=20)
    assert r["lost"].tolist() == [[30]] and r["orders"].tolist() == [0]
    # only the days after the start count
    assert run([[10] * 5], at=0, up=40, start=20, first=3)["lost"].tolist() == [[20]]


def test_minimum_and_goods_ordered_together():
    r = run([[1] * 3, [1] * 3], at=[5, 5], up=[6, 6], minimum=50, group=(0, 0))
    assert r["orders"].tolist() == [1]                                              # one order for both, and the minimum lasts
    assert run([[1] * 3, [1] * 3], at=[5, 5], up=[6, 6], minimum=50, group=(0, 1))["orders"].tolist() == [2]


def test_the_rule_of_a_day_knows_only_the_days_before():
    y = np.arange(10.0)[None]
    assert policy.known(y, 3, np.mean).tolist() == [[0, 0, 0.5, 1, 2, 3, 4, 5, 6, 7]]


def ask(shop, **q):
    return shop.call("GET", "/performance/policy?" + "&".join(f"{k}={v}" for k, v in q.items()))


def test_steady_demand_through_the_api(store, db):
    assert code(ask(store)) == (409, "not_enough_history")
    sell(db, store, [(n, store.product, 10, 10) for n in range(1, 200)])
    db.commit()                                     # the refused request below rolls back
    assert code(ask(store, order_below=30, fill_to=30)) == (422, "invalid_rule")
    r = ask(store, days=90, order_below=2, fill_to=5).json()                        # 4 days on the way, but ordered at 2 days left
    yours, ours = r["results"]
    assert (r["products"], r["left_out"], r["date_to"]) == (1, 0, str(DAY - timedelta(days=1)))
    assert yours["demand"] == ours["demand"] == 900
    # exact deliveries and steady demand: a week after filling up it is exactly at the order level, so every second week is enough
    assert ours["supplied"] == 1 and ours["missed_profit"] == 0 and ours["purchase_orders"] == pytest.approx(90 / 14, abs=1)
    assert yours["supplied"] < 0.8 and yours["missed_profit"] == pytest.approx((1 - yours["supplied"]) * 900 * 20)
    assert (ours["ordering"], ours["holding"], ours["total"], r["cheaper_runs"]) == (None, None, None, None)
    store.ok("PATCH", "/company", order_cost="100")
    store.ok("PATCH", f"/warehouses/{store.wh}", holding_rate_annual="0.2")
    r = ask(store, days=90, order_below=2, fill_to=5).json()
    yours, ours = r["results"]
    assert ours["holding"] == pytest.approx(ours["stock_value"] * 0.2 * 90 / 365) and ours["ordering"] == ours["purchase_orders"] * 100
    assert ours["total"] == pytest.approx(ours["ordering"] + ours["holding"] + ours["missed_profit"]) and r["cheaper_runs"] == 20
    # the same rule against itself costs the same: 11 days ordered at, 18 filled up to
    r = ask(store, days=90, order_below=11, fill_to=18, check_every=7).json()
    assert r["results"][0]["total"] == pytest.approx(r["results"][1]["total"], rel=0.01)


def test_who_may_compare(store):
    assert store.call("GET", "/performance/policy", store.sign_in("Viewer")).status_code == 403
