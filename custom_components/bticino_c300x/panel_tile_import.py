"""One-time import of chosen HA tiles from a single dashboard."""

import json
from hashlib import sha256

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from . import panel_gauge, panel_tiles
from .panel_render import WEATHER_UNITS
from .smart_home import PAGES

CARD_TYPES = (
    "tile",
    "gauge",
    "button",
    "entity",
    "picture-entity",
    "light",
    "thermostat",
    "humidifier",
    "entity-button",
    "media-control",
    "todo-list",
    "timer-list",
    "sensor",
    "plant-status",
    "weather-forecast",
    "alarm-panel",
)
GESTURES = ("tap_action", "hold_action", "double_tap_action")
FIELDS = {
    "gauge": {"min", "max", "needle", "severity", "segments", "color", "unit"},
    "entity": {"attribute"},
    "button": {"show_icon", "show_name", "show_state"},
    "picture-entity": {"show_name", "show_state", "camera_view", "camera_image"},
    "media-control": set(),
    "todo-list": set(),
    "timer-list": set(),
    "sensor": {"graph", "unit", "detail", "hours_to_show", "limits", "color"},
    "plant-status": set(),
    "weather-forecast": {
        "show_forecast",
        "show_current",
        "forecast_type",
        "round_temperature",
        "secondary_info_attribute",
    },
    "alarm-panel": {"states"},
    "light": set(),
    "thermostat": {"features"},
    "humidifier": {"features"},
}
FEATURE = {
    "light": ("light", "light-brightness"),
    "alarm-panel": ("alarm_control_panel", "alarm-modes"),
    "media-control": ("media_player", "media-player-playback"),
    "plant-status": ("plant", "none"),
    "todo-list": ("todo", "todo-add"),
    "timer-list": ("timer_list", "none"),
    "thermostat": ("climate", "target-temperature"),
    "humidifier": ("humidifier", "target-humidity"),
}


def dashboards(hass):
    data = getattr(hass, "data", {}).get(LOVELACE_DATA)
    return {
        path or "": dashboard
        for path, dashboard in getattr(data, "dashboards", {}).items()
    }


def _shown(card, key, default):
    value = card.pop(key, default)
    if type(value) is not bool:
        raise ValueError
    return value


def _native_card(source):
    """Adapt single-entity cards without introducing a second action target."""
    kind = source.get("type")
    if kind == "tile":
        return source
    if kind == "entity-button":
        kind = "button"
    entity = source["entity"]
    if source.keys() - FIELDS[kind] - {
        "type", "entity", "name", "icon", "visibility", "grid_options", *GESTURES,
    }:
        raise ValueError
    domain = entity.partition(".")[0]
    card = dict(source, type="tile")
    if kind in ("button", "picture-entity"):
        for part in ("name", "state", "icon"):
            # A button hides its state by default; a picture shows no icon.
            default = part != "state" or kind == "picture-entity"
            if not _shown(card, "show_" + part, default) or (
                part == "icon" and kind == "picture-entity"
            ):
                card["hide_" + part] = True
    if kind == "gauge":
        card["features"] = "gauge"
        config = {k: card.pop(k) for k in ("severity", "segments") if k in card}
        card.update(panel_gauge.options(config))
        if config:
            card.pop("color", None)
        elif (
            "color" in card
            and isinstance(card["color"], str)
            and card["color"] not in panel_tiles.COLORS
        ):
            card["color"] = panel_gauge.opaque(card["color"])
    elif kind == "button":
        card["vertical"] = True
        card.setdefault(
            "tap_action", "toggle" if domain in panel_tiles.TOGGLE else "more-info"
        )
    elif kind == "picture-entity":
        if (
            domain not in ("camera", "image")
            or card.pop("camera_image", entity) != entity
            or card.pop("camera_view", "auto") != "auto"
        ):
            raise ValueError
        card["show_entity_picture"] = True
    elif kind == "sensor":
        if domain != "sensor" or card.get("graph") not in (None, "none", "line"):
            raise ValueError
        if card.pop("graph", None) == "line":
            card["features"] = "trend-graph"
            limits = card.pop("limits", {})
            if not isinstance(limits, dict) or limits.keys() - {"min", "max"}:
                raise ValueError
            card.update({"graph_" + k: v for k, v in limits.items()})
            hours = card.get("hours_to_show")
            if type(hours) in (int, float) and hours > 24:
                # The panel draws at most 24 hours.
                card["hours_to_show"] = 24
            if "detail" in card:
                detail = card.pop("detail")
                if type(detail) is not int or detail not in (1, 2):
                    raise ValueError
                card["graph_detail"] = "fine" if detail == 2 else "hourly"
        else:
            for field in ("limits", "hours_to_show", "detail"):
                card.pop(field, None)
    elif kind == "weather-forecast":
        current = _shown(card, "show_current", True)
        forecast = _shown(card, "show_forecast", True)
        period = card.get("forecast_type", "daily")
        extra = card.pop("secondary_info_attribute", None)
        if (
            domain != "weather"
            or not (current or forecast)
            or period not in panel_tiles.CHOICES["forecast_type"][1:]
            or extra not in (None, "extrema", "precipitation", *WEATHER_UNITS)
        ):
            raise ValueError
        if current:
            card["state_content"] = list(
                dict.fromkeys(("temperature", extra or "forecast_summary"))
            )
        else:
            card["hide_state"] = True
        if forecast:
            card["features"] = "temperature-forecast"
    elif kind == "entity":
        if "attribute" in card:
            card["state_content"] = [card.pop("attribute")]
    else:
        expected, feature = FEATURE[kind]
        if domain != expected:
            raise ValueError
        if kind == "alarm-panel":
            # Without a states list the HA card arms Home and Away.
            states = card.pop("states", ["arm_home", "arm_away"])
            if not isinstance(states, list) or not all(
                isinstance(state, str) and state.startswith("arm_") for state in states
            ):
                raise ValueError
            card["alarm_modes"] = [
                "armed_" + state[4:] for state in states
            ] + ["disarmed"]
        features = card.get("features", [])
        if not isinstance(features, list):
            raise ValueError
        card["features"] = [feature, *features]
    card.setdefault("features", "none")
    card.setdefault("tap_action", "more-info")
    for action in GESTURES:
        card["icon_" + action] = card.get(action, "none")
    return card


def _cards(node):
    if (
        not isinstance(node, dict)
        or node.get("visible") is not None
        or (node.get("visibility") and node.get("type") not in CARD_TYPES)
    ):
        return
    if node.get("type") in CARD_TYPES:
        yield node
        return
    if node.get("type") not in (
        None,
        "sections",
        "masonry",
        "panel",
        "grid",
        "horizontal-stack",
        "vertical-stack",
    ):
        return
    for attr in ("sections", "cards"):
        if isinstance(node.get(attr), list):
            for child in node[attr]:
                yield from _cards(child)


def unsupported(card, refused=None):
    """Gestures the panel cannot run, then those the entity or permissions refuse."""
    keys = [
        key
        for key in panel_tiles.GESTURES
        if key in card and not panel_tiles.supported_gesture(card["entity"], card[key])
    ]
    if refused is not None:
        try:
            extra = refused({**card, **dict.fromkeys(keys, "none")})
        except (TypeError, ValueError):
            extra = ()
        keys += [key for key in extra if key not in keys]
    return keys


async def choices(dashboard, refused=None):
    try:
        config = await dashboard.async_load(False)
    except HomeAssistantError:
        return {}
    if not isinstance(config, dict) or not isinstance(config.get("views"), list):
        return {}
    result = {}
    for index, view in enumerate(config["views"], 1):
        for number, card in enumerate(_cards(view), 1):
            entity = card.get("entity")
            if not isinstance(entity, str):
                continue
            label = f"{view.get('title') or index} · {number} · {entity}"
            source_kind = card["type"]
            try:
                card = _native_card(card)
                panel_tiles.validate(
                    [{**card, **dict.fromkeys(unsupported(card), "none")}],
                    PAGES["favorites"],
                )
            except (KeyError, TypeError, ValueError):
                continue
            if source_kind != "tile":
                label += " · " + source_kind
            if disabled := unsupported(card, refused):
                label += " ⚠ " + ", ".join(
                    key.removesuffix("_action") for key in disabled
                )
            token = sha256(
                json.dumps([index, number, card], sort_keys=True).encode()
            ).hexdigest()[:20]
            result[token] = (label, card)
    return result


def selection(options):
    return SelectSelector(
        SelectSelectorConfig(
            options=[{"value": key, "label": label} for key, label in options.items()],
            multiple=True,
            sort=False,
        )
    )


def merge(current, choices, selected, domains, *, refused=None, disable_unsupported=False):
    """Keep the selection atomic and require consent to disable gestures."""
    if not selected or any(key not in choices for key in selected):
        raise ValueError
    additions = []
    for key in selected:
        card = choices[key][1]
        if "code" in card:
            raise ValueError
        if disabled := unsupported(card, refused):
            if not disable_unsupported:
                raise ValueError
            card = {**card, **dict.fromkeys(disabled, "none")}
        panel_tiles.validate([card], domains)
        additions.append(panel_tiles.editable(card))
    replaced = {row["entity"] for row in additions}
    keep = [item for item in current if item["entity"] not in replaced]
    return panel_tiles.validate(keep + additions, domains)
