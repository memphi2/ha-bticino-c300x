"""Read the configured Home Assistant electricity sources while Energy is visible."""

import asyncio
import logging
import math
from datetime import timedelta

from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt

from . import panel_jobs, panel_power_stats
from .panel_extras import ENERGY_FIELDS, ENERGY_START, energy_settings
from .smart_home import _text

_LOGGER = logging.getLogger(__name__)
ROLES = ("solar", "grid", "battery", "home")
FLOWS = (
    ("solar", "from"),
    ("grid", "from"),
    ("grid", "to"),
    ("battery", "from"),
    ("battery", "to"),
    ("home", "to"),
)


DIRECTIONS = ("from_grid", "from_solar", "to_home", "to_grid")


def _live_sources(sources):
    """Use HA's resolved power sensors, including combined and inverted meters."""
    rates = {role: [] for role in ROLES}
    directions = {key: [] for key in DIRECTIONS}
    for source in sources:
        role = source["type"]
        if role not in rates:
            continue
        if role == "battery" and any(
            source.get("stat_energy_" + d) for d in DIRECTIONS
        ):
            config = source.get("power_config") or {}
            for d in DIRECTIONS:
                if key := config.get("stat_rate_" + d):
                    directions[d].append(key)
        elif (key := source.get("stat_rate")) and (role != "home" or not rates["home"]):
            rates[role].append(key)
    return rates, directions


def _live_power(rates, directions, readings):
    """Return signed panel flows and the dashboard's total consumption in watts."""

    def total(keys, *, positive=False):
        values = (readings[key] or 0 for key in keys)
        return sum(max(0, v) if positive else v for v in values)

    solar = total(rates["solar"], positive=True)
    grid = total(rates["grid"])
    battery = total(rates["battery"])
    charge_grid, charge_solar, to_home, to_grid = (
        total(directions[d], positive=True) for d in DIRECTIONS
    )
    home = readings[rates["home"][0]] if rates["home"] else None
    if home is None and readings:
        home = grid + solar + battery + to_home
        if rates["grid"]:
            home += to_grid - charge_grid
        if rates["solar"]:
            home -= charge_solar
    return [
        solar if rates["solar"] else None,
        grid if rates["grid"] else None,
        battery + to_home + to_grid - charge_grid - charge_solar
        if rates["battery"] or any(directions.values())
        else None,
        max(0, home) if home is not None else None,
    ]


async def sources(hass):
    if "energy" not in getattr(getattr(hass, "config", None), "components", ()):
        return []
    from homeassistant.components.energy import async_get_manager

    manager = await async_get_manager(hass)
    config = manager.data or {}
    result = [s for s in config.get("energy_sources", ()) if s["type"] in ROLES]
    for item in config.get("device_consumption", ()):
        if item.get("stat_rate"):
            result.append({"type": "device", **item})
    return result


def _query(hass, start, end, keys, mode=0, co2=None):
    from homeassistant.components.recorder.statistics import statistics_during_period

    if mode == 1:
        result = statistics_during_period(
            hass, start, end, keys, "5minute", {"power": "W"}, {"mean"}
        )
        if missing := {key for key in keys if not result.get(key)}:
            for key, rows in statistics_during_period(
                hass, start, end, missing, "hour", {"power": "W"}, {"mean"}
            ).items():
                result[key] = [
                    {"start": row["start"] + offset, "mean": row.get("mean")}
                    for row in rows
                    for offset in range(0, 3600, 300)
                ]
        return result
    if mode == 3:
        return statistics_during_period(
            hass,
            start,
            end,
            keys | ({co2} if co2 else set()),
            "hour",
            {"energy": "kWh"},
            {"mean", "change"},
        )

    def read(group, period):
        return statistics_during_period(
            hass, start, end, group, period, {"energy": "kWh"}, {"change"}
        )

    result = read(keys, "5minute")
    # Imported statistics can have hourly values only.
    if missing := {key for key in keys if not result.get(key)}:
        result.update(read(missing, "hour"))
    return result


def _sum(values):
    return sum(values) if values and None not in values else None


def _balance(values, roles):
    if "home" in roles and values[-1] is not None:
        return values[-1] if values[-1] >= 0 else None
    if "grid" not in roles:
        return None
    if any(
        v is None and role in roles
        for v, role in zip(values[:3], ROLES[:3], strict=True)
    ):
        return None
    return max(0, sum(v or 0 for v in values))


def daily(sources, data, start, end):
    """Keep import and export separate. Never turn a missing meter into zero."""
    ids = [
        [
            s["stat_energy_" + direction]
            for s in sources
            if s["type"] == role
            and s.get("stat_energy_" + direction)
            and not (
                role == "battery" and any(s.get("stat_energy_" + d) for d in DIRECTIONS)
            )
        ]
        for role, direction in FLOWS
    ]
    for s in sources:
        if s["type"] == "battery" and any(
            s.get("stat_energy_" + d) for d in DIRECTIONS
        ):
            for i, d in enumerate(DIRECTIONS):
                if key := s.get("stat_energy_" + d):
                    ids[4 if i < 2 else 3].append(key)
    roles = {s["type"] for s in sources}
    start_ts, end_ts = start.timestamp(), end.timestamp()
    hours = {}
    for key in {k for group in ids for k in group}:
        by_hour = hours[key] = {}
        for row in data.get(key, ()):
            value = row.get("change")
            if (
                value is None
                or not math.isfinite(value)
                or not start_ts <= row["start"] < end_ts
            ):
                continue
            hour = dt.as_local(dt.utc_from_timestamp(row["start"])).hour
            by_hour[hour] = by_hour.get(hour, 0) + value * 1000

    def totals(hour=None):
        def read(k):
            return (
                hours[k].get(hour)
                if hour is not None
                else _sum(list(hours[k].values()))
            )

        values = [_sum([read(k) for k in group]) for group in ids]

        def net(i):
            if not ids[i] and not ids[i + 1]:
                return None
            incoming = values[i] if ids[i] else 0
            outgoing = values[i + 1] if ids[i + 1] else 0
            return None if incoming is None or outgoing is None else incoming - outgoing

        values[-1] = _balance([values[0], net(1), net(3), values[-1]], roles)
        return values

    return totals() + [totals(hour)[-1] for hour in range(24)]


def _field(value):
    return (
        str(round(value))
        if value is not None and math.isfinite(value) and abs(round(value)) < 1e9
        else "-"
    )


class Energy:
    def __init__(self, hass, changed, sources):
        self.hass = hass
        self.changed = changed
        self.sources = sources
        self.rates, self.directions = _live_sources(sources)
        self.keys = {
            key
            for group in (self.rates, self.directions)
            for keys in group.values()
            for key in keys
        }
        self.stats = {
            s[k]
            for s in sources
            for k in s
            if k.startswith("stat_energy_") and s.get(k)
        }
        self.jobs = set()
        self.job = self.period = self.day = None
        self.today = [None] * 30
        self.cache = {}
        self.devices = {}
        self.configure({}, False)

    def configure(self, options, de):
        prefs = energy_settings(options)
        self.mask = sum(
            1 << i for i, k in enumerate(ENERGY_FIELDS.values()) if prefs[k]
        )
        self.start = list(ENERGY_FIELDS).index(prefs[ENERGY_START])
        self.de = de
        self.devices = {}
        self.select(self.start)

    def select(self, mode, room=0):
        if not 0 <= mode < 4 or not self.mask & (1 << mode):
            return False
        if mode != 2 and room:
            return False
        if mode == 2 and not self.devices:
            self.devices = self._devices()
        if not 0 <= room <= len(self.devices):
            return False
        if self.period and self.period[0] != mode:
            self.stop()
        self.mode, self.room = mode, room
        return True

    def _devices(self):
        groups = {}
        devices = {s["stat_rate"]: s for s in self.sources if s["type"] == "device"}
        if not devices:
            return groups
        registry = er.async_get(self.hass)
        areas = ar.async_get(self.hass)
        parents = {s["stat_consumption"] for s in devices.values()}
        for key, item in devices.items():
            if item.get("included_in_stat") in parents:
                continue
            entry = registry.async_get(key) or registry.async_get(
                item["stat_consumption"]
            )
            area_id = (
                er.async_get_effective_area_id(self.hass, entry) if entry else None
            )
            area = areas.async_get_area(area_id) if area_id else None
            name = area.name if area else ("Ohne Raum" if self.de else "No area")
            groups.setdefault(name, {})[key] = item.get("name")
        return groups

    def watched(self):
        if self.mode == 3:
            return set()
        if self.mode != 2:
            return self.keys
        return self.keys | {key for group in self.devices.values() for key in group}

    def flow(self):
        rows = []
        total = 0
        title = "-"
        for index, (area, devices) in enumerate(self.devices.items(), 1):
            subtotal = 0
            for key, name in devices.items():
                state = self.hass.states.get(key)
                watts = _watts(state)
                if watts is None or watts <= 0:
                    continue
                subtotal += watts
                if index == self.room:
                    rows.append((watts, 0, name or state.name))
            total += subtotal
            if self.room == index:
                title = area
            elif not self.room and subtotal:
                rows.append((subtotal, index, area))
        rows.sort(reverse=True)
        if len(rows) > 5:
            rows = rows[:4] + [
                (sum(w for w, _, _ in rows[4:]), 0, "Weitere" if self.de else "Other")
            ]
        fields = [str(self.room), _text(title, 40), _field(total)]
        for watts, index, name in rows:
            amount = _field(watts)
            if amount != "-":
                fields.extend((str(index), amount, _text(name, 40)))
        return "$F" + "\t".join(fields) + "\n"

    def extras(self):
        value = f"$V{self.mask}\t{self.mode}\n"
        if self.mode == 2:
            value += self.flow()
        elif self.mode in (1, 3):
            value += self.cache.get(self.mode, (None, "$C\n"))[1]
        return value.encode()

    def stop(self):
        if self.job and not self.job.done():
            self.job.cancel()
            self.period = None
        self.job = None

    async def close(self):
        self.stop()
        await asyncio.gather(*self.jobs, return_exceptions=True)

    async def load(self, start, end):
        # Skip Recorder work when swiping through the energy page.
        await asyncio.sleep(panel_jobs.PAGE_SETTLE_SECONDS)
        try:
            mode, bucket = self.period
            co2 = None
            if mode == 3 and hasattr(self.hass, "data"):
                co2 = next(
                    (
                        e.entity_id
                        for e in er.async_get(self.hass).entities.values()
                        if e.platform == "co2signal"
                        and (state := self.hass.states.get(e.entity_id))
                        and state.attributes.get("unit_of_measurement") == "%"
                    ),
                    None,
                )
            async with asyncio.timeout(6):
                data = await get_instance(self.hass).async_add_executor_job(
                    _query,
                    self.hass,
                    start,
                    end,
                    self.keys if mode == 1 else self.stats,
                    mode,
                    co2,
                )
            if self.job is not asyncio.current_task():
                return
            payload = ""
            if mode == 1:
                series = panel_power_stats.profile(
                    data,
                    self.keys,
                    start.timestamp(),
                    end.timestamp(),
                    lambda readings: _live_power(self.rates, self.directions, readings),
                )
                for i, values in enumerate(series):
                    for j in range(0, 288, 48):
                        payload += (
                            f"$P{i}\t{j}\t"
                            + "\t".join(map(_field, values[j : j + 48]))
                            + "\n"
                        )
            else:
                totals = daily(self.sources, data, start, end)
                if mode == 3:
                    values = panel_power_stats.balance(
                        self.sources, data, data.get(co2), totals
                    )
                    values = (*values, (totals[1] or 0) + (totals[2] or 0))
                    payload = "$B" + "\t".join(map(_field, values)) + "\n"
                else:
                    self.today = totals
            self.cache[mode] = (bucket, payload)
            self.changed.set()
        except Exception:
            _LOGGER.debug("Energy statistics unavailable", exc_info=True)

    def line(self, *, visible=True):
        if (
            not self.stats
            and not self.keys
            and not any(s["type"] == "device" for s in self.sources)
        ):
            return b"$empty\n"
        start = dt.as_utc(dt.start_of_local_day())
        if self.day != start:
            self.stop()
            self.day = start
            self.period = None
            self.today = [None] * 30
            self.cache.clear()
        if (
            visible
            and self.mode != 2
            and (self.keys if self.mode == 1 else self.stats)
            and "recorder" in self.hass.config.components
        ):
            now = dt.utcnow()
            bucket = int((now - timedelta(seconds=20)).timestamp()) // 300
            if self.period != (self.mode, bucket):
                self.stop()
                self.period = (self.mode, bucket)
                if self.cache.get(self.mode, (None,))[0] != bucket:
                    self.job = panel_jobs.start(self.jobs, self.load(start, now))
        readings = {key: _watts(self.hass.states.get(key)) for key in self.keys}

        values = _live_power(self.rates, self.directions, readings)
        day = self.today
        if day[1] is not None and not any(
            s.get("stat_energy_to") for s in self.sources if s["type"] == "grid"
        ):
            day = day.copy()
            day[2] = 0
        return ("$" + "\t".join(map(_field, values + day)) + "\n").encode()


_PREFIX = {"T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "m": 1e-3, "µ": 1e-6, "μ": 1e-6}


def _watts(state):
    if state is None:
        return None
    unit = state.attributes.get("unit_of_measurement")
    if unit != "W" and not (
        isinstance(unit, str)
        and len(unit) == 2
        and unit.endswith("W")
        and unit[0] in _PREFIX
    ):
        return None
    scale = _PREFIX.get(unit[0], 1)
    try:
        value = float(state.state) * scale
    except (ValueError, TypeError):
        return None
    return value if math.isfinite(value) and abs(value) < 1e9 else None
