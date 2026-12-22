"""Batched statistics for visible panel sensors."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt

from . import panel_jobs
from .panel_details import number
from .smart_home import PAGE_SIZE, _text


@dataclass(frozen=True, slots=True)
class Plot:
    """One sensor graph: hours shown, ten-minute points and fixed limits."""

    key: str
    energy: bool
    unit: str | None
    hours: int = 24
    fine: bool = False
    low: float | None = None
    high: float | None = None


_LOGGER = logging.getLogger(__name__)
# Recorder compiles the hourly statistics at ten seconds past the hour.
COMPILED = timedelta(seconds=15)


def period_end(now):
    """Last completed Recorder hour, allowing time for compilation."""
    return (dt.as_utc(now) - COMPILED).replace(minute=0, second=0, microsecond=0)


def _query(hass, end, keys, fine_hours=0):
    from homeassistant.components.recorder.statistics import statistics_during_period

    return statistics_during_period(
        hass,
        end
        - (timedelta(hours=fine_hours, minutes=10) if fine_hours else timedelta(hours=25)),
        end,
        keys,
        "5minute" if fine_hours else "hour",
        None,
        {"mean", "sum", "min", "max"},
    )


def series(rows, end, energy, unit, plot=None):
    """Keep gaps. An energy interval needs both adjacent Recorder sums."""
    end_ts = end.timestamp()
    values = {row["start"]: row.get("sum" if energy else "mean") for row in rows}
    plot = plot or Plot("", energy, unit)
    step = 600 if plot.fine else 3600
    count = plot.hours * (6 if plot.fine else 1)
    points = []
    for interval in range(count, 0, -1):
        timestamp = end_ts - interval * step
        value = values.get(timestamp)
        if plot.fine:
            # Combine two complete five-minute windows. Sums are cumulative.
            latter = values.get(timestamp + 300)
            if energy:
                value = latter
            else:
                value = (value + latter) / 2 if number(value) and number(latter) else None
        if energy:
            prev = values.get(timestamp - (300 if plot.fine else 3600))
            value = value - prev if number(value) and number(prev) else None
        points.append(f"{value:.8g}" if number(value) and abs(value) <= 1e18 else "-")
    if all(v == "-" for v in points):
        return None
    clock = dt.as_local(end).strftime("%H:%M")
    bounds = "\t".join("-" if x is None else str(x) for x in (plot.low, plot.high))
    return (
        f"{'E' if energy else 'M'}\t{clock}\t{_text(unit or '-', 12)}\t"
        f"{plot.hours}\t{count}\t{bounds}\t" + ",".join(points)
    )


async def fetch(hass, keys, end, fine_hours=0):
    async with asyncio.timeout(5):
        return await get_instance(hass).async_add_executor_job(
            _query, hass, end, keys, fine_hours
        )


class Statistics:
    """Share complete hourly data across charts on one monitor."""

    def __init__(self, hass):
        self.hass = hass
        self.end = None
        self.rows = {}
        self.until = 0.0
        # Charts and boards share this cache. A read waits for the one before,
        # so overlapping keys are queried once.
        self._lock = asyncio.Lock()

    async def read(self, keys, end):
        async with self._lock:
            return await self._read(keys, end)

    async def _read(self, keys, end):
        now = asyncio.get_running_loop().time()
        if self.end != end or now >= self.until:
            self.end, self.until, self.rows = end, now + 60, {}
        cache = self.rows
        missing = keys - cache.keys()
        result = {key: cache[key] for key in keys - missing}
        if missing:
            fresh = await fetch(self.hass, missing, end)
            result.update(fresh)
            for key, rows in fresh.items():
                if not rows or rows[-1]["start"] != end.timestamp() - 3600:
                    continue
                if number(rows[-1].get("mean")) or number(rows[-1].get("sum")):
                    cache[key] = rows
                    if len(cache) > PAGE_SIZE:
                        del cache[next(iter(cache))]
        return result


class Charts:
    def __init__(self, hass, changed):
        self.hass = hass
        self.changed = changed
        self.statistics = Statistics(hass)
        self.jobs = set()
        self.visible = {}
        self.styles = {}
        self.cache = {}
        self.job = None
        self.end = None
        self.fine_end = None
        self.missing_until = {}

    def select(self, visible, styles=None):
        self.styles = styles or {}
        if self.job:
            self.job.cancel()
        self.visible = visible
        self.job = None

    def update(self):
        if "recorder" not in getattr(
            getattr(self.hass, "config", None), "components", ()
        ):
            return {}
        now_utc = dt.utcnow()
        end = period_end(now_utc)
        # Ten-minute points end at the last complete pair of five-minute windows.
        fine_end = end + timedelta(
            minutes=int((now_utc - COMPILED - end).total_seconds() // 600) * 10
        )
        if self.fine_end != fine_end:
            if self.end != end or any(
                self.styles.get(k, {}).get("graph_detail") == "fine"
                for k in self.visible.values()
            ):
                self.select(self.visible, self.styles)
            for plot in list(self.cache):
                if plot.fine or self.end != end:
                    del self.cache[plot]
                    self.missing_until.pop(plot, None)
            self.end, self.fine_end = end, fine_end
        sensors = {}
        for index, key in self.visible.items():
            if key.startswith("sensor.") and (state := self.hass.states.get(key)):
                a = state.attributes
                style = self.styles.get(key, {})
                unit = style.get("unit", a.get("unit_of_measurement"))
                sensors[index] = Plot(
                    key,
                    a.get("device_class") == "energy",
                    unit if isinstance(unit, str) else None,
                    int(style.get("hours_to_show", 24)),
                    style.get("graph_detail") == "fine",
                    style.get("graph_min"),
                    style.get("graph_max"),
                )
        now = asyncio.get_running_loop().time()
        needed = {
            k
            for k in sensors.values()
            if k not in self.cache
            or (k in self.missing_until and self.missing_until[k] <= now)
        }
        if needed and (not self.job or self.job.done()):
            self.job = panel_jobs.start(self.jobs, self.load(needed, end, fine_end))
        return {
            i: f"#{i}\t{self.cache.get(k) or '-'}\n".encode()
            for i, k in sensors.items()
        }

    async def load(self, needed, end, fine_end):
        await asyncio.sleep(panel_jobs.PAGE_SETTLE_SECONDS)
        for fine, cutoff in ((False, end), (True, fine_end)):
            group = {p for p in needed if p.fine == fine}
            if group and asyncio.current_task() is self.job:
                await self._batch(group, cutoff, fine)

    async def _batch(self, needed, end, fine):
        result_failed = False
        try:
            keys = {p.key for p in needed}
            # Ten-minute graphs bypass the shared hourly cache.
            data = (
                await fetch(self.hass, keys, end, max(p.hours for p in needed))
                if fine
                else await self.statistics.read(keys, end)
            )
            result = {
                p: series(data.get(p.key, ()), end, p.energy, p.unit, p) for p in needed
            }
        except Exception as err:  # noqa: BLE001 - optional statistics must not close the panel
            _LOGGER.debug("Panel statistics unavailable (%s)", type(err).__name__)
            result_failed = True
            result = dict.fromkeys(needed)
        if asyncio.current_task() is self.job:
            # A late statistics run can fill gaps. Bound memory even if units change.
            if len(self.cache) + len(result) > 128:
                self.cache.clear()
                self.missing_until.clear()
            now = asyncio.get_running_loop().time()
            for key, row in result.items():
                # Retry late or failed queries, but avoid polling empty histories
                # every minute. The next hourly window invalidates all entries.
                if row is None and not result_failed:
                    self.missing_until[key] = now + 900
                elif row is None or row.endswith(",-"):
                    self.missing_until[key] = now + 60
                else:
                    self.missing_until.pop(key, None)
            self.cache.update(result)
            self.changed.set()

    async def close(self):
        self.select({})
        await asyncio.gather(*self.jobs, return_exceptions=True)
