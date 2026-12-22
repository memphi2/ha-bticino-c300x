"""Station and outdoor-unit automation triggers on the live C300X event bus."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components.device_automation import DEVICE_TRIGGER_BASE_SCHEMA
from homeassistant.core import CALLBACK_TYPE, Event, HassJob, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.selector import SelectSelector
from homeassistant.helpers.trigger import TriggerActionType, TriggerInfo
from homeassistant.helpers.typing import ConfigType

from ._api_calls import valid_unit_id
from .capabilities import event_label, events_for_capabilities
from .const import DOMAIN, EVENT_AGENT_EVENT_RECEIVED
from .event_payload import intercom_call_event
from .event_types import HA_EVENT_TYPES
from .identity import (
    station_device_identifier,
    station_id_known,
    unit_device_identifier,
)
from .schema_compat import vol
from .visitor_journal import SIGNAL_VISITOR_DESCRIBED, get_journal

_ACTIONS = {"door_unlock_started", "door_unlock_ended", "stair_light_activated", "stair_light_released"}
_CONTACTS = {"door_opened", "door_closed"}
_CALLS = {"doorbell_pressed", "call_caller_identified", "call_answered", "call_view_started", "call_ended"}
_UNIT_TYPES = _CALLS | _CONTACTS | {"door_unlock_started", "door_unlock_ended", "call_missed"}
_TYPES = _UNIT_TYPES | _ACTIONS | {
    "display_wake", "floor_bell_pressed", "star_key_pressed", "star_key_released", "activation_executed",
    "intercom_call", "doorbell_view_requested", "visitor_described",
}
_ACTION_SOURCES = ["agent", "station", "service", "bus", "unknown"]
_ANSWER_SOURCES = ["ha", "station", "app", "display", "answering_machine"]
_INTERCOM = {
    "direction": ["incoming", "outgoing"],
    "call_type": ["internal", "external", "general", "pager"],
    "phase": ["ringing", "peer_identified", "answered", "ended"],
}

TRIGGER_SCHEMA = DEVICE_TRIGGER_BASE_SCHEMA.extend({
    vol.Required("type"): vol.In(_TYPES),
    vol.Optional("source"): str,
    vol.Optional("address"): vol.All(str, vol.Match(r"^[0-9#]{1,31}\Z")),
    vol.Optional("unit_id"): vol.All(str, vol.Match(r"^[0-9][0-9_]{0,22}\Z")),
    vol.Optional("peer_address"): vol.All(str, vol.Match(r"^[0-9]{1,20}(?:#[0-9]{1,2})?\Z")),
    **{vol.Optional(key): vol.In(values) for key, values in _INTERCOM.items()},
})


def _target(hass: HomeAssistant, device_id: str) -> tuple[str, str | None] | None:
    device = dr.async_get(hass).async_get(device_id)
    if not device or device.disabled_by:
        return None
    entry = hass.config_entries.async_get_entry(device.config_entry_id)
    if not entry or entry.domain != DOMAIN or not station_id_known(entry):
        return None
    identifiers = [value for domain, value in device.identifiers if domain == DOMAIN]
    if identifiers == [station_device_identifier(entry)[1]]:
        return entry.entry_id, None
    prefix = unit_device_identifier(entry, "")[1]
    if (len(identifiers) == 1 and identifiers[0].startswith(prefix)
            and (unit := valid_unit_id(identifiers[0][len(prefix):]))):
        return entry.entry_id, unit
    return None


async def async_get_triggers(hass: HomeAssistant, device_id: str) -> list[ConfigType]:
    """Offer only events subscribed to by this station."""
    target = _target(hass, device_id)
    if not target:
        return []
    entry_id, unit = target
    entry = hass.config_entries.async_get_entry(entry_id)
    capabilities = getattr(getattr(entry, "runtime_data", None), "capabilities", {})
    allowed = _UNIT_TYPES if unit else _TYPES
    types = [HA_EVENT_TYPES[topic] for topic in events_for_capabilities(capabilities)]
    if "call_ended" in types and "doorbell_pressed" in types:
        types.append("call_missed")
    if "doorbell_pressed" in types:
        types.append("visitor_described")
    return [
        {"platform": "device", "domain": DOMAIN, "device_id": device_id, "type": kind}
        for kind in types if kind in allowed
    ]


def _fields(kind: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if kind in _ACTIONS or kind in _CONTACTS:
        fields["address"] = str
    if kind in _ACTIONS or kind == "call_answered":
        fields["source"] = SelectSelector({
            "options": _ACTION_SOURCES if kind in _ACTIONS else _ANSWER_SOURCES,
            "translation_key": "event_source",
        })
    if kind in _CALLS or kind == "call_missed":
        fields["unit_id"] = str
    if kind == "intercom_call":
        fields["peer_address"] = str
        for key, values in _INTERCOM.items():
            fields[key] = SelectSelector({"options": values, "translation_key": f"intercom_{key}"})
    return fields


async def async_get_trigger_capabilities(hass: HomeAssistant, config: ConfigType) -> dict[str, Any]:
    """Expose just the filters present on this event."""
    fields = _fields(config["type"])
    if (target := _target(hass, config["device_id"])) and target[1]:
        fields.pop("unit_id", None)
    return {"extra_fields": vol.Schema({vol.Optional(k): v for k, v in fields.items()})}


async def async_validate_trigger_config(hass: HomeAssistant, config: ConfigType) -> ConfigType:
    """Reject filters that would be ignored, even for hand-written automations."""
    validated: ConfigType = TRIGGER_SCHEMA(config)
    kind = validated["type"]
    fields = _fields(kind)
    for key in ("address", "source", "unit_id", "peer_address", *_INTERCOM):
        if key in validated:
            if key not in fields:
                raise vol.Invalid(f"{key} does not apply to {kind}")
            if key == "source":
                fields[key](validated[key])
    return validated


def _matches(config: ConfigType, unit: str | None, data: Mapping[str, Any]) -> bool:
    kind = config["type"]
    expected = unit or config.get("unit_id")
    if kind == "doorbell_pressed" and expected:
        # A late caller frame can identify the entrance after the press.
        # The registry supplies this field only once per unit and press.
        return (data.get("event_type") in ("doorbell_pressed", "call_caller_identified")
                and data.get("ring_unit_id") == expected)
    if data.get("event_type") != kind or (expected and data.get("unit") != expected):
        return False
    if kind == "intercom_call":
        parsed = intercom_call_event(data)
        if not parsed:
            return False
        state, attrs = parsed
        values = {
            "phase": "ringing" if state in ("incoming", "outgoing") else state,
            "direction": attrs["direction"], "call_type": attrs["kind"], "peer_address": attrs["peer"],
        }
        return all(config[key] == value for key, value in values.items() if key in config)
    payload = data.get("data")
    if "source" in config:
        source = data.get("source")
        if kind == "call_answered":
            source = payload.get("answered_by") if isinstance(payload, Mapping) else None
        if source != config["source"]:
            return False
    if "address" in config:
        key = "where" if kind in _CONTACTS else "address"
        return isinstance(payload, Mapping) and payload.get(key) == config["address"]
    return True


async def async_attach_trigger(
    hass: HomeAssistant, config: ConfigType, action: TriggerActionType, trigger_info: TriggerInfo,
) -> CALLBACK_TYPE:
    """Follow fresh events, preserving the original event and automation context."""
    config = await async_validate_trigger_config(hass, config)
    device_id = config["device_id"]
    target = _target(hass, device_id)
    if not target:
        raise vol.Invalid("Unknown C300X device")
    entry_id, unit = target
    if unit and (config["type"] not in _UNIT_TYPES or "unit_id" in config):
        raise vol.Invalid("Invalid outdoor unit trigger")
    job = HassJob(action, f"C300X {config['type']}")
    if config["type"] == "visitor_described":
        # Only a newly completed description, never a restored sensor or an
        # unrelated journal update. Read the exact visit, not the latest one.
        @callback
        def described(owner: str, visit_id: str) -> None:
            if owner != entry_id or _target(hass, device_id) != target:
                return
            journal = get_journal(hass, entry_id)
            if journal is None or journal.closed or not (visit := journal.records.get(visit_id)):
                return
            trigger = {
                **trigger_info["trigger_data"], "platform": "device", "device_id": device_id,
                "type": "visitor_described", "visit_id": visit_id,
                "visitor_description": visit["description"], "described_at": visit["described_at"],
            }
            hass.loop.call_soon(hass.async_run_hass_job, job, {"trigger": trigger}, None)

        return async_dispatcher_connect(hass, SIGNAL_VISITOR_DESCRIBED, described)

    @callback
    def receive(event: Event) -> None:
        # Station triggers include events routed to a child of the same entry.
        if event.data.get("entry_id") != entry_id or (unit and event.data.get("device_id") != device_id):
            return
        if not _matches(config, unit, event.data) or _target(hass, device_id) != target:
            return
        trigger = {
            **trigger_info["trigger_data"], "platform": "device", "event": event,
            "device_id": device_id, "type": config["type"],
            "description": event_label(config["type"], hass.config.language) or event.event_type,
        }
        hass.loop.call_soon(hass.async_run_hass_job, job, {"trigger": trigger}, event.context)

    return hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, receive)
