"""Road distances from an OSRM server that you run yourself, or a labelled estimate.

Without SUPPLYSENSE_OSRM_URL nothing is sent anywhere. The address of a public server works too, but it would then receive
the coordinates of your warehouses and customers.
"""
import logging
from collections.abc import Callable

import httpx

from ..core.config import settings
from . import routing

log = logging.getLogger("supplysense.roads")
METHOD = "osrm_road_network"
OFF_THE_MAP = 5000              # metres from the nearest known road: the server's map does not cover this place
Place = tuple[float, float]
Distance = Callable[[Place, Place], float]


def distances(places: list[Place]) -> tuple[Distance, str]:
    """(km from one place to another, how it was measured). One missing answer means estimates for all: they must not be mixed."""
    places = list(dict.fromkeys(places))
    if not settings.osrm_url or len(places) < 2:
        return routing.km, routing.METHOD
    try:
        where = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in places)
        r = httpx.get(f"{settings.osrm_url.rstrip('/')}/table/v1/driving/{where}", params={"annotations": "distance"}, timeout=10)
        r.raise_for_status()
        data = r.json()
        table = data["distances"]
        if any(d is None for row in table for d in row) or any(p["distance"] > OFF_THE_MAP for p in data["sources"]):
            raise ValueError("a place cannot be reached by road on this map")
        known = {(a, b): table[i][j] / 1000 for i, a in enumerate(places) for j, b in enumerate(places)}
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, IndexError) as e:
        log.warning("road distances not available, using estimates: %s", type(e).__name__)       # the message contains the address
        return routing.km, routing.METHOD
    return lambda a, b: known[a, b], METHOD
