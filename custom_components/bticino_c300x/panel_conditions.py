"""Page conditions and entity filters for the tab list, cards and editors."""

import math
import operator
from collections.abc import Callable, Collection, Iterator, Mapping
from typing import Any, TypeGuard

from homeassistant.core import State

from .panel_details import masked
from .panel_render import DOMAIN_FIELDS

OPERATORS = ("state", "state_not", "above", "below")
COMPARISONS: dict[str, Callable[[float, float], bool]] = {
    "above": operator.gt,
    "below": operator.lt,
    "at_least": operator.ge,
    "at_most": operator.le,
}
RULE_OPERATORS = ("state", "state_not", *COMPARISONS)
# Compare raw scalar attributes, independently of display units and rounding.
ATTRIBUTES = (
    "temperature",
    "current_temperature",
    "target_temp_low",
    "target_temp_high",
    "humidity",
    "current_humidity",
    "brightness",
    "color_temp_kelvin",
    "percentage",
    "current_position",
    "current_tilt_position",
    "battery_level",
    "volume_level",
    "hvac_action",
    "fan_mode",
    "preset_mode",
    "operation_mode",
    "wind_speed",
    "pressure",
    "apparent_temperature",
    "wind_gust_speed",
    "wind_bearing",
    "cloud_coverage",
    "dew_point",
    "visibility",
    "uv_index",
    "event_type",
    "device_class",
    "unit_of_measurement",
    "direction",
    "swing_mode",
    "effect",
    "repeat",
    "source",
    "sound_mode",
    "fan_speed",
    "mode",
)
MAX_RULES = 16
LAYOUTS = ("entities", "glance", "gauge", "grid", "horizontal-stack", "vertical-stack")


def _number(raw: str) -> float | None:
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _available(state: State | None) -> TypeGuard[State]:
    return (
        state is not None
        and not masked(state)
        and state.state not in ("unknown", "unavailable")
    )


def comparison_value(state: State | None, attribute: str) -> str | None:
    """Read only displayable scalar values for tile and page conditions."""
    if not _available(state):
        return None
    raw = state.state
    if attribute != "state":
        if (
            attribute not in ATTRIBUTES
            or DOMAIN_FIELDS.get(attribute, state.domain) != state.domain
        ):
            return None
        part = state.attributes.get(attribute)
        if type(part) not in (str, int, float) or part in (
            "",
            "unknown",
            "unavailable",
        ):
            return None
        raw = str(part)
    return raw


def _matches(
    state: State | None,
    key: str,
    value: str,
    states: Mapping[str, State | None],
    attribute: str = "state",
) -> bool:
    raw = comparison_value(state, attribute)
    if raw is None:
        return False
    if key in ("state", "state_not"):
        return (raw in (item.strip() for item in value.split(","))) == (key == "state")
    threshold = _number(value)
    if threshold is None:
        source = states.get(value)
        if not _available(source):
            return False
        threshold = _number(source.state)
    actual = _number(raw)
    if actual is None or threshold is None:
        return False
    return COMPARISONS[key](actual, threshold)


def condition(
    opts: Mapping[str, Any],
    state: State | None,
    states: Mapping[str, State | None] | None = None,
) -> bool:
    """Combine the primary test with optional tests on pinned entities."""
    states = states if states is not None else {}
    tests = [
        (_matches(state, key, opts[key], states)) for key in OPERATORS if key in opts
    ]
    if not tests and not opts.get("rules"):
        return bool(_available(state) and state.state not in ("off", "idle", "closed"))
    for rule in opts.get("rules", ()):
        target = states.get(rule["entity"]) if "entity" in rule else state
        tests.append(
            _matches(
                target,
                rule["operator"],
                rule["value"],
                states,
                rule.get("attribute", "state"),
            )
        )
    return any(tests) if opts.get("match_any") else all(tests)


def dependencies(opts: Mapping[str, Any]) -> Iterator[str]:
    """Only subscribe to entity references used by the condition."""
    if "entity" in opts:
        yield opts["entity"]
    for key in ("above", "below"):
        if key in opts and _number(opts[key]) is None:
            yield opts[key]
    for rule in opts.get("rules", ()):
        if "entity" in rule:
            yield rule["entity"]
        if rule["operator"] in COMPARISONS and _number(rule["value"]) is None:
            yield rule["value"]


def validate(
    opts: Mapping[str, Any], entities: Collection[str], conditional: bool
) -> None:
    if opts.get("content_layout", "entities") not in LAYOUTS:
        raise ValueError
    keys = [k for k in OPERATORS if k in opts]
    rules = opts.get("rules", [])
    if (
        not isinstance(rules, list)
        or len(rules) + len(keys) > MAX_RULES
        or type(opts.get("match_any", False)) is not bool
        or (conditional and not keys and not rules)
        # Rules carry their own entities; the page entity serves its own tests.
        or (
            conditional
            and (keys or "entity" in opts)
            and opts.get("entity") not in entities
        )
        or ("state" in keys and "state_not" in keys)
    ):
        raise ValueError
    allowed = {"operator", "value"}
    if conditional:
        allowed.add("entity")
    for rule in rules:
        if (
            not isinstance(rule, dict)
            or rule.keys() - {"attribute"} != allowed
            or rule.get("attribute", "state") not in ("state", *ATTRIBUTES)
            or rule["operator"] not in RULE_OPERATORS
            or (conditional and rule["entity"] not in entities)
        ):
            raise ValueError
    items = [(k, opts[k]) for k in keys]
    items.extend((r["operator"], r["value"]) for r in rules)
    for key, value in items:
        if not isinstance(value, str) or not 1 <= len(value) <= 96 or not value.strip():
            raise ValueError
        if key in COMPARISONS:
            if _number(value) is None and (not conditional or value not in entities):
                raise ValueError
        elif any(not v.strip() for v in value.split(",")):
            raise ValueError


def tile_visibility(rules: list[object], entity: str | None) -> dict[str, object]:
    """Reduce same-entity HA conditions to one editable range or state set."""
    if not entity or not 1 <= len(rules) <= MAX_RULES:
        raise ValueError
    bounds: dict[str, float] = {}
    included: dict[str, None] | None = None
    excluded: dict[str, None] = {}
    for rule in rules:
        if not isinstance(rule, dict) or rule.get("entity") != entity:
            raise ValueError
        fields = rule.keys() - {"condition", "entity"}
        if rule.get("condition") == "numeric_state":
            if not fields or fields - {"above", "below"}:
                raise ValueError
            for key in fields:
                limit = rule[key]
                if type(limit) not in (int, float) or not -1e12 <= limit <= 1e12:
                    raise ValueError
                previous = bounds.get(key)
                if previous is None:
                    bounds[key] = limit
                    continue
                bounds[key] = (
                    max(limit, previous) if key == "above" else min(limit, previous)
                )
        elif rule.get("condition") == "state" and fields in ({"state"}, {"state_not"}):
            key = next(iter(fields))
            raw = rule[key]
            values = raw if isinstance(raw, list) else [raw]
            if (
                not values
                or len(values) > 16
                or any(not isinstance(v, str) or not 0 < len(v) <= 64 for v in values)
            ):
                raise ValueError
            if key == "state_not":
                excluded.update(dict.fromkeys(values))
            elif included is None:
                included = dict.fromkeys(values)
            else:
                included = {v: None for v in included if v in values}
        else:
            raise ValueError
    if bounds:
        if included is not None or excluded:
            raise ValueError
        return {"visibility": "numeric_state", **bounds}
    if included is None:
        return {"visibility": "state_not", "states": list(excluded)}
    remaining = [v for v in included if v not in excluded]
    if not remaining:
        raise ValueError
    return {"visibility": "state", "states": remaining}
