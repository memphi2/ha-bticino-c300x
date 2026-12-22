"""Page-specific card options and visible-only data feeds."""

import asyncio
import logging
import math
import zoneinfo
from collections.abc import Collection, Mapping
from datetime import timedelta
from functools import cache
from time import monotonic
from typing import Any

from homeassistant.components import image as ha_image
from homeassistant.core import valid_entity_id
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt

from . import panel_conditions, panel_gauge, panel_history, panel_jobs, panel_tiles
from .panel_canvas import fit_background, render
from .panel_conditions import condition
from .panel_details import masked
from .panel_drawing import number
from .panel_gauge import child_scale
from .panel_map import MapTargets, point
from .panel_map_tiles import visible_tiles
from .smart_home import describe, tile

GLANCE_FIELDS = ("show_name", "show_icon", "show_state")
NO_ENTITIES = ("clock", "date", "markdown")
KINDS = (
    "tiles",
    "map",
    "gauge",
    "history-graph",
    "statistics-graph",
    "distribution",
    "area",
    "entities",
    "glance",
    "clock",
    "date",
    "picture-elements",
    "energy",
    "alert",
    "markdown",
    "activity",
    "conditional",
    "grid",
    "horizontal-stack",
    "vertical-stack",
    "statistic",
    "entity-filter",
    "picture-glance",
)
AGGREGATES = ("mean", "max", "min", "change")
GRAPH_VALUES = ("auto", *AGGREGATES, "sum")
STATISTICS = ("statistics-graph", "statistic")
STACKS = ("vertical-stack", "horizontal-stack", "grid")
CHILDREN = ("entity", "gauge", "history-graph", "heading", "button")
DIALS = {
    "ticks": ("minute", "hour", "quarter", "none"),
    "face": ("plain", "numbers", "roman"),
}
MAP_DOMAINS = ("person", "device_tracker", "geo_location", "zone", "sensor")
AREA_DOMAINS = ("light", "switch", "fan", "input_boolean", "humidifier")
HISTORY = {"activity", "history-graph", "map"}
# States read per graphed entity, and the time slots they are thinned to.
GRAPH_STATES = 8192
GRAPH_SLOTS = 128
_LOGGER = logging.getLogger(__name__)


@cache
def clock_zones():
    """Read the IANA names once; call it in a worker thread."""
    return tuple(sorted(zoneinfo.available_timezones()))


def visible_tabs(tabs, rooms, states, styles=None):
    """Hide a conditional page whose condition fails; keep one tab for editing."""
    visible = []
    for page in tabs:
        room = rooms.get(page, {})
        if room.get("card") == "conditional":
            opts = room["settings"]
            selected = {}
            for key in panel_conditions.dependencies(opts):
                state = states.get(key)
                if not styles or panel_tiles.visible(styles.get(key, {}), state):
                    selected[key] = state
            if not condition(opts, selected.get(opts.get("entity")), selected):
                continue
        visible.append(page)
    return visible or tabs[:1]


def validate(
    room: Mapping[str, Any], entities: Collection[str], *, editing: bool = False
) -> dict[str, Any]:
    kind = room.get("card", "tiles")
    if kind not in KINDS:
        raise ValueError
    if kind == "tiles":
        return {}
    if not entities and not room.get("area") and kind not in NO_ENTITIES:
        raise ValueError
    opts = room.get("settings", {})
    if not isinstance(opts, dict):
        raise ValueError("Invalid card settings")  # noqa: TRY004 - form validation contract
    allowed = {
        "glance": set(GLANCE_FIELDS),
        "area": {"area_controls"},
        "gauge": {
            "segments",
            "unit",
            "color",
            "min",
            "max",
            "green",
            "yellow",
            "red",
            "needle",
        },
        "map": {"hours", "zoom", "tiles", "attribution", "light"},
        "clock": {
            "analog",
            "twelve",
            "hide_date",
            "hide_border",
            "seconds",
            "time_zone",
            *DIALS,
        },
        "picture-glance": {"image"},
        "picture-elements": {"image", "positions"},
        "markdown": {"content"},
        "conditional": {
            "entity",
            *panel_conditions.OPERATORS,
            "rules",
            "match_any",
            "content_layout",
        },
        "entity-filter": {
            *panel_conditions.OPERATORS,
            "rules",
            "match_any",
            "content_layout",
        },
        "grid": {"columns"},
        "activity": {"hours"},
        "history-graph": {"hours"},
        "statistic": {"aggregate", "hours"},
        "statistics-graph": {"aggregate", "hours", "bars"},
    }.get(kind, set())
    if kind in STACKS:
        allowed.update(("children", "clock", "hours"))
        children = opts.get("children", {})
        if (
            not isinstance(children, dict)
            or children.keys() - set(entities)
            or any(t not in CHILDREN for t in children.values())
            or type(opts.get("clock", False)) is not bool
        ):
            raise ValueError
        if opts.get("clock") and len(entities) >= 16:
            raise ValueError
    if kind in ("entity-filter", "conditional") and not editing:
        panel_conditions.validate(opts, entities, kind == "conditional")
    if kind == "glance" and not any(opts.get(k, True) for k in GLANCE_FIELDS):
        raise ValueError
    if kind == "statistic" and opts.get("aggregate", "mean") not in AGGREGATES:
        raise ValueError
    if kind == "statistics-graph" and opts.get("aggregate", "auto") not in GRAPH_VALUES:
        raise ValueError
    if opts.keys() - allowed:
        raise ValueError
    if kind == "area":
        keys = opts.get("area_controls", [])
        if (
            not isinstance(keys, list)
            or any(
                key not in entities
                or key.partition(".")[0] not in AREA_DOMAINS
                or key.endswith(".all")
                for key in keys
            )
            or len(keys) != len(set(keys))
        ):
            raise ValueError
    for field in ("min", "max", "green", "yellow", "red"):
        if field in opts and (
            type(opts[field]) not in (int, float) or not -1e12 <= opts[field] <= 1e12
        ):
            raise ValueError
    if kind == "gauge":
        opts = dict(opts)
        if "segments" in opts:
            opts["segments"] = panel_gauge.segments(opts["segments"])
        if "unit" in opts and (
            not isinstance(opts["unit"], str)
            or not opts["unit"].isprintable()
            or len(opts["unit"].encode()) > 12
        ):
            raise ValueError
        if "color" in opts:
            opts["color"] = panel_gauge.opaque(opts["color"])
    thresholds = [opts[k] for k in ("green", "yellow", "red") if k in opts]
    if opts.get("min", 0) >= opts.get("max", 100) or len(set(thresholds)) != len(
        thresholds
    ):
        raise ValueError
    for key, low, high in (
        ("zoom", 1, 19),
        ("hours", 0 if kind == "map" else 1, 24),
        ("columns", 1, 4),
    ):
        if key in opts and (type(opts[key]) is not int or not low <= opts[key] <= high):
            raise ValueError
    if "time_zone" in opts and (
        not isinstance(opts["time_zone"], str)
        or not 1 <= len(opts["time_zone"]) <= 96
        or any(part in ("", ".", "..") for part in opts["time_zone"].split("/"))
    ):
        raise ValueError
    if kind == "clock" and any(
        opts[k] not in choices for k, choices in DIALS.items() if k in opts
    ):
        raise ValueError
    for flag in (
        *GLANCE_FIELDS,
        "bars",
        "seconds",
        "hide_border",
        "light",
        "analog",
        "needle",
        "bars",
        "twelve",
        "hide_date",
        "hide_border",
        "seconds",
    ):
        if flag in opts and type(opts[flag]) is not bool:
            raise ValueError
    if kind == "map":
        if any(k.split(".")[0] not in MAP_DOMAINS for k in entities) or room.get(
            "area"
        ):
            raise ValueError
        if "tiles" in opts and type(opts["tiles"]) is not bool:
            raise ValueError
        if opts.get("tiles") and (
            not isinstance(opts.get("attribution"), str)
            or not 1 <= len(opts["attribution"].strip()) <= 64
        ):
            raise ValueError
    if editing and kind == "conditional" and not entities:
        raise ValueError
    if not editing and kind in ("picture-elements", "picture-glance"):
        image = opts.get("image")
        if (
            not isinstance(image, str)
            or not image.startswith("image.")
            or not valid_entity_id(image)
        ):
            raise ValueError
        positions = opts.get("positions", {})
        if (
            not isinstance(positions, dict)
            or positions.keys() - set(entities)
            or any(
                not isinstance(pair, list)
                or len(pair) != 2
                or any(type(v) not in (int, float) or not 0 <= v <= 100 for v in pair)
                for pair in positions.values()
            )
        ):
            raise ValueError
    if (
        not editing
        and kind == "markdown"
        and (
            not isinstance(opts.get("content"), str)
            or not 1 <= len(opts["content"].strip()) <= 1024
        )
    ):
        raise ValueError
    return {"card": kind, "settings": opts}


def _history(hass, keys, hours, locations, baseline=False):
    from homeassistant.components.recorder.history import state_changes_during_period

    end = dt.utcnow()
    if locations:
        from homeassistant.components.recorder.history import get_significant_states

        states = get_significant_states(
            hass,
            end - timedelta(hours=hours),
            end,
            entity_ids=keys,
            significant_changes_only=False,
            include_start_time_state=False,
        )
        return {
            key: [p for state in items[-128:] if (p := point(state)) is not None]
            for key, items in states.items()
        }
    result = {}
    for key in keys:
        if key.startswith(("input_text.", "text.")):
            continue
        # A graph covers the chosen span; the activity list wants the newest rows.
        limit = GRAPH_STATES if baseline else 128
        changes = state_changes_during_period(
            hass,
            end - timedelta(hours=hours),
            end,
            key,
            no_attributes=True,
            descending=True,
            limit=limit + 1 if baseline else limit,
            include_start_time_state=baseline,
        )
        items = sorted(changes.get(key, ()), key=lambda s: s.last_updated)
        # Avoid drawing an uninterrupted interval across truncated history.
        items = items[-limit:]
        result[key] = (
            _thin(items, end - timedelta(hours=hours), end) if baseline else items
        )
    return result


def _thin(items, start, end):
    """Reduce numeric samples without merging state bands or bridging gaps."""
    if len(items) <= GRAPH_SLOTS:
        return items
    begin, span = start.timestamp(), (end - start).total_seconds()
    slots = {}
    for state in items:
        slot = int((state.last_updated.timestamp() - begin) * GRAPH_SLOTS / span)
        slots.setdefault(min(GRAPH_SLOTS - 1, max(0, slot)), []).append(state)
    kept = []
    for group in slots.values():
        picks = {0, len(group) - 1}
        values = []
        for i, state in enumerate(group):
            if (value := number(state.state)) is not None:
                values.append((value, i))
                continue
            # Preserve the last reading before a gap and the first after it.
            picks.update(range(max(0, i - 1), min(len(group), i + 2)))
        if values:
            picks |= {min(values)[1], max(values)[1]}
        kept.extend(group[i] for i in sorted(picks))
    return kept


class Boards:
    def __init__(
        self, hass, styles, changed, de, rooms, *, statistics=None, online_maps=False
    ):
        self.online_maps = online_maps
        self.statistics = statistics or panel_history.Statistics(hass)
        self.styles = styles
        self.hass = hass
        self.changed = changed
        self.de = de
        self.rooms = rooms
        self.job = None
        self.jobs = set()
        self.serial = 0
        self.history = None
        self.select(None, {})

    def select(self, page, visible):
        if self.job:
            self.job.cancel()
        self.job = None
        self.room = self.rooms.get(page)
        self.visible = visible if self.room else {}
        self.signature = None
        self.plot = None
        self.stats_retry = False
        self.last_frame = None
        self.packet = None
        self.targets = []
        self.data = {}
        self.background = None
        self.image_version = None
        self.data_keys = ()
        self.until = 0
        self.zoom = 0
        self.pan = (0, 0)
        self.index = 0
        self.next_draw = 0
        self.frame_view = None
        self.map_retry_at = math.inf
        self.map_retries = 0

    def keys(self):
        if self.room and (key := self.room["settings"].get("image")):
            return {key}
        return set()

    def location(self, visible):
        """Show only the selected entity, without inheriting a page's trail."""
        key = next(iter(visible.values()), "")
        if not key.startswith(("person.", "device_tracker.")):
            return
        state = self.hass.states.get(key)
        if (
            point(state) is None
            or masked(state)
            or not panel_tiles.visible(self.styles.get(key, {}), state)
        ):
            return
        opts = next(
            (
                room["settings"]
                for room in self.rooms.values()
                if room["card"] == "map" and key in room.get("entities", ())
            ),
            {},
        )
        self.room = {"card": "map", "settings": {**opts, "hours": 0}}
        self.visible = visible

    @property
    def seconds(self):
        return bool(
            self.room
            and self.room["card"] == "clock"
            and self.room["settings"].get("seconds")
        )

    @property
    def paged(self):
        return any(action == "next" for _, action in self.targets)

    def turn(self, serial, direction):
        if serial == self.serial and direction in (-1, 1) and self.paged:
            self.index += direction
            if self.room["card"] == "date":
                self.index = max(-1200, min(1200, self.index))
            self.next_draw = 0
            self.changed.set()

    def gesture(self, serial, steps, x, y, dx, dy):
        """Apply one completed gesture to its displayed frame."""
        if (
            not self.room
            or self.room["card"] != "map"
            or serial != self.serial
            or not self.targets
            or not -3 <= steps <= 3
            or not 0 <= x < 920
            or not 0 <= y < 424
            or abs(dx) > 1024
            or abs(dy) > 600
        ):
            return
        if not isinstance(self.targets, MapTargets):
            return
        base = self.targets.base_zoom
        current = max(1, min(19, base + self.zoom))
        level = max(1, min(19, current + steps))
        zoom = level - base
        scale = 2 ** (level - current)
        self.pan = tuple(
            max(-134217728, min(134217728, round((p + a) * scale - a - d)))
            for p, a, d in zip(self.pan, (x - 460, y - 212), (dx, dy), strict=True)
        )
        self.zoom = zoom
        self.next_draw = 0
        self.changed.set()

    def touch(self, serial, x, y):
        if serial != self.serial or x < 0 or y < 0:
            return None
        for (left, top, right, bottom), action in reversed(self.targets):
            if left <= x <= right and top <= y <= bottom:
                if isinstance(action, int):
                    return action
                if action == "today":
                    self.index = 0
                elif action == "reset":
                    self.zoom = 0
                    self.pan = (0, 0)
                elif action in ("+", "-"):
                    self.gesture(serial, 1 if action == "+" else -1, 460, 212, 0, 0)
                    return None
                elif isinstance(action, tuple) and action[0] == "power":
                    _, slot, expected = action
                    key = self.visible.get(slot)
                    state = self.hass.states.get(key) if key else None
                    if (
                        self.room["card"] == "area"
                        and key in self.room["settings"].get("area_controls", [])
                        and state
                        and state.state == expected
                        and "power" in describe(state)[1]
                        and panel_tiles.visible(self.styles.get(key, {}), state)
                    ):
                        return action
                    return None
                elif isinstance(action, tuple):
                    self.pan = (self.pan[0] + action[0], self.pan[1] + action[1])
                else:
                    self.turn(serial, 1 if action == "next" else -1)
                    return None
                self.next_draw = 0
                self.changed.set()
                break
        return None

    def update(self):
        if not self.room:
            return None
        now = dt.now()
        kind = self.room["card"]
        states = {i: self.hass.states.get(k) for i, k in self.visible.items()}
        image_key = self.room["settings"].get("image")
        image = self.hass.states.get(image_key) if image_key else None
        stamp = (
            int(now.timestamp())
            if self.seconds
            else now.strftime("%Y%m%d%H%M")
            if kind in ("clock", "history-graph")
            or self.room["settings"].get("clock")
            or "history-graph" in self.room["settings"].get("children", {}).values()
            else now.date()
            if kind == "date"
            else None
        )
        if kind in STATISTICS:
            stamp = panel_history.period_end(now)
        sig = (
            tuple(v.last_updated if v else None for v in states.values()),
            image.state if image else None,
            stamp,
            self.zoom,
            self.pan,
            self.index,
        )
        if kind == "map" and self.job and sig != self.signature:
            self.job.cancel()
            self.job = None
        if (
            not self.job
            and monotonic() >= self.next_draw
            and (
                sig != self.signature
                or monotonic() >= min(self.until, self.map_retry_at)
            )
        ):
            if sig != self.signature:
                self.map_retries = 0
            self.map_retry_at = math.inf
            self.signature = sig
            self.next_draw = monotonic() + 0.25
            rows = []
            for i, key in self.visible.items():
                state = states[i]
                style = self.styles.get(key)
                if (
                    key.startswith("_")
                    or (state and masked(state))
                    or (style and not panel_tiles.visible(style, state))
                ):
                    continue
                fields = (
                    tile(i, key, state, de=self.de, hass=self.hass, style=style)
                    .decode()
                    .split("\t")
                )
                rows.append((i, key, fields[3], fields[4].replace(" deg ", "°"), state))
            if kind not in (*STATISTICS, "activity") or self._plot_changed(stamp, rows):
                self.job = panel_jobs.start(self.jobs, self.load(rows, stamp if kind in STATISTICS else now, image))
        packet, self.packet = self.packet, None
        return packet

    def _plot_changed(self, end, rows):
        # Activity and hourly plots use recorded data, not live values.
        # Activity also omits entries whose current entity is absent.
        plot = end, self.index, tuple((*row[:3], row[4] is not None) for row in rows)
        if plot == self.plot and monotonic() < self.until:
            return False
        if not self.plot or self.plot[0] != end:
            self.until = 0
            self.stats_retry = False
        self.plot = plot
        return True

    async def _read_history(self, kind, hours, keys):
        """Keep one bounded result across tab changes without extending its lifetime."""
        query = (kind, hours, frozenset(keys))
        now = monotonic()
        if self.history and self.history[0] == query and now < self.history[1]:
            _, self.until, self.data = self.history
            return
        self.history = None
        self.until = now + 60
        await asyncio.sleep(panel_jobs.PAGE_SETTLE_SECONDS)
        async with asyncio.timeout(4):
            data = await get_instance(self.hass).async_add_executor_job(
                _history, self.hass, keys, hours, kind == "map", kind == "history-graph"
            )
        if self.job is asyncio.current_task():
            self.data = data
            self.history = (query, self.until, data)

    async def load(self, rows, now, image):
        kind = self.room["card"]
        opts = {
            **self.room["settings"],
            **{k: self.room[k] for k in ("rows", "columns") if k in self.room},
        }
        keys = [
            key for _, key, _, _, state in rows
            if kind != "map" or point(state) is not None
        ]
        if kind in STACKS:
            opts["scales"] = {
                key: child_scale(self.styles[key])
                for key in keys
                if key in self.styles and opts.get("children", {}).get(key) == "gauge"
            }
        try:
            if keys != self.data_keys:
                self.data = {}
                self.data_keys = keys
                self.stats_retry = False
                self.until = 0
            if monotonic() >= self.until:
                self.until = math.inf
                charts = [
                    key
                    for key in keys
                    if opts.get("children", {}).get(key) == "history-graph"
                ]
                if (
                    kind in HISTORY
                    and (hours := opts.get("hours", 0 if kind == "map" else 6))
                    and keys
                ):
                    await self._read_history(kind, hours, keys)
                elif kind in STACKS and charts:
                    # Only the entries shown as history graphs need Recorder.
                    await self._read_history("history-graph", opts.get("hours", 6), charts)
                elif kind in STATISTICS and keys:
                    # One early retry for late hourly data, then the normal gap interval.
                    self.until = monotonic() + (900 if self.stats_retry else 60)
                    self.stats_retry = True
                    await asyncio.sleep(panel_jobs.PAGE_SETTLE_SECONDS)
                    data = await self.statistics.read(set(keys), now)
                    if self.job is not asyncio.current_task():
                        return
                    self.data = data
                    latest = now.timestamp() - 3600
                    if all(
                        any(row["start"] == latest and (
                            row.get("mean") is not None or row.get("sum") is not None
                        ) for row in self.data.get(key, ()))
                        for key in keys
                    ):
                        self.until = math.inf
                    elif any(not self.data.get(key) for key in keys):
                        self.until = monotonic() + 900
            version = image.state if image else None
            if (
                kind in ("picture-elements", "picture-glance")
                and version != self.image_version
            ):
                self.background = None
                self.image_version = None
                if version not in (None, "unavailable", "unknown"):
                    picture = await ha_image.async_get_image(
                        self.hass, opts["image"], timeout=4
                    )
                    if len(picture.content) <= 8_388_608:
                        self.background = await self.hass.async_add_executor_job(
                            fit_background, picture.content
                        )
                    del picture
                self.image_version = version
        except Exception as err:  # noqa: BLE001 - isolate optional card providers
            _LOGGER.debug("Card data unavailable (%s)", type(err).__name__)
        try:
            if self.job is not asyncio.current_task():
                return
            root = (
                self.hass.config.path("bticino_c300x_maps")
                if opts.get("tiles")
                else None
            )
            zoom, pan = self.zoom, self.pan

            async def publish(root):
                result = await self.hass.async_add_executor_job(
                    render,
                    kind,
                    opts,
                    rows,
                    now,
                    self.de,
                    self.data,
                    self.background,
                    root,
                    zoom,
                    pan,
                    self.index,
                )
                if (
                    self.job is asyncio.current_task()
                    and (zoom, pan) == (self.zoom, self.pan)
                    and (
                        result[0] != self.last_frame
                        or result[1] != self.targets
                        or (kind == "map" and self.frame_view != (zoom, pan))
                    )
                ):
                    # More tiles for the same map view keep the frame's
                    # serial, so a tap or drag on it stays valid.
                    if (
                        kind != "map"
                        or self.frame_view != (zoom, pan)
                        or result[1] != self.targets
                    ):
                        self.serial = self.serial % 999999 + 1
                    self.frame_view = (zoom, pan)
                    self.packet, self.targets = result
                    self.last_frame = self.packet
                    self.changed.set()

            if kind == "map" and self.online_maps and not opts.get("tiles"):

                def retry(pause_until):
                    # Missing tiles are fetched again twice, never during a pause.
                    if self.job is asyncio.current_task() and self.map_retries < 2:
                        self.map_retry_at = max(
                            pause_until, monotonic() + (3, 15)[self.map_retries]
                        )
                        self.map_retries += 1

                root = await visible_tiles(
                    self.hass, opts, rows, self.data, zoom, pan, publish, retry
                )
                if self.job is not asyncio.current_task() or (zoom, pan) != (
                    self.zoom,
                    self.pan,
                ):
                    return
            await publish(root)
        except Exception as err:  # noqa: BLE001 - isolate optional card providers
            _LOGGER.warning("Panel card could not be drawn (%s)", type(err).__name__)
            self.targets = []
            self.last_frame = None
            self.packet = b""
        finally:
            if self.job is asyncio.current_task():
                self.job = None
                self.changed.set()

    async def close(self):
        self.select(None, {})
        self.history = None
        await asyncio.gather(*self.jobs, return_exceptions=True)
