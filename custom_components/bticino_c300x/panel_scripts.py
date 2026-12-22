"""Named script buttons for explicitly selected Smart Home tiles."""

from collections.abc import Callable, Collection, Iterable, Mapping
from hashlib import blake2s

from homeassistant.core import State, valid_entity_id

from .panel_controls import Control
from .panel_details import unavailable

SCRIPTS = "smart_home_tile_scripts"
SPECIAL = {"alarm_control_panel", "lock", "camera", "image", "weather", "calendar"}


type Script = Mapping[str, str]


def validate(
    items: object, domains: Collection[str], clean: Callable[[str], str]
) -> list[dict[str, str]]:
    if not isinstance(items, list) or len(items) > 64:
        raise ValueError("Invalid script list")
    result: list[dict[str, str]] = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {"tile", "label", "script"}:
            raise ValueError("Invalid script fields")
        tile, label, script = item["tile"], item["label"], item["script"]
        if (
            not all(isinstance(v, str) for v in (tile, label, script))
            or not valid_entity_id(tile)
            or tile.partition(".")[0] not in domains
            or tile.partition(".")[0] in SPECIAL
            or not valid_entity_id(script)
            or not script.startswith("script.")
            or script == "script.all"
            or not label.isprintable()
            or len(label) > 24
            or clean(label) == "-"
            or (tile, clean(label).casefold()) in seen
            or sum(row["tile"] == tile for row in result) >= 8
        ):
            raise ValueError("Invalid tile script")
        seen.add((tile, clean(label).casefold()))
        result.append(dict(item, label=label.strip()))
    return result


def action_key(row: Script) -> str:
    data = "\0".join((row["tile"], row["label"], row["script"]))
    return blake2s(data.encode(), digest_size=5).hexdigest()


def bindings(
    state: State | None, scripts: Iterable[Script] | None
) -> dict[str, Script]:
    if not scripts or state is None or unavailable(state) or state.domain in SPECIAL:
        return {}
    result = {}
    for row in scripts:
        if row["tile"] == state.entity_id:
            result[action_key(row)] = row
    return result


def controls(
    state: State | None, scripts: Iterable[Script] | None
) -> dict[str, Control]:
    return {
        key: Control("Script / " + row["label"], "turn_on")
        for key, row in bindings(state, scripts).items()
    }
