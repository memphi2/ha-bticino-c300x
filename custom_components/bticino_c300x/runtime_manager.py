"""Config-entry runtime lifecycle for BTicino C300X."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed

from .agent_setup import adopt_agent_setup
from .api import (
    C300XAgentApi,
    C300XAgentApiAuthError,
    C300XAgentApiError,
    build_agent_base_url,
)
from .assist_support import ASSIST_PLATFORM, assist_satellite_supported
from .c100x_display_activation import async_follow_c100x_display_if_open
from .capabilities import (
    capability_is_supported,
    entry_device_ui_enabled,
)
from .config_flow_entry_update import LISTENER_IGNORED_DATA_KEYS
from .const import (
    AI_OPTION_KEYS,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_AGENT_UPDATE_PAYLOAD_PENDING,
    CONF_AGENT_UPDATE_QML_PENDING,
    CONF_AI_TASK_ENTITY,
    CONF_EVENT_WEBHOOK_ID,
    CONF_EVENT_WEBHOOK_TOKEN,
    CONF_MAINTENANCE_TOKEN,
    CONF_SHARED_SECRET,
    CONF_WEBHOOK_ID,
    DATA_RUNTIME_ENTRIES,
    DEFAULT_AGENT_PORT,
    DEFAULT_RECONNECT_GRACE_SECONDS,
    DOMAIN,
    SIGNAL_CONNECTION_STATE_CHANGED,
    SPEECH_OPTION_KEYS,
)
from .data import (
    BticinoC300XRuntimeData,
    C300XConnectionState,
    C300XEventState,
    C300XRuntimeResources,
)
from .display_patch_sync import async_settle_display_setting, display_setting_pending
from .display_settings import DISPLAY_SETTING_KEYS, display_settings
from .display_unread import async_release_unread_claim
from .entry_config import entry_config_value as _entry_config_value
from .entry_config import entry_video_enabled, visitor_ai_configured
from .entry_locks import clear_entry_locks
from .entry_types import BticinoC300XConfigEntry
from .error_text import compact_error_text
from .identity import station_id_known
from .install_pcmu import async_start_install_pcmu
from .legacy_registry_identity import (
    LegacyRegistryProof,
    async_prove_registry_owner,
    uses_usb_id,
)
from .panel_options import PANEL_OPTION_KEYS, wanted
from .runtime_auth import async_request_reauth
from .speaker_queue import SpeakerQueue

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

    from homeassistant.core import HomeAssistant

    from .agent_update import AgentUpdateState
from . import (
    runtime_activations,
    runtime_device_user,
    runtime_display,
    runtime_display_watchers,
)

BASE_PLATFORMS = (
    "binary_sensor",
    "button",
    "event",
    "number",
    "sensor",
    "select",
    "switch",
)
CAMERA_PLATFORM = "camera"
SPEAKER_PLATFORM = "media_player"
_LOGGER = logging.getLogger(__name__)
_GUI_DEPENDENT_ENTITY_KEYS = (
    ("button", "delete_latest_video_message"),
    ("button", "delete_latest_text_memo"),
    ("button", "delete_latest_voice_memo"),
    ("notify", "monitor"),
)


class C300XRuntimeManager:
    """Own the lifecycle orchestration for one C300X config entry."""

    def __init__(self, hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
        """Initialize the runtime manager."""

        self.hass = hass
        self.entry = entry
        self.api: C300XAgentApi | None = None
        self.event_state = C300XEventState()
        self.connection_state = C300XConnectionState()
        self.setup_data: Mapping[str, Any] = {}
        self.capabilities: dict[str, Any] = {}
        self.agent_update_state: AgentUpdateState | None = None
        self._legacy_registry_proof: LegacyRegistryProof | None = None
        self.unregister_webhook: Callable[[], None] | None = None
        self.unregister_event_webhook: Callable[[], None] | None = None
        self.unregister_event_registration: Callable[[], None] | None = None
        self.on_runtime_registration_created: Callable[[], Awaitable[None]] | None = (
            None
        )
        self.platforms: tuple[str, ...] = BASE_PLATFORMS
        self._platform_gate_state_loaded = False
        self._display_setup_lock = asyncio.Lock()
        self._display_registered = False
        self._setup_runtime_data: BticinoC300XRuntimeData | None = None

    async def async_prepare(self) -> bool:
        """Prepare runtime data and finish Home Assistant setup."""

        self.hass.data.setdefault(DOMAIN, {})
        if not self._required_config_present():
            return False

        try:
            return await self._async_prepare_runtime()
        except (Exception, asyncio.CancelledError):
            try:
                from .snapshots import async_shutdown_snapshots

                await async_shutdown_snapshots(self.hass, self.entry.entry_id)
            finally:
                self._cleanup_interrupted_setup()
            raise

    def _cleanup_interrupted_setup(self) -> None:
        """Release synchronous callbacks after awaited snapshot shutdown."""

        try:
            if self._setup_runtime_data is not None:
                cleanup_entry_runtime_resources(
                    self.hass, self.entry, self._setup_runtime_data
                )
            else:
                # Registration can fail before runtime_data owns the callbacks.
                C300XRuntimeResources(
                    unregister_webhook=self.unregister_webhook,
                    unregister_event_webhook=self.unregister_event_webhook,
                    unregister_event_registration=self.unregister_event_registration,
                ).close()
        except Exception:
            _LOGGER.exception("Failed to clean up interrupted C300X setup")

    async def _async_prepare_runtime(self) -> bool:
        """Acquire runtime resources within the setup rollback boundary."""

        self.api = self._build_agent_api()
        await self.async_validate_agent()
        await self.async_register_callbacks()
        self._store_runtime_data()

        from .message_transcript import async_setup_message_transcripts
        from .panel_session import async_setup_panel
        from .picture_memory import async_setup_picture_memory
        from .repair_issues import async_sync_entry_repair_issues
        from .services import async_setup_services
        from .snapshots import async_setup_snapshots

        async_sync_entry_repair_issues(self.hass, self.entry)
        await async_setup_snapshots(self.hass, self.entry)
        await async_setup_message_transcripts(self.hass, self.entry)
        await async_setup_picture_memory(self.hass, self.entry)
        # Complete any panel migration before listening for user edits.
        await async_setup_panel(self.hass, self.entry)
        self.entry.async_on_unload(
            self.entry.add_update_listener(_entry_update_listener(self.entry))
        )
        await self.async_sync_platform_gate_state()
        # Delete services depend on the patch status loaded by the gate read.
        await async_setup_services(self.hass)
        # After the gate state, never before: the cleanup asks whether the
        # Display patch is active, and _store_runtime_data has just replaced
        # runtime_data with a fresh object whose qml_patch_status is empty.
        # Asking earlier answers "no patch" for every entry and tears down the
        # very buttons the platform re-creates two lines further down.
        _async_remove_stale_gui_dependent_entities(self.hass, self.entry)
        _async_remove_unconfigured_ai_entities(self.hass, self.entry)
        _async_remove_replaced_entities(self.hass, self.entry)
        self._async_remove_withdrawn_capability_entities()
        await self.async_sync_activation_state()
        await self.async_sync_calls()
        video_status = None
        if station_id_known(self.entry):
            video_status = await self.async_forward_platforms()
        else:
            self._wait_for_identity()
        self.async_schedule_startup_sync(video_status)
        return True

    def _async_remove_withdrawn_capability_entities(self) -> None:
        """Remove the entities whose function the current agent no longer offers.

        Only an agent that answered this start and needs no update is
        judged: an offline or outdated one says nothing about what the
        current agent offers.
        """

        from .capability_entities import withdrawn_capability_entity_keys

        if (
            not station_id_known(self.entry)
            or not self.connection_state.available
            or getattr(self.agent_update_state, "update_required", True)
        ):
            return
        _async_remove_registered_entities(
            self.hass, self.entry, withdrawn_capability_entity_keys(self.capabilities),
        )

    def _wait_for_identity(self) -> None:
        """An entry from before 3.1.0 whose identity migration could not run yet.

        Its entities need the station id, which the migration stores together
        with the station's units: the station is offline (the entry reloads
        when it answers) or its agent is outdated (the agent update Repair is
        open and reloads the entry). Until then no entity is built.
        """

        self.entry.runtime_data.loaded_platforms = ()
        _LOGGER.warning(
            "C300X entry %s waits for the station's outdoor units (%s) before it builds entities",
            self.entry.entry_id,
            "agent update required" if getattr(self.agent_update_state, "update_required", False)
            else "station not reachable or no units reported",
        )

    async def async_validate_agent(self) -> None:
        """Validate the device-agent setup state and derive capabilities."""

        from .agent_update import (
            async_load_packaged_bundle_metadata,
            compare_agent_bundle,
        )

        legacy = uses_usb_id(self.entry)
        bundle = await async_load_packaged_bundle_metadata(self.hass) if legacy else None
        if legacy:
            self._legacy_registry_proof = await async_prove_registry_owner(
                self.hass, self.entry, (bundle or {}).get("agent_version"),
            )
            if self._legacy_registry_proof is not None:
                # Do not resolve a saved hostname again for authenticated reads.
                self.api = self._build_agent_api(host=self._legacy_registry_proof.owner.endpoint[0])
        api = self._api()
        try:
            self.setup_data = await api.async_validate_setup()
        except C300XAgentApiAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except C300XAgentApiError as err:
            _LOGGER.info("C300X device agent is offline during setup: %s", err)
            self.setup_data = _offline_setup_data(err)
            self.capabilities = {}
            self.connection_state.mark_reconnecting(
                type(err).__name__,
                DEFAULT_RECONNECT_GRACE_SECONDS,
                compact_error_text(err),
            )
            self.connection_state.mark_unavailable()
            self.unregister_event_registration = _async_start_setup_recovery(
                self.hass,
                self.entry,
                api,
                self.connection_state,
            )
        else:
            self.capabilities = adopt_agent_setup(self.hass, self.entry, self.setup_data)

        if self.connection_state.available:
            self.agent_update_state = compare_agent_bundle(
                self.setup_data,
                bundle if legacy else await async_load_packaged_bundle_metadata(self.hass),
                payload_bootstrap_pending=(
                    self.entry.data.get(CONF_AGENT_UPDATE_PAYLOAD_PENDING) is True
                ),
                qml_patch_pending=CONF_AGENT_UPDATE_QML_PENDING in self.entry.data,
            )

    async def async_register_callbacks(self) -> None:
        """Register webhooks and runtime callbacks for the entry."""

        from .events import async_start_agent_event_registration
        from .webhook import (
            async_register_agent_event_webhook,
            async_register_webhook,
        )

        api = self._api()
        self.unregister_webhook = async_register_webhook(self.hass, self.entry)
        self.unregister_event_webhook = async_register_agent_event_webhook(
            self.hass,
            self.entry,
            self.event_state,
        )

        async def _async_refresh_runtime_registration() -> None:
            from .qml_status_watch import async_schedule_qml_status_refresh

            # A reconnect can follow an agent restart the metrics did not show.
            async_schedule_qml_status_refresh(self.hass, self.entry, restarted=False)
            runtime_device_user.schedule_pending_routing_refresh(self.hass, self.entry, api)
            await self._async_refresh_display_registration(api)
            # The agent keeps the panel's switch in RAM only.
            if (panel := getattr(self.entry.runtime_data, "smart_home", None)) is not None:
                panel.sync()

        self.on_runtime_registration_created = _async_refresh_runtime_registration
        if self.unregister_event_registration is None:
            self.unregister_event_registration = await async_start_agent_event_registration(
                self.hass,
                self.entry,
                api,
                self.capabilities,
                self.connection_state,
                on_runtime_registration_created=_async_refresh_runtime_registration,
            )

    async def async_sync_device_state(self, video_status: Mapping[str, Any] | None = None) -> None:
        """Synchronize startup-only runtime state with the device agent."""

        from .doorstation_audio import async_sync_doorstation_audio_level

        api = self._api()
        await self._async_refresh_display_registration(api, startup=True)
        if not self.connection_state.available:
            return
        # Before the slower steps, and it never raises: a failed later step
        # must not keep a lowered door level from the station.
        await async_sync_doorstation_audio_level(self.entry, status=video_status)
        await runtime_device_user.async_sync_device_user(self.hass, self.entry)
        await _async_refresh_self_test(self.entry)
        if display_setting_pending(self.entry):
            await async_settle_display_setting(self.hass, self.entry)
        async_follow_c100x_display_if_open(self.hass, self.entry)
        # Last: its one station restart also starts what the steps above replaced.
        async_start_install_pcmu(self.hass, self.entry)

    async def _async_refresh_display_registration(
        self, api: C300XAgentApi, *, startup: bool = False,
    ) -> None:
        async with self._display_setup_lock:
            runtime = self.entry.runtime_data
            if startup:
                if not self._platform_gate_state_loaded:
                    await self.async_sync_platform_gate_state()
                if entry_device_ui_enabled(self.entry):
                    runtime.resources.unregister_display_bridge_updates = (
                        await runtime_display_watchers.async_track_display_updates(self.hass, self.entry)
                    )
            if not self.connection_state.available:
                if entry_device_ui_enabled(self.entry):
                    runtime.resources.display_bridge_registration_pending = True
                return
            # First subscription can already have completed this setup. Reconnects
            # must still verify the bridge, even after a successful startup.
            if startup and self._display_registered and not runtime.resources.display_bridge_registration_pending:
                return
            await runtime_display.async_configure_display_bridge(self.hass, self.entry, api)
            if not startup:
                self._display_registered = not runtime.resources.display_bridge_registration_pending

    async def async_sync_calls(self) -> None:
        """Know the station's outdoor units and calls before the platforms load."""

        from .call_sync import (
            async_refresh_calls,
            async_refresh_units,
            load_stored_units,
        )
        from .identity import station_id_known
        from .identity_migration import (
            async_migrate_reported_identity,
            async_rehome_call_camera,
        )

        registry = self.entry.runtime_data.calls
        # The event registration runs beside the setup: when it has read both
        # after it confirmed the subscription, the registry is the station's.
        read = registry.read_since_subscription()
        if not read:
            load_stored_units(self.entry, registry)
        online = self.connection_state.available
        fresh_units = read or (
            online and await async_refresh_units(self.hass, self.entry, during_setup=True)
        )
        if online and fresh_units and registry.default_unit is not None:
            agent_station_id = self.setup_data.get("device_id")
            default_unit = registry.unit(registry.default_unit)
            if default_unit is not None and isinstance(agent_station_id, str):
                async_migrate_reported_identity(
                    self.hass, self.entry, agent_station_id, default_unit,
                    getattr(self, "_legacy_registry_proof", None), getattr(self, "agent_update_state", None),
                )
        if station_id_known(self.entry):
            async_rehome_call_camera(self.hass, self.entry)
        if online and not read:
            await async_refresh_calls(self.hass, self.entry)

    async def async_sync_activation_state(self) -> None:
        """Synchronize device activations before platform entity creation."""

        if not self.connection_state.available:
            return
        await runtime_activations.async_configure_device_activations(self.entry, self._api())

    async def async_sync_platform_gate_state(self) -> None:
        """Synchronize read-only state needed before platform entity creation."""

        if not self.connection_state.available:
            return
        self._platform_gate_state_loaded = (
            await runtime_display.async_sync_device_ui_patch(self.entry)
        ) is not False

    def async_schedule_startup_sync(self, video_status: Mapping[str, Any] | None = None) -> None:
        """Run slow startup-only agent synchronization after entity setup."""

        from homeassistant.helpers.dispatcher import async_dispatcher_send

        from .repair_issues import async_sync_entry_repair_issues

        runtime_data = self.entry.runtime_data
        task: asyncio.Task[None] | None = None

        async def _async_run_startup_sync() -> None:
            sync_repairs = False
            try:
                await self.async_sync_device_state(video_status)
                sync_repairs = True
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - keep entry setup available
                _LOGGER.warning(
                    "C300X startup device-state sync failed after setup: %s",
                    compact_error_text(err),
                )
                sync_repairs = True
            finally:
                if sync_repairs:
                    async_sync_entry_repair_issues(self.hass, self.entry)
                    async_dispatcher_send(
                        self.hass,
                        SIGNAL_CONNECTION_STATE_CHANGED,
                        self.entry.entry_id,
                    )
                if runtime_data.resources.startup_sync_task is task:
                    runtime_data.resources.startup_sync_task = None

        create_task = getattr(self.hass, "async_create_task", None)
        task = (
            create_task(_async_run_startup_sync())
            if callable(create_task)
            else asyncio.create_task(_async_run_startup_sync())
        )
        runtime_data.resources.startup_sync_task = task

    async def async_forward_platforms(self) -> Mapping[str, Any] | None:
        """Set up media routes and forward entity platforms."""

        from .inventory_devices import async_register_inventory_devices
        from .media import async_setup_media_view

        await async_register_inventory_devices(self.hass, self.entry)
        async_setup_media_view(self.hass)
        try:
            await self.hass.config_entries.async_forward_entry_setups(
                self.entry,
                self.platforms,
            )
            return self.entry.runtime_data.setup_reads.video_status()
        finally:
            # Entities added from here on read the station themselves.
            self.entry.runtime_data.setup_reads.close()

    async def async_unload(self) -> bool:
        """Unload platforms and runtime callbacks for the entry."""

        runtime_data = self.entry.runtime_data
        unload_ok = await self.hass.config_entries.async_unload_platforms(
            self.entry,
            runtime_data.loaded_platforms,
        )
        if unload_ok:
            from .snapshots import async_shutdown_snapshots

            try:
                await async_shutdown_snapshots(self.hass, self.entry.entry_id)
            finally:
                cleanup_entry_runtime_resources(self.hass, self.entry, runtime_data)
                await async_release_unread_claim(self.entry, runtime_data)
        return unload_ok

    def _build_agent_api(self, *, host: str | None = None) -> C300XAgentApi:
        """Build the device-agent API client for this entry."""

        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        agent_host = host or str(_entry_config_value(self.entry, CONF_AGENT_HOST, "")).strip()
        base_url = build_agent_base_url(
            agent_host,
            int(_entry_config_value(self.entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT)),
        )
        return C300XAgentApi(
            async_get_clientsession(self.hass),
            base_url,
            str(_entry_config_value(self.entry, CONF_AGENT_TOKEN, "")),
            str(_entry_config_value(self.entry, CONF_MAINTENANCE_TOKEN, "")),
        )

    def _required_config_present(self) -> bool:
        """Return whether the migrated entry contains all setup secrets."""

        required = (
            CONF_AGENT_HOST,
            CONF_WEBHOOK_ID,
            CONF_SHARED_SECRET,
            CONF_EVENT_WEBHOOK_ID,
            CONF_EVENT_WEBHOOK_TOKEN,
        )
        missing_required = tuple(
            key for key in required if not _entry_config_value(self.entry, key)
        )
        if not missing_required:
            return True

        _LOGGER.error(
            "C300X config entry is missing required setup field(s): %s",
            ", ".join(missing_required),
        )
        return False

    def _store_runtime_data(self) -> None:
        """Attach runtime data to the entry and domain registry."""

        self.platforms = _entry_platforms(self.entry, self.capabilities)
        self.entry.runtime_data = BticinoC300XRuntimeData(
            api=self._api(),
            event_state=self.event_state,
            connection_state=self.connection_state,
            capabilities=self.capabilities,
            agent_info=self.setup_data,
            loaded_platforms=self.platforms,
            agent_update_state=self.agent_update_state,
            legacy_registry_proof=getattr(self, "_legacy_registry_proof", None),
            speaker_queue=(
                SpeakerQueue(
                    self.hass, self._api(), mic=assist_satellite_supported(self.capabilities),
                ) if SPEAKER_PLATFORM in self.platforms else None
            ),
            resources=C300XRuntimeResources(
                unregister_webhook=self._unregister_webhook(),
                unregister_event_webhook=self._unregister_event_webhook(),
                unregister_event_registration=self.unregister_event_registration,
                on_runtime_registration_created=self.on_runtime_registration_created,
                unregister_display_bridge_updates=None,
            ),
        )
        self.hass.data.setdefault(DOMAIN, {}).setdefault(DATA_RUNTIME_ENTRIES, {})[
            self.entry.entry_id
        ] = self.entry.runtime_data
        self._setup_runtime_data = self.entry.runtime_data

    def _api(self) -> C300XAgentApi:
        """Return the initialized API client."""

        if self.api is None:
            raise RuntimeError("C300X runtime API is not initialized")
        return self.api

    def _unregister_webhook(self) -> Callable[[], None]:
        """Return the registered main-webhook unsubscriber."""

        if self.unregister_webhook is None:
            raise RuntimeError("C300X runtime webhook is not registered")
        return self.unregister_webhook

    def _unregister_event_webhook(self) -> Callable[[], None]:
        """Return the registered event-webhook unsubscriber."""

        if self.unregister_event_webhook is None:
            raise RuntimeError("C300X runtime event webhook is not registered")
        return self.unregister_event_webhook


def _entry_update_listener(
    entry: BticinoC300XConfigEntry,
) -> Callable[[HomeAssistant, BticinoC300XConfigEntry], Coroutine[Any, Any, None]]:
    """Do not reload for the bookkeeping markers the integration writes itself.

    The recovery markers of an active update, and the record that the media
    user was set up, and the handled-marker of the Lovelace card hint, change
    no setting. Reloading for the last two ran the setup a second time, the
    card hint one when the repair card was merely opened or dismissed.
    """

    def settings(current: BticinoC300XConfigEntry) -> tuple[dict[str, Any], dict[str, Any]]:
        data = {
            key: value for key, value in current.data.items()
            if key not in LISTENER_IGNORED_DATA_KEYS
        }
        # The speech settings are read when a notification is spoken, and the
        # two settings the station may change itself with every page it loads.
        # A reload for those would drop the display registration the station
        # is using to change them.
        options = {
            key: value for key, value in current.options.items()
            if key not in SPEECH_OPTION_KEYS and key not in DISPLAY_SETTING_KEYS
            and key not in AI_OPTION_KEYS and key not in PANEL_OPTION_KEYS
        }
        # The Speech and AI settings are read when an image is described; only the
        # description sensor comes and goes with the choice of an entity.
        options[CONF_AI_TASK_ENTITY] = visitor_ai_configured(current)
        return data, options

    previous = settings(entry)
    previous_display = display_settings(entry)
    previous_panel = wanted(entry)

    async def listener(hass: HomeAssistant, updated: BticinoC300XConfigEntry) -> None:
        nonlocal previous, previous_display, previous_panel
        current = settings(updated)
        current_display = display_settings(updated)
        display_changed = current_display != previous_display
        previous_display = current_display
        current_panel = wanted(updated)
        switch_changed = current_panel != previous_panel
        previous_panel = current_panel
        if current == previous:
            # A reload already synchronizes the switch at startup.
            panel = getattr(getattr(updated, "runtime_data", None), "smart_home", None)
            if switch_changed and panel is not None:
                panel.sync()
            if panel is not None:
                # An open panel ends itself when its options changed.
                panel.refresh(None)
            if display_changed:
                await _async_refresh_display_after_setting(updated)
            return
        previous = current
        # A changed home page layout reaches the device with the Display
        # setting the dashboard step marks: the start after this reload.
        await _async_update_listener(hass, updated)

    return listener


async def _async_refresh_display_after_setting(entry: BticinoC300XConfigEntry) -> None:
    """Let an open display page read a changed display setting, without a reload."""

    api = getattr(getattr(entry, "runtime_data", None), "api", None)
    if api is None:
        return
    try:
        await runtime_display.async_notify_display_configuration(entry, api)
    except C300XAgentApiError as err:
        _LOGGER.debug("C300X display was not told about a changed display setting: %s", compact_error_text(err))


async def _async_update_listener(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Reload when options change."""

    await hass.config_entries.async_reload(entry.entry_id)


def _async_remove_stale_gui_dependent_entities(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Remove stale HA entities for C300X GUI functions that are currently gated."""

    if not station_id_known(entry):
        # Without the station id no entity is built; the reload after the
        # identity migration runs this again.
        return
    # Only when the Display integration is off, by the same predicate the
    # button and notification platforms use to create them.
    if entry_device_ui_enabled(entry):
        return

    _async_remove_registered_entities(hass, entry, _GUI_DEPENDENT_ENTITY_KEYS)


def _async_remove_unconfigured_ai_entities(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Remove the description sensor once no AI Task entity is chosen any more."""

    if station_id_known(entry) and not visitor_ai_configured(entry):
        _async_remove_registered_entities(hass, entry, (("sensor", "visitor_description"),))


# Exact former station keys, independent of today's model and capabilities.
_REPLACED_ENTITY_KEYS = (
    ("switch", "legacy_mqtt_bridge"),
    ("switch", "legacy_tcpdump2mqtt_bridge"),
    ("sensor", "device_load"),
    ("sensor", "wifi_link_rate"),
    ("sensor", "agent_diagnostics"),
    ("switch", "maintenance_ssh"),
    ("switch", "maintenance_no_auth"),
    ("switch", "maintenance_no_auth_access"),
    ("switch", "maintenance_mdns_discovery"),
    ("switch", "gui_function_patch"),
    ("switch", "firewall_patch"),
    ("switch", "ipv6_firewall_patch"),
    ("switch", "homeassistant_media_user_setup"),
    ("button", "remove_agent"),
    ("button", "stop_doorbell_video"),
)


def _async_remove_replaced_entities(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Remove the entities another one took over, so none stays unprovided."""

    if station_id_known(entry):
        _async_remove_registered_entities(hass, entry, _REPLACED_ENTITY_KEYS)


def _async_remove_registered_entities(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    keys: tuple[tuple[str, str], ...],
) -> None:
    import homeassistant.helpers.entity_registry as er

    # Local like the registry import: pulling the entity layer in at
    # module scope changes when Home Assistant's entity module is first
    # imported, which is load-order sensitive.
    from .entity import entry_entity_unique_id

    registry = er.async_get(hass)
    states = getattr(hass, "states", None)
    for platform, key in keys:
        entity_id = registry.async_get_entity_id(
            platform,
            DOMAIN,
            entry_entity_unique_id(entry, key),
        )
        if entity_id is None:
            continue
        registered = registry.async_get(entity_id)
        if registered is None or registered.config_entry_id != entry.entry_id:
            continue
        registry.async_remove(entity_id)
        if states is not None and hasattr(states, "async_remove"):
            states.async_remove(entity_id)


def _entry_platforms(
    entry: BticinoC300XConfigEntry,
    capabilities: dict[str, Any] | None,
) -> tuple[str, ...]:
    """Return platforms enabled for this config entry."""

    platforms: tuple[str, ...] = BASE_PLATFORMS
    if entry_device_ui_enabled(entry):
        platforms = (*platforms, "notify")
    if entry_video_enabled(entry) and capability_is_supported(
        capabilities or {},
        "doorbell_video",
    ):
        platforms = (*platforms, CAMERA_PLATFORM)
    # The speaker needs sound tools on the device that an older agent does not use.
    if capability_is_supported(capabilities or {}, "announcements"):
        platforms = (*platforms, SPEAKER_PLATFORM)
    if assist_satellite_supported(capabilities):
        platforms = (*platforms, ASSIST_PLATFORM)
    return platforms


def _offline_setup_data(err: Exception) -> dict[str, Any]:
    """Return minimal agent metadata for a non-blocking offline setup."""

    return {
        "version": None,
        "implementation": None,
        "api_version": None,
        "model": None,
        "display_kind": None,
        "camera": None,
        "model_check": None,
        "board": None,
        "article": None,
        "firmware": None,
        "capabilities": {},
        "offline_error": compact_error_text(err),
    }


def cleanup_entry_runtime_resources(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    runtime_data: BticinoC300XRuntimeData | None = None,
) -> None:
    """Release runtime-only resources after confirmed unload or removal."""

    runtime_data = runtime_data or getattr(entry, "runtime_data", None)
    errors: list[Exception] = []
    try:
        if runtime_data is not None:
            cache = getattr(runtime_data, "system_metrics_cache", None)
            speaker = getattr(runtime_data, "speaker_queue", None)
            cleanup = (
                cache.cancel if cache is not None else None,
                # The speaker belongs to the entry, not to one of the entities that play on it.
                speaker.close if speaker is not None else None,
                runtime_data.connection_state.expire_unavailable,
                runtime_data.resources.close,
            )
            runtime_data.display_bridge_alarm_notify_pending = False
            runtime_data.display_bridge_notify_dirty = False
            runtime_data.connection_state.expire_unavailable = None
            for release in cleanup:
                if release is not None:
                    try:
                        release()
                    except Exception as err:
                        errors.append(err)
    finally:
        clear_entry_locks(entry.entry_id)
        hass.data.get(DOMAIN, {}).get(DATA_RUNTIME_ENTRIES, {}).pop(
            entry.entry_id,
            None,
        )
    if errors:
        raise ExceptionGroup("Failed to clean up C300X entry", errors)


def _async_start_setup_recovery(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    api: C300XAgentApi,
    connection_state: C300XConnectionState,
) -> Callable[[], None]:
    """Reload the entry once an agent that was offline during setup returns."""

    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from homeassistant.helpers.event import async_call_later

    stopped = False
    retry_cancel = None
    retry_delay_seconds = DEFAULT_RECONNECT_GRACE_SECONDS
    probe_task: asyncio.Task[Any] | None = None

    async def _retry(now: Any = None) -> None:
        nonlocal retry_cancel, retry_delay_seconds, probe_task, stopped
        if stopped or probe_task is not None:
            return
        retry_cancel = None
        probe_task = asyncio.current_task()
        try:
            await api.async_validate_setup()
        except C300XAgentApiAuthError as err:
            if not stopped:
                stopped = True
                async_request_reauth(hass, entry, connection_state, err)
                async_dispatcher_send(hass, SIGNAL_CONNECTION_STATE_CHANGED, entry.entry_id)
            return
        except C300XAgentApiError as err:
            if stopped:
                return
            connection_state.mark_reconnecting(
                type(err).__name__,
                retry_delay_seconds,
                compact_error_text(err),
            )
            connection_state.mark_unavailable()
            async_dispatcher_send(
                hass,
                SIGNAL_CONNECTION_STATE_CHANGED,
                entry.entry_id,
            )
            retry_cancel = async_call_later(hass, retry_delay_seconds, _retry)
            retry_delay_seconds = min(300, retry_delay_seconds * 2)
            return
        finally:
            # A successful reload unloads this entry; it must not cancel itself.
            probe_task = None
        if not stopped:
            await hass.config_entries.async_reload(entry.entry_id)

    retry_cancel = async_call_later(hass, retry_delay_seconds, _retry)

    def _cancel() -> None:
        nonlocal stopped, retry_cancel
        stopped = True
        if retry_cancel is not None:
            retry_cancel()
            retry_cancel = None
        if probe_task is not None:
            probe_task.cancel()

    return _cancel


async def _async_refresh_self_test(entry: BticinoC300XConfigEntry) -> None:
    """Refresh the read-only device-agent architecture self-test."""

    try:
        entry.runtime_data.self_test_status = await entry.runtime_data.api.async_self_test()
        entry.runtime_data.self_test_status_updated_at = datetime.now(UTC)
    except C300XAgentApiError as err:
        _LOGGER.warning(
            "C300X device-agent self-test failed: %s",
            compact_error_text(err),
        )
