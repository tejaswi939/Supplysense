"""Seeded simulator of a distributor. All output is SYNTHETIC: every row says so in data_origin, the names look realistic.

Stock moves only through the inventory ledger, day by day:
receipts -> expiry and damage -> returns -> retailer orders (first-expiry-first-out) -> dispatch -> reordering.
So balances never go negative, and stockouts appear as qty_fulfilled < qty_ordered.
"""
from __future__ import annotations

from collections import defaultdict, deque

import numpy as np
import pandas as pd

from . import demo_names
from .calendar_in import festival_calendar, uplift_matrix
from .distance import METHOD, estimate_km
from .schema import TABLES, columns


class ConfigError(ValueError):
    pass


def check_config(cfg: dict) -> None:
    for k, v in cfg["counts"].items():
        if not isinstance(v, int) or v < 1:
            raise ConfigError(f"counts.{k} must be a whole number of at least 1")
    if cfg["period"]["days"] < 1:
        raise ConfigError("period.days must be at least 1")
    c = cfg["counts"]
    if min(c["vehicles"], c["drivers"]) < c["warehouses"]:
        raise ConfigError("need at least one vehicle and one driver per warehouse")
    if abs(sum(cfg["demand"]["velocity_mix"].values()) - 1) > 1e-6:
        raise ConfigError("demand.velocity_mix must sum to 1")


def generate(cfg: dict) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, dict]:
    """Returns (tables, festival calendar, run statistics)."""
    check_config(cfg)
    start = pd.Timestamp(cfg["period"]["start"])
    days = pd.date_range(start, periods=cfg["period"]["days"])
    cal = festival_calendar([c["state"] for c in cfg["geography"]["cities"]], days[0].date(), days[-1].date())
    rows: dict[str, list] = defaultdict(list)
    seeds = np.random.SeedSequence(cfg["seed"]).spawn(cfg["counts"]["companies"] + 1)
    fuel = _fuel_prices(cfg, days, np.random.default_rng(seeds[0]), rows)
    stats = defaultdict(int)
    for i in range(cfg["counts"]["companies"]):
        _Company(cfg, i + 1, days, cal, fuel, np.random.default_rng(seeds[i + 1]), rows, stats).run()
    tables = {}
    for name in TABLES:
        cols = columns(name)
        df = pd.DataFrame(rows[name], columns=[c.name for c in cols])
        for c in cols:
            if c.type == "date":
                df[c.name] = pd.to_datetime(df[c.name]).astype("datetime64[ms]")
            elif c.type == "int":
                df[c.name] = df[c.name].astype("Int64" if c.nullable else "int64")
            elif c.type == "float":
                df[c.name] = df[c.name].astype("float64")
            else:
                df[c.name] = df[c.name].astype("string")
        df["data_origin"] = pd.Series("SYNTHETIC", index=df.index, dtype="string")
        tables[name] = df
    return tables, cal, dict(stats)


def _fuel_prices(cfg, days, rng, rows):
    out = {}
    for fuel, p0 in sorted(cfg["transport"]["fuel_price_start"].items()):
        out[fuel] = np.round(p0 * np.exp(np.cumsum(rng.normal(0, 0.002, len(days)))), 2)
        rows["fuel_prices"] += [(f"FP-{fuel}-{d:%Y%m%d}", d, fuel, p) for d, p in zip(days, out[fuel])]
    return out


class _Company:
    def __init__(self, cfg, number, days, cal, fuel, rng, rows, stats):
        self.cfg, self.days, self.cal, self.fuel = cfg, days, cal, fuel
        self.rng, self.rows, self.stats = rng, rows, stats
        self.p = f"C{number}"
        self.n = 0

    def uid(self, kind):
        self.n += 1
        return f"{self.p}-{kind}{self.n:07d}"

    # ---------------------------------------------------------------- master data
    def masters(self):
        cfg, rng, rows, P = self.cfg, self.rng, self.rows, self.p
        n = cfg["counts"]
        cities = cfg["geography"]["cities"]
        rows["companies"].append((P, f"Demo Distributor {P}"))
        W, R, K = n["warehouses"], n["retailers"], n["products"]
        jitter = lambda c, km: (c["lat"] + rng.normal(0, km / 2 / 111),
                                c["lon"] + rng.normal(0, km / 2 / 111 / np.cos(np.radians(c["lat"]))))
        self.wid = [f"{P}-W{i + 1:03d}" for i in range(W)]
        wcity = [cities[i % len(cities)] for i in range(W)]
        self.wloc = np.array([jitter(c, 8) for c in wcity])

        # retailers only in cities that have a warehouse; served by the nearest one
        served = [c for c in cities if c in wcity]
        self.rid = [f"{P}-R{i + 1:05d}" for i in range(R)]
        rcity = [served[j] for j in rng.integers(0, len(served), R)]
        self.rloc = np.array([jitter(c, cfg["geography"]["retailer_radius_km"]) for c in rcity])
        self.rstate = [c["state"] for c in rcity]
        rf = cfg["geography"]["road_factor"]
        d = estimate_km(self.rloc[:, None, 0], self.rloc[:, None, 1], self.wloc[None, :, 0], self.wloc[None, :, 1], rf)
        self.rw = d.argmin(axis=1)
        for i in range(R):
            open_h = int(rng.integers(8, 11))
            segment = str(rng.choice(["kirana", "supermarket", "pharmacy_general"], p=[.7, .2, .1]))
            rows["retailers"].append((self.rid[i], P, self.wid[self.rw[i]], demo_names.shop(segment, i), segment,
                                      rcity[i]["name"], rcity[i]["state"], *self.rloc[i].round(6),
                                      f"{open_h:02d}:00", f"{open_h + int(rng.integers(6, 11)):02d}:00"))

        # products
        self.cats = list(cfg["categories"])
        self.pcat = rng.integers(0, len(self.cats), K)
        self.pid = [f"{P}-P{i + 1:05d}" for i in range(K)]
        mix = cfg["demand"]["velocity_mix"]
        speed = rng.choice(list(mix), K, p=list(mix.values()))
        self.rate = np.array([cfg["demand"]["daily_units"][s] for s in speed]) * rng.lognormal(0, 0.35, K)
        self.cost, self.price, self.kg, self.m3 = (np.zeros(K) for _ in range(4))
        self.gst, self.shelf = np.zeros(K), [None] * K
        named = defaultdict(int)
        for i in range(K):
            c = cfg["categories"][self.cats[self.pcat[i]]]
            self.cost[i] = round(rng.uniform(*c["cost"]), 2)
            self.price[i] = round(self.cost[i] * (1 + rng.uniform(*c["margin"])), 2)
            self.kg[i] = round(rng.uniform(*c["kg"]), 3)
            volume = self.kg[i] / rng.uniform(250, 600)                 # kg per m3 packed density
            shape = rng.uniform(0.7, 1.4, 3)
            dims = np.maximum(np.round(shape * (volume / shape.prod()) ** (1 / 3) * 100, 1), 0.1)
            self.m3[i] = dims.prod() / 1e6                              # volume always equals the dimensions
            self.gst[i] = c["gst"]
            self.shelf[i] = int(rng.integers(*c["shelf_days"])) if c["shelf_days"] else None
            category = self.cats[self.pcat[i]]
            name = demo_names.product(category, named[category])
            named[category] += 1
            rows["products"].append((self.pid[i], P, name, category, self.gst[i], self.cost[i], self.price[i], self.kg[i],
                                     *dims, self.m3[i], self.shelf[i]))

        # suppliers: one active contract per product
        S = n["suppliers"]
        sid = [f"{P}-S{i + 1:04d}" for i in range(S)]
        for i in range(S):
            c = cities[int(rng.integers(len(cities)))]
            rows["suppliers"].append((sid[i], P, demo_names.supplier(i), c["name"], c["state"]))
        sup_lt = rng.uniform(*cfg["supply"]["lead_time_mean_days"], S)
        self.psup = np.array([i % S for i in range(K)])
        rng.shuffle(self.psup)
        self.sid = sid
        self.lt = sup_lt[self.psup]
        self.lt_sd = self.lt * cfg["supply"]["lead_time_cv"]
        self.moq = np.maximum(1, np.round(self.rate * R * cfg["demand"]["assortment_share"] / W * 3)).astype(int)
        for i in range(K):
            rows["supplier_contracts"].append((f"{P}-CT{i + 1:05d}", sid[self.psup[i]], self.pid[i], self.cost[i],
                                               int(self.moq[i]), round(self.lt[i], 2), round(self.lt_sd[i], 2),
                                               self.days[0], self.days[-1]))

        # vehicles and drivers, spread over warehouses
        types = cfg["transport"]["vehicle_types"]
        self.veh = defaultdict(list)
        for i in range(n["vehicles"]):
            t = types[int(rng.integers(len(types)))]
            v = (f"{P}-V{i + 1:04d}", self.wid[i % W], t["type"], t["kg"], t["m3"], t["km_per_litre"], t["fuel"],
                 t["fixed"])
            rows["vehicles"].append(v)
            self.veh[i % W].append(v)
        self.drv = defaultdict(list)
        for i in range(n["drivers"]):
            r = (f"{P}-D{i + 1:04d}", self.wid[i % W], demo_names.driver(i), round(rng.uniform(350, 600), 0))
            rows["drivers"].append(r)
            self.drv[i % W].append(r)

        # demand structure
        dm = cfg["demand"]
        self.assort = rng.random((R, K)) < dm["assortment_share"]
        self.assort[np.arange(R), rng.integers(0, K, R)] = True         # every shop sells something
        self.size = rng.lognormal(0, 0.4, R)
        self.every = rng.integers(dm["order_every_days"][0], dm["order_every_days"][1] + 1, R)
        self.offset = rng.integers(0, self.every)
        T = len(self.days)
        self.fest = {s: uplift_matrix(s, self.days, self.cats, self.cal) for s in sorted(set(self.rstate))}
        self.promo = np.zeros((T, K))
        for k in range(K):
            for _ in range(rng.poisson(dm["promotions_per_product_year"] * T / 365)):
                a = int(rng.integers(T))
                self.promo[a:a + 7, k] = round(rng.uniform(*dm["promo_discount"]), 2)

        # expected daily demand per warehouse-product drives the reorder policy
        self.mu = np.zeros((W, K))
        for r in range(R):
            self.mu[self.rw[r]] += self.assort[r] * self.size[r] * self.rate
        z = cfg["supply"]["service_z"]
        cover = self.lt + cfg["supply"]["review_cover_days"]
        self.rop = np.ceil(self.mu * self.lt + z * np.sqrt(self.lt * self.mu * 4 + (self.mu * self.lt_sd) ** 2))
        self.upto = np.ceil(self.rop + self.mu * cover)
        target = (self.upto * self.m3).sum(axis=1)
        fixed = cfg["warehouse"]["capacity_m3"]
        self.cap = np.full(W, float(fixed)) if fixed else np.ceil(np.maximum(target * 1.5, 10))
        for i in range(W):
            rows["warehouses"].append((self.wid[i], P, demo_names.warehouse(wcity[i]["name"], i, len(cities)),
                                       wcity[i]["name"], wcity[i]["state"], *self.wloc[i].round(6), self.cap[i]))
            hr = round(rng.uniform(*cfg["warehouse"]["holding_rate_annual"]), 4)
            rows["holding_costs"] += [(f"{self.wid[i]}-H{k + 1:05d}", self.wid[i], self.pid[k], hr,
                                       round(self.cost[k] * hr / 365, 6)) for k in range(K)]

    # ---------------------------------------------------------------- stock primitives
    def ledger(self, day, w, k, batch, kind, qty, ref):
        self.rows["inventory_transactions"].append(
            (self.uid("T"), day, self.wid[w], self.pid[k], batch, kind, int(qty), ref))

    def add(self, day, w, k, batch, expiry, qty, kind, ref):
        self.lots[w, k].append([expiry, batch, int(qty)])
        self.lots[w, k].sort(key=lambda x: (x[0], x[1]))
        self.on[w, k] += qty
        self.used[w] += qty * self.m3[k]
        self.ledger(day, w, k, batch, kind, qty, ref)

    def take(self, day, w, k, qty, kind, ref):
        """Remove up to qty, earliest expiry first. Returns [(batch, expiry, qty)]."""
        out, lots = [], self.lots[w, k]
        while qty > 0 and lots:
            lot = lots[0]
            q = min(qty, lot[2])
            lot[2] -= q
            qty -= q
            out.append((lot[1], lot[0], q))
            self.on[w, k] -= q
            self.used[w] -= q * self.m3[k]
            self.ledger(day, w, k, lot[1], kind, -q, ref)
            if lot[2] == 0:
                lots.pop(0)
        return out

    def new_batch(self, day, w, k, qty, po_line, kind, ref):
        batch = self.uid("B")
        made = day - pd.Timedelta(days=int(self.rng.integers(3, 20)))
        exp = made + pd.Timedelta(days=self.shelf[k]) if self.shelf[k] else None
        self.rows["batches"].append((batch, self.pid[k], self.wid[w], po_line, made, exp, day, int(qty)))
        self.add(day, w, k, batch, exp if exp is not None else pd.Timestamp.max, qty, kind, ref)
        return batch

    def damage(self, day, w, k, batch, qty, cause):
        did = self.uid("DG")
        self.rows["damaged_goods"].append((did, day, self.wid[w], self.pid[k], batch, int(qty), cause,
                                           round(qty * self.cost[k], 2)))
        return did

    # ---------------------------------------------------------------- daily loop
    def run(self):
        self.masters()
        W, K = len(self.wid), len(self.pid)
        self.lots = defaultdict(list)
        self.on = np.zeros((W, K), dtype=np.int64)
        self.incoming = np.zeros((W, K), dtype=np.int64)
        self.used = np.zeros(W)
        self.pos_due, self.transfers_due, self.returns_due = (defaultdict(list) for _ in range(3))
        self.queue = [deque() for _ in range(W)]
        self.so_status = {}
        for w in range(W):
            for k in np.flatnonzero(self.upto[w]):
                q = min(int(self.upto[w, k]), int((self.cap[w] - self.used[w]) / self.m3[k]))
                if q > 0:
                    self.new_batch(self.days[0], w, k, q, None, "OPENING", None)
        for t, day in enumerate(self.days):
            self.receive(day)
            self.spoil(day)
            self.take_returns(day)
            self.sell(t, day)
            for w in range(W):
                self.dispatch(t, day, w)
            self.reorder(day)
            if t % 7 == 6 and W > 1:
                self.rebalance(day)
        for po in (p for d in sorted(self.pos_due) for p in self.pos_due[d]):   # not yet due at period end
            self.write_po(po, None)
        for so_id, head in self.so_status.items():
            self.rows["sales_orders"].append(head)
        self.stats["orders_waiting_for_a_vehicle_at_end"] += sum(len(q) for q in self.queue)

    def write_po(self, po, received):
        self.rows["purchase_orders"].append((po["id"], self.sid[po["s"]], self.wid[po["w"]], po["day"], po["exp"],
                                             received, "received" if received is not None else "open"))
        for ln in po["lines"]:
            k = ln["k"]
            self.rows["purchase_order_lines"].append((ln["id"], po["id"], self.pid[k], ln["q"], ln.get("ok", 0),
                                                      ln.get("bad", 0), self.cost[k], self.gst[k]))

    def receive(self, day):
        for po in self.pos_due.pop(day, []):
            for ln in po["lines"]:
                k, w = ln["k"], po["w"]
                ln["bad"] = int(self.rng.binomial(ln["q"], self.cfg["supply"]["damage_rate_receipt"]))
                ln["ok"] = ln["q"] - ln["bad"]
                self.incoming[w, k] -= ln["q"]
                if ln["ok"]:
                    self.new_batch(day, w, k, ln["ok"], ln["id"], "PURCHASE_RECEIPT", ln["id"])
                if ln["bad"]:                     # rejected at the dock, so it never enters the ledger
                    self.damage(day, w, k, None, ln["bad"], "damaged_on_receipt")
            self.write_po(po, day)
        for w, k, batch, exp, q, ref in self.transfers_due.pop(day, []):
            self.incoming[w, k] -= q
            self.add(day, w, k, batch, exp, q, "TRANSFER_IN", ref)

    def spoil(self, day):
        for (w, k), lots in self.lots.items():
            while lots and lots[0][0] <= day:
                q, batch = lots[0][2], lots[0][1]
                self.take(day, w, k, q, "EXPIRY", self.damage(day, w, k, batch, q, "expired"))
        hit = np.argwhere(self.rng.random(self.on.shape) < self.cfg["supply"]["damage_rate_daily"])
        for w, k in hit:
            if self.lots[w, k]:
                lot = self.lots[w, k][0]
                q = int(self.rng.integers(1, min(lot[2], 10) + 1))
                self.take(day, w, k, q, "DAMAGE", self.damage(day, w, k, lot[1], q, "handling"))

    def take_returns(self, day):
        for line, w, k, batch, exp, q in self.returns_due.pop(day, []):
            fits = self.free_space(w) >= q * self.m3[k]
            restock = exp > day and fits and self.rng.random() < self.cfg["returns"]["restock_share"]
            rid = self.uid("RT")
            reason = "wrong_or_excess_item" if restock else str(self.rng.choice(["damaged", "near_expiry", "quality"]))
            self.rows["stock_returns"].append((rid, line, self.pid[k], day, int(q), reason,
                                               "restock" if restock else "scrap"))
            if restock:
                self.add(day, w, k, batch, exp, q, "RETURN_IN", rid)

    def free_space(self, w):
        return self.cap[w] - self.used[w] - (self.incoming[w] * self.m3).sum()

    def sell(self, t, day):
        dm, rng = self.cfg["demand"], self.rng
        shape = dm["dispersion"]
        for r in np.flatnonzero((t + self.offset) % self.every == 0):
            mean = (self.rate * self.size[r] * self.every[r] * self.assort[r]
                    * self.fest[self.rstate[r]][t][self.pcat] * (1 + dm["promo_elasticity"] * self.promo[t]))
            qty = rng.poisson(rng.gamma(shape, mean / shape))
            items = np.flatnonzero(qty)
            if not len(items):
                continue
            w, so = int(self.rw[r]), self.uid("SO")
            cancelled = rng.random() < self.cfg["supply"]["cancel_rate"]
            kg = m3 = 0.0
            picked = []
            for k in items:
                line = self.uid("SL")
                got = [] if cancelled else self.take(day, w, k, int(qty[k]), "SALE", line)
                done = sum(g[2] for g in got)
                kg += done * self.kg[k]
                m3 += done * self.m3[k]
                picked += [(line, k, *g) for g in got]
                self.rows["sales_order_lines"].append((line, so, self.pid[k], int(qty[k]), done,
                                                       round(self.price[k] * (1 - self.promo[t, k]), 2),
                                                       self.promo[t, k], self.gst[k]))
            status = "cancelled" if cancelled else "pending_dispatch" if picked else "unfulfilled"
            self.so_status[so] = [so, self.rid[r], self.wid[w], day, status]
            if picked:
                self.queue[w].append({"so": so, "r": r, "kg": kg, "m3": m3, "picked": picked})

    def dispatch(self, t, day, w):
        """Fill vehicles first-come-first-served; an order may be split over trips, leftovers wait a day."""
        tr = self.cfg["transport"]
        q = self.queue[w]
        trips = [v for _ in range(tr["max_trips_per_vehicle_day"]) for v in
                 sorted(self.veh[w], key=lambda v: -v[4])]
        drivers = self.drv[w]
        # drivers limit trips too
        for i, v in enumerate(trips[:len(drivers) * tr["max_trips_per_vehicle_day"]]):
            if not q:
                break
            load, kg, m3 = [], 0.0, 0.0
            while q and len(load) < tr["max_stops_per_trip"]:
                o = q[0]
                share = min(1.0, (v[3] - kg) / o["kg"], (v[4] - m3) / o["m3"])
                if share < 1 and load:            # only split an order that has a vehicle to itself
                    break
                a, b = o["kg"] * share, o["m3"] * share
                load.append((o, a, b))
                kg, m3 = kg + a, m3 + b
                if share == 1.0:
                    q.popleft()
                    self.delivered(day, w, o)
                else:
                    o["kg"], o["m3"] = o["kg"] - a, o["m3"] - b
                    break
            km, order = self.route(w, [o["r"] for o, _, _ in load])
            did = self.uid("DL")
            d = drivers[i % len(drivers)]
            fuel = km / v[5] * self.fuel[v[6]][t]
            self.rows["delivery_orders"].append((did, self.wid[w], v[0], d[0], day, len(load), round(kg, 3),
                                                 round(m3, 6), round(km, 2), METHOD, round(fuel, 2),
                                                 round(fuel + v[7] + d[3], 2)))
            for seq, j in enumerate(order, 1):
                o, a, b = load[j]
                self.rows["delivery_stops"].append((self.uid("ST"), did, o["so"], seq, round(a, 3), round(b, 6)))

    def route(self, w, shops):
        """Nearest-neighbour tour. A placeholder until the OR-Tools routing module."""
        rf = self.cfg["geography"]["road_factor"]
        here, left, order, km = self.wloc[w], list(range(len(shops))), [], 0.0
        while left:
            loc = self.rloc[[shops[j] for j in left]]
            d = estimate_km(here[0], here[1], loc[:, 0], loc[:, 1], rf)
            j = int(d.argmin())
            km += float(d[j])
            here = loc[j]
            order.append(left.pop(j))
        return km + float(estimate_km(*here, *self.wloc[w], rf)), order

    def delivered(self, day, w, o):
        self.so_status[o["so"]][4] = "delivered"
        for line, k, batch, exp, q in o["picked"]:
            if self.rng.random() < self.cfg["returns"]["rate"]:
                back = day + pd.Timedelta(days=int(self.rng.integers(1, 15)))
                self.returns_due[back].append((line, w, k, batch, exp, int(self.rng.integers(1, q + 1))))

    def reorder(self, day):
        position = self.on + self.incoming
        for w in range(len(self.wid)):
            space = self.free_space(w)
            by_supplier = defaultdict(list)
            for k in np.flatnonzero((position[w] <= self.rop[w]) & (self.mu[w] > 0)):
                want = max(int(self.upto[w, k] - position[w, k]), int(self.moq[k]))
                if want * self.m3[k] > space:
                    want = int(space / self.m3[k])
                    self.stats["purchase_lines_limited_by_warehouse_space"] += 1
                if want < self.moq[k]:
                    continue
                space -= want * self.m3[k]
                by_supplier[int(self.psup[k])].append((int(k), want))
            for s, items in sorted(by_supplier.items()):
                k0 = items[0][0]
                lead = max(1, int(round(self.rng.normal(self.lt[k0], self.lt_sd[k0]))))
                po = {"id": self.uid("PO"), "s": s, "w": w, "day": day,
                      "exp": day + pd.Timedelta(days=int(np.ceil(self.lt[k0]))),
                      "lines": [{"id": self.uid("PL"), "k": k, "q": q} for k, q in items]}
                for k, q in items:
                    self.incoming[w, k] += q
                self.pos_due[day + pd.Timedelta(days=lead)].append(po)

    def rebalance(self, day):
        """Weekly transfer from the warehouse with most cover to one that is out of stock."""
        for w, k in np.argwhere((self.on == 0) & (self.mu > 0)):
            donor = int(np.argmax(self.on[:, k] - self.rop[:, k]))
            spare = int(self.on[donor, k] - self.rop[donor, k])
            q = min(spare, int(np.ceil(self.mu[w, k] * 5)), int(max(self.free_space(w), 0) / self.m3[k]))
            if donor == w or q <= 0:
                continue
            arrive = day + pd.Timedelta(days=2)
            while q > 0:
                n = min(q, self.lots[donor, k][0][2])       # one transfer per batch
                tid = self.uid("TR")
                [(batch, exp, _)] = self.take(day, donor, k, n, "TRANSFER_OUT", tid)
                q -= n
                self.rows["stock_transfers"].append((tid, self.wid[donor], self.wid[w], self.pid[k], batch, n, day,
                                                     arrive if arrive <= self.days[-1] else None))
                self.incoming[w, k] += n
                self.transfers_due[arrive].append((w, k, batch, exp, n, tid))
