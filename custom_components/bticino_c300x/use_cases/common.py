"""Shared helpers for C300X service use cases."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, async_get_hass
from homeassistant.helpers.dispatcher import async_dispatcher_send

from ..agent_diagnostics import async_refresh_agent_diagnostics
from ..api_errors import (
    VIEW_UNIT_RETRY_WAIT,
    C300XAgentApiAuthError,
    C300XCallNotCurrentError,
    C300XCallUnitPendingError,
    C300XRingCallNotActiveError,
    C300XStationBusyError,
    C300XUnitVideoUnsupportedError,
    C300XUnknownUnitError,
    C300XViewUnitRetryWaitError,
)
from ..capabilities import (
    capability_is_supported,
    entry_gui_function_patch_active,
    maintenance_action_is_supported,
    memo_text_write_supported,
    stored_media_offered,
)
from ..const import CONF_MAINTENANCE_TOKEN, SIGNAL_CONNECTION_STATE_CHANGED
from ..display_support import entry_is_c100x
from ..entity import entry_video_enabled
from ..entry_config import entry_config_value
from ..exceptions import home_assistant_error, service_validation_error
from ..qml_patch import async_refresh_qml_patch_status
from ..runtime_auth import (
    async_classify_runtime_auth_error,
    async_request_maintenance_reauth,
    async_request_reauth,
)

MEDIA_PLAYER_DOMAIN = "media_player"
MEDIA_PLAYER_PLAY_MEDIA_SERVICE = "play_media"


async def raise_agent_command_failed[T](awaitable: Awaitable[T], *, entry: Any) -> T:
    """Run an agent command, return its result, translate failures into HA errors.

    An unreachable agent, a rejected key or a failed command is a device-side
    failure: HomeAssistantError, not ServiceValidationError (invalid input).
    A command the station does not run during a call says so.
    """

    runtime = getattr(entry, "runtime_data", None)
    try:
        return await awaitable
    except C300XAgentApiAuthError as err:
        ensure_current_runtime(entry, runtime)
        if runtime is None:
            raise home_assistant_error("agent_command_failed", entry=entry) from err
        failure = await async_classify_runtime_auth_error(runtime.api, err)
        ensure_current_runtime(entry, runtime)
        if isinstance(failure, C300XAgentApiAuthError) and failure.maintenance:
            async_request_maintenance_reauth(async_get_hass(), entry)
        elif isinstance(failure, C300XAgentApiAuthError):
            hass = async_get_hass()
            resources = runtime.resources
            unregister = resources.unregister_event_registration
            resources.unregister_event_registration = None
            if unregister is not None:
                unregister()
            async_request_reauth(hass, entry, runtime.connection_state, failure)
            async_dispatcher_send(hass, SIGNAL_CONNECTION_STATE_CHANGED, entry.entry_id)
        raise home_assistant_error("agent_command_failed", entry=entry) from failure
    except C300XStationBusyError as err:
        raise home_assistant_error("station_busy") from err
    except C300XViewUnitRetryWaitError as err:
        # The unit did not answer a moment ago: the agent did not ask the station again.
        raise home_assistant_error(VIEW_UNIT_RETRY_WAIT) from err
    except C300XRingCallNotActiveError as err:
        # Only the station rings: Home Assistant has no leg to answer or hang up.
        raise home_assistant_error("ring_call_not_active") from err
    except C300XCallUnitPendingError as err:
        # The station did not name the ringing unit in time: nothing was sent.
        raise home_assistant_error("call_unit_pending") from err
    except C300XCallNotCurrentError as err:
        # Asked for a call that is over or not the current one: nothing was sent.
        raise service_validation_error("call_not_current") from err
    except C300XUnknownUnitError as err:
        raise service_validation_error("unknown_unit") from err
    except C300XUnitVideoUnsupportedError as err:
        raise service_validation_error("unit_video_unsupported") from err
    except Exception as err:
        raise home_assistant_error("agent_command_failed", entry=entry) from err


def ensure_current_runtime(entry: Any, runtime: Any) -> None:
    """Reject commands whose entry lifetime ended during an awaited operation."""

    if (getattr(entry, "runtime_data", None) is not runtime
            or getattr(getattr(runtime, "resources", None), "closed", False)):
        raise service_validation_error("agent_command_failed", entry=entry)


def ensure_maintenance_action(entry: Any, action: str) -> None:
    """Reject maintenance services unless the agent advertises and authorizes them."""

    capabilities = getattr(entry.runtime_data, "capabilities", {})
    if not maintenance_action_is_supported(
        capabilities,
        action,
        entry_config_value(entry, CONF_MAINTENANCE_TOKEN, ""),
    ):
        raise service_validation_error("maintenance_action_not_supported", entry=entry)


def ensure_doorbell_video_supported(entry: Any) -> None:
    """Reject video activation unless HA and the agent expose doorbell video."""

    runtime_data = getattr(entry, "runtime_data", None)
    capabilities = getattr(runtime_data, "capabilities", {})
    if not (
        entry_video_enabled(entry)
        and capability_is_supported(capabilities, "doorbell_video")
    ):
        raise service_validation_error("doorbell_video_not_available", entry=entry)


def ensure_doorbell_call_supported(entry: Any) -> None:
    """Reject ring-call control unless HA and the agent expose it."""

    runtime_data = getattr(entry, "runtime_data", None)
    capabilities = getattr(runtime_data, "capabilities", {})
    if not (
        entry_video_enabled(entry)
        and capability_is_supported(capabilities, "doorbell_call")
    ):
        raise service_validation_error("doorbell_video_not_available", entry=entry)


def ensure_home_call_supported(entry: Any) -> None:
    """Reject local Home Call actions unless HA and the agent expose them."""

    runtime_data = getattr(entry, "runtime_data", None)
    capabilities = getattr(runtime_data, "capabilities", {})
    if not (
        entry_video_enabled(entry)
        and capability_is_supported(capabilities, "home_call")
    ):
        raise service_validation_error("home_call_not_available", entry=entry)


def ensure_text_memo_write_supported(entry: Any) -> None:
    """Reject text-memo creation unless the agent exposes it."""

    runtime_data = getattr(entry, "runtime_data", None)
    capabilities = getattr(runtime_data, "capabilities", {})
    # A C100X is refused whatever its agent reports: the station cannot show a text memo.
    if entry_is_c100x(entry) or not memo_text_write_supported(capabilities):
        raise service_validation_error("text_memo_write_not_supported", entry=entry)


def ensure_stored_media_supported(entry: Any, kind: str) -> None:
    """Reject video-message or voice-memo services on an agent without them (a C100X)."""

    capabilities = getattr(getattr(entry, "runtime_data", None), "capabilities", {})
    if not stored_media_offered(capabilities, kind):
        raise service_validation_error(
            "video_message_not_available" if kind == "video" else "voice_memo_not_available", entry=entry
        )


async def async_ensure_gui_function_patch(entry: Any) -> None:
    """Reject display-coupled actions unless the full C300X Display patch is active."""

    if entry_gui_function_patch_active(entry):
        return
    try:
        await async_refresh_qml_patch_status(entry)
    except Exception as err:
        raise home_assistant_error("agent_command_failed", entry=entry) from err
    if not entry_gui_function_patch_active(entry):
        raise service_validation_error("gui_function_patch_required", entry=entry)


async def latest_item_id_for_entry(
    entry: Any,
    *,
    cache_attr: str,
    refresh: Callable[[], Awaitable[dict[str, Any]]],
    latest: Callable[[dict[str, Any]], str | None],
    unavailable_error: str,
    refresh_before_lookup: bool = False,
) -> str:
    """Return a cached latest id, refreshing once if the cache has none."""

    payload = getattr(entry.runtime_data, cache_attr, {})
    item_id = latest(payload) if isinstance(payload, dict) else None
    if item_id is not None and not refresh_before_lookup:
        return item_id
    try:
        payload = await refresh()
    except Exception as err:
        raise home_assistant_error("agent_command_failed", entry=entry) from err
    item_id = latest(payload)
    if item_id is None:
        raise service_validation_error(unavailable_error, entry=entry)
    return item_id


_LOGGER = logging.getLogger(__name__)


async def async_refresh_after_message_mutation(
    hass: HomeAssistant,
    entry: Any,
    *,
    refresh: Callable[[], Awaitable[dict[str, Any]]],
    signal: str,
    retry: Callable[[], None] | None = None,
) -> None:
    """Refresh a message-backed cache and notify HA listeners.

    The write this follows has already succeeded, so a failed refresh is
    logged and not reported: a caller that retried a "failed" create would
    add the memo twice, a retried delete would find nothing to delete.
    The listeners only re-publish the cached data, so after a failed refresh
    ``retry`` schedules the background refresh that fetches it again.
    """

    try:
        await refresh()
    except Exception as err:  # noqa: BLE001 - the write itself went through
        _LOGGER.warning(
            "Refreshing the C300X message cache after a change failed: %s", err
        )
        if retry is not None:
            retry()
    async_dispatcher_send(hass, signal, entry.entry_id)
    await async_refresh_agent_diagnostics(hass, entry)


async def async_play_media(
    hass: HomeAssistant,
    media_player_entity_id: str,
    *,
    media_content_id: str,
    media_content_type: str,
) -> None:
    """Play one media-source item through Home Assistant media_player."""

    await hass.services.async_call(
        MEDIA_PLAYER_DOMAIN,
        MEDIA_PLAYER_PLAY_MEDIA_SERVICE,
        {
            ATTR_ENTITY_ID: media_player_entity_id,
            "media_content_id": media_content_id,
            "media_content_type": media_content_type,
        },
        blocking=True,
    )
