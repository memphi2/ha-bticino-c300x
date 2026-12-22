"""User-triggered Home Assistant and device commands."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from homeassistant.core import Context, HomeAssistant

from .action import (
    alarm_service_for_command,
    normalize_action_id,
)
from .activation_address import user_stair_light_where
from .alarm_state import (
    _ALARMO_DOMAIN,
    _alarmo_command_preflight,
    _current_alarm_state,
    _target_alarm_states,
)
from .assist_display import ASSIST_KEY_ACTION, assist_display_state, async_assist_key
from .const import (
    ALARM_DOMAIN,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    DASHBOARD_ENTITY_ANSWERING_MACHINE,
    DASHBOARD_ENTITY_DOOR_UNLOCK,
    DASHBOARD_ENTITY_STAIR_LIGHT,
)
from .dashboard_config import (
    _DASHBOARD_CHOICE_ENTITY_DOMAINS,
    _DASHBOARD_SLIDER_ACTIONS,
    _DASHBOARD_SLIDER_ENTITY_DOMAINS,
    _DASHBOARD_TOGGLE_ENTITY_DOMAINS,
    _dashboard_first_attribute,
    _dashboard_float,
    configured_actions,
    configured_alarm_entity_id,
    configured_alarm_page_entity_id,
    configured_dashboard_entities,
)
from .dashboard_controls import async_execute_control
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry

_ALARMO_FORCE_ARM_MODES = {
    "arm_away": "away",
    "arm_home": "home",
    "arm_night": "night",
    "arm_custom_bypass": "custom",
    "arm_vacation": "vacation",
}


# From the service call on. The agent waits 7 s for the answer (ALARM_COMMAND_TIMEOUT_MS).
_ALARM_STATE_CHANGE_TIMEOUT_SECONDS = 5.0


_ALARM_STATE_CHANGE_INTERVAL_SECONDS = 0.2


async def async_execute_action(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    action_id: str,
    *,
    context: Context | None = None,
    blocking: bool = False,
) -> dict[str, Any]:
    """Execute a configured action by id."""

    normalized_id = normalize_action_id(action_id)
    actions = configured_actions(entry)
    if normalized_id not in actions:
        raise KeyError(normalized_id)

    action = actions[normalized_id]
    service_data = dict(action.get("data") or {})
    target = dict(action.get("target") or {})
    if "entity_id" in target and "entity_id" not in service_data:
        service_data["entity_id"] = target["entity_id"]

    await hass.services.async_call(
        action["domain"],
        action["service"],
        service_data,
        blocking=blocking,
        target=target or None,
        context=context,
    )
    return {"ok": True, "action_id": normalized_id}


async def async_execute_alarm_command(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    command: str,
    code: str | None,
    *,
    force: bool = False,
    check: bool = False,
    context: Context | None = None,
) -> dict[str, Any]:
    """Execute an alarm command against the configured alarm entity."""

    alarm_entity_id = configured_alarm_entity_id(entry)
    if alarm_entity_id is None:
        raise ValueError("alarm entity is not configured")

    current_state = _current_alarm_state(hass, alarm_entity_id)
    alarm_state = hass.states.get(alarm_entity_id)
    if check:
        preflight = _alarmo_command_preflight(
            hass,
            alarm_entity_id,
            alarm_state,
            command,
            for_command=True,
        )
        if preflight is not None and preflight["ready"] is False:
            return _alarm_not_ready_response(
                command,
                alarm_entity_id,
                current_state,
                preflight,
                check=True,
            )
        return {
            "ok": True,
            "check": True,
            "command": command,
            "entity_id": alarm_entity_id,
            "state": current_state,
            **(
                preflight
                if preflight is not None
                else {
                    "ready": True,
                    "blocking_sensors": [],
                    "blocking_sensor_count": 0,
                }
            ),
        }

    if (
        not force
        and (
            preflight := _alarmo_command_preflight(
                hass,
                alarm_entity_id,
                alarm_state,
                command,
                for_command=True,
            )
        )
        is not None
        and preflight["ready"] is False
    ):
        return _alarm_not_ready_response(
            command, alarm_entity_id, current_state, preflight
        )

    if force and command in _ALARMO_FORCE_ARM_MODES:
        domain = _ALARMO_DOMAIN
        service = "arm"
        service_data = {
            "entity_id": alarm_entity_id,
            "mode": _ALARMO_FORCE_ARM_MODES[command],
            "force": True,
        }
        if code:
            service_data["code"] = code
    else:
        domain = ALARM_DOMAIN
        service = alarm_service_for_command(command)
        service_data = {"entity_id": alarm_entity_id}
        if code:
            service_data["code"] = code

    deadline = asyncio.get_running_loop().time() + _ALARM_STATE_CHANGE_TIMEOUT_SECONDS
    try:
        await hass.services.async_call(
            domain,
            service,
            service_data,
            blocking=True,
            context=context,
        )
    except Exception as err:
        if not force and (
            preflight := _alarmo_command_preflight(
                hass,
                alarm_entity_id,
                hass.states.get(alarm_entity_id),
                command,
                for_command=True,
            )
        ) is not None and preflight["ready"] is False:
            return _alarm_not_ready_response(
                command,
                alarm_entity_id,
                _current_alarm_state(hass, alarm_entity_id),
                preflight,
            )
        return _alarm_service_error_response(
            command,
            alarm_entity_id,
            _current_alarm_state(hass, alarm_entity_id),
            err,
        )
    target_states = _target_alarm_states(command)
    if (
        current_state is not None
        and target_states
        and not await _async_wait_for_alarm_state(
            hass, alarm_entity_id, target_states, deadline,
            _delay_left_as_it_was(alarm_state, command),
        )
    ):
        if not force and (
            preflight := _alarmo_command_preflight(
                hass,
                alarm_entity_id,
                hass.states.get(alarm_entity_id),
                command,
                for_command=True,
            )
        ) is not None and preflight["ready"] is False:
            return _alarm_not_ready_response(
                command,
                alarm_entity_id,
                _current_alarm_state(hass, alarm_entity_id),
                preflight,
            )
        return _alarm_state_unchanged_response(
            command,
            alarm_entity_id,
            _current_alarm_state(hass, alarm_entity_id),
        )
    return {
        "ok": True,
        "command": command,
        "entity_id": alarm_entity_id,
        "state": _current_alarm_state(hass, alarm_entity_id),
    }


def user_stair_light_address(entry: BticinoC300XConfigEntry) -> str | None:
    """The stair light's address the user set, else None: the agent takes its own."""

    return user_stair_light_where(
        entry_config_value(entry, CONF_DEVICE_ACTIVATION_MODE, ""),
        entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, ""),
        entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, ""),
    )


async def async_trigger_stair_light(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    address: str | None = None,
) -> dict[str, Any]:
    """Activate the staircase light through the configured agent.

    An address goes along only when given or set by the user; else the agent
    takes its own and answers which one it used.
    """

    target_address = address or user_stair_light_address(entry)
    result = await entry.runtime_data.api.async_stair_light(target_address)
    used = result.get("address")
    return {
        "ok": True,
        "action_id": DASHBOARD_ENTITY_STAIR_LIGHT,
        "address": used if isinstance(used, str) else target_address,
    }


async def async_unlock_door(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    unit_id: str = "current",
    call_id: str | None = None,
) -> dict[str, Any]:
    """Open an outdoor unit's lock; ``current`` is the calling unit, else the default one.

    With ``call_id`` the agent opens only while that call belongs to the unit.
    The station's own frame fires the unit's Door event, whatever opened the door.
    """

    from .assignments import native_lock_allowed
    from .exceptions import service_validation_error

    if not native_lock_allowed(entry, unit_id):
        raise service_validation_error("invalid_call_door")
    result = await entry.runtime_data.api.async_unlock_outdoor_unit(unit_id, call_id)
    unit = result.get("unit") if isinstance(result.get("unit"), str) else unit_id
    return {"ok": True, "action_id": DASHBOARD_ENTITY_DOOR_UNLOCK, "unit_id": unit}


async def async_execute_dashboard_action(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    entity_id: str,
    *,
    option: str | None = None,
) -> dict[str, Any]:
    """Execute a dashboard-compatible c300x action id."""

    from .display_notifications import NOTIFICATION_PREFIX, async_notification_action

    if entity_id.startswith(NOTIFICATION_PREFIX):
        return await async_notification_action(hass, entry, entity_id[len(NOTIFICATION_PREFIX):], option)

    if entity_id == ASSIST_KEY_ACTION and assist_display_state(entry) is not None:
        return await async_assist_key(entry)
    if entity_id == DASHBOARD_ENTITY_STAIR_LIGHT:
        return await async_trigger_stair_light(hass, entry)
    if entity_id == DASHBOARD_ENTITY_DOOR_UNLOCK:
        return await async_unlock_door(hass, entry)
    if entity_id == DASHBOARD_ENTITY_ANSWERING_MACHINE:
        status = await entry.runtime_data.api.async_answering_machine_status()
        enabled = bool(status.get("enabled"))
        result = await entry.runtime_data.api.async_set_answering_machine_enabled(
            not enabled
        )
        return {
            "ok": True,
            "action_id": DASHBOARD_ENTITY_ANSWERING_MACHINE,
            "enabled": result.get("enabled"),
        }
    selected_entity_id, selected_action = _dashboard_selected_entity_action(entity_id)
    allowed_dashboard_entities = set(configured_dashboard_entities(entry))
    alarm_page_entity_id = configured_alarm_page_entity_id(entry)
    if alarm_page_entity_id:
        allowed_dashboard_entities.add(alarm_page_entity_id)
    if selected_entity_id in allowed_dashboard_entities:
        return await _async_execute_dashboard_entity(
            hass,
            entry,
            selected_entity_id,
            selected_action,
            option=option,
        )
    return await async_execute_action(hass, entry, entity_id)


async def _async_execute_dashboard_entity(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    entity_id: str,
    action: str | None,
    *,
    option: str | None = None,
) -> dict[str, Any]:
    """Execute the default action for a directly selected dashboard entity."""

    domain = entity_id.split(".", 1)[0]
    if action in _DASHBOARD_SLIDER_ACTIONS and domain not in _DASHBOARD_SLIDER_ENTITY_DOMAINS:
        raise ValueError("unsupported_dashboard_control")
    if action and action not in _DASHBOARD_SLIDER_ACTIONS:
        await async_execute_control(hass, entity_id, action, option)
    elif domain in _DASHBOARD_TOGGLE_ENTITY_DOMAINS:
        await hass.services.async_call(
            domain,
            "toggle",
            {"entity_id": entity_id},
            blocking=True,
        )
    elif domain == "button":
        await hass.services.async_call(
            domain,
            "press",
            {"entity_id": entity_id},
            blocking=True,
        )
    elif domain == "input_button":
        await hass.services.async_call(
            "input_button",
            "press",
            {"entity_id": entity_id},
            blocking=True,
        )
    elif domain in {"scene", "script"}:
        await hass.services.async_call(
            domain,
            "turn_on",
            {"entity_id": entity_id},
            blocking=True,
        )
    elif domain in _DASHBOARD_SLIDER_ENTITY_DOMAINS:
        await _async_adjust_dashboard_slider(hass, entity_id, action)
    elif domain in _DASHBOARD_CHOICE_ENTITY_DOMAINS:
        await _async_adjust_dashboard_choice(hass, entity_id, option)
    else:
        raise ValueError("read_only_dashboard_entity")

    return {"ok": True, "action_id": entity_id}


async def _async_adjust_dashboard_slider(
    hass: HomeAssistant,
    entity_id: str,
    action: str | None,
) -> None:
    """Increment or decrement a selected number/input_number entity."""

    if action not in _DASHBOARD_SLIDER_ACTIONS:
        raise ValueError("invalid_dashboard_slider_action")
    state = hass.states.get(entity_id)
    if state is None:
        raise ValueError("dashboard_entity_unavailable")
    attributes = getattr(state, "attributes", None)
    if not isinstance(attributes, dict):
        attributes = {}
    current = _dashboard_float(state.state, None)
    if current is None:
        raise ValueError("invalid_dashboard_slider_state")
    step = _dashboard_float(
        _dashboard_first_attribute(
            attributes,
            "step",
            "native_step",
            "native_step_value",
        ),
        1.0,
    )
    if step is None or step <= 0:
        step = 1.0
    next_value = current + (step if action == "increment" else -step)
    minimum = _dashboard_float(
        _dashboard_first_attribute(
            attributes,
            "min",
            "native_min",
            "native_min_value",
        ),
        None,
    )
    maximum = _dashboard_float(
        _dashboard_first_attribute(
            attributes,
            "max",
            "native_max",
            "native_max_value",
        ),
        None,
    )
    if minimum is not None:
        next_value = max(next_value, minimum)
    if maximum is not None:
        next_value = min(next_value, maximum)
    await hass.services.async_call(
        entity_id.split(".", 1)[0],
        "set_value",
        {"entity_id": entity_id, "value": next_value},
        blocking=True,
    )


async def _async_adjust_dashboard_choice(
    hass: HomeAssistant,
    entity_id: str,
    option: str | None,
) -> None:
    """Select an option of a select/input_select entity."""

    if not option:
        raise ValueError("invalid_dashboard_choice_action")
    await hass.services.async_call(
        entity_id.split(".", 1)[0],
        "select_option",
        {"entity_id": entity_id, "option": option},
        blocking=True,
    )


def _dashboard_selected_entity_action(action_id: str) -> tuple[str, str | None]:
    """Split a selected entity action such as `input_number.temp:increment`."""

    raw = str(action_id or "").strip()
    normalized = raw.lower()
    if ":" not in raw:
        return normalized, None
    entity_id, action = raw.rsplit(":", 1)
    normalized_action = action.lower()
    if entity_id and normalized_action:
        return entity_id.lower(), normalized_action
    return normalized, None


def _alarm_not_ready_response(
    command: str,
    entity_id: str,
    current_state: str | None,
    preflight: dict[str, Any],
    *,
    check: bool = False,
) -> dict[str, Any]:
    """Return a structured Alarmo block response without treating it as transport failure."""

    response = {
        "ok": False,
        "error": "not_ready_to_arm",
        "command": command,
        "entity_id": entity_id,
        "state": current_state,
        **preflight,
    }
    if check:
        response["check"] = True
    return response


def _alarm_state_unchanged_response(
    command: str,
    entity_id: str,
    current_state: str | None,
) -> dict[str, Any]:
    """Return a structured alarm command failure without surfacing a HTTP error."""

    # A missing state confirmation does not prove that a supplied PIN was bad.
    # Only an explicit service rejection can identify an invalid code.
    return {
        "ok": False,
        "error": "alarm_state_unchanged",
        "command": command,
        "entity_id": entity_id,
        "state": current_state,
    }


def _alarm_service_error_response(
    command: str,
    entity_id: str,
    current_state: str | None,
    err: Exception,
) -> dict[str, Any]:
    """Return a structured alarm service error for the C300X UI."""

    message = str(err).strip()
    error = (
        "invalid_code"
        if _looks_like_invalid_code_error(message)
        else "alarm_command_rejected"
    )
    # Service errors can echo the supplied PIN. Only return the classified reason.
    return {
        "ok": False,
        "error": error,
        "command": command,
        "entity_id": entity_id,
        "state": current_state,
    }


def _looks_like_invalid_code_error(message: str) -> bool:
    """Return true when a service error is most likely a bad alarm code."""

    normalized = message.lower()
    return "code" in normalized and any(
        token in normalized
        for token in ("invalid", "incorrect", "wrong", "bad", "falsch", "ungueltig")
    )


def _delay_left_as_it_was(before: Any, command: str) -> Any:
    """Tell an arm command accepted during a delay from one ignored by the provider.

    An arming or pending state already there before the call proves nothing:
    only a new state, a new start of the delay or a new arm mode does.
    """

    if (
        before is None
        or not command.startswith("arm_")
        or str(before.state) not in {"arming", "pending"}
    ):
        return None

    def arm_mode(state: Any) -> Any:
        attributes = getattr(state, "attributes", None)
        return attributes.get("arm_mode") if isinstance(attributes, Mapping) else None

    return lambda state: (
        str(state.state) == str(before.state)
        and getattr(state, "last_changed", None) == getattr(before, "last_changed", None)
        and arm_mode(state) == arm_mode(before)
    )


async def _async_wait_for_alarm_state(
    hass: HomeAssistant,
    entity_id: str,
    wanted_states: set[str],
    deadline: float,
    unchanged: Any = None,
) -> bool:
    """Wait briefly for an alarm state transition triggered by a service call."""

    while True:
        state = hass.states.get(entity_id)
        if (
            state is not None
            and str(state.state) in wanted_states
            and not (unchanged is not None and unchanged(state))
        ):
            return True
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(_ALARM_STATE_CHANGE_INTERVAL_SECONDS)
