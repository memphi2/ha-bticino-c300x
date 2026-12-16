"""Config-entry runtime lifecycle for BTicino C300X."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed

from .activation_address import (
    stair_light_where_from_entry_values,
    user_stair_light_where,
)
from .api import (
    C300XAgentApi,
    C300XAgentApiAuthError,
    C300XAgentApiError,
    C300XAgentApiUnsupportedError,
    build_agent_base_url,
    display_bridge_callback_fingerprint,
)
from .api_errors import C300XDisplayBridgeNotRegisteredError
from .assist_support import ASSIST_PLATFORM, assist_satellite_supported
from .c100x_display_activation import async_follow_c100x_display_if_open
from .capabilities import (
    capability_is_supported,
    entry_device_ui_enabled,
    maintenance_action_is_advertised,
)
from .const import (
    AI_OPTION_KEYS,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_AGENT_UPDATE_PAYLOAD_PENDING,
    CONF_AGENT_UPDATE_QML_PENDING,
    CONF_AI_TASK_ENTITY,
    CONF_ALARM_ENTITY_ID,
    CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_ACTIVATIONS,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_EVENT_WEBHOOK_ID,
    CONF_EVENT_WEBHOOK_TOKEN,
    CONF_FRONTEND_CARD_SETUP_DISMISSED,
    CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION,
    CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED,
    CONF_INSTALL_PCMU_PENDING,
    CONF_MAINTENANCE_TOKEN,
    CONF_OUTDOOR_UNITS,
    CONF_SHARED_SECRET,
    CONF_STATION_ID,
    CONF_VIDEO_ENABLED,
    CONF_WEBHOOK_ID,
    DATA_RUNTIME_ENTRIES,
    DEFAULT_AGENT_PORT,
    DEFAULT_DASHBOARD_DYNAMIC_HOMEPAGE,
    DEFAULT_RECONNECT_GRACE_SECONDS,
    DEVICE_ACTIVATION_MODE_AUTO,
    DOMAIN,
    SIGNAL_CONNECTION_STATE_CHANGED,
    SPEECH_OPTION_KEYS,
)
from .dashboard_images import image_tile_base_url
from .data import (
    BticinoC300XRuntimeData,
    C300XConnectionState,
    C300XEventState,
    C300XRuntimeResources,
)
from .device_activations import (
    activation_items_match,
    desired_activation_items,
)
from .device_profile import STATION_MODEL, remember_station_model
from .device_user import (
    device_user_bootstrap_needed,
    device_user_bootstrap_satisfied,
    routing_reboot_required,
)
from .display_patch_sync import async_settle_display_setting, display_setting_pending
from .display_settings import DISPLAY_SETTING_KEYS, display_settings
from .display_support import (
    entry_display_supported,
    entry_is_c100x,
    remember_display_support,
    setup_is_c100x,
)
from .display_unread import async_release_unread_claim, async_send_unread_event
from .entry_config import entry_config_value as _entry_config_value
from .entry_config import visitor_ai_configured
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
from .runtime_auth import async_request_reauth
from .smartphone_ring_ha import (
    async_ensure_entry_user,
    manages_media_user,
    requested_ring_route,
    ring_route_mismatch,
    store_device_user_status,
)
from .speaker_queue import SpeakerQueue
from .stair_light import async_refresh_stair_light_capability

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

    from homeassistant.core import HomeAssistant

    from .agent_update import AgentUpdateState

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
# Pauses between the questions while the station's services still start.
_PENDING_ROUTING_RETRY_SECONDS = (10, 20, 30, 60, 60, 120)
_GUI_DEPENDENT_ENTITY_KEYS = (
    ("button", "delete_latest_video_message"),
    ("button", "delete_latest_text_memo"),
    ("button", "delete_latest_voice_memo"),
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
        from .repair_issues import async_sync_entry_repair_issues
        from .services import async_setup_services
        from .snapshots import async_setup_snapshots

        async_sync_entry_repair_issues(self.hass, self.entry)
        self.entry.async_on_unload(
            self.entry.add_update_listener(_entry_update_listener(self.entry))
        )
        await async_setup_snapshots(self.hass, self.entry)
        await async_setup_message_transcripts(self.hass, self.entry)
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
        await self.async_sync_activation_state()
        await self.async_sync_calls()
        if station_id_known(self.entry):
            await self.async_forward_platforms()
        else:
            self._wait_for_identity()
        self.async_schedule_startup_sync()
        return True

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
        from .capabilities import gate_capabilities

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
            capabilities = self.setup_data.get("capabilities", {})
            if not isinstance(capabilities, dict):
                capabilities = {}
            self.capabilities = gate_capabilities(
                capabilities,
                doorbell_video_enabled=_entry_video_enabled(self.entry),
                c100x=setup_is_c100x(self.setup_data),
            )
            remember_display_support(self.hass, self.entry, self.setup_data)
            remember_station_model(self.hass, self.entry, self.setup_data)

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
            _schedule_pending_routing_refresh(self.hass, self.entry, api)
            await self._async_refresh_display_registration(api)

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

    async def async_sync_device_state(self) -> None:
        """Synchronize startup-only runtime state with the device agent."""

        from .doorstation_audio import async_sync_doorstation_audio_level

        api = self._api()
        await self._async_refresh_display_registration(api, startup=True)
        if not self.connection_state.available:
            return
        # Before the slower steps, and it never raises: a failed later step
        # must not keep a lowered door level from the station.
        await async_sync_doorstation_audio_level(self.entry)
        await _async_sync_device_user(self.hass, self.entry)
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
                        await _async_track_display_updates(self.hass, self.entry)
                    )
            if not self.connection_state.available:
                if entry_device_ui_enabled(self.entry):
                    runtime.resources.display_bridge_registration_pending = True
                return
            await _async_configure_display_bridge(self.hass, self.entry, api)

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
        await _async_configure_device_activations(self.entry, self._api())

    async def async_sync_platform_gate_state(self) -> None:
        """Synchronize read-only state needed before platform entity creation."""

        if not self.connection_state.available:
            return
        self._platform_gate_state_loaded = (
            await _async_sync_device_ui_patch(self.entry)
        ) is not False

    def async_schedule_startup_sync(self) -> None:
        """Run slow startup-only agent synchronization after entity setup."""

        from homeassistant.helpers.dispatcher import async_dispatcher_send

        from .repair_issues import async_sync_entry_repair_issues

        runtime_data = self.entry.runtime_data
        task: asyncio.Task[None] | None = None

        async def _async_run_startup_sync() -> None:
            sync_repairs = False
            try:
                await self.async_sync_device_state()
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

    async def async_forward_platforms(self) -> None:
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
        data = dict(current.data)
        data.pop(CONF_AGENT_UPDATE_PAYLOAD_PENDING, None)
        data.pop(CONF_AGENT_UPDATE_QML_PENDING, None)
        data.pop(CONF_DISPLAY_FOLLOWUP_PENDING, None)
        data.pop(CONF_DISPLAY_SETTING_PENDING, None)
        data.pop(CONF_INSTALL_PCMU_PENDING, None)
        # A loaded entry reads the model from its agent; the kept one changes nothing.
        data.pop(STATION_MODEL, None)
        data.pop(CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED, None)
        data.pop(CONF_FRONTEND_CARD_SETUP_DISMISSED, None)
        data.pop(CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION, None)
        # Written by the integration from the station's own answers.
        data.pop(CONF_OUTDOOR_UNITS, None)
        data.pop(CONF_STATION_ID, None)
        # The speech settings are read when a notification is spoken, and the
        # two settings the station may change itself with every page it loads.
        # A reload for those would drop the display registration the station
        # is using to change them.
        options = {
            key: value for key, value in current.options.items()
            if key not in SPEECH_OPTION_KEYS and key not in DISPLAY_SETTING_KEYS
            and key not in AI_OPTION_KEYS
        }
        # The AI settings are read when an image is described; only the
        # description sensor comes and goes with the choice of an entity.
        options[CONF_AI_TASK_ENTITY] = visitor_ai_configured(current)
        return data, options

    previous = settings(entry)
    previous_display = display_settings(entry)

    async def listener(hass: HomeAssistant, updated: BticinoC300XConfigEntry) -> None:
        nonlocal previous, previous_display
        current = settings(updated)
        current_display = display_settings(updated)
        display_changed = current_display != previous_display
        previous_display = current_display
        if current == previous:
            if display_changed:
                await _async_refresh_display_after_setting(updated)
            return
        was_dynamic_homepage = _dynamic_homepage_setting(previous)
        previous = current
        # Before the reload: the re-apply needs the runtime data that the
        # reload replaces.
        await _async_reapply_display_patch_for_home_page(
            updated,
            was_dynamic_homepage=was_dynamic_homepage,
        )
        await _async_update_listener(hass, updated)

    return listener


async def _async_refresh_display_after_setting(entry: BticinoC300XConfigEntry) -> None:
    """Let an open display page read a changed display setting, without a reload."""

    api = getattr(getattr(entry, "runtime_data", None), "api", None)
    if api is None:
        return
    try:
        await _async_notify_display_configuration(entry, api)
    except C300XAgentApiError as err:
        _LOGGER.debug("C300X display was not told about a changed display setting: %s", compact_error_text(err))


def _dynamic_homepage_setting(settings: tuple[dict[str, Any], dict[str, Any]]) -> bool:
    """Read the home-page button mode the way the Display patch apply reads it.

    Mirrors entry_config_value: an option overrides setup data, and an absent
    key means the apply default in qml_patch, so "absent before and after"
    counts as unchanged.
    """

    data, options = settings
    if CONF_DASHBOARD_DYNAMIC_HOMEPAGE in options:
        return bool(options[CONF_DASHBOARD_DYNAMIC_HOMEPAGE])
    return bool(
        data.get(CONF_DASHBOARD_DYNAMIC_HOMEPAGE, DEFAULT_DASHBOARD_DYNAMIC_HOMEPAGE)
    )


async def _async_reapply_display_patch_for_home_page(
    entry: BticinoC300XConfigEntry,
    *,
    was_dynamic_homepage: bool,
) -> None:
    """Make a changed home-page button mode reach the device.

    The mode is baked into the HomePage.qml that the Display patch generates,
    and saving options only reloads the entry. Without this, the new mode would
    appear only after the Display-patch switch had been turned off and on,
    because Home Assistant never calls turn_on again on a switch that is
    already on, and there is no other apply action.

    The agent regenerates the page from the pristine backup and reloads the
    device GUI only when a file actually changed, so a save that leaves the
    mode alone costs one no-op apply and never restarts the GUI.
    """

    from .capabilities import qml_patch_status_is_active
    from .entry_config import entry_config_value
    from .qml_patch import async_apply_qml_patch_and_confirm

    if bool(
        entry_config_value(
            entry, CONF_DASHBOARD_DYNAMIC_HOMEPAGE, DEFAULT_DASHBOARD_DYNAMIC_HOMEPAGE
        )
    ) == was_dynamic_homepage:
        return
    runtime_data = getattr(entry, "runtime_data", None)
    if not qml_patch_status_is_active(
        getattr(runtime_data, "qml_patch_status", None)
    ):
        return
    try:
        await async_apply_qml_patch_and_confirm(entry)
    except C300XAgentApiError:
        # The entry still has to reload with the saved options; the Display
        # patch keeps reporting its real state and can be re-applied later.
        _LOGGER.warning(
            "Could not re-apply the Display patch for the changed home page "
            "button mode; the device keeps the previous pages until the "
            "Display patch is applied again"
        )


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
    if entry_is_c100x(entry):
        # Created while the agent of a C100X entry had not named its model yet.
        _async_remove_registered_entities(hass, entry, (("button", "reload_gui"),))
    # Only when the Display integration is off, by the same predicate the
    # button platform creates them with.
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
        registry.async_remove(entity_id)
        if states is not None and hasattr(states, "async_remove"):
            states.async_remove(entity_id)


def _entry_platforms(
    entry: BticinoC300XConfigEntry,
    capabilities: dict[str, Any] | None,
) -> tuple[str, ...]:
    """Return platforms enabled for this config entry."""

    platforms: tuple[str, ...] = BASE_PLATFORMS
    if _entry_video_enabled(entry) and capability_is_supported(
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


def _entry_video_enabled(entry: BticinoC300XConfigEntry) -> bool:
    """Return the effective HA video setting for this entry."""

    return bool(_entry_config_value(entry, CONF_VIDEO_ENABLED, False))


async def _async_sync_device_ui_patch(entry: BticinoC300XConfigEntry) -> bool:
    """Refresh Display patch status without mutating the device."""

    from .qml_patch import async_refresh_qml_patch_status

    capabilities = getattr(entry.runtime_data, "capabilities", {})
    diagnostics = entry.runtime_data.diagnostics.qml_patch_diagnostics
    try:
        if maintenance_action_is_advertised(capabilities, "qml_status"):
            diagnostics.mark_attempt(datetime.now(UTC))
            status = await async_refresh_qml_patch_status(entry)
            diagnostics.mark_success(datetime.now(UTC))
        else:
            status = {}
        entry.runtime_data.qml_patch_status = status
        return True
    except C300XAgentApiError as err:
        error = compact_error_text(err)
        diagnostics.mark_failure(error, datetime.now(UTC))
        _LOGGER.warning("C300X Display patch status sync failed: %s", error)
        return False


def _schedule_pending_routing_refresh(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, api: C300XAgentApi,
) -> None:
    """Recheck a pending reboot beside the registration; unloading ends it."""
    if routing_reboot_required(getattr(getattr(entry, "runtime_data", None), "device_user_status", None)):
        entry.async_create_background_task(
            hass, _async_refresh_pending_routing(hass, entry, api), "bticino_c300x pending routing",
        )


async def _async_refresh_pending_routing(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, api: C300XAgentApi,
) -> None:
    """Recheck a pending reboot on reconnect without applying the setup again.

    After a reboot the agent answers before the station's own services run and
    cannot tell their routing yet, so an open answer is asked for again.
    """
    from .repair_issues import async_sync_entry_repair_issues

    runtime = getattr(entry, "runtime_data", None)
    if runtime is None or getattr(runtime, "api", None) is not api:
        return
    before = getattr(runtime, "device_user_status", None)
    if not routing_reboot_required(before):
        return
    for delay in (*_PENDING_ROUTING_RETRY_SECONDS, None):
        try:
            status = await api.async_device_user_status()
        except C300XAgentApiError:
            status = {}
        if (
            getattr(entry, "runtime_data", None) is not runtime
            or getattr(runtime, "device_user_status", None) is not before
        ):
            return
        if status.get("root_writable") is not None and status.get("device_routing_current") is not None:
            store_device_user_status(hass, entry, status)
            async_sync_entry_repair_issues(hass, entry)
            return
        if delay is not None:
            await asyncio.sleep(delay)


async def _async_sync_device_user(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Reconcile the media user and optional ring recipient once per entry setup."""

    desired = requested_ring_route(entry)
    if not _entry_video_enabled(entry) and desired is None:
        return
    capabilities = getattr(entry.runtime_data, "capabilities", {})
    if not capability_is_supported(capabilities, "device_user"):
        if desired is True:
            entry.runtime_data.device_user_status = {"available": False}
        return
    status = None
    try:
        status = await entry.runtime_data.api.async_device_user_status()
        entry.runtime_data.device_user_status = status
        entry.runtime_data.device_user_status_updated_at = datetime.now(UTC)
        manage = manages_media_user(entry)
        if (manage and device_user_bootstrap_needed(status)) or ring_route_mismatch(entry, status):
            status = await async_ensure_entry_user(hass, entry, status=status, cleanup_only=not manage)
            entry.runtime_data.device_user_status = status
        if _entry_video_enabled(entry) and device_user_bootstrap_satisfied(status):
            _mark_homeassistant_media_user_bootstrapped(hass, entry)
    except C300XAgentApiError as err:
        if status is None and desired is not None:
            entry.runtime_data.device_user_status = {"available": False}
        _LOGGER.warning(
            "C300X device-user status sync failed: %s",
            compact_error_text(err),
        )


def _mark_homeassistant_media_user_bootstrapped(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Record that the media-user setup has been completed successfully once.

    No longer a latch against further writes -- it is kept as reported state so
    diagnostics can tell "never set up" apart from "set up and later lost".
    """

    if _entry_config_value(entry, CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED, False):
        return
    data = dict(entry.data)
    data[CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED] = True
    hass.config_entries.async_update_entry(entry, data=data)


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


async def _async_configure_device_activations(
    entry: BticinoC300XConfigEntry,
    api: C300XAgentApi,
) -> None:
    """Synchronize configured C300X activation discovery with the native agent."""

    enabled, auto_discover, items = _entry_activation_config(entry)
    stair_light_address = _entry_stair_light_address(entry)
    try:
        status = await api.async_auth_config_status()
        current_enabled = status.get("activations_enabled")
        current_auto_discover = status.get("activations_auto_discover")
        if current_enabled is None or current_auto_discover is None:
            return
        stair_light_matches = status.get("stair_light_default_address") == stair_light_address
        if (
            current_enabled is enabled
            and current_auto_discover is auto_discover
            and stair_light_matches
            and await _async_device_activation_items_match(api, items)
        ):
            return
        await api.async_configure_device_activations(
            enabled=enabled,
            auto_discover=auto_discover,
            items=items,
            stair_light_address=stair_light_address,
        )
        if not stair_light_matches:
            # The capabilities were read before this sync: read where the agent switches it now.
            await async_refresh_stair_light_capability(api, entry.runtime_data.capabilities)
    except C300XAgentApiUnsupportedError:
        _LOGGER.debug("C300X device agent does not support activation configuration")
    except C300XAgentApiError as err:
        _LOGGER.warning(
            "C300X activation configuration sync failed: %s",
            compact_error_text(err),
        )


async def _async_device_activation_items_match(
    api: C300XAgentApi,
    desired_items: list[dict[str, Any]],
) -> bool:
    """Return true when the agent already reports the desired configured items."""

    try:
        activations = await api.async_activations()
    except C300XAgentApiError:
        return False
    items = activations.get("items")
    if not isinstance(items, list):
        return False
    configured_items = [
        item
        for item in items
        if isinstance(item, dict) and item.get("source") == "config"
    ]
    return activation_items_match(desired_items, configured_items)


def _entry_stair_light_address(entry: BticinoC300XConfigEntry) -> str:
    """The agent's stair light address: Manual's, else "" for the station's own."""

    return user_stair_light_where(
        _entry_config_value(entry, CONF_DEVICE_ACTIVATION_MODE, ""),
        _entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, ""),
        _entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, ""),
    ) or ""


def _entry_activation_config(
    entry: BticinoC300XConfigEntry,
) -> tuple[bool, bool, list[dict[str, Any]]]:
    """Return the desired native-agent activation configuration.

    The station's own items are always read: Manual only sets the stair
    light's address.
    """

    mode = str(
        _entry_config_value(
            entry,
            CONF_DEVICE_ACTIVATION_MODE,
            DEVICE_ACTIVATION_MODE_AUTO,
        )
    ).strip()
    p_value = _entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, "")
    n_value = _entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, "")
    address = stair_light_where_from_entry_values(p_value, n_value)
    items = desired_activation_items(
        mode=mode,
        stair_light_address=address,
        device_activations=_entry_config_value(entry, CONF_DEVICE_ACTIVATIONS, []),
    )
    return True, True, items


async def _async_configure_display_bridge(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    api: C300XAgentApi,
) -> None:
    """Register the HA display-bridge webhook with the running device agent."""

    from .callback_url import (
        NoLocalCallbackAddressError,
        async_generate_agent_callback_url,
    )

    runtime_data = entry.runtime_data
    resources = getattr(runtime_data, "resources", None)

    if not entry_display_supported(entry):
        if resources is not None:
            resources.display_bridge_registration_pending = False
        return

    def check_active() -> None:
        if (
            getattr(entry, "runtime_data", None) is not runtime_data
            or getattr(resources, "closed", False)
        ):
            raise asyncio.CancelledError

    check_active()
    enabled = entry_device_ui_enabled(entry)
    if resources is not None:
        resources.display_bridge_registration_pending = True
    try:
        webhook_url = (
            await async_generate_agent_callback_url(
                hass,
                entry,
                entry.data[CONF_WEBHOOK_ID],
            )
            if enabled
            else ""
        )
    except NoLocalCallbackAddressError as err:
        # The event registration raises the Repairs issue and registers the
        # bridge once an address exists; the startup steps after this go on.
        check_active()
        runtime_data.diagnostics.display_bridge_diagnostics.mark_failure(
            compact_error_text(err), datetime.now(UTC)
        )
        return
    shared_secret = entry.data.get(CONF_SHARED_SECRET, "") if enabled else ""
    check_active()
    runtime_data.display_image_base_url = image_tile_base_url(webhook_url)
    diagnostics = runtime_data.diagnostics.display_bridge_diagnostics
    if enabled:
        diagnostics.mark_callback_attempt(webhook_url, datetime.now(UTC))
    else:
        diagnostics.callback_scheme = None
        diagnostics.callback_host_type = None
        diagnostics.mark_attempt(datetime.now(UTC))
    try:
        status = await api.async_display_bridge_status()
        check_active()
        configured = bool(status.get("configured"))
        if enabled:
            expected_hash = display_bridge_callback_fingerprint(
                True,
                webhook_url,
                shared_secret,
            )
            if configured and status.get("callback_hash") == expected_hash:
                if resources is not None:
                    resources.display_bridge_registration_pending = False
                diagnostics.mark_success(datetime.now(UTC))
                await _async_notify_display_configuration(entry, api)
                return
        elif not configured:
            if resources is not None:
                resources.display_bridge_registration_pending = False
            diagnostics.mark_success(datetime.now(UTC))
            return
        await api.async_configure_display_bridge(
            enabled=enabled,
            webhook_url=webhook_url,
            shared_secret=shared_secret,
        )
        check_active()
        if resources is not None:
            resources.display_bridge_registration_pending = False
        diagnostics.mark_success(datetime.now(UTC))
        if enabled:
            await _async_notify_display_configuration(entry, api)
    except C300XAgentApiError as err:
        check_active()
        if resources is not None:
            from .events import async_notify_runtime_registration_failed

            resources.display_bridge_registration_pending = True
            async_notify_runtime_registration_failed(hass, entry)
        error = compact_error_text(err)
        diagnostics.mark_failure(error, datetime.now(UTC))
        if enabled:
            _LOGGER.warning("C300X display bridge registration failed: %s", error)


async def _async_notify_display_configuration(
    entry: BticinoC300XConfigEntry, api: C300XAgentApi,
) -> None:
    """Refresh visible pages once after setup/options reload, even with the same URL."""
    await async_send_unread_event(entry, entry.runtime_data, api, "display_bridge.state")


async def _async_track_display_updates(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> Any:
    """Track everything that changes the display pages, the energy page included."""

    unsubscribe = _async_track_display_bridge_updates(hass, entry)
    if unsubscribe is None:
        return None
    from .dashboard_energy_updates import async_track_energy_page_updates

    try:
        stop_energy = await async_track_energy_page_updates(
            hass, entry, lambda: _async_schedule_display_bridge_notify(hass, entry),
        )
    except BaseException:
        # The caller never gets the unsubscribe when this is cancelled by an
        # unload or fails, so the listeners registered above end here.
        unsubscribe()
        raise
    if stop_energy is None:
        return unsubscribe

    def _unsub_all() -> None:
        unsubscribe()
        stop_energy()

    return _unsub_all


def _async_track_display_bridge_updates(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> Any:
    """Wake visible display pages for selected HA state changes, without polling."""

    alarm_entity_id = _entry_config_value(entry, CONF_ALARM_ENTITY_ID, "")
    if not entry_device_ui_enabled(entry):
        return None

    from homeassistant.core import callback
    from homeassistant.helpers.dispatcher import async_dispatcher_connect

    from .dashboard import _dashboard_state_entity_id
    from .dashboard_agenda import async_setup_agenda_updates
    from .dashboard_config import (
        _DASHBOARD_DEFAULT_PAGE,
        configured_actions,
        configured_alarm_page_entity_id,
        configured_dashboard_entities,
        configured_dashboard_entity_display_overrides,
        configured_status_page_enabled,
        configured_weather_entity_id,
    )
    from .dashboard_leave_home import leave_home_entity_ids
    from .dashboard_situations import situations_entity_ids
    from .dashboard_updates import dashboard_state_event_changes_display

    status_enabled = configured_status_page_enabled(entry)
    overrides = configured_dashboard_entity_display_overrides(entry)
    selected_entity_ids = {
        entity_id for entity_id in configured_dashboard_entities(entry)
        if status_enabled or overrides.get(entity_id, {}).get("page") != _DASHBOARD_DEFAULT_PAGE
    }
    selected_entity_ids.update(leave_home_entity_ids(entry))
    selected_entity_ids.update(situations_entity_ids(entry))
    projected_entity_ids = selected_entity_ids.copy()
    alarm_page_entity_id = configured_alarm_page_entity_id(entry)
    if alarm_page_entity_id:
        projected_entity_ids.add(alarm_page_entity_id)
    weather_entity_id = configured_weather_entity_id(entry) if status_enabled else None
    unfiltered_entity_ids = {str(alarm_entity_id), weather_entity_id}
    # Add each visible use independently: a hidden tile may share its source
    # with an action on another page or the Alarmo quick entity.
    for entity_id in (alarm_page_entity_id, weather_entity_id):
        if entity_id:
            selected_entity_ids.add(entity_id)
    for action in configured_actions(entry).values():
        if not status_enabled and action.get("dashboard", {}).get("page") == _DASHBOARD_DEFAULT_PAGE:
            continue
        entity_id = _dashboard_state_entity_id(action, action.get("dashboard", {}))
        if entity_id:
            selected_entity_ids.add(entity_id)
            unfiltered_entity_ids.add(entity_id)
    alarm_only_entity_ids = set(_alarmo_sensor_entity_ids(hass))
    alarm_sensor_entity_ids = selected_entity_ids | alarm_only_entity_ids

    def _refresh_alarm_sensor_entity_ids() -> None:
        alarm_only_entity_ids.clear()
        alarm_only_entity_ids.update(_alarmo_sensor_entity_ids(hass))
        alarm_sensor_entity_ids.clear()
        alarm_sensor_entity_ids.update(selected_entity_ids)
        alarm_sensor_entity_ids.update(alarm_only_entity_ids)

    @callback
    def _handle_alarm_state_change(event: Any) -> None:
        if not _display_bridge_alarm_state_event_relevant(
            str(alarm_entity_id),
            alarm_sensor_entity_ids,
            event,
        ):
            return
        entity_id = event.data["entity_id"]
        if (
            entity_id in projected_entity_ids
            and entity_id not in unfiltered_entity_ids
            and entity_id not in alarm_only_entity_ids
            and not dashboard_state_event_changes_display(hass, entry, event.data)
        ):
            return
        _async_schedule_display_bridge_notify(hass, entry)

    @callback
    def _handle_alarmo_event(*_args: Any) -> None:
        _refresh_alarm_sensor_entity_ids()
        _async_schedule_display_bridge_notify(hass, entry)

    bus = getattr(hass, "bus", None)
    async_listen = getattr(bus, "async_listen", None)
    if not callable(async_listen):
        return None

    unsubscribers = [async_listen("state_changed", _handle_alarm_state_change)]
    unsubscribers.append(
        async_dispatcher_connect(
            hass,
            "alarmo_event",
            _handle_alarmo_event,
        )
    )
    stop_agenda = async_setup_agenda_updates(
        hass, entry, lambda: _async_schedule_display_bridge_notify(hass, entry),
    )
    if stop_agenda is not None:
        unsubscribers.append(stop_agenda)

    def _unsub_all() -> None:
        for unsubscribe in unsubscribers:
            unsubscribe()

    return _unsub_all


def _display_bridge_alarm_state_event_relevant(
    alarm_entity_id: str,
    alarm_sensor_entity_ids: set[str],
    event: Any,
) -> bool:
    """Return whether a HA state change can affect the display alarm page."""

    data = getattr(event, "data", None)
    if not isinstance(data, dict):
        return False
    changed_entity_id = data.get("entity_id")
    if not isinstance(changed_entity_id, str) or not changed_entity_id:
        return False
    if changed_entity_id == alarm_entity_id:
        return True
    return changed_entity_id in alarm_sensor_entity_ids


def _alarmo_sensor_entity_ids(hass: HomeAssistant) -> tuple[str, ...]:
    """Return Alarmo sensor entity ids relevant for live display refreshes."""

    alarmo_data = _alarmo_runtime_data(hass)
    if not isinstance(alarmo_data, dict):
        return ()

    entity_ids: set[str] = set()
    sensor_handler = alarmo_data.get("sensor_handler")
    sensor_config = getattr(sensor_handler, "_config", None)
    if isinstance(sensor_config, dict):
        entity_ids.update(
            str(entity_id)
            for entity_id in sensor_config
            if isinstance(entity_id, str) and "." in entity_id
        )

    for alarmo_entity in _alarmo_display_entities(alarmo_data):
        for open_sensors_name in ("open_sensors", "_open_sensors"):
            open_sensors = getattr(alarmo_entity, open_sensors_name, None)
            if isinstance(open_sensors, dict):
                entity_ids.update(
                    str(entity_id)
                    for entity_id in open_sensors
                    if isinstance(entity_id, str) and "." in entity_id
                )
    return tuple(entity_ids)


def _alarmo_runtime_data(hass: HomeAssistant) -> Any:
    """Return Alarmo runtime data from Home Assistant."""

    hass_data = getattr(hass, "data", None)
    if not isinstance(hass_data, dict):
        return None
    return hass_data.get("alarmo")


def _alarmo_display_entities(alarmo_data: dict[str, Any]) -> tuple[Any, ...]:
    """Return Alarmo master and area entities known to the runtime."""

    entities: list[Any] = []
    master = alarmo_data.get("master")
    if master is not None:
        entities.append(master)
    areas = alarmo_data.get("areas")
    if isinstance(areas, dict):
        entities.extend(area for area in areas.values() if area is not None)
    return tuple(entities)


def _async_schedule_display_bridge_notify(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    *, notifications: bool = False,
) -> None:
    """Schedule one non-blocking display bridge wake-up."""

    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return
    connection_state = getattr(runtime_data, "connection_state", None)
    if connection_state is not None and not connection_state.available:
        if notifications:
            runtime_data.resources.display_bridge_registration_pending = True
        return
    if not notifications and getattr(runtime_data, "display_bridge_alarm_unheard", False):
        # No page of the station shows dashboard state. The page that opens
        # next reads it and by that request ends the pause.
        return
    runtime_data.display_bridge_notify_dirty = True
    if notifications:
        runtime_data.display_bridge_notify_messages = True
    if getattr(runtime_data, "display_bridge_alarm_notify_pending", False):
        return
    runtime_data.display_bridge_alarm_notify_pending = True
    hass.add_job(_async_notify_display_bridge_alarm_if_listening, hass, entry, runtime_data)


async def _async_notify_display_bridge_alarm_if_listening(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    runtime_data: BticinoC300XRuntimeData | None = None,
) -> None:
    """Advance the event revision, including between long-poll requests."""

    runtime_data = runtime_data or getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return

    def is_current_runtime() -> bool:
        return getattr(entry, "runtime_data", None) is runtime_data

    try:
        if not is_current_runtime():
            return
        while True:
            # Coalesce a state-event burst without dropping changes during delivery.
            await asyncio.sleep(0.05)
            if not is_current_runtime():
                return
            runtime_data.display_bridge_notify_dirty = False
            topic = "notifications" if getattr(runtime_data, "display_bridge_notify_messages", False) else "alarm"
            runtime_data.display_bridge_notify_messages = False
            try:
                if topic == "notifications":
                    await async_send_unread_event(entry, runtime_data, runtime_data.api, topic)
                else:
                    asked = getattr(runtime_data, "display_bridge_requests", 0)
                    answer = await runtime_data.api.async_notify_display_bridge_event(topic)
                    if (
                        isinstance(answer, dict)
                        and answer.get("listening") is False
                        and asked == getattr(runtime_data, "display_bridge_requests", 0)
                    ):
                        runtime_data.display_bridge_alarm_unheard = True
            except C300XAgentApiError as err:
                _LOGGER.debug("C300X display bridge event failed", exc_info=True)
                registration_lost = isinstance(err, C300XDisplayBridgeNotRegisteredError)
                if (
                    (registration_lost or topic == "notifications")
                    and is_current_runtime()
                    and not runtime_data.resources.closed
                ):
                    from .events import async_notify_runtime_registration_failed

                    runtime_data.resources.display_bridge_registration_pending = True
                    async_notify_runtime_registration_failed(
                        hass, entry, prompt=registration_lost,
                    )
            if not runtime_data.display_bridge_notify_dirty:
                break
    finally:
        runtime_data.display_bridge_alarm_notify_pending = False
        runtime_data.display_bridge_notify_dirty = False
