"""Vehicle routing with OR-Tools. No database here.

Each trip starts and ends at the warehouse, stays within the vehicle's weight and volume, reaches every shop inside its
delivery window, and a vehicle's second trip starts after its first one is back. The cost of all trips is minimised.
Distances come from the caller (`dist`). The default is an estimate, great circle times a road factor, and is never presented
as a road distance. See roads.py for real ones.
"""
import math
from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

METHOD = "haversine_x_road_factor_ESTIMATE"
ROAD_FACTOR = 1.3
RELOAD = 30 * 60                        # seconds between two trips of a vehicle
MAX_SECONDS = 10


@dataclass(frozen=True)
class Job:
    order: int                          # parts of the same order are delivered on the same day, or not at all
    kg: float
    m3: float
    lat: float
    lon: float
    open: int                           # seconds after midnight
    close: int
    weight: int = 1                     # how much it matters to deliver it


@dataclass(frozen=True)
class Truck:
    kg: float
    m3: float
    per_km: float
    per_trip: float


@dataclass(frozen=True)
class Trip:
    truck: int
    jobs: list[int]                     # in driving order
    start: int


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    (la1, lo1), (la2, lo2) = [tuple(map(math.radians, p)) for p in (a, b)]
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h)) * ROAD_FACTOR


def timetable(depot, stops: list[tuple], start: int, speed: float, service: int, dist=km) -> tuple[float, list[int], int]:
    """(km, arrival per stop, back at the warehouse) of a trip. stops: (lat, lon, opening time). Early means waiting."""
    here, now, total, arrivals = depot, start, 0.0, []
    for lat, lon, opens in stops:
        leg = dist(here, (lat, lon))
        now = max(now + round(leg / speed * 3600), opens)
        arrivals.append(now)
        now, total, here = now + service, total + leg, (lat, lon)
    leg = dist(here, depot)
    return total + leg, arrivals, now + round(leg / speed * 3600)


def best_start(depot, stops: list[Job], earliest: int, speed: float, service: int, dist=km) -> int:
    """Leave as early as possible, but not so early that the vehicle only waits for a shop to open."""
    here, now, waited, slack = depot, earliest, 0, 24 * 3600
    for j in stops:
        now += round(dist(here, (j.lat, j.lon)) / speed * 3600)
        waited += max(0, j.open - now)
        now = max(now, j.open)
        slack = min(slack, j.close - now + waited)      # leaving this much later still reaches every shop in time
        now, here = now + service, (j.lat, j.lon)
    return earliest + max(0, min(waited, slack))


def split(lines: list[tuple], trucks: list[Truck]) -> list[list[tuple]] | None:
    """Parts of an order that each fit into one trip. lines: (id, quantity, kg per unit, m3 per unit).
    An order that fits into some vehicle stays whole. None: a single unit is too large for every vehicle."""
    kg, m3 = (sum(float(q) * u[i] for _, q, *u in lines) for i in (0, 1))
    if any(kg <= t.kg and m3 <= t.m3 for t in trucks):
        return [[(i, q) for i, q, *_ in lines]]
    big = max(trucks, key=lambda t: min(t.kg / kg, t.m3 / m3))
    parts, part, left_kg, left_m3 = [], [], big.kg, big.m3
    for i, q, unit_kg, unit_m3 in lines:
        step = Decimal(1) if q == q.to_integral_value() else Decimal("0.001")
        while q > 0:
            room = min(left_kg / unit_kg, left_m3 / unit_m3) + 1e-9
            take = min(q, Decimal(room).quantize(step, ROUND_DOWN))
            if take <= 0:
                if not part:
                    return None
                parts.append(part)
                part, left_kg, left_m3 = [], big.kg, big.m3
                continue
            part.append((i, take))
            q, left_kg, left_m3 = q - take, left_kg - float(take) * unit_kg, left_m3 - float(take) * unit_m3
    return [*parts, part]


def solve(depot, jobs: list[Job], trucks: list[Truck], trips: int, depart: int, back_by: int, speed: float,
          service: int, drivers: int, dist=km) -> tuple[list[Trip], list[int]]:
    """(trips, jobs that could not be planned). An order is planned with all its parts or not at all.

    The search adds one stop at a time, so with that rule inside it, it would never find a place for an order in parts.
    Instead the parts are planned freely, and as long as an order fits only partly, it is left out and the rest planned again.
    """
    parts = Counter(j.order for j in jobs)
    limit = min(MAX_SECONDS, 1 + 0.15 * len(jobs)) / (1 + sum(n > 1 for n in parts.values()))
    keep = list(range(len(jobs)))
    while True:
        trips_, left = _search(depot, [jobs[n] for n in keep], trucks, trips, depart, back_by, speed, service, drivers, max(0.5, limit), parts, dist)
        missing = Counter(jobs[keep[n]].order for n in left)
        if not (partly := [o for o, n in missing.items() if n < parts[o]]):
            planned = [Trip(t.truck, [keep[n] for n in t.jobs], t.start) for t in trips_]
            return planned, sorted(set(range(len(jobs))) - {n for t in planned for n in t.jobs})
        first = {jobs[n].order: jobs[n].weight for n in keep}
        out = min(partly, key=lambda o: (first[o], -missing[o], o))
        keep = [n for n in keep if jobs[n].order != out]


def _search(depot, jobs, trucks, trips, depart, back_by, speed, service, drivers, seconds, parts, dist) -> tuple[list[Trip], list[int]]:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2 as enums      # slow to import, only needed here

    if not jobs or not trucks:
        return [], list(range(len(jobs)))
    points = [depot, *((j.lat, j.lon) for j in jobs)]
    metres = [[round(dist(a, b) * 1000) for b in points] for a in points]
    vans = [(t, n) for t in range(len(trucks)) for n in range(trips)]
    manager = pywrapcp.RoutingIndexManager(len(points), len(vans), 0)
    model = pywrapcp.RoutingModel(manager)
    node = manager.IndexToNode

    def drive(a, b):
        return round(metres[node(a)][node(b)] / 1000 / speed * 3600) + (service if node(a) else 0)

    model.AddDimension(model.RegisterTransitCallback(drive), 24 * 3600, 48 * 3600, False, "time")
    time = model.GetDimensionOrDie("time")
    for name, load, room in (("kg", [math.ceil(j.kg * 1000 - 1e-6) for j in jobs], [math.floor(t.kg * 1000 + 1e-6) for t in trucks]),
                             ("m3", [math.ceil(j.m3 * 1e6 - 1e-6) for j in jobs], [math.floor(t.m3 * 1e6 + 1e-6) for t in trucks])):
        model.AddDimensionWithVehicleCapacity(model.RegisterUnaryTransitCallback(lambda i, load=load: load[node(i) - 1] if node(i) else 0),
                                              0, [room[t] for t, _ in vans], True, name)
    solver = model.solver()
    for v, (t, n) in enumerate(vans):
        # costs in paise, so that whole numbers are exact enough
        cost = lambda a, b, r=trucks[t].per_km / 10: round(metres[node(a)][node(b)] * r)  # noqa: E731
        model.SetArcCostEvaluatorOfVehicle(model.RegisterTransitCallback(cost), v)
        model.SetFixedCostOfVehicle(round(trucks[t].per_trip * 100), v)
        time.CumulVar(model.Start(v)).SetRange(depart, back_by)
        time.CumulVar(model.End(v)).SetRange(depart, back_by)
        if n:                                           # the second trip needs the vehicle back, and only follows a first one
            solver.Add(time.CumulVar(model.Start(v)) >= time.CumulVar(model.End(v - 1))
                       + RELOAD * model.ActiveVehicleVar(v))
            solver.Add(model.ActiveVehicleVar(v) <= model.ActiveVehicleVar(v - 1))
        model.AddVariableMinimizedByFinalizer(time.CumulVar(model.Start(v)))
        model.AddVariableMinimizedByFinalizer(time.CumulVar(model.End(v)))
    if drivers < len(trucks):
        solver.Add(solver.Sum([model.ActiveVehicleVar(v) for v, (_, n) in enumerate(vans) if n == 0]) <= drivers)
    # leaving a job out must cost more than any way of delivering it
    worst = max(parts.values()) * (100 * sum(t.per_trip for t in trucks) * trips + 100_000
                                   + max(t.per_km for t in trucks) * 0.1 * 2 * sum(map(max, metres)))
    for n, j in enumerate(jobs, 1):
        i = manager.NodeToIndex(n)
        time.CumulVar(i).SetRange(j.open, j.close)
        model.AddDisjunction([i], round(worst * j.weight / parts[j.order]))
    search = pywrapcp.DefaultRoutingSearchParameters()
    search.first_solution_strategy = enums.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    if len(jobs) > 1:                                   # also small plans get stuck without it, on two trips instead of one
        search.local_search_metaheuristic = enums.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    search.time_limit.FromMilliseconds(int(1000 * seconds))
    found = model.SolveWithParameters(search)
    if found is None:
        return [], list(range(len(jobs)))
    out, planned, back = [], set(), {}
    for v, (t, _) in enumerate(vans):
        i, tour = found.Value(model.NextVar(model.Start(v))), []
        while not model.IsEnd(i):
            tour.append(node(i) - 1)
            i = found.Value(model.NextVar(i))
        if tour:
            stops = [jobs[j] for j in tour]
            start = best_start(depot, stops, back[t] + RELOAD if t in back else depart, speed, service, dist)
            back[t] = timetable(depot, [(j.lat, j.lon, j.open) for j in stops], start, speed, service, dist)[2]
            out.append(Trip(t, tour, start))
            planned.update(tour)
    return out, [n for n in range(len(jobs)) if n not in planned]
