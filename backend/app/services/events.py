"""Festivals and promotions: what past ones did to demand, and what planned ones do to the forecast.

An event changes the forecast only by the percentage that the user entered. The measured effect of earlier events helps to
choose it. It is not applied by itself: a few festivals in one or two years are too little to learn an effect from.
"""
from collections import defaultdict
from datetime import date, timedelta

import numpy as np
from sqlalchemy import Float, func, select
from sqlalchemy.orm import Session

from ..models import Category, Company, DemandEvent, Product, SalesOrder, SalesOrderItem, Warehouse
from . import forecast_runs as runs
from .forecasting import GRAINS

BASE_DAYS = 28                  # ordinary days compared with, on each side of the event
MIN_BASE = 14
# name in the `holidays` library: (days before it with changed demand, only in these states)
FESTIVALS = {"Diwali": (14, None), "Dussehra": (8, None), "Holi": (5, None), "Id-ul-Fitr": (10, None), "Id-ul-Zuha": (5, None), "Christmas": (7, None),
             "Ganesh Chaturthi": (7, None), "Sankranti": (7, None), "Pongal": (7, ("TN", "PY")), "Ugadi": (5, ("TS", "TG", "AP", "KA")), "Onam": (7, ("KL",)),
             "Raksha Bandhan": (4, None), "Janmashtami": (4, None)}


def festivals(db: Session, company: Company, start: date, end: date) -> list[dict]:
    """Dates to choose from, for the states of the warehouses. Dates that follow the moon can shift by a day."""
    import holidays

    known = holidays.India.subdivisions
    states = {s.upper() for s in db.scalars(select(Warehouse.state).distinct().where(Warehouse.company_id == company.id, Warehouse.state.is_not(None)))}
    states = {next((k for k in ("TG", "TS") if k in known), s) if s in ("TG", "TS") else s for s in states}
    count = defaultdict(int)                            # states per festival and date
    for state in sorted(states & set(known)) or [None]:
        cal = holidays.India(subdiv=state, years=range(start.year, end.year + 1), language="en_IN", categories=holidays.India.supported_categories)
        for day, names in cal.items():
            for name in (n.strip() for n in names.split(";")):
                for key, (_, only) in FESTIVALS.items():
                    # "Dussehra (Saptami)" and "Holika Dahan" are days before the festival itself
                    hit = key in name and not (key == "Dussehra" and "(" in name) and not (key == "Holi" and name != "Holi") and not (key == "Christmas" and name != "Christmas")
                    if hit and start <= day <= end and (only is None or state in only):
                        count[key, day] += 1
    # where the states differ by a day or two, the date of most states, or else the earlier one
    days = [(k, d) for k, d in count if not any(o == k and e != d and abs((e - d).days) <= 7 and (-count[o, e], e) < (-count[k, d], d) for o, e in count)]
    return [{"name": k, "day": d, "starts": d - timedelta(days=FESTIVALS[k][0]), "ends": d} for k, d in sorted(days, key=lambda f: (f[1], f[0]))]


def _daily(db: Session, company_id: int, start: date, end: date, scope: tuple) -> dict[date, tuple[float, float]]:
    """(units ordered, their value after discount) per day, for one category, one product or everything."""
    S, I = SalesOrder, SalesOrderItem
    category, product = scope
    stmt = (select(S.order_date, func.sum(I.qty_ordered).cast(Float), func.sum(I.qty_ordered * I.unit_price * (1 - I.discount_rate)).cast(Float))
            .join(I, I.order_id == S.id).where(S.company_id == company_id, S.status.in_(runs.DEMAND), S.order_date >= start, S.order_date < end))
    if product:
        stmt = stmt.where(I.product_id == product)
    elif category:
        stmt = stmt.join(Product, Product.id == I.product_id).where(Product.category_id == category)
    return {d: (u, v) for d, u, v in db.execute(stmt.group_by(S.order_date))}


def _touch(a: DemandEvent, b: DemandEvent, category_of: dict[int, int]) -> bool:
    """Whether two events change the demand for some of the same products."""
    place = lambda e: (e.category_id or category_of.get(e.product_id), e.product_id)  # noqa: E731
    (ca, pa), (cb, pb) = place(a), place(b)
    return (ca is None or cb is None or ca == cb) and (pa is None or pb is None or pa == pb)


def effects(db: Session, company: Company, events: list[DemandEvent]) -> dict[int, dict]:
    """Demand during past events against ordinary days before and after them, weekday by weekday. None: cannot be said."""
    span = runs.span(db, company, "day")
    past = [e for e in events if span and span.first <= e.starts and e.ends < span.end]
    if not past:
        return {}
    others = db.scalars(select(DemandEvent).where(DemandEvent.company_id == company.id)).all()
    category_of = dict(db.execute(select(Product.id, Product.category_id).where(Product.id.in_([e.product_id for e in others if e.product_id]))).all())
    scopes = defaultdict(list)
    for e in past:
        scopes[e.category_id, e.product_id].append(e)
    out = {}
    for scope, group in scopes.items():
        reach = timedelta(days=BASE_DAYS)
        sales = _daily(db, company.id, max(span.first, min(e.starts for e in group) - reach), min(span.end, max(e.ends for e in group) + reach + timedelta(days=1)), scope)
        for e in group:
            busy = [o for o in others if o.id != e.id and _touch(e, o, category_of)]
            free = [d for k in range(1, BASE_DAYS + 1) for d in (e.starts - timedelta(days=k), e.ends + timedelta(days=k))
                    if span.first <= d < span.end and not any(o.starts <= d <= o.ends for o in busy)]
            by_day = defaultdict(list)
            for d in free:
                by_day[d.weekday()].append(sales.get(d, (0.0, 0.0)))
            days = [e.starts + timedelta(days=k) for k in range((e.ends - e.starts).days + 1)]
            if len(free) < MIN_BASE or any(d.weekday() not in by_day for d in days):
                continue
            usual = [sum(np.mean([v[i] for v in by_day[d.weekday()]]) for d in days) for i in (0, 1)]
            real = [sum(sales.get(d, (0.0, 0.0))[i] for d in days) for i in (0, 1)]
            if usual[0] <= 0 or usual[1] <= 0:
                continue
            out[e.id] = {"units": real[0], "usual_units": round(usual[0], 1), "change": round(real[0] / usual[0] - 1, 4),
                         "sales_change": round(real[1] / usual[1] - 1, 4), "days_compared": len(free),
                         "shared": sorted({o.name for o in busy if o.starts <= e.ends and o.ends >= e.starts})}
    return out


def planned(db: Session, company_id: int, until: date, grain: str) -> list[DemandEvent]:
    """Events that change a forecast made from the orders until `until`. One that has begun by then is left out: the latest
    sales already contain it."""
    end = runs.add(runs.start_of(until + timedelta(days=1), grain), GRAINS[grain].horizon, grain)
    E = DemandEvent
    return list(db.scalars(select(E).where(E.company_id == company_id, E.expected_change.is_not(None), E.starts > until, E.starts < end)
                           .order_by(E.starts, E.id)))


def summary(events: list[DemandEvent]) -> list[dict]:
    """What is stored with a forecast, to show it and to see later whether the plans have changed."""
    return [{"id": e.id, "name": e.name, "starts": str(e.starts), "ends": str(e.ends), "category_id": e.category_id, "product_id": e.product_id,
             "change": float(e.expected_change)} for e in events]


def factors(events: list[DemandEvent], products: np.ndarray, category_of: dict[int, int], starts: list[date], grain: str) -> np.ndarray:
    """[series, period]: what the forecast is multiplied by. Events at the same time multiply each other."""
    ends = [*starts[1:], runs.add(starts[-1], 1, grain)]
    days = np.array([starts[0] + timedelta(days=k) for k in range((ends[-1] - starts[0]).days)])
    daily = np.ones((len(products), len(days)))
    categories = np.array([category_of[p] for p in products.tolist()])
    for e in events:
        rows = products == e.product_id if e.product_id else categories == e.category_id if e.category_id else np.ones(len(products), bool)
        daily[np.ix_(rows, (days >= e.starts) & (days <= e.ends))] *= 1 + float(e.expected_change)
    return np.stack([daily[:, (days >= a) & (days < b)].mean(axis=1) for a, b in zip(starts, ends)], axis=1)


def seasons(db: Session, company: Company, category_id: int | None, product_id: int | None) -> dict:
    """Demand by weekday and by month, 1.0 being an average day."""
    span = runs.span(db, company, "day")
    if span is None or span.periods("day") < 28:
        return {"date_from": None, "date_to": None, "weekdays": [], "months": []}
    sales = _daily(db, company.id, span.first, span.end, (category_id, product_id))
    units = {span.first + timedelta(days=k): 0.0 for k in range(span.periods("day"))} | {d: u for d, (u, _) in sales.items()}
    average = sum(units.values()) / len(units) or 1.0
    week, month = defaultdict(list), defaultdict(list)
    for d, u in units.items():
        week[d.weekday()].append(u)
        month[d.replace(day=1)].append(u)
    whole = lambda m: (runs.add(m, 1, "month") - m).days  # noqa: E731
    return {"date_from": span.first, "date_to": span.end - timedelta(days=1),
            "weekdays": [{"key": k, "index": round(sum(v) / len(v) / average, 3)} for k, v in sorted(week.items())],
            "months": [{"start": m, "index": round(sum(v) / len(v) / average, 3)} for m, v in sorted(month.items()) if len(v) == whole(m)]}


def named(db: Session, events: list[DemandEvent]) -> dict[int, str]:
    """What each event is about, in words."""
    pick = lambda model, ids: dict(db.execute(select(model.id, model.name).where(model.id.in_({i for i in ids if i}))).all())  # noqa: E731
    c, p = pick(Category, [e.category_id for e in events]), pick(Product, [e.product_id for e in events])
    return {e.id: p[e.product_id] if e.product_id else c[e.category_id] if e.category_id else "All products" for e in events}
