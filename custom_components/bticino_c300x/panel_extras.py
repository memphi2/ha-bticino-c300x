"""On-demand agenda and forecast for the native panel."""

import asyncio
from datetime import timedelta

from homeassistant.util import dt

from . import panel_jobs
from .panel_details import feature_mask, number, weather_symbol
from .panel_features import FORECAST_PERIODS
from .panel_language import condition, ha_labels
from .smart_home import _text

POWER = "smart_home_power"
ENERGY_START = "smart_home_energy_start"
ENERGY_VIEWS = {
    "overview": ("Overview", "Übersicht"),
    "profile": ("Power profile", "Leistungsprofil"),
    "flow": ("Live power flow", "Leistungsfluss"),
    "balance": ("Balance", "Bilanz"),
}
ENERGY_FIELDS = {name: "smart_home_energy_" + name for name in ENERGY_VIEWS}


def energy_settings(options):
    start = options.get(ENERGY_START, "overview")
    if start not in ENERGY_VIEWS:
        raise ValueError
    enabled = {k: options.get(k, True) for k in ENERGY_FIELDS.values()}
    if not any(enabled.values()):
        enabled[ENERGY_FIELDS["overview"]] = True
    if not enabled[ENERGY_FIELDS[start]]:
        start = next(n for n, k in ENERGY_FIELDS.items() if enabled[k])
    return {ENERGY_START: start, **enabled}



def stamp(raw):
    if not isinstance(raw, str):
        return "-"
    if len(raw) == 10 and (date := dt.parse_date(raw)):
        return date.strftime("%d.%m.")
    when = dt.parse_datetime(raw)
    if not when:
        return "-"
    if when.tzinfo:
        when = dt.as_local(when)
    return when.strftime("%d.%m. %H:%M")


def _forecast_number(raw, minimum=-999, maximum=999):
    if type(raw) in (float, int) and minimum <= raw <= maximum:
        return round(raw * 10)
    return None


def _forecast(entry, unit, de, kind, lookup=None):
    when = stamp(entry.get("datetime"))
    if kind == "daily":
        when = when.split(" ")[0]
    elif (
        kind == "twice_daily" and type(entry.get("is_daytime")) is bool and when != "-"
    ):
        day = "Tag" if de else "Day"
        night = "Nacht" if de else "Night"
        when = when.split(" ")[0] + " " + (day if entry["is_daytime"] else night)
    code = str(entry.get("condition") or "")
    icon = weather_symbol(code)
    high = _forecast_number(entry.get("temperature"))
    low = _forecast_number(entry.get("templow"))
    if high is None or low is not None and low > high:
        low = None
    rain = _forecast_number(entry.get("precipitation_probability"), 0, 100)
    temp = "-" if high is None else f"{high / 10:g}{unit}"
    return (
        when,
        icon,
        "-" if low is None else str(low),
        "-" if high is None else str(high),
        "-" if rain is None else f"{round(rain / 10)}%",
        (lookup(code) if lookup else None) or condition(code, de),
        temp,
    )


def _event(item, de):
    start, end = stamp(item.get("start")), stamp(item.get("end"))
    if start != "-" and end != "-":
        if len(start) == 6 and len(end) == 6:
            # Calendar dates have an exclusive end.
            first = dt.parse_date(item["start"])
            last = dt.parse_date(item["end"]) - timedelta(days=1)
            if first and last == first:
                end = "Ganztägig" if de else "All day"
            else:
                end = ("Bis " if de else "Until ") + last.strftime("%d.%m.")
        elif start[:6] == end[:6] and len(end) == 12:
            end = ("Bis " if de else "Until ") + end[7:]
    return start, item.get("summary") or "-", end


PAGE_SIZE = 5
MAX_ROWS = 50
FORECASTS = {value: name for name, value in FORECAST_PERIODS.items()}


def forecast_mask(state):
    if not state or state.domain != "weather":
        return 0
    flags = feature_mask(state.attributes.get("supported_features", 0))
    return flags & 7


async def agenda(hass, state, de, period, *, preview=False):
    key = state.entity_id
    if state.domain == "calendar":
        start = dt.now()
        response = await hass.services.async_call(
            "calendar",
            "get_events",
            {
                "entity_id": key,
                "start_date_time": start.isoformat(),
                "end_date_time": (start + timedelta(days=7)).isoformat(),
            },
            blocking=True,
            return_response=True,
        )
        events = response[key]["events"]
        rows = [
            _event(item, de)
            for item in sorted(events, key=lambda e: str(e.get("start")))[:MAX_ROWS]
        ]
    else:
        if period not in FORECASTS or not forecast_mask(state) & period:
            raise ValueError("No forecast")
        kind = FORECASTS[period]
        response = await hass.services.async_call(
            "weather",
            "get_forecasts",
            {"entity_id": key, "type": kind},
            blocking=True,
            return_response=True,
        )
        unit = state.attributes.get("temperature_unit", "")
        lookup = ha_labels(hass, state)
        periods = response[key]["forecast"]
        rows = [
            _forecast(item, unit, de, kind, lookup)
            for item in periods[: 3 if preview else MAX_ROWS]
        ]
        if rows:
            # The tile's precipitation reading: the first period's amount.
            amount = periods[0].get("precipitation")
            if number(amount) and amount >= 0:
                rain_unit = state.attributes.get("precipitation_unit") or ""
                rows[0] += (f"{amount:g} {rain_unit}".strip(),)
    return rows or [("-", "Keine Einträge" if de else "No entries", "-")]


class Agenda:
    """Fetch and cache one selected calendar or forecast."""

    def __init__(self, hass, changed, de, *, preview=False):
        self.preview = preview
        self.hass, self.changed, self.de = hass, changed, de
        self.job = None
        self.rows = ()
        self.page = 0
        self.key = None
        self.until = 0
        self.jobs = set()
        self.period = self.mask = 0
        self.preferred = "auto"
        self.cache = {}
        self.observations = ()

    def select(self, key, preferred="auto"):
        self.preferred = preferred
        self.cache.clear()
        self.period = self.mask = 0
        self.key = key if key and key.startswith(("weather.", "calendar.")) else None
        self._switch(0)

    def _default_period(self):
        requested = FORECAST_PERIODS.get(self.preferred, 0)
        return requested if requested & self.mask else self.mask & -self.mask

    def choose(self, period):
        if not self.key or period not in FORECASTS or period == self.period:
            return
        if not forecast_mask(self.hass.states.get(self.key)) & period:
            return
        self._switch(period)
        self.changed.set()

    def _switch(self, period):
        if self.job:
            self.job.cancel()
        self.job = None
        self.period = period
        self.page = 0
        self.rows, self.until = self.cache.get(period, ((), 0))
        self.observations = ()

    def turn(self, page):
        if 0 <= page * PAGE_SIZE < len(self.rows) and page != self.page:
            self.page = page
            self.changed.set()

    def render(self):
        if not self.rows and not self.mask:
            return b""
        header = "=\n"
        if self.mask:
            header += f"=@{self.mask}{self.period}\n"
        pages = (len(self.rows) + PAGE_SIZE - 1) // PAGE_SIZE
        if pages > 1:
            header += f"=#{self.page}/{pages}\n"
        first = self.page * PAGE_SIZE
        return header.encode() + b"".join(self.rows[first : first + PAGE_SIZE])

    def update(self):
        if self.key and self.key.startswith("weather."):
            mask = forecast_mask(self.hass.states.get(self.key))
            if mask != self.mask:
                self.mask = mask
                self.cache.clear()
                self._switch(
                    self.period
                    if not self.preview and self.period & mask
                    else self._default_period()
                )
        if (
            self.key
            and self.job is None
            and asyncio.get_running_loop().time() >= self.until
        ):
            self.job = panel_jobs.start(self.jobs, self.load(self.key))
        return b"" if self.preview else self.render()

    async def load(self, key):
        try:
            if self.preview:
                await asyncio.sleep(panel_jobs.PAGE_SETTLE_SECONDS)
            async with asyncio.timeout(6):
                rows = await agenda(
                    self.hass, self.hass.states.get(key), self.de, self.period, preview=self.preview
                )
        except Exception:  # noqa: BLE001 - calendar and weather providers are optional
            rows = [("-", "Nicht verfügbar" if self.de else "Unavailable", "-")]
        if self.job is asyncio.current_task():
            self.until = asyncio.get_running_loop().time() + 60
            if self.preview:
                self.observations = tuple(rows)
            else:
                self.rows = tuple(
                    ("=" + "\t".join(_text(x) for x in row[:7]) + "\n").encode()
                    for row in rows
                )
                self.page = min(self.page, (len(self.rows) - 1) // PAGE_SIZE)
                self.cache[self.period] = (self.rows, self.until)
            self.job = None
            self.changed.set()

    async def close(self):
        self.select(None)
        await asyncio.gather(*self.jobs, return_exceptions=True)


class TileForecasts:
    """Load forecasts for visible weather features using the agenda cache."""

    def __init__(self, hass, changed, de):
        self.hass, self.changed, self.de = hass, changed, de
        self.feeds = {}
        self.jobs = set()

    def select(self, keys):
        for key in self.feeds.keys() - set(keys):
            self.feeds.pop(key).select(None)

    def _visible_feed(self, key, opts):
        state = self.hass.states.get(key)
        if state is None or not forecast_mask(state):
            self.select(self.feeds.keys() - {key})
            return None
        preferred = (opts or {}).get("forecast_type", "auto")
        if key not in self.feeds:
            self.feeds[key] = Agenda(self.hass, self.changed, self.de, preview=True)
        feed = self.feeds[key]
        if feed.key != key or feed.preferred != preferred:
            feed.select(key, preferred)
        feed.update()
        if feed.job and feed.job not in self.jobs:
            self.jobs.add(feed.job)
            feed.job.add_done_callback(self.jobs.discard)
        return state, feed

    def summary(self, key, opts):
        """High and low or precipitation of the first period, for State content."""
        source = self._visible_feed(key, opts)
        if not source:
            return {}
        state, feed = source
        if not feed.observations or len(feed.observations[0]) < 7:
            return {}
        first = feed.observations[0]
        values = {}
        if first[2] != "-" and first[3] != "-":
            high, low = int(first[3]), int(first[2])
            if opts.get("round_temperature"):
                high, low = (high + 5) // 10 * 10, (low + 5) // 10 * 10
            unit = state.attributes.get("temperature_unit", "")
            values["extrema"] = f"{high / 10:g} / {low / 10:g}{unit}"
        if len(first) > 7:
            values["precipitation"] = first[7]
        if values:
            values["forecast_summary"] = values.get("extrema") or values["precipitation"]
        return values

    def preview(self, key, feature, opts=None):
        source = self._visible_feed(key, opts)
        if not source:
            return ""
        state, feed = source
        cells = []
        for parts in feed.observations:
            if len(parts) < 7:
                continue
            stamp = parts[0]
            when = stamp.split()[-1] if feed.period == 2 else stamp
            value = parts[4] if feature == "precipitation-forecast" else parts[6]
            if (
                feature == "temperature-forecast"
                and opts
                and opts.get("round_temperature")
                and parts[3] != "-"
            ):
                high = int(parts[3])
                value = f"{(high + 5) // 10}{state.attributes.get('temperature_unit', '')}"
            cells.append("\tW" + _text(when + " " + value, 24))
        return "".join(cells)

    async def close(self):
        self.select(())
        await asyncio.gather(*self.jobs, return_exceptions=True)
