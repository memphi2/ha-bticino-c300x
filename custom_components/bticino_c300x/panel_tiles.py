"""Per-entity presentation for the panel's fixed grid."""

import math
import re
from collections.abc import Collection, Mapping
from typing import Any

from homeassistant.core import State, valid_entity_id

from . import (
    panel_choices,
    panel_conditions,
    panel_features,
    panel_gauge,
    panel_scripts,
)
from .panel_access import ALARM_MODES
from .panel_controls import controls
from .panel_describe import describe
from .panel_details import SYMBOLS, feature_mask, masked, unavailable
from .panel_page_domains import PAGES, SPECIAL_PAGE_NAMES
from .panel_render import (
    DOMAIN_FIELDS,
    FORECAST_FIELDS,
    WEATHER_UNITS,
    Style,
    attribute,
    time_text,
    weather_reading,
)

TILES = "smart_home_tiles"
GESTURES = tuple(
    prefix + gesture + "_action"
    for prefix in ("", "icon_")
    for gesture in ("tap", "hold", "double_tap")
)
ACTIONS = ("default", "more-info", "toggle", "none")
TOGGLE = {
    "switch",
    "light",
    "input_boolean",
    "automation",
    "remote",
    "fan",
    "humidifier",
}
FEATURES = {
    "toggle": TOGGLE,
    "light-brightness": {"light"},
    "fan-speed": {"fan"},
    "cover-position": {"cover"},
    "cover-open-close": {"cover"},
    "valve-position": {"valve"},
    "valve-open-close": {"valve"},
    "target-temperature": {"climate", "water_heater"},
    "media-player-playback": {"media_player"},
    "button": {"button", "input_button"},
    "trend-graph": {"sensor"},
    "numeric-input": {"number", "input_number"},
    "select-options": {"select", "input_select"},
    "alarm-modes": {"alarm_control_panel"},
}
BASE_FEATURES = ("auto", "none", *FEATURES)
FEATURES.update(panel_features.DOMAINS)
FEATURES["humidifier-toggle"] = {"humidifier"}
CHOICES = {
    "features": ("auto", "none", *FEATURES),
    "features_position": ("bottom", "inline"),
    "size": ("fill", "compact", "medium"),
    "numeric_style": ("slider", "buttons"),
    "graph_detail": ("hourly", "fine"),
    "forecast_type": ("auto", *panel_features.FORECAST_PERIODS),
    "time_format": ("relative", "date", "time", "datetime"),
    "visibility": (
        "always",
        "available",
        "unavailable",
        "state",
        "state_not",
        "numeric_state",
    ),
}
CONTENT = [
    "state",
    "last_changed",
    "last_updated",
    "temperature",
    "current_temperature",
    "target_temp_high",
    "target_temp_low",
    "humidity",
    "current_humidity",
    "brightness",
    "percentage",
    "current_position",
    "current_tilt_position",
    "battery_level",
    "unit_of_measurement",
    "media_title",
    "media_artist",
    "volume_level",
    "hvac_action",
    "fan_mode",
    "preset_mode",
    "operation_mode",
    "friendly_name",
    "device_class",
    "event_type",
    "remaining",
    "duration",
    "last_triggered",
    "supported_features",
    *DOMAIN_FIELDS,
]
COLORS = panel_gauge.COLORS
FLAGS = (
    "needle",
    "round_temperature",
    "vertical",
    "hide_name",
    "hide_icon",
    "hide_state",
    "show_entity_picture",
)


CONTROL_SERVICES = {
    service: {domain}
    for domain, names in {
        "media_player": (
            "media_next_track",
            "media_previous_track",
            "volume_up",
            "volume_down",
        ),
        "fan": ("decrease_speed", "increase_speed"),
        "counter": ("increment", "decrement", "reset"),
        "cover": ("open_cover_tilt", "stop_cover_tilt", "close_cover_tilt"),
        "valve": ("open_valve", "stop_valve", "close_valve"),
        "vacuum": ("return_to_base", "locate", "clean_spot"),
        "lawn_mower": ("start_mowing", "dock"),
        "timer": ("cancel",),
        "image_processing": ("scan",),
    }.items()
    for service in names
}
CONTROL_SERVICES.update(
    {
        "start": {"vacuum", "timer"},
        "pause": {"vacuum", "lawn_mower", "timer"},
        "stop": {"vacuum", "lawn_mower"},
    }
)
SERVICES = {
    **CONTROL_SERVICES,
    "turn_on": TOGGLE,
    "turn_off": TOGGLE - {"automation"},
    "open_cover": {"cover"},
    "stop_cover": {"cover"},
    "close_cover": {"cover"},
    "media_play": {"media_player"},
    "media_pause": {"media_player"},
    "media_stop": {"media_player"},
}
GESTURE_CHOICES = (*ACTIONS, "direct", "assist", *SERVICES)


SERVICE_FEATURES = {
    "open_cover": 1,
    "close_cover": 2,
    "stop_cover": 8,
    "media_play": 16384,
    "media_pause": 1,
    "media_stop": 4096,
}


def service_available(state, action):
    if action in CONTROL_SERVICES:
        return not unavailable(state) and (
            any(svc == action and not params for svc, params in describe(state)[1].values())
            or any(
                control.service == action and not control.field and not control.editor
                for control in controls(state)
            )
        )
    required = SERVICE_FEATURES.get(action)
    if state is not None and state.domain == "fan":
        required = {"turn_on": 32, "turn_off": 16}.get(action)
    return not required or bool(
        state is not None and feature_mask(state.attributes.get("supported_features")) & required
    )


def _settings(item: Mapping[str, Any]) -> dict[str, Any]:
    code = item.get("code", {})
    if (
        not isinstance(code, dict)
        or code.get("entity", item.get("entity")) != item.get("entity")
        or "code" in code
    ):
        raise ValueError
    opts = {**item, **code}
    if isinstance(opts.get("entity"), str) and opts["entity"].startswith("camera."):
        opts.setdefault("show_entity_picture", True)
    if isinstance(opts.get("features"), list) and len(opts["features"]) > 1:
        if len(opts["features"]) != 2 or "secondary" in opts:
            raise ValueError
        opts["features"], opts["secondary"] = opts["features"]
    for field in ("features", "secondary"):
        if field not in opts:
            continue
        feature = panel_choices.unpack(opts, field, _single(opts[field]))
        if (
            isinstance(feature, dict)
            and feature.get("type") == "alarm-modes"
            and "modes" in feature
        ):
            if feature.keys() != {"type", "modes"} or "alarm_modes" in opts:
                raise ValueError
            opts["alarm_modes"] = feature["modes"]
            feature = "alarm-modes"
        if (
            isinstance(feature, dict)
            and feature.get("type") == "numeric-input"
            and set(feature) == {"type", "style"}
        ):
            opts["numeric_style"] = feature["style"]
            feature = "numeric-input"
        if (
            isinstance(feature, dict)
            and feature.get("type") in ("bar-gauge", "gauge")
            and feature.keys() <= {"type", "min", "max", "segments", "severity"}
        ):
            gauge = panel_gauge.options(feature)
            if any(k in opts and opts[k] != v for k, v in gauge.items()):
                raise ValueError
            opts.update(gauge)
            feature = feature["type"]
        opts[field] = _feature(feature)
    if "segments" in opts:
        opts["segments"] = panel_gauge.segments(opts["segments"])
    if opts.get("name") == {"type": "entity"}:
        opts.pop("name")
    grid = opts.pop("grid_options", {})
    if not isinstance(grid, dict) or grid.keys() - {"rows", "columns"}:
        raise ValueError
    if "_columns" in opts:
        raise ValueError
    if "width" in opts:
        width = opts.pop("width")
        if (
            type(width) not in (int, float)
            or not 1 <= width <= 12
            or int(width) != width
        ):
            raise ValueError
        opts["_columns"] = int(width)
    if grid:
        rows, cols = grid.get("rows", "auto"), grid.get("columns", "full")
        if cols != "full" and (type(cols) is not int or not 1 <= cols <= 12):
            raise ValueError
        if rows != "auto" and (type(rows) is not int or not 1 <= rows <= 12):
            raise ValueError
        if "rows" in grid:
            opts["size"] = "compact" if rows == 1 else "medium" if rows == 2 else "fill"
        if "columns" in grid:
            opts["_columns"] = 12 if cols == "full" else cols
    conditions = opts.get("visibility")
    if isinstance(conditions, list):
        opts.pop("visibility")
        if conditions:
            if opts.keys() & {"states", "above", "below", "visibility_attribute"}:
                raise ValueError
            opts.update(
                panel_conditions.tile_visibility(conditions, item.get("entity"))
            )
    return opts


def direct(entity: str, action: object) -> bool:
    """Restrict service gestures to the configured button, script or scene."""
    if action == "direct":
        return entity.partition(".")[0] in (
            "button",
            "input_button",
            "scene",
            "script",
        ) and not entity.endswith(".all")
    if not isinstance(action, dict) or action.get("action") != "perform-action":
        return False
    if action.keys() - {"action", "perform_action", "target"}:
        return False
    domain = entity.partition(".")[0]
    target = action.get("target", {})
    service = action.get("perform_action")
    if domain == "script" and service == entity and target == {}:
        return entity != "script.all"
    if domain not in ("button", "input_button", "scene", "script") or entity.endswith(
        ".all"
    ):
        return False
    expected = domain + (".press" if "button" in domain else ".turn_on")
    return service == expected and target in (
        {"entity_id": entity},
        {"entity_id": [entity]},
    )


def redirect_pages(
    tiles: Collection[dict[str, Any]],
    renamed: Mapping[str, str],
    *,
    visible: Collection[str] | None = None,
) -> list[dict[str, Any]]:
    """Update all six gesture targets in one pass, including swaps of two page names."""
    targets = {"navigate:room:" + old: "navigate:room:" + new for old, new in renamed.items() if old != new}
    result = []
    for tile in tiles:
        item = tile.copy()
        if visible is None or item["entity"] in visible:
            for key in GESTURES:
                action = item.get(key)
                if isinstance(action, str) and action in targets:
                    item[key] = targets[action]
        result.append(item)
    return result


def gesture_value(entity: str, action: object) -> str | None:
    if direct(entity, action):
        return "direct"
    if isinstance(action, str):
        return action
    if not isinstance(action, dict):
        return None
    if (
        set(action) == {"action"}
        and isinstance(action["action"], str)
        and action["action"] in (*ACTIONS, "assist")
    ):
        return action["action"]
    if (
        set(action) == {"action", "perform_action", "target"}
        and action["action"] == "perform-action"
        and action["target"] in ({"entity_id": entity}, {"entity_id": [entity]})
    ):
        for service in SERVICES:
            if action["perform_action"] == f"{entity.partition('.')[0]}.{service}":
                return service
    return None


def supported_gesture(entity: str, action: object) -> bool:
    value = gesture_value(entity, action)
    domain = entity.partition(".")[0]
    if not value:
        return False
    if value == "direct":
        return direct(entity, action)
    if value in SERVICES:
        return domain in SERVICES[value] and not entity.endswith(".all")
    if value.startswith("navigate:"):
        key = value.removeprefix("navigate:")
        if key.startswith("room:"):
            name = key[5:]
            return bool(name.strip()) and len(name) <= 64 and name.isprintable()
        return key in PAGES or key in SPECIAL_PAGE_NAMES
    if value.startswith("script:"):
        return domain not in panel_scripts.SPECIAL and bool(
            re.fullmatch(r"script:[0-9a-f]{10}", value)
        )
    return value in (*ACTIONS, "assist") and (value != "toggle" or domain in TOGGLE)


def _single(value: object) -> object:
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def blank(opts):
    """A tile hiding its name, icon and state shows nothing but a picture."""
    return all(
        opts.get(key) for key in ("hide_name", "hide_icon", "hide_state")
    ) and not opts.get("show_entity_picture")


def shows_nothing(item: Mapping[str, Any]) -> bool:
    """A tile that would show nothing with its effective settings; a camera
    tile shows its picture unless told otherwise."""
    try:
        return bool(blank(_settings(item)))
    except ValueError:
        return False


def validate(items: object, domains: Collection[str]) -> list[dict[str, Any]]:
    if not isinstance(items, list) or len(items) > 192:
        raise ValueError
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not item:
            raise ValueError
        opts = _settings(item)
        entity = opts.get("entity")
        if not isinstance(entity, str) or not valid_entity_id(entity) or entity in seen:
            raise ValueError
        seen.add(entity)
        domain = entity.partition(".")[0]
        if (
            entity.endswith(".all")
            or domain not in domains
            or opts.get("type", "tile") != "tile"
        ):
            raise ValueError
        allowed = {
            "entity",
            "_columns",
            "above",
            "below",
            "type",
            "name",
            "icon",
            "color",
            "code",
            "states",
            "visibility_attribute",
            "presets",
            "first_choices",
            "second_choices",
            "first_display",
            "second_display",
            "alarm_modes",
            "secondary",
            "min",
            "max",
            "colors",
            "state_content",
            "hours_to_show",
            "segments",
            "graph_min",
            "graph_max",
            "unit",
            *FLAGS,
            *GESTURES,
            *CHOICES,
        }
        if opts.keys() - allowed or any(
            type(opts.get(k, False)) is not bool for k in FLAGS
        ):
            raise ValueError
        if domain != "weather" and (
            "forecast_type" in opts or "round_temperature" in opts
        ):
            raise ValueError
        if opts.get("show_entity_picture") and domain not in ("image", "camera"):
            raise ValueError
        if blank(opts):
            raise ValueError
        if opts.get("vertical") and opts.get("features_position") == "inline":
            raise ValueError
        for key in ("name", "icon", "color"):
            value = opts.get(key, "")
            if (
                not isinstance(value, str)
                or len(value) > 48
                or (value and not value.isprintable())
            ):
                raise ValueError
        if opts.get("icon") and opts["icon"].removeprefix("mdi:") not in SYMBOLS:
            raise ValueError
        color = opts.get("color")
        if color and color not in COLORS and not re.fullmatch("#[0-9a-fA-F]{6}", color):
            raise ValueError
        for key in GESTURES:
            if not supported_gesture(entity, opts.get(key, "default")):
                raise ValueError
        for key, options in CHOICES.items():
            value = opts.get(key, options[0])
            if key == "features":
                value = _feature(value)
                if value not in options or (
                    value in FEATURES and domain not in FEATURES[value]
                ):
                    raise ValueError
            elif value not in options:
                raise ValueError
        presets = opts.get("presets", [])
        feature = _feature(opts.get("features"))
        second = opts.get("secondary", "none")
        if second != "none" and (
            not isinstance(second, str)
            or second not in FEATURES
            or domain not in FEATURES[second]
            or feature not in FEATURES
            or feature == second
            or {feature, second} == {"toggle", "humidifier-toggle"}
        ):
            raise ValueError
        panel_choices.validate(opts)
        selected = {name for name in (feature, second) if isinstance(name, str)}
        if "alarm_modes" in opts:
            modes = opts["alarm_modes"]
            if (
                "alarm-modes" not in selected
                or not isinstance(modes, list)
                or not modes
                or any(mode not in ALARM_MODES for mode in modes)
                or len(set(modes)) != len(modes)
            ):
                raise ValueError
        if "unit" in opts:
            unit = opts["unit"]
            if (
                (domain != "sensor" and "gauge" not in selected)
                or not isinstance(unit, str)
                or not unit.isprintable()
                or len(unit.encode()) > 12
            ):
                raise ValueError
        if "trend-graph" in selected:
            hours = opts.get("hours_to_show", 24)
            if (
                type(hours) not in (int, float)
                or not 1 <= hours <= 24
                or int(hours) != hours
            ):
                raise ValueError
            limits = [opts[k] for k in ("graph_min", "graph_max") if k in opts]
            if any(
                type(n) not in (int, float) or not -1e12 <= n <= 1e12 for n in limits
            ) or (len(limits) == 2 and limits[0] >= limits[1]):
                raise ValueError
        elif opts.keys() & {"graph_detail", "hours_to_show", "graph_min", "graph_max"}:
            raise ValueError
        if "needle" in opts and "gauge" not in selected:
            raise ValueError
        if selected.intersection(("bar-gauge", "gauge")):
            low, high = opts.get("min", 0), opts.get("max", 100)
            if (
                any(
                    type(n) not in (float, int) or not -1e12 <= n <= 1e12
                    for n in (low, high)
                )
                or low >= high
            ):
                raise ValueError
        elif opts.keys() & {"min", "max", "segments"}:
            raise ValueError
        colors = opts.get("colors", [])
        if "light-color-favorites" in selected:
            if (
                not isinstance(colors, list)
                or not 1 <= len(colors) <= 3
                or any(
                    not isinstance(color, str)
                    or not re.fullmatch("#[0-9a-fA-F]{6}", color)
                    for color in colors
                )
            ):
                raise ValueError
        elif colors:
            raise ValueError
        if favorites := selected.intersection(panel_features.PRESETS):
            for favorite in favorites:
                panel_features.preset_values(favorite, presets)
        elif presets:
            raise ValueError
        if "visibility_attribute" in opts:
            attr = opts["visibility_attribute"]
            if (
                opts.get("visibility") not in ("numeric_state", "state", "state_not")
                or attr not in ("state", *panel_conditions.ATTRIBUTES)
                or DOMAIN_FIELDS.get(attr, domain) != domain
            ):
                raise ValueError
        bounds = [opts[k] for k in ("above", "below") if k in opts]
        if opts.get("visibility") == "numeric_state":
            if (
                not bounds
                or any(
                    type(v) not in (int, float) or not -1e12 <= v <= 1e12
                    for v in bounds
                )
                or len(bounds) == 2
                and bounds[0] >= bounds[1]
            ):
                raise ValueError
        elif bounds:
            raise ValueError
        states = opts.get("states", [])
        if (
            not isinstance(states, list)
            or len(states) > 16
            or any(not isinstance(s, str) or not 0 < len(s) <= 64 for s in states)
        ):
            raise ValueError
        if opts.get("visibility") in ("state", "state_not") and not states:
            raise ValueError
        content = opts.get("state_content", [])
        if isinstance(content, str):
            content = [content]
        if (
            not isinstance(content, list)
            or len(content) > 6
            or any(
                k not in CONTENT or DOMAIN_FIELDS.get(k, domain) != domain
                for k in content
            )
        ):
            raise ValueError
    return items


def _feature(value: object) -> object:
    if value == []:
        return "none"
    value = _single(value)
    return (
        value["type"] if isinstance(value, dict) and set(value) == {"type"} else value
    )


def editable(card: Mapping[str, Any]) -> dict[str, Any]:
    """Translate dashboard options into editable controls."""
    opts = _settings(card)
    opts.pop("type", None)
    opts.pop("code", None)
    if "_columns" in opts:
        opts["width"] = opts.pop("_columns")
    for key in GESTURES:
        if key in opts and isinstance(opts[key], dict):
            opts[key] = gesture_value(card["entity"], opts[key])
    if isinstance(opts.get("state_content"), str):
        opts["state_content"] = [opts["state_content"]]
    if opts.get("icon"):
        opts["icon"] = "mdi:" + opts["icon"].removeprefix("mdi:")
    if "features" in opts:
        opts["features"] = _feature(opts["features"])
    return opts


def secondary(opts: Style) -> dict[str, Any] | None:
    if opts and opts.get("secondary", "none") != "none":
        result = {**opts, "features": opts["secondary"], "secondary": "none"}
        for suffix in ("choices", "display"):
            result.pop("first_" + suffix, None)
            if "second_" + suffix in result:
                result["first_" + suffix] = result.pop("second_" + suffix)
        return result
    return None


def forecast_content(opts: Style) -> tuple[str, ...]:
    if not opts or opts.get("hide_state"):
        return ()
    content = opts.get("state_content") or ()
    if isinstance(content, str):
        content = (content,)
    return tuple(k for k in content if k in FORECAST_FIELDS)


def forecast_enabled(opts: Style, state: State | None) -> bool:
    """Refresh the tile when either feature row needs an updated forecast."""
    return bool(
        forecast(opts, state)
        or (
            opts
            and (
                opts.get("secondary") in panel_features.FORECASTS
                or forecast_content(opts)
            )
            and not unavailable(state)
            and visible(opts, state)
        )
    )


def forecast(opts: Style, state: State | None) -> str | None:
    if not opts or unavailable(state) or not visible(opts, state):
        return None
    feature = _feature(opts.get("features"))
    return (
        feature
        if isinstance(feature, str) and feature in panel_features.FORECASTS
        else None
    )


def feature_row(opts, state, label, de, temperature_unit="°C"):
    if not opts or unavailable(state) or not visible(opts, state):
        return ""
    feature = _feature(opts.get("features"))
    if not panel_features.inline(feature, opts):
        return ""
    return panel_features.row(state, feature, label, opts, de, temperature_unit)


def needs_plot(opts: Mapping[str, Any]) -> bool:
    return "trend-graph" in (_feature(opts.get("features")), opts.get("secondary"))


def settings(options: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["entity"]: _settings(item) for item in options.get(TILES, ())}


def visible(opts: Mapping[str, Any], state: State | None) -> bool:
    condition: str | None = opts.get("visibility")
    if not condition or condition == "always":
        return True
    if condition in ("available", "unavailable"):
        return unavailable(state) == (condition == "unavailable")
    attr = opts.get("visibility_attribute", "state")
    if attr != "state":
        raw = panel_conditions.comparison_value(state, attr)
        if raw is None:
            return False
    else:
        raw = getattr(state, "state", "unavailable")
    if condition == "numeric_state":
        if unavailable(state):
            return False
        try:
            value = float(raw)
        except ValueError:
            return False
        return bool(opts.get("above", -math.inf) < value < opts.get("below", math.inf))
    if condition in ("state", "state_not"):
        if state and masked(state):
            return False
        return (raw in opts["states"]) == (condition == "state")
    return True


def present(opts, state, name, value, fields, *, de=False, lookup=None, summary=None):
    """Keep the original action mask, raw state and bounds intact."""
    flags = 1 << 12
    for j, key in enumerate(GESTURES):
        action = gesture_value(opts["entity"], opts.get(key, "default"))
        if action not in ACTIONS:
            flags |= 1 << (22 + j)
            continue
        flags |= ACTIONS.index(action) << (2 * j)
    flags |= int(opts.get("vertical", False)) << 13
    flags |= int(opts.get("hide_state", False)) << 14
    flags |= int(not visible(opts, state)) << 15
    flags |= int(opts.get("features_position") == "inline") << 16
    feature = _feature(opts.get("features", "auto"))
    if panel_features.inline(feature, opts):
        feature = "none"
    elif feature == "humidifier-toggle":
        feature = "toggle"
    flags |= BASE_FEATURES.index(feature) << 17
    flags |= int(opts.get("show_entity_picture", False)) << 21
    fields = list(fields)
    if not unavailable(state):
        if feature == "numeric-input":
            scale = next((ctrl.scale for ctrl in controls(state) if ctrl.scale), None)
            if scale and opts.get("numeric_style", "slider") == "slider":
                low, high, _ = scale
                fields[3] = round((float(state.state) - low) * 1000 / (high - low))
                flags |= 1 << 30
            elif not scale:
                flags = (flags & ~(15 << 17)) | (1 << 17)
        if icon := opts.get("icon"):
            fields[0] = SYMBOLS[icon.removeprefix("mdi:")]
        if color := opts.get("color"):
            fields[-1] = COLORS.get(color, color[1:].lower())
        if "unit" in opts:
            value = f"{state.state} {opts['unit']}".strip()
        if opts.get("segments") and "gauge" in (
            opts.get("features"),
            opts.get("secondary"),
        ):
            try:
                reading = float(state.state)
            except ValueError:
                pass
            else:
                if math.isfinite(reading):
                    value = panel_gauge.active(opts["segments"], reading).get(
                        "label", value
                    )
        content = opts.get("state_content") or ["state"]
        parts = []
        for key in [content] if isinstance(content, str) else content:
            if key == "state":
                part = value
            elif key == "unit_of_measurement" and "unit" in opts:
                part = opts["unit"]
            elif key in ("last_changed", "last_updated"):
                part = time_text(
                    getattr(state, key), opts.get("time_format", "relative")
                )
            elif state.domain == "weather" and key in WEATHER_UNITS:
                part = weather_reading(state, key, opts.get("round_temperature", False))
            elif state.domain == "weather" and key in FORECAST_FIELDS:
                part = (summary or {}).get(key)
                if part is None and key == "forecast_summary":
                    part = weather_reading(state, "humidity", False)
            else:
                part = attribute(state, key, de, lookup)
            if isinstance(part, (str, int, float)):
                parts.append(str(part))
        value = " / ".join(parts) or "-"
    flags |= CHOICES["size"].index(opts.get("size", "fill")) << 28
    columns = opts.get("_columns", 12)
    return opts.get("name") or name, value, fields, f"{columns:x}{flags:08x}"


async def activate(hass, options, entity, command):
    """Resolve the action again in HA. The panel cannot supply a service or target."""
    opts = settings(options).get(entity)
    state = hass.states.get(entity)
    if not opts or unavailable(state) or not visible(opts, state):
        raise ValueError
    domain = state.domain
    if command.startswith("^"):
        opts = secondary(opts)
        command = command[1:]
        if not opts or command.startswith("gesture"):
            raise ValueError
    feature = _feature(opts.get("features"))
    if panel_features.inline(feature, opts) and command.startswith(("!", "range ")):
        service, data = panel_features.resolve(state, feature, command, opts)
    elif (
        command.startswith("range ")
        and feature == "numeric-input"
        and opts.get("numeric_style", "slider") == "slider"
    ):
        value = command[6:]
        if not value.isascii() or not value.isdecimal() or len(value) > 4:
            raise ValueError
        control = next((ctrl for ctrl in controls(state) if ctrl.scale), None)
        if not control:
            raise ValueError
        service, data = control.resolve(int(value))
    elif (
        command in ("step-", "step+")
        and feature == "numeric-input"
        and opts.get("numeric_style") == "buttons"
    ):
        for control in controls(state):
            if (
                control.field == "value"
                and not control.editor
                and not control.scale
                and (control.value > float(state.state)) == (command == "step+")
            ):
                service, data = control.resolve(None)
                break
        else:
            raise ValueError
    elif command == "press" and feature == "button":
        service, data = "press", {}
    elif command in {f"gesture{n}" for n in range(len(GESTURES))}:
        raw = opts.get(GESTURES[int(command[-1])])
        action = gesture_value(entity, raw)
        if not action or not supported_gesture(entity, raw):
            raise ValueError
        if action == "assist" or action.startswith("navigate:"):
            return action
        if action.startswith("script:"):
            row = panel_scripts.bindings(
                state, options.get(panel_scripts.SCRIPTS, ())
            ).get(action[7:])
            script = hass.states.get(row["script"]) if row else None
            if (
                row is None
                or script is None
                or script.state != "off"
                or row["script"] == "script.all"
            ):
                raise ValueError
            domain, service, entity = "script", "turn_on", row["script"]
        elif action == "direct":
            service = "press" if domain in ("button", "input_button") else "turn_on"
        elif action in SERVICES and service_available(state, action):
            service = action
        else:
            raise ValueError
        data = {}
    else:
        raise ValueError
    await hass.services.async_call(
        domain, service, {"entity_id": entity, **data}, blocking=True
    )
