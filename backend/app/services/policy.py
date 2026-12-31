"""Compares two ordering rules on the same past demand. A simulation: it says nothing about what the company really did.

Both rules see the same demand (what retailers ordered, supplied or not), start with the same stock, buy from the same
suppliers and meet the same delivery times, drawn at random from each supplier's mean and variation. Every draw is one run.

    yours         every `check_every` days: below `order_below` days of demand, fill up to `fill_to` days
    supplysense   the order level of the Replenishment page, with the settings last used there

Both know only the demand before the day they decide, as the average of the last 28 days. The app itself uses the forecast,
which cannot be repeated for every past day here, so its real result can differ. What is not in stock counts as a lost sale.
Left out for both rules: budget, warehouse space, expiry, transfers and maximum stock.
"""
import math
from datetime import date, timedelta
from statistics import NormalDist

import numpy as np
from sqlalchemy import Float, select
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import Company, Product, Warehouse
from . import forecast_runs, replenishment

AVERAGE, SPREAD = 28, 84        # days behind the average and the variation of demand
SETTLE = 56                     # days simulated before the costs are counted, so that the starting stock matters less
RUNS = 20


def simulate(y, order_at, up_to, every, minimum, lead, start: np.ndarray, first: int, group) -> dict:
    """y: [series, day] of demand. order_at, up_to: [series, day] in units, as known on the morning of that day.
    lead: [run, series, day], the days an order takes if it is placed then. Costs are counted from day `first` on."""
    runs, n, days = lead.shape
    stock = np.repeat(start[None], runs, axis=0)
    arrives = np.zeros((runs, n, days + int(lead.max()) + 1))
    coming = np.zeros((runs, n))
    lost, held, orders = np.zeros((runs, n)), np.zeros((runs, n)), np.zeros(runs)
    r, i = np.indices((runs, n))
    groups = np.unique(group, return_inverse=True)[1]
    for t in range(days):
        stock += arrives[:, :, t]
        coming -= arrives[:, :, t]
        if t % every == 0:
            position = stock + coming
            need = np.ceil(up_to[:, t] - position - 1e-9)
            quantity = np.where((position < order_at[:, t]) & (need > 0), np.maximum(need, minimum), 0)
            np.add.at(arrives, (r, i, t + lead[:, :, t]), quantity)
            coming += quantity
            if t >= first:                              # everything for one warehouse from one supplier is one order
                placed = np.zeros((runs, groups.max() + 1), bool)
                np.logical_or.at(placed, (r, groups[i]), quantity > 0)
                orders += placed.sum(axis=1)
        sold = np.minimum(stock, y[:, t])
        stock -= sold
        if t >= first:
            lost += y[:, t] - sold
            held += stock
    return {"lost": lost, "held": held / (days - first), "orders": orders}


def known(y: np.ndarray, window: int, f) -> np.ndarray:
    """f over the `window` days before each day."""
    out = np.zeros_like(y)
    for t in range(1, y.shape[1]):
        out[:, t] = f(y[:, max(0, t - window):t], axis=1)
    return out


def compare(db: Session, company: Company, order_below: int, fill_to: int, check_every: int, days: int, warehouse_id: int | None = None) -> dict:
    span = forecast_runs.span(db, company, "day")
    whole = days + SETTLE
    if span is None or span.periods("day") < whole + AVERAGE:
        raise ApiError(409, "not_enough_history", f"This needs {whole + AVERAGE} days of sales. There are {span.periods('day') if span else 0}.")
    span.first = max(span.first, span.end - timedelta(days=whole + SPREAD))
    past = forecast_runs.load(db, company.id, "day", span)
    used = replenishment.settings_of(company)
    offers = replenishment.best_offers(db, company, used["late_weight"])
    before = past.y.shape[1] - whole
    keep = [k for k, (w, p) in enumerate(past.keys.tolist()) if warehouse_id in (None, w)]
    use = [k for k in keep if past.keys[k, 1] in offers and (~np.isnan(past.y[k, :before])).sum() >= AVERAGE]
    if not use:
        raise ApiError(409, "nothing_to_compare", "No product has enough sales and a supplier with a known lead time.")
    y, keys = np.nan_to_num(past.y[use]), past.keys[use].tolist()
    o = [offers[p] for _, p in keys]
    price = {i: (float(c), float(s)) for i, c, s in db.execute(select(Product.id, Product.purchase_cost, Product.selling_price).where(Product.company_id == company.id))}
    rate = dict(db.execute(select(Warehouse.id, Warehouse.holding_rate_annual.cast(Float)).where(Warehouse.company_id == company.id)).all())
    cost, margin = np.array([price[p][0] for _, p in keys]), np.array([price[p][1] - price[p][0] for _, p in keys])
    holding = None if any(rate[w] is None for w, _ in keys) else np.array([rate[w] for w, _ in keys])
    mean, sd = np.array([x.lead for x in o]), np.array([x.lead_sd or 0.0 for x in o])
    minimum = np.array([x.minimum for x in o])
    group = np.unique(np.array([(w, x.supplier_id) for (w, _), x in zip(keys, o)]), axis=0, return_inverse=True)[1].ravel()

    per_day, spread = known(y, AVERAGE, np.mean), known(y, SPREAD, np.std)
    y, per_day, spread = y[:, before:], per_day[:, before:], spread[:, before:]
    # one draw per supplier, warehouse and day: goods ordered together arrive together, under both rules
    draws = np.random.default_rng(7).standard_normal((RUNS, group.max() + 1, whole))[:, group]
    lead = np.maximum(1, np.rint(mean[None, :, None] + sd[None, :, None] * np.clip(draws, -3, 3))).astype(int)
    review, service = used["review_days"], used["service_level"]
    wait = np.ceil(mean) + review
    level = per_day * wait[:, None] + NormalDist().inv_cdf(service) * np.sqrt(wait[:, None] * spread ** 2 + (per_day * sd[:, None]) ** 2)
    rules = {"yours": (per_day * order_below, per_day * fill_to, check_every), "supplysense": (level, level + per_day * review, review)}
    start = np.ceil(per_day[:, 0] * fill_to)
    demand, each, results, totals = y[:, SETTLE:].sum(), company.order_cost and float(company.order_cost), [], {}
    for name, (at, up, every) in rules.items():
        got = simulate(y, at, up, every, minimum, lead, start, SETTLE, group)
        parts = {"ordering": None if each is None else got["orders"] * each,
                 "holding": None if holding is None else (got["held"] * cost * holding).sum(axis=1) * days / 365,
                 "missed_profit": (got["lost"] * margin).sum(axis=1)}
        totals[name] = None if None in (each,) or holding is None else sum(parts.values())
        results.append({"name": name, "demand": demand, "supplied": 1 - got["lost"].sum(axis=1).mean() / demand if demand else 1.0,
                        "stock_value": (got["held"] * cost).sum(axis=1).mean(), "purchase_orders": got["orders"].mean(),
                        **{k: None if v is None else v.mean() for k, v in parts.items()}, "total": None if totals[name] is None else totals[name].mean()})
    return {"date_from": span.end - timedelta(days=days), "date_to": span.end - timedelta(days=1), "products": len(use), "left_out": len(keep) - len(use),
            "runs": RUNS, "cheaper_runs": None if totals["yours"] is None else int((totals["supplysense"] < totals["yours"]).sum()),
            "results": results, "service_level": service, "review_days": review}
