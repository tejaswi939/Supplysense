"""Configurable Indian festival calendar built on the `holidays` library.

Dates that depend on moon sighting can shift by a day; check them against the state government gazette.
"""
from __future__ import annotations

import datetime as dt

import holidays
import pandas as pd

from .common import CONFIG, load_yaml


def festival_calendar(states: list[str], start: dt.date, end: dt.date, cfg: dict | None = None) -> pd.DataFrame:
    """One row per state, festival and date. `states` are ISO-style codes such as TS, KA, MH."""
    cfg = cfg or load_yaml(CONFIG / "holidays.yaml")
    rows = []
    years = range(start.year, end.year + 2)  # include next year so lead-up effects near `end` are kept
    for state in sorted(set(states)):
        cal = holidays.India(subdiv=state, years=years, language="en_IN",
                             categories=holidays.India.supported_categories)
        for day, joined in sorted(cal.items()):
            names = [n.strip() for n in joined.split(";")]
            for key, f in cfg["festivals"].items():
                if f.get("states") and state not in f["states"]:
                    continue
                hit = next((n for n in names if (n == f["match"] if f.get("exact") else f["match"] in n)), None)
                # "Dussehra (Saptami)" etc. are lead-up days of the main date
                if not hit or (key == "dussehra" and "(" in hit):
                    continue
                rows.append((state, key, day, hit, "estimated" in hit))
                if key == "eid_al_fitr" and cfg.get("ramadan"):
                    begin = day - dt.timedelta(days=cfg["ramadan"]["days_before_eid"])
                    rows.append((state, "ramadan_start", begin, "Ramadan begins (approximation)", True))
    df = pd.DataFrame(rows, columns=["state", "festival", "date", "source_name", "is_estimated"])
    return df.drop_duplicates(["state", "festival", "date"]).sort_values(["date", "state", "festival"],
                                                                         ignore_index=True)


def uplift_matrix(state: str, days: pd.DatetimeIndex, categories: list[str], cal: pd.DataFrame,
                  cfg: dict | None = None):
    """Demand multiplier [day, category] >= 1: ramps up before each festival. Synthetic use only."""
    import numpy as np
    cfg = cfg or load_yaml(CONFIG / "holidays.yaml")
    m = np.ones((len(days), len(categories)))
    d = days.values.astype("datetime64[D]").astype(int)
    for r in cal[cal["state"] == state].itertuples():
        day = np.datetime64(r.date, "D").astype(int)
        if r.festival == "ramadan_start":
            up, n = cfg["ramadan"]["uplift"], cfg["ramadan"]["days_before_eid"]
            shape = ((d >= day) & (d < day + n)).astype(float)
        else:
            f = cfg["festivals"][r.festival]
            up, lead = f["uplift"], f["lead_days"]
            gap = day - d
            shape = np.where((gap >= 0) & (gap <= lead), 1 - 0.7 * gap / max(lead, 1), 0.0)
        for j, c in enumerate(categories):
            m[:, j] += shape * up.get(c, up.get("default", 0.0))
    return m
