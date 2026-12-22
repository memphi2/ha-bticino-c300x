"""Ordered choices on each of the two independent tile feature rows."""

from collections.abc import Iterable, Sequence
from typing import Any

from homeassistant.core import State

from .panel_controls import Control
from .panel_details import feature_mask

MODES = {
    "climate-hvac-modes": ("hvac_modes", "hvac_modes"),
    "climate-fan-modes": ("fan_modes", "fan_modes"),
    "climate-preset-modes": ("preset_modes", "preset_modes"),
    "climate-swing-modes": ("swing_modes", "swing_modes"),
    "climate-swing-horizontal-modes": (
        "swing_horizontal_modes",
        "swing_horizontal_modes",
    ),
    "fan-preset-modes": ("preset_modes", "preset_modes"),
    "humidifier-modes": ("modes", "available_modes"),
    "water-heater-operation-modes": ("operation_modes", "operation_list"),
    "media-player-source": ("sources", "source_list"),
    "media-player-sound-mode": ("sound_modes", "sound_mode_list"),
    "vacuum-fan-speed": ("fan_speeds", "fan_speed_list"),
}
COMMANDS = {
    "timer-actions": ("actions", ("start", "pause", "cancel", "finish")),
    "counter-actions": ("actions", ("increment", "decrement", "reset")),
    "vacuum-commands": (
        "commands",
        ("start_pause", "stop", "clean_spot", "locate", "return_home"),
    ),
    "lawn-mower-commands": ("commands", ("start_pause", "stop", "dock")),
    "media-player-playback": (
        "controls",
        (
            "turn_on",
            "turn_off",
            "media_play",
            "media_pause",
            "media_play_pause",
            "media_stop",
            "media_previous_track",
            "media_next_track",
            "volume_down",
            "volume_up",
            "volume_mute",
            "shuffle",
            "repeat",
        ),
    ),
}
ROWS = {"features": "first", "secondary": "second"}
MAX_ITEMS = 16


def unpack(opts: dict[str, Any], field: str, feature: object) -> object:
    if not isinstance(feature, dict):
        return feature
    name = feature.get("type")
    if not isinstance(name, str) or not name:
        raise ValueError
    if name == "fan-speed" and feature.keys() == {"type", "style"}:
        if feature["style"] not in ("buttons", "slider"):
            raise ValueError
        return "fan-speed-buttons" if feature["style"] == "buttons" else name
    if name not in MODES and name not in COMMANDS:
        return feature
    key = MODES[name][0] if name in MODES else COMMANDS[name][0]
    if feature.keys() - {"type", key, "style"}:
        raise ValueError
    for source, suffix in ((key, "_choices"), ("style", "_display")):
        if source in feature:
            target = ROWS[field] + suffix
            if target in opts:
                raise ValueError
            opts[target] = feature[source]
    return name


def validate(opts: dict[str, Any]) -> None:
    for field, prefix in ROWS.items():
        name = opts.get(field)
        if prefix + "_display" in opts and (
            name not in MODES or opts[prefix + "_display"] not in ("icons", "dropdown")
        ):
            raise ValueError
        key = prefix + "_choices"
        if key not in opts:
            continue
        items = opts[key]
        if (
            name not in MODES
            and name not in COMMANDS
            or not isinstance(items, list)
            or not 1 <= len(items) <= MAX_ITEMS
            or any(
                not isinstance(v, str)
                or not v.strip()
                or not v.isprintable()
                or len(v) > 128
                or (name in COMMANDS and v not in COMMANDS[name][1])
                for v in items
            )
            or len(set(items)) != len(items)
        ):
            raise ValueError


def playback(value: str, features: int) -> str | None:
    if value == "playing" and features & 1:
        return "media_pause"
    if value in ("paused", "idle") and features & 16384:
        return "media_play"
    return None


def commands(
    state: State,
    feature: str,
    order: Sequence[str],
    available: Iterable[Control],
    tracks: Iterable[Control],
) -> list[Control]:
    """Limit aliases to actions available for this entity and current state."""
    index: dict[str, Control] = {}
    cycle = ("off", "one", "all")
    repeat = state.attributes.get("repeat")
    for item in available:
        if item.editor or item.scale:
            continue
        if not item.field or item.service == "volume_mute":
            index[item.service] = item
        elif item.service == "shuffle_set":
            index["shuffle"] = item
        elif (
            item.service == "repeat_set"
            and repeat in cycle
            and item.value == cycle[(cycle.index(repeat) + 1) % 3]
        ):
            index["repeat"] = item
    if feature == "media-player-playback":
        index.update({item.service: item for item in tracks})
        action = playback(
            state.state, feature_mask(state.attributes.get("supported_features"))
        )
        if action:
            index[action] = index["media_play_pause"] = Control(
                "Pause" if action == "media_pause" else "Play", action
            )
    else:
        start = "start_mowing" if state.domain == "lawn_mower" else "start"
        toggle = "pause" if state.state in ("cleaning", "mowing") else start
        if toggle in index:
            index["start_pause"] = index[toggle]
        if "return_to_base" in index:
            index["return_home"] = index["return_to_base"]
    return list({index[k].key: index[k] for k in order if k in index}.values())
