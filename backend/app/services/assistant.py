"""Answers questions from the company's own data.

There is no language model and no free SQL: fixed word patterns choose one of the calculations below, which are the same ones the pages
use. The answer always says what it covers, how it was calculated and which words of the question were not used, so a question
that was only half understood cannot pass for a full answer.
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable

from sqlalchemy import Float, func, literal, select
from sqlalchemy.orm import Session

from ..api import profit as profit_api, sales as sales_api
from ..core.errors import ApiError
from ..models import (Batch, Category, DeliveryRoute, Product, PurchaseOrder, Retailer, Supplier, User, Vehicle, Warehouse,
                      SalesOrder, WarehouseInventory)
from . import delivery, forecast_runs, performance, replenishment
from .stock import today

KINDS = {"warehouse": Warehouse, "category": Category, "supplier": Supplier, "retailer": Retailer, "product": Product}
TREND_DAYS = 28
FILLER = set("""a about all am an and any are at be been by can could did do does for from get give had has have how i in inventory is it last list
many may me might money most much my need now of on one ones or our please rate should show than that the their them there these they this to top total
us was we were what when which who whom will with would you your highest high biggest largest first current currently today product products item items
warehouse warehouses company business see tell find need per each batch batches vehicle vehicles delivery demand order orders unit units""".split())
# These change the meaning of a question. Answering without them would answer another question.
TURNS = r"\b(not|no|never|except|excluding|without|other than|compared?|comparison|versus|vs|difference|why|if|\w+n't)\b"


def inr(x) -> str:
    """Indian grouping: 12,34,567"""
    s = f"{abs(float(x)):.0f}"
    head, tail = s[:-3], s[-3:]
    while head:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return ("-" if float(x) <= -0.5 else "") + "₹" + tail


def n(x) -> str:
    return f"{float(x):,.1f}".rstrip("0").rstrip(".") if x is not None else "not known"


def pct(x) -> str:
    return "not known" if x is None else f"{x * 100:.1f}%"


def day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


@dataclass
class Ask:
    db: Session
    user: User
    text: str
    names: dict[str, tuple[int, str]]                                      # kind -> (id, name) found in the question
    used: list[tuple[int, int]]                                            # parts of the text that were understood
    limit: int = 10
    low: bool = False                                                      # the lowest instead of the highest

    @property
    def company(self):
        return self.user.company

    def id(self, kind: str) -> int | None:
        return self.names[kind][0] if kind in self.names else None

    def find(self, pattern: str) -> re.Match | None:
        if m := re.search(pattern, self.text):
            self.used.append(m.span())
        return m

    def where(self) -> str:
        return ", ".join(name for _, name in self.names.values()) or "whole company"

    def ahead(self, default: int = 7) -> int:
        """Days from today."""
        if m := self.find(r"\b(?:next|in|within|coming)\s+(\d{1,3})\s+(day|week|month)s?\b"):
            return max(1, int(m[1]) * {"day": 1, "week": 7, "month": 30}[m[2]])
        if m := self.find(r"\b(tomorrow|(?:next|this|coming) (?:week|month))\b"):
            return 1 if m[1] == "tomorrow" else 30 if "month" in m[1] else 7
        return default

    def past(self) -> tuple[date, date, str]:
        now = today(self.company)
        month = now.replace(day=1)
        if m := self.find(r"\b(?:last|past|previous)\s+(\d{1,3})\s+(day|week|month)s?\b"):
            start = now - timedelta(days=max(1, int(m[1]) * {"day": 1, "week": 7, "month": 30}[m[2]]) - 1)
            return start, now, f"{day(start)} to today"
        for pattern, start, end in ((r"\byesterday\b", now - timedelta(days=1), now - timedelta(days=1)), (r"\btoday\b", now, now),
                                    (r"\bthis week\b", now - timedelta(days=now.weekday()), now),
                                    (r"\blast week\b", now - timedelta(days=now.weekday() + 7), now - timedelta(days=now.weekday() + 1)),
                                    (r"\bthis month\b", month, now), (r"\blast month\b", (month - timedelta(days=1)).replace(day=1), month - timedelta(days=1)),
                                    (r"\bthis year\b", now.replace(month=1, day=1), now),
                                    (r"\blast year\b", date(now.year - 1, 1, 1), date(now.year - 1, 12, 31))):
            if self.find(pattern):
                return start, end, day(start) if start == end else f"{day(start)} to {day(end)}"
        return now - timedelta(days=29), now, "last 30 days"


@dataclass
class Answer:
    text: str
    how: str
    path: str                                                              # the page with the same figures
    scope: str
    columns: list[tuple[str, str]] = field(default_factory=list)           # (heading, text | qty | money | percent | date)
    rows: list[list] = field(default_factory=list)
    total: int = 0


@dataclass(frozen=True)
class Topic:
    key: str
    example: str
    patterns: tuple[str, ...]                                              # all of them must occur
    needs: tuple[str, ...]
    uses: tuple[str, ...]                                                  # names that can narrow the answer
    answer: Callable[[Ask], Answer]


def _cut(ask: Ask, rows: list) -> tuple[list, int]:
    return rows[:ask.limit], len(rows)


def _plural(k: int, one: str, many: str | None = None) -> str:
    return f"{k:,} {one if k == 1 else many or one + 's'}"


def _items(ask: Ask):
    """What the replenishment page starts from, narrowed to the names in the question."""
    _, items = replenishment.gather(ask.db, ask.company)
    cid = ask.user.company_id
    products = {i: (name, c) for i, name, c in ask.db.execute(select(Product.id, Product.name, Product.category_id).where(Product.company_id == cid))}
    places = dict(ask.db.execute(select(Warehouse.id, Warehouse.name).where(Warehouse.company_id == cid)).all())
    w, p, c = ask.id("warehouse"), ask.id("product"), ask.id("category")
    keep = [i for i in items if (w is None or i.warehouse_id == w) and (p is None or i.product_id == p) and (c is None or products[i.product_id][1] == c)]
    return items, keep, products, places


def stockout(ask: Ask) -> Answer:
    days = ask.ahead()
    _, items, products, places = _items(ask)
    risky = sorted((i for i in items if i.per_day > 0 and i.available < i.demand(days)), key=lambda i: (i.available / i.per_day, i.product_id, i.warehouse_id))
    rows, total = _cut(ask, [[products[i.product_id][0], places[i.warehouse_id], round(max(i.available, 0), 3), round(i.per_day, 2),
                              round(max(i.available, 0) / i.per_day, 1), round(i.incoming, 3)] for i in risky])
    reach = _plural(days, "day")
    text = (f"{_plural(total, 'product')} may run out within {reach} (counted per warehouse). First: {rows[0][0]} in {rows[0][1]}, which lasts {n(rows[0][4])} days." if rows
            else f"No product with a forecast is expected to run out within {reach}.")
    return Answer(text, "Free stock that is not expired, compared with the expected demand of the daily forecast. Goods on order are shown but not counted, because they may be late. Beyond the forecast the average day is repeated.",
                  "/replenishment", f"{ask.where()}, next {reach}",
                  [("Product", "text"), ("Warehouse", "text"), ("Free stock", "qty"), ("Expected per day", "qty"), ("Lasts, days", "qty"), ("On order", "qty")], rows, total)


def reorder(ask: Ask) -> Answer:
    everything, keep, products, places = _items(ask)
    used = replenishment.settings_of(ask.company)
    review, service, budget = used["review_days"], used["service_level"], used["budget"]
    chosen = {(i.warehouse_id, i.product_id) for i in keep}
    suppliers = dict(ask.db.execute(select(Supplier.id, Supplier.name).where(Supplier.company_id == ask.user.company_id)).all())
    # planned for everything, because spare stock is shared, and narrowed afterwards
    found = replenishment.plan(everything, review, service, None if budget is None else float(budget), replenishment.free_space(ask.db, ask.company))
    found = [r for r in found if (r["warehouse_id"], r["product_id"]) in chosen]
    plan, later = [r for r in found if not r["postponed"]], sum(bool(r["postponed"]) for r in found)
    plan.sort(key=lambda r: (not r["explanation"]["urgent"], r["explanation"]["days_left"] or 0))
    urgent = sum(r["explanation"]["urgent"] for r in plan)
    rows, total = _cut(ask, [[products[r["product_id"]][0], places[r["warehouse_id"]], r["quantity"],
                              suppliers[r["supplier_id"]] if r["supplier_id"] else f"Move from {places[r['from_warehouse_id']]}", "Yes" if r["explanation"]["urgent"] else "No"] for r in plan])
    text = (f"{_plural(total, 'product')} should be ordered or moved now (counted per warehouse), {urgent:,} of them urgent. First: {n(rows[0][2])} of {rows[0][0]} for {rows[0][1]}." if rows
            else "Nothing can be ordered now." if later else "Nothing needs to be ordered today.")
    if later:
        text += f" {_plural(later, 'more purchase does', 'more purchases do')} not fit into the warehouse space or the budget."
    return Answer(text, f"The rule of the Replenishment page: expected demand until the next order arrives, plus safety stock. You order every {review} days, service level {service:.0%}. "
                  "Products without a supplier and a known lead time are left out.", "/replenishment", ask.where(),
                  [("Product", "text"), ("Warehouse", "text"), ("Quantity", "qty"), ("From", "text"), ("Urgent", "text")], rows, total)


def _stock(ask: Ask) -> list[dict]:
    where = [m.id == ask.id(k) for k, m in (("warehouse", Warehouse), ("product", Product), ("category", Category)) if ask.id(k)]
    return performance.stock(ask.db, ask.company, *where)


def excess(ask: Ask) -> Answer:
    found = sorted((r for r in _stock(ask) if r["excess_value"] > 0), key=lambda r: -r["excess_value"])
    money = sum(r["excess_value"] for r in found)
    rows, total = _cut(ask, [[r["product_name"], r["warehouse_name"], r["on_hand"], r["on_hand"] if r["dead"] else round(r["excess"], 1), r["excess_value"]] for r in found])
    text = f"{inr(money)} is tied up in excess stock. The largest part is {rows[0][0]} in {rows[0][1]} with {inr(rows[0][4])}." if rows else "No stock is in excess: nothing lasts longer than 90 days."
    return Answer(text, "Excess is what lasts longer than 90 days at the sales of the last 90 days, plus all stock that did not sell. Valued at today's purchase cost.", "/reports/stock", ask.where(),
                  [("Product", "text"), ("Warehouse", "text"), ("In stock", "qty"), ("Excess", "qty"), ("Value of the excess", "money")], rows, total)


def dead(ask: Ask) -> Answer:
    S = SalesOrder
    first = ask.db.scalar(select(func.min(S.order_date)).where(S.company_id == ask.user.company_id, S.status != "cancelled"))
    if first is None or (today(ask.company) - first).days < performance.SALES_DAYS:
        raise ApiError(409, "too_little_history", f"This needs at least {performance.SALES_DAYS} days of sales.")
    found = sorted((r for r in _stock(ask) if r["dead"]), key=lambda r: -r["on_hand"])
    rows, total = _cut(ask, [[r["product_name"], r["warehouse_name"], r["on_hand"], r["last_sale"], r["oldest"]] for r in found])
    text = f"{_plural(total, 'product')} did not sell for 90 days (counted per warehouse). Most units: {rows[0][0]} in {rows[0][1]}." if rows else "Every product that has been in stock for more than 90 days was sold at least once in that time."
    return Answer(text, "In stock for more than 90 days without a sale in the last 90 days.", "/reports/stock", ask.where(),
                  [("Product", "text"), ("Warehouse", "text"), ("In stock", "qty"), ("Last sale", "date"), ("Oldest, days", "qty")], rows, total)


def on_hand(ask: Ask) -> Answer:
    found = _stock(ask)
    rows, total = _cut(ask, [[r["product_name"], r["warehouse_name"], r["on_hand"], r["expired"], r["days_left"] and round(r["days_left"], 1)] for r in found])
    text = f"{n(sum(r['on_hand'] for r in found))} units of {ask.names['product'][1]} are in stock, in {_plural(total, 'warehouse')}." if rows else f"{ask.names['product'][1]} is not in stock."
    return Answer(text, "The stock on the shelves now, including units reserved for orders. How long it lasts comes from the sales of the last 90 days.", "/inventory", ask.where(),
                  [("Product", "text"), ("Warehouse", "text"), ("In stock", "qty"), ("Of these expired", "qty"), ("Lasts, days", "qty")], rows, total)


def value(ask: Ask) -> Answer:
    if ask.id("product") or ask.id("category"):
        sums = defaultdict(float)
        for r in _stock(ask):
            sums[r["warehouse_name"]] += r["value"]
        found = list(sums.items())
    else:
        found = [(r["warehouse_name"], r["value"]) for r in performance.warehouses(ask.db, ask.company) if ask.id("warehouse") in (None, r["warehouse_id"])]
    found.sort(key=lambda r: r[1] if ask.low else -r[1])
    rows, total = _cut(ask, [list(r) for r in found])
    text = "There is no stock." if not found else f"{rows[0][0]} holds stock worth {inr(rows[0][1])}." if total == 1 else (
        f"{rows[0][0]} has the {'lowest' if ask.low else 'highest'} stock value: {inr(rows[0][1])} of {inr(sum(r[1] for r in found))} in all warehouses.")
    return Answer(text, "Sellable units on the shelves now, times today's purchase cost of each product.", "/profit", ask.where(), [("Warehouse", "text"), ("Stock value", "money")], rows, total)


def suppliers(ask: Ask) -> Answer:
    everyone = [s for s in performance.suppliers(ask.db, ask.company) if ask.id("supplier") in (None, s["supplier_id"])]
    best = ask.low or bool(ask.find(r"\b(best|fastest|most reliable|reliable|punctual)\b"))
    judged = sorted((s for s in everyone if s["delay_rate"] is not None), key=lambda s: (s["delay_rate"] if best else -s["delay_rate"], -s["completed"] - s["overdue"], s["supplier_name"]))
    rows, total = _cut(ask, [[s["supplier_name"], s["completed"] + s["overdue"], s["delay_rate"], s["overdue"], s["worst_delay"]] for s in judged])
    if rows:
        text = f"{rows[0][0]} has the {'lowest' if best else 'highest'} delay rate: {pct(rows[0][2])} of {_plural(rows[0][1], 'order')}."
        text += f" {_plural(len(everyone) - total, 'supplier')} cannot be judged yet." if len(everyone) > total else ""
    else:
        text = "The delay rate is not known for any supplier: no purchase order with an expected date has been completed or is overdue in the last 365 days."
    return Answer(text, "Orders of the last 365 days that were complete after their expected date or are overdue now, divided by all that were completed or are overdue.", "/reports/suppliers", ask.where(),
                  [("Supplier", "text"), ("Orders judged", "qty"), ("Late", "percent"), ("Overdue now", "qty"), ("Worst delay, days", "qty")], rows, total)


def purchases(ask: Ask) -> Answer:
    PO, now = PurchaseOrder, today(ask.company)
    late = bool(ask.find(r"\b(late|overdue|delayed)\b"))
    where = [PO.company_id == ask.user.company_id, PO.status.in_(("placed", "partially_received"))]
    where += [PO.expected_date < now] if late else []
    where += [c == ask.id(k) for k, c in (("supplier", PO.supplier_id), ("warehouse", PO.warehouse_id)) if ask.id(k)]
    found = ask.db.execute(select(PO.number, Supplier.name, Warehouse.name, PO.expected_date).join(Supplier, Supplier.id == PO.supplier_id).join(Warehouse, Warehouse.id == PO.warehouse_id)
                           .where(*where).order_by(PO.expected_date.nulls_last(), PO.id)).all()
    rows, total = _cut(ask, [[*r, (now - r[3]).days if r[3] and r[3] < now else 0] for r in found])
    text = f"{_plural(total, 'purchase order')} {'is' if total == 1 else 'are'} {'late' if late else 'on the way'}." if rows else f"No purchase order is {'late' if late else 'on the way'}."
    return Answer(text, "Orders that were placed and have not arrived completely. Drafts are not counted.", "/purchase-orders", ask.where(),
                  [("Order", "text"), ("Supplier", "text"), ("Warehouse", "text"), ("Expected", "date"), ("Days late", "qty")], rows, total)


def expiry(ask: Ask) -> Answer:
    days, now, B = ask.ahead(30), today(ask.company), WarehouseInventory
    where = [B.company_id == ask.user.company_id, B.on_hand > 0, Batch.expiry_date <= now + timedelta(days=days)]
    where += [c == ask.id(k) for k, c in (("product", B.product_id), ("warehouse", B.warehouse_id), ("category", Product.category_id)) if ask.id(k)]
    found = ask.db.execute(select(Product.name, Warehouse.name, Batch.code, B.on_hand.cast(Float), Batch.expiry_date).join(Batch, Batch.id == B.batch_id).join(Product, Product.id == B.product_id)
                           .join(Warehouse, Warehouse.id == B.warehouse_id).where(*where).order_by(Batch.expiry_date, B.id)).all()
    gone = sum(r[4] <= now for r in found)
    rows, total = _cut(ask, [list(r) for r in found])
    text = (f"{_plural(total, 'batch', 'batches')} with {n(sum(r[3] for r in found))} units expire within {_plural(days, 'day')}" + (f", {gone} of them already expired" if gone else "") + "." if rows
            else f"No batch in stock expires within {_plural(days, 'day')}.")
    return Answer(text, "Batches with stock and their expiry date. Stock without a batch has no date and is not counted.", "/inventory", f"{ask.where()}, next {_plural(days, 'day')}",
                  [("Product", "text"), ("Warehouse", "text"), ("Batch", "text"), ("Units", "qty"), ("Expires", "date")], rows, total)


def _trend(ask: Ask, up: bool) -> Answer:
    span = forecast_runs.span(ask.db, ask.company, "day")
    if span is None or span.periods("day") < 2 * TREND_DAYS:
        raise ApiError(409, "too_little_history", f"This needs at least {2 * TREND_DAYS} days of sales.")
    first, middle = span.end - timedelta(days=2 * TREND_DAYS), span.end - timedelta(days=TREND_DAYS)
    where = [m.id == ask.id(k) for k, m in (("warehouse", Warehouse), ("product", Product)) if ask.id(k)] + ([Product.category_id == ask.id("category")] if ask.id("category") else [])
    sums = defaultdict(lambda: [0.0, 0.0])
    for name, d, ordered, _ in forecast_runs.demand(ask.db, ask.user.company_id, "day", first, span.end, *where, by=(Product.name,)):
        sums[name][d >= middle] += ordered
    change = {k: round(b / a - 1, 6) for k, (a, b) in sums.items() if a >= 10}
    found = sorted((k for k, c in change.items() if (c >= 0.2 if up else c <= -0.2)), key=lambda k: (-change[k] if up else change[k], k))
    rows, total = _cut(ask, [[k, sums[k][0], sums[k][1], change[k]] for k in found])
    word = "growing" if up else "declining"
    text = (f"{_plural(total, 'product')} {'has' if total == 1 else 'have'} clearly {word} demand. Strongest: {rows[0][0]}, {rows[0][3] * 100:+.0f}%." if rows else f"No product has clearly {word} demand.")
    return Answer(text, f"Units ordered from {day(middle)} to {day(span.end - timedelta(days=1))} compared with the {TREND_DAYS} days before. Listed from 20% change, and from 10 units before. "
                  "A normal season can also cause such a change.", "/analysis", ask.where(), [("Product", "text"), ("28 days before", "qty"), ("Last 28 days", "qty"), ("Change", "percent")], rows, total)


def forecast(ask: Ask) -> Answer:
    days = ask.ahead()
    _, items, products, _ = _items(ask)
    reach = min((len(i.daily) for i in items), default=0)
    if not items:
        return Answer("There is no forecast for that.", "Only products with enough sales have a forecast.", "/forecast", ask.where())
    if days > reach:
        raise ApiError(409, "too_far", f"The daily forecast reaches {reach} days from today. Ask for fewer days.")
    sums = defaultdict(float)
    for i in items:
        sums[products[i.product_id][0]] += i.demand(days)
    found = sorted(sums.items(), key=lambda r: r[1] if ask.low else -r[1])
    rows, total = _cut(ask, [[k, round(v, 1)] for k, v in found])
    head = f"Expected demand for {rows[0][0]}: about {n(rows[0][1])} units" if total == 1 else f"Expected demand: about {n(sum(sums.values()))} units of {_plural(total, 'product')}. {'Least' if ask.low else 'Most'}: {rows[0][0]} with {n(rows[0][1])}"
    return Answer(f"{head}.", "Sum of the daily forecast, from today on. It is an estimate; its measured error is on the forecast page.", "/forecast", f"{ask.where()}, next {_plural(days, 'day')}",
                  [("Product", "text"), ("Expected units", "qty")], rows, total)


def routes(ask: Ask) -> Answer:
    R, (start, end, period) = DeliveryRoute, ask.past()
    where = [R.company_id == ask.user.company_id, R.status != "cancelled", R.route_date.between(start, end), R.total_cost.is_not(None)]
    where += [R.warehouse_id == ask.id("warehouse")] if ask.id("warehouse") else []
    low = ask.low or bool(ask.find(r"\bcheap\w*\b"))
    found = ask.db.execute(select(R.number, Warehouse.name, Vehicle.code, R.route_date, R.distance_km.cast(Float), R.total_cost.cast(Float)).join(Vehicle, Vehicle.id == R.vehicle_id)
                           .join(Warehouse, Warehouse.id == R.warehouse_id).where(*where).order_by(R.total_cost.asc() if low else R.total_cost.desc(), R.id)).all()
    rows, total = _cut(ask, [list(r) for r in found])
    text = f"{rows[0][0]} from {rows[0][1]} is the {'cheapest' if low else 'most expensive'} of {_plural(total, 'route')}: {inr(rows[0][5])} for {n(rows[0][4])} km." if rows else "There are no delivery routes in this period."
    return Answer(text, "Planned cost of each route: fuel, driver and fixed cost of the vehicle. Distances are estimates from coordinates.", "/routes", f"{ask.where()}, {period}",
                  [("Route", "text"), ("Warehouse", "text"), ("Vehicle", "text"), ("Day", "date"), ("Distance, km", "qty"), ("Cost", "money")], rows, total)


def overloaded(ask: Ask) -> Answer:
    R = DeliveryRoute
    where = [R.company_id == ask.user.company_id, R.status == "planned"] + ([R.warehouse_id == ask.id("warehouse")] if ask.id("warehouse") else [])
    found = []
    for r in ask.db.scalars(select(R).where(*where).order_by(R.route_date, R.id)).all():
        kg, m3, v = delivery.load_now(ask.db, r)
        found.append([v.code, r.number, r.route_date, float(kg), float(v.capacity_kg), float(m3), float(v.capacity_m3), float(max(kg / v.capacity_kg, m3 / v.capacity_m3))])
    found.sort(key=lambda r: -r[7])
    over = sum(r[7] > 1 for r in found)
    rows, total = _cut(ask, found)
    text = "No route is planned, so no vehicle is loaded." if not rows else (
        f"{_plural(over, 'planned route')} {'is' if over == 1 else 'are'} overloaded. The worst is {rows[0][0]} on {rows[0][1]}, loaded to {pct(rows[0][7])}." if over
        else f"No vehicle is overloaded. The fullest is {rows[0][0]} on {rows[0][1]}, loaded to {pct(rows[0][7])}.")
    return Answer(text, "Weight and volume of planned routes with today's product sizes, compared with the limits of the vehicle. An overloaded vehicle cannot be sent.", "/routes", ask.where(),
                  [("Vehicle", "text"), ("Route", "text"), ("Day", "date"), ("Load, kg", "qty"), ("Limit, kg", "qty"), ("Load, m³", "qty"), ("Limit, m³", "qty"), ("Loaded", "percent")], rows, total)


def space(ask: Ask) -> Answer:
    found = sorted((r for r in performance.warehouses(ask.db, ask.company) if ask.id("warehouse") in (None, r["warehouse_id"])), key=lambda r: r["used"] if ask.low else -r["used"])
    rows, total = _cut(ask, [[r["warehouse_name"], r["used"], r["used_m3"], r["capacity_m3"], r["unmeasured"]] for r in found])
    text = f"{rows[0][0]} is {pct(rows[0][1])} full" + (f", the {'least' if ask.low else 'most'} of {_plural(total, 'warehouse')}." if total > 1 else ".") if rows else "There are no warehouses yet."
    return Answer(text, "Volume of all units in stock, damaged ones included, divided by the capacity. Products without a volume are not counted.", "/reports/warehouses", ask.where(),
                  [("Warehouse", "text"), ("Used", "percent"), ("Used, m³", "qty"), ("Capacity, m³", "qty"), ("Products without a volume", "qty")], rows, total)


def _group(ask: Ask, default: str) -> str:
    for group, pattern in (("retailer", r"\b(retailers?|shops?|customers?|stores?)\b"), ("category", r"\b(category|categories)\b"), ("warehouse", r"\bwarehouses?\b"),
                           ("month", r"\b(monthly|(by|per|each) month)\b"), ("day", r"\b(daily|(by|per|each) day)\b"), ("product", r"\b(products?|items?|skus?)\b")):
        if group not in ask.names and ask.find(pattern):
            return group
    return default


def _report(ask: Ask, field_: str, label: str, report, how: str, path: str, period: str, sentence: str) -> Answer:
    group = report[0]
    data = report[1]
    if data.more and ask.low and field_ == "net_revenue":                    # the sales report keeps the 200 highest only
        raise ApiError(409, "too_many", "There are too many to find the lowest. Name a category or a warehouse.")
    get = lambda r: float(getattr(r, field_))  # noqa: E731
    found = [r for r in data.rows if r.orders or get(r)]
    if group not in ("day", "month"):
        found.sort(key=lambda r: (get(r) if ask.low else -get(r), r.label))
    rows, total = _cut(ask, [[r.label, r.orders, get(r)] for r in found])
    text = sentence
    if rows and group not in ("day", "month") and total > 1:
        text += f" {'Lowest' if ask.low else 'Highest'}: {rows[0][0]} with {inr(rows[0][2])}."
    return Answer(text, how, path, f"{ask.where()}, {period}", [(group.capitalize(), "text"), ("Orders", "qty"), (label, "money")], rows, total)


def sales(ask: Ask) -> Answer:
    start, end, period = ask.past()
    group = _group(ask, "product")
    r = sales_api.analysis(ask.db, group, start, end, ask.id("product"), ask.id("category"), ask.id("retailer"), ask.id("warehouse"), ask.user)
    return _report(ask, "net_revenue", "Net revenue", (group, r), "Dispatched and delivered orders by order date, before GST and without returned goods.", "/analysis", period,
                   f"Net revenue is {inr(r.totals.net_revenue)} from {_plural(r.totals.orders, 'order')}.")


def profit(ask: Ask) -> Answer:
    start, end, period = ask.past()
    group = _group(ask, "product")
    r = profit_api.report(ask.db, group=group, date_from=start, date_to=end, product_id=ask.id("product"), category_id=ask.id("category"), retailer_id=ask.id("retailer"),
                          warehouse_id=ask.id("warehouse"), estimate=False, worst=ask.low, user=ask.user)
    t = r.totals
    unknown = float(t.all_revenue) - float(t.revenue)
    if float(t.all_revenue) > 0 and float(t.revenue) == 0:
        return Answer(f"The profit is not known. There are sales of {inr(t.all_revenue)}, but the goods cost of none of them is recorded. The Costs and profit page can estimate it.",
                      "Profit is only calculated for sales with a recorded goods cost.", "/profit", f"{ask.where()}, {period}")
    text = f"Profit before overheads is {inr(t.profit)}" + (f", {pct(t.margin)} of net revenue" if t.margin is not None else "") + "."
    text += f" Sales of {inr(unknown)} are left out, because their goods cost is not known." if unknown > 0 else ""
    return _report(ask, "profit", "Profit", (group, r), "Net revenue less goods cost, delivery cost and stock losses. Rent, salaries and other overheads are not included.", "/profit", period, text)


STOCK, ALL = ("warehouse", "product", "category"), ("warehouse", "product", "category", "retailer")
# The first topic whose patterns all occur is taken, so the more specific ones come first.
TOPICS = [
    Topic("stockout", "Which products may run out of stock next week?", (r"\b(runs?|running) (out|low|short)( of stock)?\b|\bstock ?-?outs?\b|\bout of stock\b|\blow (on )?stock\b|\bshortages?\b",),
          ("inventory:read", "forecasts:read"), STOCK, stockout),
    Topic("reorder", "What products should I reorder today?", (r"\bre-?order\w*\b|\breplenish\w*\b|\b(should|must|need|have|what) (i |we |to )*(order|buy|purchase)\b",), ("purchasing:read", "forecasts:read"), STOCK, reorder),
    Topic("dead", "Which products are not selling?", (r"\bdead stock\b|\b(not|never|isn't|aren't|don't|doesn't) (being )?(sell\w*|sold)\b|\bunsold\b|\bslow.moving\b|\bwithout (a |any )?sales?\b",), ("inventory:read",), STOCK, dead),
    Topic("excess", "How much money is blocked in excess inventory?", (r"\bexcess\w*( (stock|inventory))?\b|\bover-?stock\w*\b|\btoo much (stock|inventory)\b|\b(blocked|tied up|stuck)\b",), ("inventory:read", "analytics:read"), STOCK, excess),
    Topic("expiry", "Which batches expire in the next 30 days?", (r"\bexpir\w*\b",), ("inventory:read",), STOCK, expiry),
    Topic("overload", "Which vehicles are overloaded?", (r"\boverload\w*\b|\btoo heavy\b|\bover capacity\b",), ("logistics:read",), ("warehouse",), overloaded),
    Topic("routes", "Which delivery route is the most expensive?", (r"\b(routes?|trips?)\b", r"\bexpensive\b|\bcost\w*\b|\bcheap\w*\b"), ("logistics:read", "analytics:read|logistics:write"), ("warehouse",), routes),
    Topic("purchases", "Which purchase orders are late?", (r"\bpurchase orders?\b|\bpos?\b",), ("purchasing:read",), ("supplier", "warehouse"), purchases),
    Topic("suppliers", "Which suppliers have the highest delay rate?", (r"\b(suppliers?|vendors?)\b", r"\b(delay\w*|late|on time|slow\w*|reliab\w*|unreliable|worst|best|fastest|punctual)\b"), ("purchasing:read",), ("supplier",), suppliers),
    Topic("declining", "Which products have declining demand?", (r"\b(declin\w*|fall\w*|fell|dropp?\w*|decreas\w*|shrink\w*|going down)\b",), ("sales:read",), STOCK, lambda a: _trend(a, False)),
    Topic("growing", "Which products have growing demand?", (r"\b(grow\w*|rising|increas\w*|going up|trending)\b",), ("sales:read",), STOCK, lambda a: _trend(a, True)),
    Topic("space", "How full are the warehouses?", (r"\bfull(est)?\b|\bspace\b|\bwarehouse capacity\b",), ("inventory:read",), ("warehouse",), space),
    Topic("profit", "What was the profit by retailer last month?", (r"\bprofit\w*\b|\bmargins?\b",), ("analytics:read",), ALL, profit),
    Topic("value", "Which warehouse has the highest inventory value?", (r"\b(stock|inventory) (value|worth)\b|\b(value|worth) of\b.*\b(stock|inventory)\b|\b(stock|inventory)\b.*\bworth\b",), ("analytics:read",), STOCK, value),
    Topic("forecast", "How much will we sell next week?", (r"\bforecast\w*\b|\bexpected\b|\b(next|coming) (week|month|\d+)\b|\btomorrow\b|\bwill\b.*\b(sell|need)\b",), ("forecasts:read",), STOCK, forecast),
    Topic("sales", "Which retailers bought the most last month?", (r"\bsales?\b|\bsell\w*\b|\bsold\b|\brevenue\b|\bbuys?\b|\bbought\b",), ("sales:read",), ALL, sales),
    Topic("stock", "How much of a product is in stock? Write its name.", (r"\bstock\b|\bhow (much|many)\b|\bleft\b|\bavailable\b",), ("inventory:read",), ("product", "warehouse"), on_hand),
]


def _names(db: Session, company_id: int, text: str) -> tuple[dict[str, tuple[int, str]], list[tuple[int, int]]]:
    """Names of this company's records in the question. A longer name wins over one inside it."""
    found = []
    for kind, M in KINDS.items():
        columns = [M.name] + [c for c in (getattr(M, "code", None), getattr(M, "sku", None)) if c is not None]
        for i, name, *others in db.execute(select(M.id, *columns).where(M.company_id == company_id, func.length(M.name) > 1, _inside(columns, text)).limit(200)):
            for word in (name, *others):
                if len(word) > 1 and (m := re.search(rf"(?<!\w){re.escape(' '.join(word.lower().split()))}(?!\w)", text)):
                    found.append((m.start() - m.end(), m.span(), kind, i, name))
    names, spans, used = {}, [], []
    for _, (a, b), kind, i, name in sorted(found):
        if (same := [x for x in used if x[0] == (a, b)]) and any(x[1] == kind and x[2] != i for x in same):
            raise ApiError(409, "ambiguous", f"Several {kind} records are called {name}. Use the code or SKU instead.")
        if kind in names or any(a < y and x < b for x, y in spans):
            continue
        names[kind] = (i, name)
        spans.append((a, b))
        used.append(((a, b), kind, i))
    return names, spans


def _inside(columns, text):
    from sqlalchemy import or_
    return or_(*[func.strpos(literal(text), func.lower(c)) > 0 for c in columns])


def allowed(topic: Topic, permissions) -> bool:
    return all(any(p in permissions for p in need.split("|")) for need in topic.needs)


def ask(db: Session, user: User, question: str, permissions) -> dict:
    text = " ".join(re.sub(r"[?!,;:\"“”]|\.(?=\s|$)", " ", question.lower().replace("’", "'")).split())
    try:
        names, spans = _names(db, user.company_id, text)
    except ApiError as e:
        return {"status": "not_possible", "text": e.detail}
    masked = text
    for a, b in spans:                                                     # a product called "Low Stock Tea" is not a question about low stock
        masked = masked[:a] + "\x00" * (b - a) + masked[b:]
    topic = next((t for t in TOPICS if all(re.search(p, masked) for p in t.patterns) and (t.key != "stock" or "product" in names)), None)
    if topic is None:
        return {"status": "not_understood", "text": "I cannot answer that. I only answer the kinds of questions below, from your own data."}
    if not allowed(topic, permissions):
        return {"status": "not_allowed", "topic": topic.key, "text": "Your role cannot see the data for this question. Ask an owner."}
    used = [m.span() for p in topic.patterns for m in re.finditer(p, masked)]
    a = Ask(db, user, masked, {k: v for k, v in names.items() if k in topic.uses}, used)
    if m := a.find(r"\btop (\d{1,2})\b"):
        a.limit = max(1, int(m[1]))
    a.low = bool(a.find(r"\b(lowest|least|smallest|fewest|worst|weakest)\b")) and topic.key not in ("suppliers",) or bool(topic.key == "suppliers" and re.search(r"\b(lowest|least)\b", masked))
    try:
        r = topic.answer(a)
    except ApiError as e:
        return {"status": "not_possible", "topic": topic.key, "text": e.detail}
    seen = [False] * len(text)
    for x, y in a.used:
        seen[x:y] = [True] * (y - x)
    if any(not all(seen[m.start():m.end()]) for m in re.finditer(TURNS, masked)):
        return {"status": "not_understood", "text": "I cannot leave things out, compare two things or explain reasons. Ask for one thing at a time, for example one warehouse."}
    ignored = [name for k, (_, name) in names.items() if k not in topic.uses]
    ignored += [w.group() for w in re.finditer(r"[\w'-]+", masked) if "\x00" not in w.group() and not all(seen[w.start():w.end()]) and w.group() not in FILLER]
    return {"status": "answered", "topic": topic.key, "text": r.text, "how": r.how, "path": r.path, "scope": r.scope, "ignored": list(dict.fromkeys(ignored)),
            "columns": [{"label": c, "kind": k} for c, k in r.columns], "rows": r.rows, "total": r.total}
