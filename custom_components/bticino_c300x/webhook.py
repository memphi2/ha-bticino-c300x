"""Webhook endpoints for C300X device-agent and display-bridge events."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from typing import Any

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .action import ActionValidationError
from .agent_diagnostics import (
    apply_agent_diagnostics_event,
    async_refresh_agent_diagnostics,
)
from .api import (
    C300XAgentApiResponseError,
    normalize_answering_machine_messages,
    normalize_memos,
    normalize_system_metrics,
)
from .call_registry import SIGNAL_CALLS_CHANGED
from .call_sync import async_apply_call_event, entry_call_registry
from .capabilities import capability_is_supported
from .const import (
    CONF_EVENT_WEBHOOK_ID,
    CONF_EVENT_WEBHOOK_TOKEN,
    CONF_LOCAL_DOOR_EVENTS_ONLY,
    CONF_LOCAL_LIGHT_EVENTS_ONLY,
    CONF_SHARED_SECRET,
    CONF_VIDEO_STREAM_PATH,
    CONF_WEBHOOK_ID,
    DEFAULT_VIDEO_STREAM_PATH,
    DOMAIN,
    EVENT_AGENT_EVENT_RECEIVED,
    HEADER_EVENT_TOKEN,
    HEADER_SHARED_SECRET,
    SIGNAL_FORWARDING_CHANGED,
    SIGNAL_MEMOS_CHANGED,
    SIGNAL_SETTING_STATE,
    SIGNAL_SYSTEM_METRICS_CHANGED,
    SIGNAL_VIDEO_MESSAGES_CHANGED,
    SIGNAL_VIEW_CHANGED,
)
from .dashboard import (
    async_dashboard_payload,
    async_status,
)
from .dashboard_response import display_json_dumps
from .data import C300XEventState
from .display_settings import async_set_display_setting
from .doorbell_state import raw_doorbell_state_value
from .entity import entry_config_value
from .entry_types import BticinoC300XConfigEntry
from .event_types import payload_event_key
from .executor import (
    async_execute_action,
    async_execute_alarm_command,
    async_execute_dashboard_action,
    async_trigger_stair_light,
)
from .forwarding import forwarding_state_from_value
from .http_body import read_capped_body
from .live_cameras import async_schedule_live_camera_sync
from .media_watchdog import handle_runtime_cpu_metrics_changed
from .message_refresh import (
    schedule_answering_machine_messages_refresh,
    schedule_memos_refresh,
)
from .stair_light import (
    STAIR_LIGHT_RETRIGGER_EVENT,
    StairLightTimer,
    bus_stair_light_address,
    configured_stair_light_seconds,
)
from .system_metrics import apply_system_metrics, metrics_are_fresh
from .unit_entity import event_device_id
from .value_parsing import (
    DEFAULT_FALSE_VALUES,
    DEFAULT_TRUE_VALUES,
    optional_mapping,
    optional_string,
    ringer_volume,
)
from .value_parsing import (
    optional_bool as _parse_optional_bool,
)
from .value_parsing import (
    optional_int as _optional_int,
)
from .video import (
    resolve_doorbell_camera_entity_id,
    safe_stream_path,
)

_LOGGER = logging.getLogger(__name__)
# Defensive cap on agent event webhook bodies read into memory. Agent events
# are small JSON; this only guards against a runaway or hostile body.
_MAX_WEBHOOK_BODY_BYTES = 1024 * 1024
type _DisplayBridgeHandler = Callable[["_DisplayBridgeContext"], Awaitable[dict[str, Any]]]
type _AgentEventStateHandler = Callable[["_AgentEventContext"], None]


@dataclass(slots=True)
class _DisplayBridgeContext:
    """Display-bridge command payload context."""

    hass: HomeAssistant
    entry: BticinoC300XConfigEntry
    payload: dict[str, Any]


@dataclass(slots=True)
class _AgentEventContext:
    """Event payload context used by state mutation handlers."""

    hass: HomeAssistant
    entry: BticinoC300XConfigEntry
    event_state: C300XEventState
    event_type: str
    payload: dict[str, Any]
    data: dict[str, Any]


def _secrets_match(expected: object, supplied: str) -> bool:
    """Reject malformed credentials before the constant-time ASCII comparison."""

    return (
        isinstance(expected, str)
        and bool(expected)
        and expected.isascii()
        and supplied.isascii()
        and compare_digest(expected, supplied)
    )


def async_register_webhook(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> Callable[[], None]:
    """Register the per-entry webhook and return an unregister callback."""

    webhook_id = entry.data[CONF_WEBHOOK_ID]

    async def _handler(
        hass: HomeAssistant,
        webhook_id: str,
        request: web.Request,
    ) -> web.Response:
        return await _async_handle_webhook(hass, entry, request)

    webhook.async_register(
        hass,
        DOMAIN,
        entry.title,
        webhook_id,
        _handler,
        local_only=False,
        allowed_methods=("POST",),
    )

    def _unregister() -> None:
        webhook.async_unregister(hass, webhook_id)

    return _unregister


def async_register_agent_event_webhook(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    event_state: C300XEventState,
) -> Callable[[], None]:
    """Register the device-agent-to-HA push-event webhook."""

    webhook_id = entry.data[CONF_EVENT_WEBHOOK_ID]
    if seconds := configured_stair_light_seconds(entry):
        event_state.stair_light_timer = StairLightTimer(hass, entry.entry_id, seconds)

    async def _handler(
        hass: HomeAssistant,
        webhook_id: str,
        request: web.Request,
    ) -> web.Response:
        return await _async_handle_agent_event(hass, entry, event_state, request)

    webhook.async_register(
        hass,
        DOMAIN,
        f"{entry.title} device-agent events",
        webhook_id,
        _handler,
        local_only=False,
        allowed_methods=("POST",),
    )

    def _unregister() -> None:
        webhook.async_unregister(hass, webhook_id)
        if (timer := event_state.stair_light_timer) is not None:
            timer.close()
            event_state.stair_light_timer = None

    return _unregister


async def _async_handle_webhook(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    request: web.Request,
) -> web.Response:
    """Handle a webhook request from the local C300X display bridge."""

    runtime_data = getattr(entry, "runtime_data", None)
    expected_secret = entry.data.get(CONF_SHARED_SECRET, "")
    supplied_secret = request.headers.get(HEADER_SHARED_SECRET, "")
    if not _secrets_match(expected_secret, supplied_secret):
        return _json_error("unauthorized", status=401)

    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - request body parsing must not leak details
        return _json_error("invalid_json", status=400)

    # Removing the route cannot cancel a request already reading its body.
    if (
        getattr(entry, "runtime_data", None) is not runtime_data
        or getattr(getattr(runtime_data, "resources", None), "closed", False)
    ):
        return _json_error("entry_unloaded", status=503)

    if not isinstance(payload, dict):
        return _json_error("invalid_payload", status=400)

    message_type = payload.get("type", "status")
    handler = _DISPLAY_BRIDGE_HANDLERS.get(str(message_type))
    if handler is None:
        return _json_error("unsupported_type", status=400)

    if runtime_data is not None:
        # A page is asking: it shows state again, so changes are reported again.
        runtime_data.display_bridge_requests = getattr(runtime_data, "display_bridge_requests", 0) + 1
        runtime_data.display_bridge_alarm_unheard = False
    try:
        return web.json_response(
            await handler(_DisplayBridgeContext(hass, entry, payload)),
            dumps=display_json_dumps,
        )
    except KeyError:
        return _json_error("unknown_action", status=404)
    except (ActionValidationError, ValueError) as err:
        return _json_error(str(err), status=400)
    except Exception as err:  # noqa: BLE001 - HA service errors should be contained
        _LOGGER.warning("C300X webhook command failed: %s", err)
        return _json_error("command_failed", status=500)


async def _display_bridge_status(context: _DisplayBridgeContext) -> dict[str, Any]:
    return await async_status(context.hass, context.entry)


async def _display_bridge_dashboard(context: _DisplayBridgeContext) -> dict[str, Any]:
    dashboard = await async_dashboard_payload(context.hass, context.entry)
    revision = _dashboard_revision(dashboard)
    requested_revision = str(context.payload.get("revision") or "").strip()
    if requested_revision and requested_revision == revision:
        return {"ok": True, "not_modified": True, "revision": revision}
    return {**dashboard, "revision": revision}


def _dashboard_revision(payload: Mapping[str, Any]) -> str:
    """Return a stable short revision for the display dashboard payload."""

    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()[:16]


async def _display_bridge_action(context: _DisplayBridgeContext) -> dict[str, Any]:
    return await async_execute_action(
        context.hass,
        context.entry,
        context.payload.get("action_id", ""),
    )


async def _display_bridge_dashboard_action(
    context: _DisplayBridgeContext,
) -> dict[str, Any]:
    return await async_execute_dashboard_action(
        context.hass,
        context.entry,
        str(context.payload.get("entity_id", "")),
        option=optional_string(context.payload.get("option")),
    )


async def _display_bridge_stair_light(context: _DisplayBridgeContext) -> dict[str, Any]:
    return await async_trigger_stair_light(
        context.hass,
        context.entry,
        optional_string(context.payload.get("address")),
    )


async def _display_bridge_alarm_command(
    context: _DisplayBridgeContext,
) -> dict[str, Any]:
    code = optional_string(context.payload.get("code"))
    result = await async_execute_alarm_command(
        context.hass,
        context.entry,
        str(context.payload.get("command", "")),
        code,
        force=context.payload.get("force") is True,
        check=context.payload.get("check") is True,
    )
    # Some alarm providers ignore a wrong code without raising, so the keypad
    # would only see an unchanged state. Service callers get the neutral error;
    # the display keeps its "PIN wrong" hint.
    if code and result.get("ok") is False and result.get("error") == "alarm_state_unchanged":
        return {**result, "error": "invalid_code"}
    return result


async def _display_bridge_setting(context: _DisplayBridgeContext) -> dict[str, Any]:
    return await async_set_display_setting(
        context.hass,
        context.entry,
        context.payload.get("key"),
        context.payload.get("value"),
    )


_DISPLAY_BRIDGE_HANDLERS: dict[str, _DisplayBridgeHandler] = {
    "status": _display_bridge_status,
    "dashboard": _display_bridge_dashboard,
    "action": _display_bridge_action,
    "dashboard_action": _display_bridge_dashboard_action,
    "stair_light": _display_bridge_stair_light,
    "alarm_command": _display_bridge_alarm_command,
    "display_setting": _display_bridge_setting,
}


async def _async_handle_agent_event(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    event_state: C300XEventState,
    request: web.Request,
) -> web.Response:
    """Handle device-agent push events."""

    runtime_data = getattr(entry, "runtime_data", None)
    runtime_event_state = getattr(runtime_data, "event_state", None)
    if isinstance(runtime_event_state, C300XEventState):
        event_state = runtime_event_state

    expected_token = entry.data.get(CONF_EVENT_WEBHOOK_TOKEN, "")
    supplied_token = request.headers.get(HEADER_EVENT_TOKEN, "")
    if not _secrets_match(expected_token, supplied_token):
        return _json_error("unauthorized", status=401)

    payload = await _event_payload(request)
    # Unregistering the route does not stop requests already reading their body.
    if (
        getattr(entry, "runtime_data", None) is not runtime_data
        or getattr(getattr(runtime_data, "resources", None), "closed", False)
    ):
        return _json_error("entry_unloaded", status=503)
    event_type = payload_event_key(payload)
    if payload.get("type") == STAIR_LIGHT_RETRIGGER_EVENT:
        if event_state.stair_light_timer is None:
            # The agent may still have the prior subscription during a reload.
            return web.json_response({"ok": True})
        event_type = "stair_light_activated"
    if not event_type:
        return _json_error("unsupported_event", status=400)
    if event_type == "floor_bell_pressed" and not capability_is_supported(
        getattr(runtime_data, "capabilities", {}), "floor_bell",
    ):
        return web.json_response({"ok": True})

    # A wired button press carries no call, unit or media payload.
    data = {} if event_type == "floor_bell_pressed" else optional_mapping(payload.get("data"))
    snapshot = _is_snapshot_payload(payload)
    action_filter = _ACTION_FILTERS.get(event_type)
    origin = _action_source(data) if action_filter else None
    if (action_filter and origin in ("bus", "unknown")
            and entry_config_value(entry, action_filter, False) is True):
        return web.json_response({"ok": True})
    if event_type == "system_metrics_changed":
        if not _apply_system_metrics_event(hass, entry, data):
            return _json_error("invalid_system_metrics", status=400)
        return web.json_response({"ok": True})
    if event_type == "agent_diagnostics_changed":
        if apply_agent_diagnostics_event(hass, entry, data) is None:
            await async_refresh_agent_diagnostics(hass, entry)
        return web.json_response({"ok": True})
    if event_type == "video_view_changed":
        # A proof-only change needs no status GET and is not another ring or view.
        if "media_unit_confirmed" in data:
            registry = entry_call_registry(entry)
            if registry is not None and registry.update_media_match(data):
                async_dispatcher_send(hass, SIGNAL_CALLS_CHANGED, entry.entry_id)
        else:
            async_dispatcher_send(hass, SIGNAL_VIEW_CHANGED, entry.entry_id)
        return web.json_response({"ok": True})

    event_at = dt_util.utcnow().isoformat()
    _apply_agent_event_state(
        _AgentEventContext(
            hass=hass,
            entry=entry,
            event_state=event_state,
            event_type=event_type,
            payload=payload,
            data=data,
        )
    )

    event_data = _event_data(
        _AgentEventContext(
            hass=hass,
            entry=entry,
            event_state=event_state,
            event_type=event_type,
            payload=payload,
            data=data,
        ),
        event_at,
    )

    if origin:
        event_data["source"] = origin
    if snapshot:
        _apply_snapshot_entity_refresh(hass, entry, event_type, data)
    else:
        if (
            event_type == "stair_light_activated"
            and (timer := event_state.stair_light_timer) is not None
            and (address := bus_stair_light_address(data.get("address"))) is not None
        ):
            timer.pulse(address)
        # The call fields come from the registry: a caller frame may already
        # have named the unit of a call whose event arrives now.
        if event_type != "floor_bell_pressed":
            event_data.update(async_apply_call_event(hass, entry, event_type, data))
        if event_type == "agent_restarted":
            async_schedule_live_camera_sync(hass, entry)
        event_data["device_id"] = event_device_id(hass, entry, event_data["unit"])
        event_state.last_event = event_type
        event_state.last_event_time = event_at
        event_state.event_sequence += 1
        event_state.last_event_data = event_data
        hass.bus.async_fire(
            EVENT_AGENT_EVENT_RECEIVED,
            event_data,
        )
    return web.json_response({"ok": True})


_ACTION_FILTERS = {
    "door_unlock_started": CONF_LOCAL_DOOR_EVENTS_ONLY,
    "door_unlock_ended": CONF_LOCAL_DOOR_EVENTS_ONLY,
    "stair_light_activated": CONF_LOCAL_LIGHT_EVENTS_ONLY,
    "stair_light_released": CONF_LOCAL_LIGHT_EVENTS_ONLY,
}


def _action_source(data: Mapping[str, Any]) -> str:
    """Report the command path, not the identity of the person using it."""
    source = data.get("source")
    if source == "activation":
        return "agent"
    if isinstance(source, str) and source in ("station", "service", "bus"):
        return source
    return "unknown"


async def _event_payload(request: web.Request) -> dict[str, Any]:
    if request.method != "POST":
        return {}
    try:
        raw = await read_capped_body(
            request.content,
            request.content_length,
            _MAX_WEBHOOK_BODY_BYTES,
        )
        if raw is None:
            return {}
        payload = json.loads(raw)
    except Exception:  # noqa: BLE001 - event parsing must not leak details
        return {}
    return payload if isinstance(payload, dict) else {}


def _apply_agent_event_state(context: _AgentEventContext) -> None:
    """Apply state side effects for a normalized device-agent event."""

    handler = _AGENT_EVENT_STATE_HANDLERS.get(context.event_type)
    if handler is not None:
        handler(context)


def _apply_doorbell_pressed(context: _AgentEventContext) -> None:
    _activate_doorbell_state(context)


def _apply_doorbell_view_requested(context: _AgentEventContext) -> None:
    _activate_video_state(context, default_available=False)


def _apply_doorbell_media_closed(context: _AgentEventContext) -> None:
    _clear_video_state(context.event_state)


def _apply_door_unlock_event(context: _AgentEventContext) -> None:
    context.event_state.door_unlock_state = context.event_type


def _apply_ringer_event(context: _AgentEventContext) -> None:
    if context.data.get("available") is False:
        return
    context.event_state.ringer_muted = context.event_type == "ringer_muted"


def _apply_ringer_volume_event(context: _AgentEventContext) -> None:
    volume = ringer_volume(context.data.get("volume"))
    if context.data.get("available") is not False and volume is not None:
        context.event_state.ringer_volume = volume


def _apply_smartphone_forwarding_event(context: _AgentEventContext) -> None:
    if context.data.get("available") is False:
        context.event_state.smartphone_forwarding_mode = None
        return
    mode = _optional_forwarding_mode(context.data.get("mode"))
    if mode is None and context.event_state.smartphone_forwarding_mode is not None:
        # A push we cannot parse carries no reading, so it must not overwrite a
        # known state with "unknown".
        return
    context.event_state.smartphone_forwarding_mode = mode


def _apply_voicemail_event_context(context: _AgentEventContext) -> None:
    _apply_voicemail_event(context.event_state, context.data)
    if _is_snapshot_payload(context.payload):
        _cache_voicemail_snapshot(context.entry, context.event_state)


def _apply_memos_event_context(context: _AgentEventContext) -> None:
    _apply_memos_event(context.event_state, context.data)
    if _is_snapshot_payload(context.payload):
        _cache_memos_snapshot(context.entry, context.event_state)


_AGENT_EVENT_STATE_HANDLERS: dict[str, _AgentEventStateHandler] = {
    "doorbell_pressed": _apply_doorbell_pressed,
    "doorbell_view_requested": _apply_doorbell_view_requested,
    "doorbell_media_closed": _apply_doorbell_media_closed,
    "door_unlock_started": _apply_door_unlock_event,
    "door_unlock_ended": _apply_door_unlock_event,
    "ringer_muted": _apply_ringer_event,
    "ringer_unmuted": _apply_ringer_event,
    "ringer_volume_changed": _apply_ringer_volume_event,
    "smartphone_forwarding_changed": _apply_smartphone_forwarding_event,
    "answering_machine_messages_changed": _apply_voicemail_event_context,
    "memos_changed": _apply_memos_event_context,
}


def _activate_doorbell_state(context: _AgentEventContext) -> None:
    _activate_video_state(context, default_available=False)


def _activate_video_state(
    context: _AgentEventContext,
    *,
    default_available: bool,
) -> None:
    video = optional_mapping(context.data.get("video"))
    external_media_active = _optional_bool(video.get("external_media_active")) is True
    context.event_state.video_available = (
        bool(video.get("available", default_available)) and not external_media_active
    )
    context.event_state.video_window_available = (
        _optional_bool(video.get("window_available")) is True
        and not external_media_active
    )
    stream_path = video.get("stream_path")
    context.event_state.video_stream_path = str(stream_path) if stream_path else None


def _clear_video_state(event_state: C300XEventState) -> None:
    event_state.video_available = False
    event_state.video_window_available = False
    event_state.video_stream_path = None


def _event_data(context: _AgentEventContext, event_at: str) -> dict[str, Any]:
    # The stable key, never a label: automations compare it, the logbook
    # translates it. unit, call_id and device_id are set before it is fired.
    event_data: dict[str, Any] = {
        "event_type": context.event_type,
        "entry_id": context.entry.entry_id,
        "device_id": None,
        "unit": None,
        "call_id": None,
        "event_at": event_at,
        "data": context.data,
    }
    source_id = context.payload.get("event_id")
    if isinstance(source_id, str) and 1 <= len(source_id) <= 128:
        event_data["source_event_id"] = source_id
    if context.event_type in {
        "doorbell_pressed",
        "doorbell_view_requested",
        "doorbell_media_closed",
    }:
        doorbell_state = raw_doorbell_state_value(
            context.data.get("doorbell")
        )
        event_data.update(
            _doorbell_event_data(
                context.hass,
                context.entry,
                context.event_state,
                context.data,
                doorbell_state,
            )
        )
    elif context.event_type in {"ringer_muted", "ringer_unmuted"}:
        event_data["muted"] = context.event_state.ringer_muted
    elif context.event_type == "ringer_volume_changed":
        event_data["volume"] = ringer_volume(context.data.get("volume"))
    elif context.event_type == "smartphone_forwarding_changed":
        # From the push, not from the store: the store deliberately keeps the
        # last known mode when a push cannot be parsed, and an automation
        # triggering on "changed" must not be handed that old value as if it
        # were the new one.
        event_data["mode"] = _optional_forwarding_mode(context.data.get("mode"))
    elif context.event_type == "answering_machine_messages_changed":
        event_data["voicemail"] = _voicemail_event_data(context.event_state)
    elif context.event_type == "memos_changed":
        event_data["memos"] = _memos_event_data(context.event_state)
    return event_data


def _apply_voicemail_event(event_state: C300XEventState, data: dict[str, Any]) -> None:
    raw_voicemail = data.get("voicemail")
    voicemail = raw_voicemail if isinstance(raw_voicemail, dict) else data
    event_state.voicemail_available = _optional_bool(voicemail.get("available"))
    event_state.voicemail_total = _optional_int(voicemail.get("total"))
    event_state.voicemail_unread = _optional_int(voicemail.get("unread"))
    event_state.voicemail_read = _optional_int(voicemail.get("read"))
    event_state.voicemail_newest_at = optional_string(voicemail.get("newest_at"))


def _voicemail_event_data(event_state: C300XEventState) -> dict[str, Any]:
    return {
        "available": event_state.voicemail_available,
        "total": event_state.voicemail_total,
        "unread": event_state.voicemail_unread,
        "read": event_state.voicemail_read,
        "newest_at": event_state.voicemail_newest_at,
    }


def _apply_memos_event(event_state: C300XEventState, data: dict[str, Any]) -> None:
    raw_memos = data.get("memos")
    memos = raw_memos if isinstance(raw_memos, dict) else data
    event_state.memos_available = _optional_bool(memos.get("available"))
    event_state.memos_total = _optional_int(memos.get("total"))
    event_state.memos_text_total = _optional_int(memos.get("text_total"))
    event_state.memos_voice_total = _optional_int(memos.get("voice_total"))
    event_state.memos_unread = _optional_int(memos.get("unread"))
    event_state.memos_read = _optional_int(memos.get("read"))
    event_state.memos_newest_at = optional_string(memos.get("newest_at"))


def _memos_event_data(event_state: C300XEventState) -> dict[str, Any]:
    return {
        "available": event_state.memos_available,
        "total": event_state.memos_total,
        "text_total": event_state.memos_text_total,
        "voice_total": event_state.memos_voice_total,
        "unread": event_state.memos_unread,
        "read": event_state.memos_read,
        "newest_at": event_state.memos_newest_at,
    }


def _apply_snapshot_entity_refresh(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    event_type: str,
    data: dict[str, Any],
) -> None:
    """Refresh stateful entities for subscription snapshots without firing events."""

    if event_type in {"display_touch_tone_changed", "smartphone_forwarding_changed",
                      "ringer_muted", "ringer_unmuted", "ringer_volume_changed"}:
        async_dispatcher_send(hass, SIGNAL_SETTING_STATE, entry.entry_id, event_type, data)
        if event_type == "smartphone_forwarding_changed":
            async_dispatcher_send(hass, SIGNAL_FORWARDING_CHANGED, entry.entry_id)
        return

    # A snapshot carries the counters only; the cache was just stored with an
    # empty item list. The signal re-publishes that, the scheduled read brings
    # the items back (and signals again). Without it the sensors would show a
    # count with no latest item until the next change on the device.
    resources = getattr(getattr(entry, "runtime_data", None), "resources", None)
    if event_type == "answering_machine_messages_changed":
        async_dispatcher_send(hass, SIGNAL_VIDEO_MESSAGES_CHANGED, entry.entry_id)
        if resources is not None:
            schedule_answering_machine_messages_refresh(hass, entry)
    elif event_type == "memos_changed":
        async_dispatcher_send(hass, SIGNAL_MEMOS_CHANGED, entry.entry_id)
        if resources is not None:
            schedule_memos_refresh(hass, entry)


def _cache_voicemail_snapshot(entry: BticinoC300XConfigEntry, event_state: C300XEventState) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return
    runtime_data.answering_machine_messages = normalize_answering_machine_messages(
        {**_voicemail_event_data(event_state), "messages": []}
    )
    runtime_data.answering_machine_messages_updated_at = None


def _cache_memos_snapshot(entry: BticinoC300XConfigEntry, event_state: C300XEventState) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return
    runtime_data.memos = normalize_memos({**_memos_event_data(event_state), "memos": []})
    runtime_data.memos_updated_at = None


def _apply_system_metrics_event(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    data: dict[str, Any],
) -> bool:
    metrics = (
        data.get("system_metrics")
        if isinstance(data.get("system_metrics"), dict)
        else data
    )
    try:
        normalized = normalize_system_metrics(metrics)
    except C300XAgentApiResponseError:
        _LOGGER.debug("Ignoring invalid C300X system metrics event payload")
        return False
    if apply_system_metrics(entry, normalized, hass=hass, notify=False):
        if metrics_are_fresh(entry):
            handle_runtime_cpu_metrics_changed(hass, entry)
        async_dispatcher_send(hass, SIGNAL_SYSTEM_METRICS_CHANGED, entry.entry_id)
    return True


def _doorbell_event_data(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    event_state: C300XEventState,
    source: Mapping[str, Any] | None,
    doorbell_state: str | None,
) -> dict[str, Any]:
    event_data = {
        **_video_event_data(hass, entry, event_state, source),
    }
    if doorbell_state is not None:
        event_data["doorbell"] = doorbell_state
    return event_data


def _video_event_data(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    event_state: C300XEventState,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    camera_entity_id = resolve_doorbell_camera_entity_id(hass, entry)
    video = optional_mapping(source.get("video") if source is not None else None)
    stream_path = safe_stream_path(
        event_state.video_stream_path
        or entry_config_value(entry, CONF_VIDEO_STREAM_PATH, DEFAULT_VIDEO_STREAM_PATH)
    )
    event_data: dict[str, Any] = {
        "video_available": bool(event_state.video_available),
        "video_window_available": bool(event_state.video_window_available),
        "stream_path": stream_path,
    }
    for key in (
        "audio_stream_path",
        "recorder_stream_path",
        "media_owner",
        "video_owner",
        "external_media_active",
        "external_owner",
        "last_block_reason",
    ):
        if key in video:
            event_data[key] = video[key]
    bridge = optional_mapping(video.get("bridge"))
    if bridge:
        event_data["bridge"] = dict(bridge)
    if camera_entity_id is not None:
        event_data["camera_entity_id"] = camera_entity_id
    return event_data


def _optional_bool(value: Any) -> bool | None:
    return _parse_optional_bool(
        value,
        true_values=DEFAULT_TRUE_VALUES | {"muted"},
        false_values=DEFAULT_FALSE_VALUES | {"unmuted"},
    )


def _optional_forwarding_mode(value: Any) -> str | None:
    return forwarding_state_from_value(value)


def _is_snapshot_payload(payload: dict[str, Any]) -> bool:
    """Return true when the agent explicitly marks a callback as a snapshot."""

    for key in ("snapshot", "replay"):
        value = payload.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() == "true":
            return True
    source = payload.get("source")
    return isinstance(source, str) and source.strip().lower() == "snapshot"


def _json_error(error: str, status: int) -> web.Response:
    return web.json_response({"ok": False, "error": error}, status=status)
