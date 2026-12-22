"""Daily electricity metrics and five-minute mean power for the panel."""

from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from math import isfinite
from typing import Any

from homeassistant.util import dt

type Reading = Mapping[str, Any]
type Samples = Mapping[str, Sequence[Reading]]
type Values = Sequence[float | None]


def profile(
    data: Samples,
    keys: Collection[str],
    start: float,
    end: float,
    calculate: Callable[[dict[str, float | None]], Values],
) -> list[list[float | None]]:
    samples: defaultdict[int, dict[str, float]] = defaultdict(dict)
    for key in keys:
        for row in data.get(key, ()):
            mean = row.get("mean")
            if mean is None or not isfinite(mean) or not start <= row["start"] < end:
                continue
            local = dt.as_local(dt.utc_from_timestamp(row["start"]))
            samples[local.hour * 12 + local.minute // 5][key] = mean
    series: list[list[float | None]] = [[None] * 288 for _ in range(4)]
    for slot, sample in samples.items():
        values = calculate({key: sample.get(key) for key in keys})
        for i, value in enumerate(values):
            series[i][slot] = value
    return series


def balance(
    sources: Sequence[Reading],
    data: Samples,
    carbon: Sequence[Reading] | None,
    today: Values,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Trace solar energy through storage in chronological order."""
    points: defaultdict[float, defaultdict[tuple[str, str], float]] = defaultdict(
        lambda: defaultdict(float)
    )
    for source in sources:
        for name, key in source.items():
            if name.startswith("stat_energy_") and key:
                for row in data.get(key, ()):
                    value = row.get("change")
                    if value is not None and isfinite(value):
                        points[row["start"]][source["type"], name[12:]] += max(0, value)
    pv, imported, exported, _, _, consumed = today[:6]
    grid = [s for s in sources if s["type"] == "grid"]
    if grid and not any(s.get("stat_energy_to") for s in grid):
        exported = 0
    net = imported - exported if imported is not None and exported is not None else None
    autonomy = None
    if consumed and imported is not None:
        autonomy = 100 * max(0, 1 - imported / consumed)
    saved = []
    used = sold = 0.0
    for stamp in sorted(points):
        readings = points[stamp]
        solar = readings["solar", "from"]
        draw = readings["grid", "from"]
        feed = readings["grid", "to"]
        charge = readings["battery", "to"]
        discharge = readings["battery", "from"]
        from_grid = readings["battery", "from_grid"]
        from_pv = readings["battery", "from_solar"]
        to_home = readings["battery", "to_home"]
        to_grid = readings["battery", "to_grid"]
        draw = max(0, draw - from_grid)
        solar = max(0, solar - from_pv)
        feed = max(0, feed - to_grid)
        load = max(
            0,
            readings.get(
                ("home", "to"), draw + solar + discharge - feed - charge + to_home
            )
            - to_home,
        )
        grid_charge = min(charge, max(0, draw - load))
        solar_charge = min(solar, charge - grid_charge)
        solar_export = min(solar - solar_charge, feed)
        direct = min(load, solar - solar_charge - solar_export)
        used += direct
        sold += solar_export
        grid_charge += min(draw - grid_charge, charge - grid_charge - solar_charge)
        for renewable, amount in (
            (False, grid_charge + from_grid),
            (True, solar_charge + from_pv),
        ):
            if amount > 0:
                saved.append((renewable, amount))
        battery_export = min(discharge, feed - solar_export)
        battery_use = min(discharge - battery_export, load - direct)
        for local, amount in (
            (True, battery_use + to_home),
            (False, battery_export + to_grid),
        ):
            while saved and amount > 0:
                renewable, stored = saved.pop()
                taken = min(stored, amount)
                amount -= taken
                if stored > taken:
                    saved.append((renewable, stored - taken))
                if renewable:
                    if local:
                        used += taken
                    else:
                        sold += taken
    self_use = (
        100 * used / (used + sold)
        if pv and used + sold and exported is not None
        else None
    )
    if pv and not (today[3] or today[4]) and exported is not None:
        self_use = 100 * used * 1000 / pv
    clean = None
    if carbon and imported is not None:
        intensities = {
            row["start"]: row["mean"]
            for row in carbon
            if row.get("mean") is not None and isfinite(row["mean"])
        }
        base = imported + max(0, (pv or 0) - (exported or 0))
        if base and intensities:
            fossil = sum(
                r["grid", "from"] * intensities.get(k, 100) / 100
                for k, r in points.items()
            )
            clean = 100 * max(0, 1 - fossil * 1000 / base)
    return net, self_use, autonomy, clean
