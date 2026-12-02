"""Device-agent push-event registration helpers."""

from __future__ import annotations

import asyncio
import logging
from asyncio import Task
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, cast

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_call_later

from .agent_diagnostics import async_refresh_agent_diagnostics
from .api import C300XAgentApi
from .api_errors import C300XAgentApiAuthError
from .callback_transport import CallbackTransport
from .callback_url import NoLocalCallbackAddressError, async_generate_agent_callback_url
from .capabilities import events_for_capabilities
from .const import (
    CONF_EVENT_WEBHOOK_ID,
    CONF_EVENT_WEBHOOK_TOKEN,
    DEFAULT_RECONNECT_GRACE_SECONDS,
    DOMAIN,
    SIGNAL_CONNECTION_STATE_CHANGED,
)
from .data import C300XConnectionState
from .entry_types import BticinoC300XConfigEntry
from .error_text import compact_error_text
from .fingerprint import fnv1a64_fingerprint
from .identity import station_id_known, station_unique_id
from .live_cameras import async_sync_live_cameras_safely
from .runtime_auth import async_classify_runtime_auth_error, async_request_reauth
from .stair_light import STAIR_LIGHT_RETRIGGER_EVENT, configured_stair_light_seconds
from .system_metrics import invalidate_system_metrics

_LOGGER = logging.getLogger(__name__)
_REGISTRATION_RETRY_SECONDS = 30
_MAX_REGISTRATION_RETRY_SECONDS = 300
_ENTITY_REGISTRY_REFRESH_SECONDS = 1
_SUBSCRIPTION_REFRESH_SECONDS = 300
_SIGNAL_RUNTIME_REGISTRATION_FAILED = f"{DOMAIN}_runtime_registration_failed"


@callback
def async_notify_runtime_registration_failed(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, *, prompt: bool = False,
) -> None:
    """Ask the registration worker to reconcile a failed bridge operation."""
    async_dispatcher_send(hass, _SIGNAL_RUNTIME_REGISTRATION_FAILED, entry.entry_id, prompt)


async def async_start_agent_event_registration(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    api: C300XAgentApi,
    capabilities: dict[str, Any],
    connection_state: C300XConnectionState,
    on_runtime_registration_created: Callable[[], Awaitable[None]] | None = None,
) -> Callable[[], None] | None:
    """Register the HA event webhook with the C300X device agent."""

    return _AgentEventRegistration(
        hass,
        entry,
        api,
        capabilities,
        connection_state,
        on_runtime_registration_created,
    ).start()


def async_request_agent_event_registration(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> bool:
    """Restart runtime event registration after the agent is rediscovered."""

    runtime_data = getattr(entry, "runtime_data", None)
    if (
        runtime_data is None
        or getattr(getattr(runtime_data, "resources", None), "closed", False)
    ):
        return False
    runtime = cast(Any, runtime_data)
    api = getattr(runtime, "api", None)
    capabilities = getattr(runtime, "capabilities", None)
    connection_state = getattr(runtime, "connection_state", None)
    if api is None or not isinstance(capabilities, dict) or connection_state is None:
        return False
    agent_info = getattr(runtime, "agent_info", None)
    if isinstance(agent_info, dict) and "offline_error" in agent_info:
        # The entry was set up while the agent was offline: it has no
        # capabilities and no entities for them, and the callback stored below
        # is the timer that reloads it. A registration made from this state
        # would report "connected" and cancel the only thing that sets the
        # entry up properly, so reload now instead.
        hass.config_entries.async_schedule_reload(entry.entry_id)
        return True
    if hasattr(runtime, "system_metrics"):
        invalidate_system_metrics(entry)

    unregister = getattr(runtime.resources, "unregister_event_registration", None)
    if callable(unregister):
        unregister()
        runtime.resources.unregister_event_registration = None
    on_runtime_registration_created = getattr(
        runtime.resources,
        "on_runtime_registration_created",
        None,
    )
    if not callable(on_runtime_registration_created):
        on_runtime_registration_created = None

    # Own cleanup before another discovery or unload can replace this registration.
    runtime.resources.unregister_event_registration = _AgentEventRegistration(
        hass,
        entry,
        api,
        capabilities,
        connection_state,
        on_runtime_registration_created,
    ).start()
    return True


class _AgentEventRegistration:
    """Manage one config entry's device-agent event subscription lifecycle."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BticinoC300XConfigEntry,
        api: C300XAgentApi,
        capabilities: dict[str, Any],
        connection_state: C300XConnectionState,
        on_runtime_registration_created: Callable[[], Awaitable[None]] | None,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._api = api
        self._capabilities = capabilities
        self._callback_transport = CallbackTransport(api, capabilities)
        self._connection_state = connection_state
        self._on_runtime_registration_created = on_runtime_registration_created
        self._subscription_id: str | None = None
        self._stopped = False
        self._auth_failed = False
        self._retry_cancel: CALLBACK_TYPE | None = None
        self._renewal_cancel: CALLBACK_TYPE | None = None
        self._registry_refresh_cancel: CALLBACK_TYPE | None = None
        self._entity_registry_cancel: CALLBACK_TYPE | None = None
        self._runtime_failure_cancel: CALLBACK_TYPE | None = None
        self._retry_delay_seconds = _REGISTRATION_RETRY_SECONDS
        self._task: Task[Any] | None = None
        self._active_tasks: set[Task[Any]] = set()
        self._registration_pending = False
        self._prompt_bridge_retry_used = False
        self._registration_stage = "callback_url"

    def start(self) -> Callable[[], None]:
        """Start registration and return the cleanup callback."""

        self._entity_registry_cancel = _async_listen_entity_registry_updates(
            self._hass,
            self._schedule_registry_refresh,
        )
        self._runtime_failure_cancel = async_dispatcher_connect(
            self._hass,
            _SIGNAL_RUNTIME_REGISTRATION_FAILED,
            self._schedule_runtime_retry,
        )
        self._task = self._hass.async_create_task(self._register())
        return self.unregister

    def unregister(self) -> None:
        """Stop timers, registry listeners and every in-flight registration."""

        self._stopped = True
        self._registration_pending = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
        for task in self._active_tasks:
            task.cancel()
        self._cancel_retry()
        self._cancel_renewal()
        self._cancel_registry_refresh()
        if self._entity_registry_cancel is not None:
            self._entity_registry_cancel()
        if self._runtime_failure_cancel is not None:
            self._runtime_failure_cancel()
            self._runtime_failure_cancel = None

    async def _register(self, now: Any = None) -> None:
        if self._stopped:
            return
        if self._active_tasks:
            # A registry change must be re-read after the current request,
            # never race it and let its older event selection win last.
            self._registration_pending = True
            return
        # HA creates separate tasks for timer callbacks, not just start().
        task = asyncio.current_task()
        assert task is not None
        self._active_tasks.add(task)
        try:
            while self._begin_register_attempt():
                self._registration_pending = False
                try:
                    await self._register_once()
                except C300XAgentApiAuthError as err:
                    if self._stopped:
                        return
                    failure = await async_classify_runtime_auth_error(self._api, err)
                    self._handle_registration_failure(failure)
                except Exception as err:  # noqa: BLE001 - keep HA running if agent is offline
                    self._handle_registration_failure(err)
                if not self._registration_pending:
                    break
        finally:
            self._active_tasks.discard(task)

    def _begin_register_attempt(self) -> bool:
        if self._stopped or self._auth_failed:
            return False
        self._cancel_retry()
        self._cancel_renewal()
        self._cancel_registry_refresh()
        return True

    def _check_active(self) -> None:
        if self._stopped:
            raise asyncio.CancelledError

    async def _register_once(self) -> None:
        from . import call_sync

        self._registration_stage = "callback_url"
        runtime = getattr(self._entry, "runtime_data", None)
        prior_metrics = getattr(runtime, "system_metrics", None)
        try:
            base_url = await async_generate_agent_callback_url(
                self._hass,
                self._entry,
                self._entry.data[CONF_EVENT_WEBHOOK_ID],
            )
        except NoLocalCallbackAddressError as err:
            await self._handle_no_local_address(err)
            return
        self._connection_state.event_subscription_no_local_address = False
        self._check_active()
        token = self._entry.data[CONF_EVENT_WEBHOOK_TOKEN]
        registration_events = _active_events_for_capabilities(
            self._hass,
            self._entry,
            self._capabilities,
        )
        registration_created = False
        self._connection_state.mark_event_subscription_attempt(
            base_url,
            len(registration_events),
            datetime.now(UTC),
        )
        self._registration_stage = "callback_transport"
        await self._async_check_rejected_maintenance_key()
        transport_changed = await self._callback_transport.async_prepare(base_url)
        self._check_active()
        if registration_events:
            self._registration_stage = "event_subscription_list"
            subscriptions = await self._api.async_list_event_subscriptions()
            self._check_active()
            self._registration_stage = "event_subscription_create"
            self._subscription_id, registration_created = await _ensure_subscription(
                self._api,
                subscriptions=subscriptions,
                callback_url=base_url,
                token=token,
                events=registration_events,
            )
            self._check_active()
            call_sync.note_subscription_confirmed(self._entry)
            self._connection_state.event_subscription_delivery_error = (
                _callback_delivery_error(
                    subscriptions, self._subscription_id, created=registration_created
                )
            )
            self._schedule_renewal()
        else:
            self._registration_stage = "subscription_cleanup"
            await _remove_inactive_subscriptions(
                self._api, callback_url=base_url, check_active=self._check_active,
            )
            self._check_active()
            self._subscription_id = None
        recovering = self._connection_state.event_subscription_last_error is not None
        self._connection_state.mark_event_subscription_success(
            self._subscription_id,
            len(registration_events),
            base_url,
            datetime.now(UTC),
        )
        if (
            registration_created
            and runtime is not None
            and prior_metrics is not None
            and runtime.system_metrics is prior_metrics
        ):
            invalidate_system_metrics(self._entry)
        self._connection_state.authentication_failed = False
        self._connection_state.mark_connected()
        self._retry_delay_seconds = _REGISTRATION_RETRY_SECONDS
        if recovering:
            _LOGGER.info("C300X event registration recovered")
        self._send_connection_state_changed()
        resources = getattr(runtime, "resources", None)
        if (
            registration_created or transport_changed
            or getattr(resources, "display_bridge_registration_pending", False)
        ):
            await self._handle_runtime_registration_created()
        self._check_active()
        if getattr(resources, "display_bridge_registration_pending", False):
            self._schedule_renewal()
        else:
            self._prompt_bridge_retry_used = False
        self._registration_stage = "diagnostics"
        try:
            # The connection signal of this pass has just rendered the
            # listeners and synced the Repairs: the same snapshot again
            # (every renewal of an idle station) announces nothing.
            await async_refresh_agent_diagnostics(
                self._hass, self._entry, announce_unchanged=False,
            )
        except Exception as err:  # noqa: BLE001 - optional diagnostics are not registration
            if not self._stopped:
                _LOGGER.debug("C300X post-registration diagnostics failed: %s", compact_error_text(err))
        self._registration_stage = "calls"
        try:
            await call_sync.async_resync_after_registration(self._hass, self._entry)
        except Exception as err:  # noqa: BLE001 - the call mirror is not registration
            if not self._stopped:
                _LOGGER.debug("C300X post-registration call sync failed: %s", compact_error_text(err))
        self._registration_stage = "live_cameras"
        # The agent keeps the camera names in memory only.
        await async_sync_live_cameras_safely(self._hass, self._entry)

    async def _async_check_rejected_maintenance_key(self) -> None:
        """Raise the auth error again while a rejected maintenance key is still in place."""

        if (
            getattr(self._connection_state, "authentication_failed", False)
            and self._connection_state.last_reconnect_reason == "maintenance_auth"
        ):
            await self._api.async_validate_maintenance_auth()
            self._check_active()

    async def _handle_no_local_address(self, err: NoLocalCallbackAddressError) -> None:
        """Event delivery alone fails: the agent keeps its callback and stays available.

        The subscription list only proves the agent answers; its errors take the
        normal failure path. The renewal cadence retries the address.
        """

        state = self._connection_state
        # HA's own address is missing whether or not the station answers, so
        # the address issue holds even when the steps below fail.
        state.event_subscription_no_local_address = True
        # No callback is in use: no certificate or reachability issue beside it.
        state.event_subscription_callback_scheme = None
        state.event_subscription_callback_host_type = None
        state.event_subscription_delivery_error = None
        self._registration_stage = "callback_transport"
        # Clearing the auth failure below needs the same proof as a registration.
        await self._async_check_rejected_maintenance_key()
        self._registration_stage = "event_subscription_list"
        await self._api.async_list_event_subscriptions()
        self._check_active()
        state.mark_event_subscription_failure(datetime.now(UTC), compact_error_text(err))
        state.authentication_failed = False
        state.mark_connected()
        self._retry_delay_seconds = _REGISTRATION_RETRY_SECONDS
        _LOGGER.debug("C300X event registration has no local address: %s", err)
        self._send_connection_state_changed()
        self._schedule_renewal()

    async def _handle_runtime_registration_created(self) -> None:
        """Refresh runtime-only agent features after a new agent subscription."""

        if self._stopped or self._on_runtime_registration_created is None:
            return
        try:
            await self._on_runtime_registration_created()
        except Exception as err:  # noqa: BLE001 - event registration itself succeeded
            if not self._stopped:
                _LOGGER.warning(
                    "C300X runtime callback registration refresh failed: %s",
                    compact_error_text(err),
                )

    def _handle_registration_failure(self, err: Exception) -> None:
        if self._stopped:
            return
        if hasattr(getattr(self._entry, "runtime_data", None), "system_metrics"):
            invalidate_system_metrics(self._entry)
        error = compact_error_text(err)
        log = (
            _LOGGER.warning if self._connection_state.event_subscription_last_error is None
            else _LOGGER.debug
        )
        log(
            "C300X event registration failed (%s): %s", self._registration_stage, error
        )
        self._connection_state.mark_event_subscription_failure(datetime.now(UTC), error)
        if isinstance(err, C300XAgentApiAuthError):
            self._auth_failed = True
            self._registration_pending = False
            self._cancel_retry()
            self._cancel_renewal()
            self._cancel_registry_refresh()
            async_request_reauth(self._hass, self._entry, self._connection_state, err)
            self._send_connection_state_changed()
            return
        self._connection_state.mark_reconnecting(
            "event_subscription_registration",
            self._retry_delay_seconds,
            error,
        )
        _schedule_unavailable_expiry(
            self._hass,
            self._entry,
            self._connection_state,
        )
        self._send_connection_state_changed()
        self._schedule_retry()

    def _schedule_retry(self) -> None:
        if self._stopped:
            return
        self._retry_cancel = async_call_later(
            self._hass,
            self._retry_delay_seconds,
            self._register,
        )
        self._retry_delay_seconds = min(
            _MAX_REGISTRATION_RETRY_SECONDS,
            self._retry_delay_seconds * 2,
        )

    @callback
    def _schedule_runtime_retry(self, entry_id: str, prompt: bool = False) -> None:
        runtime = getattr(self._entry, "runtime_data", None)
        resources = getattr(runtime, "resources", None)
        if (
            self._stopped
            or self._auth_failed
            or entry_id != self._entry.entry_id
            or getattr(runtime, "api", None) is not self._api
            or getattr(resources, "closed", False)
            or not getattr(resources, "display_bridge_registration_pending", False)
            or self._retry_cancel is not None
            or self._registry_refresh_cancel is not None
        ):
            return
        if prompt and not self._prompt_bridge_retry_used:
            # Advance a regular renewal once. Repeated 404s must respect backoff.
            self._prompt_bridge_retry_used = True
            self._cancel_renewal()
            self._schedule_renewal(0)
        else:
            self._schedule_renewal()

    def _schedule_renewal(self, delay: int = _SUBSCRIPTION_REFRESH_SECONDS) -> None:
        if self._stopped or self._auth_failed or self._renewal_cancel is not None:
            return
        self._renewal_cancel = async_call_later(
            self._hass,
            delay,
            self._register,
        )

    @callback
    def _schedule_registry_refresh(self, event: Any = None) -> None:
        if self._stopped or self._auth_failed or self._registry_refresh_cancel is not None:
            return
        if not _entity_registry_update_affects_entry(self._hass, event, self._entry):
            return
        self._registry_refresh_cancel = async_call_later(
            self._hass,
            _ENTITY_REGISTRY_REFRESH_SECONDS,
            self._register,
        )

    def _cancel_retry(self) -> None:
        if self._retry_cancel is not None:
            self._retry_cancel()
            self._retry_cancel = None

    def _cancel_renewal(self) -> None:
        if self._renewal_cancel is not None:
            self._renewal_cancel()
            self._renewal_cancel = None

    def _cancel_registry_refresh(self) -> None:
        if self._registry_refresh_cancel is not None:
            self._registry_refresh_cancel()
            self._registry_refresh_cancel = None

    def _send_connection_state_changed(self) -> None:
        _send_connection_update(self._hass, self._entry)


def _async_listen_entity_registry_updates(
    hass: HomeAssistant,
    callback: Callable[[Any], None],
) -> CALLBACK_TYPE | None:
    """Listen for entity enable/disable changes that affect push subscriptions."""

    try:
        from homeassistant.helpers import entity_registry as er
    except ImportError:
        return None
    event_type = getattr(er, "EVENT_ENTITY_REGISTRY_UPDATED", "entity_registry_updated")
    bus = getattr(hass, "bus", None)
    async_listen = getattr(bus, "async_listen", None)
    if not callable(async_listen):
        return None
    return cast(CALLBACK_TYPE, async_listen(event_type, callback))


def _entity_registry_update_affects_entry(
    hass: HomeAssistant, event: Any, entry: BticinoC300XConfigEntry
) -> bool:
    """Return false only when a registry update is clearly unrelated."""

    data = getattr(event, "data", None)
    if not isinstance(data, dict):
        return True
    platform = data.get("platform")
    if isinstance(platform, str) and platform != DOMAIN:
        return False
    config_entry_id = data.get("config_entry_id")
    if isinstance(config_entry_id, str) and config_entry_id != entry.entry_id:
        return False
    # Home Assistant's event names the entity only (action, entity_id,
    # changes), so the owner has to be looked up. Without this every registry
    # change of any integration started a registration cycle on the device.
    entity_id = data.get("entity_id")
    if not isinstance(entity_id, str):
        return True
    try:
        from homeassistant.helpers import entity_registry as er
    except ImportError:
        return True
    registry = er.async_get(hass) or getattr(hass, "entity_registry", None)
    if registry is None or not hasattr(registry, "async_get"):
        return True
    registered = registry.async_get(entity_id)
    if registered is None:
        # Removed entities are gone from the registry: cannot be ruled out.
        return True
    return bool(
        getattr(registered, "platform", DOMAIN) == DOMAIN
        and getattr(registered, "config_entry_id", entry.entry_id) == entry.entry_id
    )


def _active_events_for_capabilities(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    capabilities: dict[str, Any],
) -> list[str]:
    """Return only push events that currently have an enabled HA consumer."""

    events = events_for_capabilities(capabilities)
    if "stair_light.activated" in events and configured_stair_light_seconds(entry):
        events.append(STAIR_LIGHT_RETRIGGER_EVENT)
    try:
        from homeassistant.helpers import entity_registry as er
    except ImportError:
        return events
    registry = er.async_get(hass)
    if registry is None:
        registry = getattr(hass, "entity_registry", None)
    if registry is None or not hasattr(registry, "async_get_entity_id"):
        return events
    return _filter_events_for_active_entities(events, entry, registry)


# Every event reaches Home Assistant whatever entities are enabled: automations
# and the call registry depend on them. Only the write diagnostics stay tied
# to the sensor that shows them (they are large and frequent while writing).
_DEFAULT_DISABLED_EVENT_CONSUMERS = frozenset({("sensor", "agent_diagnostics")})
_EVENT_CONSUMERS: dict[str, tuple[tuple[str, str], ...]] = {
    "agent.diagnostics_changed": (("sensor", "agent_diagnostics"),),
}


def _filter_events_for_active_entities(
    events: list[str],
    entry: Any,
    registry: Any,
) -> list[str]:
    """Drop only the events whose sole consumer is a disabled entity."""

    return [
        event for event in events
        if event not in _EVENT_CONSUMERS
        or any(
            _consumer_active(registry, entry, domain, key)
            for domain, key in _EVENT_CONSUMERS[event]
        )
    ]


def _consumer_active(
    registry: Any,
    entry: Any,
    domain: str,
    key: str,
) -> bool:
    """Return true when an event consumer is enabled in the entity registry."""

    return _registry_entity_active(
        registry,
        entry,
        domain,
        key,
        missing_active=(domain, key) not in _DEFAULT_DISABLED_EVENT_CONSUMERS,
    )


def _registry_entity_active(
    registry: Any,
    entry: Any,
    domain: str,
    key: str,
    *,
    missing_active: bool = True,
) -> bool:
    if not station_id_known(entry):
        # No entity is built before the identity migration.
        return missing_active
    entity_id = registry.async_get_entity_id(domain, DOMAIN, station_unique_id(entry, key))
    if entity_id is None:
        return missing_active
    entity = registry.async_get(entity_id)
    return entity is None or getattr(entity, "disabled_by", None) is None


async def _ensure_subscription(
    api: C300XAgentApi,
    *,
    subscriptions: dict[str, Any],
    callback_url: str,
    token: str,
    events: list[str],
) -> tuple[str | None, bool]:
    """Reuse the agent's RAM event subscription or create one when needed."""

    for subscription in _subscriptions(subscriptions):
        if _subscription_matches(subscription, callback_url, token, events):
            return _subscription_id({"subscription": subscription}), False

    response = await api.async_register_event_subscription(
        callback_url=callback_url,
        token=token,
        events=events,
    )
    return _subscription_id(response), True


async def _remove_inactive_subscriptions(
    api: C300XAgentApi,
    *,
    callback_url: str,
    check_active: Callable[[], None],
) -> None:
    """Remove runtime subscriptions for this HA webhook when no events are active."""

    for subscription in _subscriptions(await api.async_list_event_subscriptions()):
        check_active()
        if not _subscription_belongs_to_webhook(subscription, callback_url):
            continue
        subscription_id = _subscription_id({"subscription": subscription})
        if subscription_id:
            await api.async_delete_event_subscription(subscription_id)


def _callback_delivery_error(
    subscriptions: dict[str, Any],
    subscription_id: str | None,
    *,
    created: bool,
) -> str | None:
    """Return the failed last delivery of the subscription in use, if any.

    The list was read before the subscription was ensured: a subscription
    created now is not in it and has delivered nothing yet. Unknown is not
    rejected, so only a reported error counts.
    """

    if created or subscription_id is None:
        return None
    for subscription in _subscriptions(subscriptions):
        if subscription.get("id") != subscription_id:
            continue
        delivery = subscription.get("last_delivery")
        if isinstance(delivery, dict) and delivery.get("ok") is not True:
            error = delivery.get("error")
            if isinstance(error, str) and error:
                return error
        return None
    return None


def _subscriptions(response: dict[str, Any]) -> list[dict[str, Any]]:
    subscriptions = response.get("subscriptions")
    if not isinstance(subscriptions, list):
        return []
    return [item for item in subscriptions if isinstance(item, dict)]


def _subscription_belongs_to_webhook(
    subscription: dict[str, Any],
    callback_url: str,
) -> bool:
    """Return true for runtime subscriptions owned by this HA entry."""

    return subscription.get("callback_url") == callback_url


def _subscription_matches(
    subscription: dict[str, Any],
    callback_url: str,
    token: str,
    events: list[str],
) -> bool:
    stored_callback_url = subscription.get("callback_url")
    stored_events = subscription.get("events")
    stored_token_fingerprint = subscription.get("token_fingerprint")
    return (
        stored_callback_url == callback_url
        and stored_token_fingerprint == event_token_fingerprint(token)
        and isinstance(stored_events, list)
        and {str(event) for event in stored_events} == set(events)
    )


def event_token_fingerprint(token: str) -> str:
    """Return a stable non-secret fingerprint for subscription token matching."""

    return fnv1a64_fingerprint(token)


def _schedule_unavailable_expiry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    connection_state: C300XConnectionState,
) -> None:
    """Mark the agent unavailable after a short reconnect grace window."""

    if connection_state.expire_unavailable is not None:
        return

    @callback
    def _expire(now: Any = None) -> None:
        connection_state.expire_unavailable = None
        connection_state.mark_unavailable()
        _send_connection_update(hass, entry)

    connection_state.expire_unavailable = async_call_later(
        hass,
        DEFAULT_RECONNECT_GRACE_SECONDS,
        _expire,
    )


def _send_connection_update(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Notify entities and refresh repair issues after connection state changes."""

    _send_connection_state_changed(hass, entry.entry_id)
    _sync_repair_issues(hass, entry)


def _send_connection_state_changed(hass: HomeAssistant, entry_id: str) -> None:
    """Notify HA entities even when called from a scheduler thread."""

    add_job = getattr(hass, "add_job", None)
    if callable(add_job):
        add_job(
            async_dispatcher_send,
            hass,
            SIGNAL_CONNECTION_STATE_CHANGED,
            entry_id,
        )
        return
    async_dispatcher_send(hass, SIGNAL_CONNECTION_STATE_CHANGED, entry_id)


def _sync_repair_issues(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Refresh repair issues after callback diagnostics change."""

    if not hasattr(entry, "runtime_data"):
        return
    try:
        from .repair_issues import async_sync_entry_repair_issues
    except ImportError:
        return
    try:
        async_sync_entry_repair_issues(hass, entry)
    except Exception as err:  # noqa: BLE001 - repairs must not break push registration
        _LOGGER.debug("C300X repair sync after event-state change failed: %s", err)


def _subscription_id(response: dict[str, Any]) -> str | None:
    subscription = response.get("subscription")
    if not isinstance(subscription, dict):
        return None
    value = subscription.get("id")
    return value if isinstance(value, str) and value else None
