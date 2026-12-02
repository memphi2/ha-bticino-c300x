"""Switches for BTicino C300X."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any, cast

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .agent_diagnostics import async_refresh_agent_diagnostics
from .api import (
    C300XAgentApiError,
    C300XAgentApiUnsupportedError,
)
from .api_errors import C300XUnsupportedActiveRouteError
from .capabilities import (
    auth_config_supported,
    entry_device_ui_configured,
    entry_maintenance_action_is_advertised,
    ringer_mute_supported,
)
from .const import (
    CONF_AGENT_TOKEN,
    CONF_DEVICE_UI_ENABLED,
    CONF_MAINTENANCE_TOKEN,
    EVENT_AGENT_EVENT_RECEIVED,
    MEDIA_USER_SETUP_ENTITY_KEY,
    SIGNAL_AUTH_CONFIG_CHANGED,
    SIGNAL_MQTT_CHANGED,
    SIGNAL_QML_PATCH_CHANGED,
    SIGNAL_SETTING_STATE,
)
from .device_user import homeassistant_account_label
from .display_activation import display_activation_confirmed, display_unsupported
from .entity import (
    C300XEntity,
    entry_config_value,
    entry_video_enabled,
    supports_capability,
)
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .exceptions import home_assistant_error
from .qml_patch import (
    async_apply_qml_patch_and_confirm,
    async_refresh_qml_patch_status,
    async_restore_qml_patch_and_confirm,
)
from .snapshots import SIGNAL_SNAPSHOT_CHANGED, get_snapshots
from .switch_display import C300XTouchToneSwitch
from .switch_wifi import C300XWifiPowerSaveSwitch

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up C300X switches."""

    entities: list[SwitchEntity] = []
    if supports_capability(entry, "touch_tone"):
        entities.append(C300XTouchToneSwitch(entry))
    if supports_capability(entry, "wifi"):
        entities.append(C300XWifiPowerSaveSwitch(entry))
    if entry_video_enabled(entry) and supports_capability(entry, "doorbell_video"):
        entities.append(C300XSnapshotSwitch(entry))
    if ringer_mute_supported(entry.runtime_data.capabilities):
        entities.append(C300XRingerMuteSwitch(entry))
    if supports_capability(entry, "answering_machine"):
        entities.append(C300XAnsweringMachineSwitch(entry))
    if entry_video_enabled(entry) and supports_capability(entry, "device_user"):
        entities.append(C300XHomeAssistantMediaUserSetupSwitch(entry))
    entities.append(C300XNoAuthSwitch(entry))
    entities.append(C300XMaintenanceNoAuthSwitch(entry))
    entities.append(C300XMdnsDiscoverySwitch(entry))
    entities.append(C300XMaintenanceSshSwitch(entry))
    if not _agent_has_no_display_patch(entry):
        entities.append(C300XGuiFunctionPatchSwitch(entry))
    entities.append(C300XFirewallPatchSwitch(entry))
    if not _ipv6_firewall_hook_missing(entry):
        entities.append(C300XIpv6FirewallPatchSwitch(entry))
    entities.append(C300XNativeMqttBridgeSwitch(entry))
    entities.append(C300XLegacyMqttBridgeSwitch(entry))
    if entities:
        await _async_refresh_initial_states(entities)
        async_add_entities(entities)


@contextmanager
def _agent_action(message: str) -> Iterator[None]:
    """Report a failed agent call of a switch action as a Home Assistant error.

    The text is fixed: the client error names the agent address and goes into
    the cause, not into what the user sees.
    """

    try:
        yield
    except C300XAgentApiError as err:
        raise HomeAssistantError(message) from err


class C300XSnapshotSwitch(C300XEntity, SwitchEntity):
    """Control HA-side image storage without reloading or changing the device."""

    _attr_should_poll = False
    _attr_translation_key = "stream_snapshots"
    _attr_icon = "mdi:camera-burst"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "stream_snapshots")

    @property
    def available(self) -> bool:
        manager = get_snapshots(self.hass, self._entry.entry_id) if self.hass else None
        return manager is not None and not manager.closed

    @property
    def is_on(self) -> bool | None:
        manager = get_snapshots(self.hass, self._entry.entry_id) if self.hass else None
        return manager.enabled if manager else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why the last visitor image could not be taken; absent after a success.

        The frontend shows a null attribute as "Unknown", which a working
        capture is not. The codes are translated under ``state_attributes``.
        """

        manager = get_snapshots(self.hass, self._entry.entry_id) if self.hass else None
        cause = manager.capture.last_failure if manager else None
        return {"last_failure": cause} if cause else {}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_enabled(False)

    async def async_update(self) -> None:
        """State is already held by the HA manager; no device read is needed."""

    async def _set_enabled(self, enabled: bool) -> None:
        manager = get_snapshots(self.hass, self._entry.entry_id)
        if manager is None or manager.closed:
            raise HomeAssistantError("C300X image storage is unavailable")
        try:
            await manager.async_set_enabled(enabled)
        except OSError as err:
            raise HomeAssistantError("Could not save C300X image settings") from err
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, SIGNAL_SNAPSHOT_CHANGED, self._handle_snapshot_changed
        ))

    @callback
    def _handle_snapshot_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id:
            self.async_write_ha_state()


class C300XHomeAssistantMediaUserSetupSwitch(C300XEntity, SwitchEntity):
    """Apply or restore the full Home Assistant media-user setup."""

    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "homeassistant_media_user_setup"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, MEDIA_USER_SETUP_ENTITY_KEY)
        self._status: dict[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the complete Home Assistant media user is active."""

        if not self._status:
            return None
        return (
            self._status.get("homeassistant_user_present") is True
            and self._status.get("routes_consistent") is True
            and self._status.get("device_routing_applied") is True
            and (
                self._status.get("media_user_label_applied") is True
                # The label is written into the Display patch files. Without
                # a Display patch (an agent that offers none, or a display the
                # agent does not know) the media user is complete without it.
                or not entry_maintenance_action_is_advertised(self._entry, "qml_core_patch")
                or display_unsupported(_qml_patch_status(self._entry)) is not None
            )
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the non-sensitive setup status reported by the agent."""

        keys = (
            "homeassistant_user_present",
            "routes_consistent",
            "media_identity_available",
            "device_routing_state",
            "device_routing_backup_present",
            "device_routing_error",
            "media_user_label_state",
            "account_label",
            "error",
        )
        return {key: self._status.get(key) for key in keys if key in self._status}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Apply the complete Home Assistant media-user setup."""

        try:
            status = await self._entry.runtime_data.api.async_ensure_homeassistant_user(
                account_label=homeassistant_account_label(self.hass)
            )
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(
                "The installed C300X device agent does not support device-user setup"
            ) from err
        except C300XUnsupportedActiveRouteError as err:
            raise home_assistant_error(err.refusal, entry=self._entry) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X Home Assistant media user failed") from err
        await self._store_status(status)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Restore the routing/QML parts of the Home Assistant media-user setup."""

        try:
            status = await self._entry.runtime_data.api.async_restore_homeassistant_media_user_setup()
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(
                "The installed C300X device agent does not support device-user restore"
            ) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X Home Assistant media user restore failed") from err
        await self._store_status(status)

    async def async_update(self) -> None:
        """Refresh setup state through the agent read-only endpoint."""

        try:
            status = await self._entry.runtime_data.api.async_device_user_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        await self._store_status(status, write_state=False)

    async def _store_status(self, status: dict[str, Any], *, write_state: bool = True) -> None:
        self._status = status
        self._attr_available = True
        self._entry.runtime_data.device_user_status = status
        hass = getattr(self, "hass", None)
        if hass is None:
            return
        from .repair_issues import async_sync_entry_repair_issues

        async_sync_entry_repair_issues(hass, self._entry)
        await async_refresh_agent_diagnostics(hass, self._entry)
        if write_state:
            self.async_write_ha_state()


class C300XRingerMuteSwitch(C300XEntity, SwitchEntity):
    """Mute or unmute the C300X ringer."""

    _attr_should_poll = False
    _attr_translation_key = "ringer_mute"
    _refresh_on_reconnect = True

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "ringer_mute")
        self._muted: bool | None = None
        self._attr_available = True
        self._state_generation = 0

    @property
    def is_on(self) -> bool | None:
        """Return whether the ringer is muted."""

        return self._muted

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Mute the ringer."""

        await self._set_muted(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Unmute the ringer."""

        await self._set_muted(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh ringer mute state."""

        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_ringer_status()
        except C300XAgentApiError:
            if generation == self._state_generation:
                self._attr_available = False
            return
        if generation == self._state_generation:
            self._apply_status(status)

    async def _set_muted(self, muted: bool) -> None:
        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_set_ringer_muted(muted)
        except C300XAgentApiError as err:
            raise HomeAssistantError(f"C300X ringer mute update failed: {err}") from err
        if generation == self._state_generation:
            self._state_generation += 1
            self._apply_status(status)

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._muted = status.get("muted")
        self._attr_available = isinstance(self._muted, bool) and status.get("available") is not False

    async def async_added_to_hass(self) -> None:
        """Subscribe to push state updates."""

        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, SIGNAL_SETTING_STATE, self._handle_setting_state,
        ))
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_AGENT_EVENT_RECEIVED,
                self._handle_agent_event,
            )
        )

    @callback
    def _handle_agent_event(self, event: Any) -> None:
        event_type = agent_event_key(event.data)
        self._handle_setting_state(event.data.get("entry_id"), event_type, event.data.get("data", {}))

    @callback
    def _handle_setting_state(self, entry_id: str, event_type: str | None, data: Any) -> None:
        if entry_id != self._entry.entry_id or not isinstance(data, Mapping):
            return
        if event_type not in {"ringer_muted", "ringer_unmuted"}:
            return
        self._state_generation += 1
        self._muted = event_type == "ringer_muted"
        self._attr_available = data.get("available") is not False
        self.async_write_ha_state()


class C300XAnsweringMachineSwitch(C300XEntity, SwitchEntity):
    """Enable or disable the C300X answering machine."""

    _attr_should_poll = False
    _attr_translation_key = "answering_machine"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "answering_machine")
        self._enabled: bool | None = None
        self._greeting_message_enabled: bool | None = None
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the answering machine is enabled."""

        return self._enabled

    @property
    def extra_state_attributes(self) -> dict[str, bool | None]:
        """Return answering-machine status metadata."""

        return {"greeting_message_enabled": self._greeting_message_enabled}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the answering machine."""

        await self._set_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the answering machine."""

        await self._set_enabled(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh answering-machine state."""

        try:
            status = await self._entry.runtime_data.api.async_answering_machine_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        try:
            status = await self._entry.runtime_data.api.async_set_answering_machine_enabled(
                enabled
            )
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X answering machine update failed") from err
        self._apply_status(status)

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._enabled = status.get("enabled")
        self._greeting_message_enabled = status.get("greeting_message_enabled")
        self._attr_available = True


_SSH_STATUS_KEYS = ("running", "state", "manager", "listening", "factory_running")


class C300XMaintenanceSshSwitch(C300XEntity, SwitchEntity):
    """Start or stop SSH through the device-agent maintenance API.

    When another tool keeps SSH running on the station (its own dropbear or a
    watchdog), the switch shows SSH as on and refuses to change it.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "maintenance_ssh"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "maintenance_ssh")
        self._running: bool | None = None
        self._status: dict[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether SSH is running."""

        return self._running

    @property
    def available(self) -> bool:
        """Return true when the SSH maintenance action is advertised."""

        return super().available and entry_maintenance_action_is_advertised(
            self._entry,
            "ssh_start",
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how SSH runs and which tool keeps it running, if any."""

        return {
            "ssh_state": self._status.get("state"),
            "managed_by": self._status.get("manager"),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start SSH."""

        await self._set_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop SSH."""

        await self._set_enabled(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh SSH state through the maintenance API."""

        if not entry_maintenance_action_is_advertised(self._entry, "ssh_start"):
            return
        try:
            status = await self._entry.runtime_data.api.async_ssh_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        if self._status.get("state") == "managed_externally":
            # The other tool may be gone since the last read.
            await self.async_update()
            if self._status.get("state") == "managed_externally":
                raise self._managed_error()
        try:
            status = await self._entry.runtime_data.api.async_set_ssh_enabled(enabled)
        except C300XAgentApiError as err:
            if getattr(err, "agent_state", None) == "ssh_managed_externally":
                await self.async_update()
                raise self._managed_error() from err
            raise HomeAssistantError("C300X SSH update failed") from err
        self._apply_status(status)

    def _managed_error(self) -> HomeAssistantError:
        manager = self._status.get("manager") or "unknown"
        return home_assistant_error(
            "ssh_managed_externally", {"manager": str(manager)}, entry=self._entry
        )

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._running = status.get("running")
        self._status = {key: status.get(key) for key in _SSH_STATUS_KEYS}
        # Diagnostics report it without asking the station again.
        self._entry.runtime_data.ssh_status = self._status
        self._attr_available = True


def _agent_has_no_display_patch(entry: BticinoC300XConfigEntry) -> bool:
    """Whether an agent with maintenance says that it has no Display patch."""

    maintenance = getattr(entry.runtime_data, "capabilities", {}).get("maintenance")
    return (
        isinstance(maintenance, dict)
        and maintenance.get("supported") is True
        and maintenance.get("qml_patch") is False
    )


class C300XGuiFunctionPatchSwitch(C300XEntity, SwitchEntity):
    """Apply or restore the device Display patch."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False
    _attr_translation_key = "gui_function_patch"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "gui_function_patch")
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the Display patch is fully applied."""

        status = _qml_patch_status(self._entry)
        patched = status.get("patched")
        if not display_activation_confirmed(status, required=patched is not False):
            return None
        return patched if isinstance(patched, bool) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return read-only patch metadata."""

        status = _qml_patch_status(self._entry)
        return {
            "state": status.get("state"),
            "backup_available": status.get("backup_available"),
            "core_state": status.get("core_state"),
            "core_patched": status.get("core_patched"),
            "core_backup_available": status.get("core_backup_available"),
            "gui_running": status.get("gui_running"),
            **({"qt5_overlay": status["qt5_overlay"]} if status.get("qt5_overlay") is not None else {}),
            **({"qt5_unsupported": status["qt5_unsupported"]} if display_unsupported(status) else {}),
        }

    @property
    def available(self) -> bool:
        """Return true when all Display patch maintenance actions are advertised."""

        return super().available and _supports_maintenance_actions(
            self._entry,
            "qml_status",
            "qml_patch",
            "qml_restore",
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Apply the Display patch."""

        with _agent_action("C300X Display patch failed"):
            status = await async_apply_qml_patch_and_confirm(
                self._entry,
                self._dispatch_qml_patch_changed,
            )
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()
        self._follow_with_setting(status, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Restore the display files."""

        with _agent_action("C300X Display patch restore failed"):
            status = await async_restore_qml_patch_and_confirm(
                self._entry,
                self._dispatch_qml_patch_changed,
            )
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()
        self._follow_with_setting(status, False)

    def _follow_with_setting(self, status: dict[str, Any], patched: bool) -> None:
        """Save the Display setting the switch just carried out.

        Saving the settings applies the Display setting to the device, so a
        setting left the other way would undo the switch at the next save.
        """

        if (
            status.get("patched") is not patched
            or not display_activation_confirmed(status, required=patched)
            or entry_device_ui_configured(self._entry) is patched
        ):
            return
        options = {**self._entry.options, CONF_DEVICE_UI_ENABLED: patched}
        self.hass.config_entries.async_update_entry(self._entry, options=options)

    async def async_update(self) -> None:
        """Refresh Display patch state through the read-only status endpoint."""

        if not _supports_maintenance_actions(
            self._entry,
            "qml_status",
            "qml_patch",
            "qml_restore",
        ):
            return
        try:
            status = await async_refresh_qml_patch_status(self._entry)
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def async_added_to_hass(self) -> None:
        """Subscribe to Display patch state updates."""

        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_QML_PATCH_CHANGED,
                self._handle_qml_patch_changed,
            )
        )

    @callback
    def _handle_qml_patch_changed(self, entry_id: str) -> None:
        if entry_id != self._entry.entry_id:
            return
        self._apply_status(_qml_patch_status(self._entry))
        self.async_write_ha_state()

    def _dispatch_qml_patch_changed(self) -> None:
        hass = getattr(self, "hass", None)
        if hass is not None:
            async_dispatcher_send(hass, SIGNAL_QML_PATCH_CHANGED, self._entry.entry_id)

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._attr_available = bool(status.get("available", True))


class C300XFirewallPatchSwitch(C300XEntity, SwitchEntity):
    """Apply or restore the persistent IPv4 API firewall patch."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "firewall_patch"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "firewall_patch")
        self._status: Mapping[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the IPv4 firewall patch is fully applied."""

        patched = self._status.get("patched")
        return patched if isinstance(patched, bool) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return read-only IPv4 firewall patch metadata."""

        return {
            "state": self._status.get("state"),
            "family": self._status.get("family"),
            "exists": self._status.get("exists"),
            "backup_available": self._status.get("backup_available"),
            "api_port": self._status.get("api_port"),
            "rtsp_port": self._status.get("rtsp_port"),
            "talkback_rtp_port": self._status.get("talkback_rtp_port"),
            "media_ports_enabled": self._status.get("media_ports_enabled"),
            "changed_files": self._status.get("changed_files"),
        }

    @property
    def available(self) -> bool:
        """Return true when IPv4 firewall maintenance is configurable."""

        return super().available and _supports_firewall_switch(self._entry)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Apply the persistent IPv4 API firewall rule."""

        with _agent_action("C300X IPv4 firewall update failed"):
            await self._async_enable_maintenance_endpoint()
            status = await self._entry.runtime_data.api.async_apply_firewall()
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Restore the original IPv4 firewall script."""

        with _agent_action("C300X IPv4 firewall restore failed"):
            status = await self._entry.runtime_data.api.async_restore_firewall()
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh IPv4 firewall patch state through the read-only status endpoint."""

        if not _supports_firewall_switch(self._entry):
            return
        try:
            status = await self._entry.runtime_data.api.async_firewall_status()
        except C300XAgentApiUnsupportedError:
            if await self._async_configured_endpoint_disabled():
                self._apply_disabled_status()
                return
            self._attr_available = False
            return
        except C300XAgentApiError:
            if await self._async_configured_endpoint_disabled():
                self._apply_disabled_status()
                return
            self._attr_available = False
            return
        self._apply_status(status)

    async def _async_enable_maintenance_endpoint(self) -> None:
        """Enable IPv4 firewall maintenance before applying the explicit patch."""

        if not _supports_auth_config(self._entry):
            return
        status = await self._entry.runtime_data.api.async_set_firewall_enabled(True)
        _dispatch_auth_config_status(self, status)

    async def _async_configured_endpoint_disabled(self) -> bool:
        """Return true when config says the IPv4 firewall endpoint is disabled."""

        if not _supports_auth_config(self._entry):
            return False
        try:
            status = await self._entry.runtime_data.api.async_auth_config_status()
        except C300XAgentApiError:
            return False
        _dispatch_auth_config_status(self, status)
        return (
            status.get("firewall_enabled") is False
            or status.get("maintenance_enabled") is False
        )

    def _apply_disabled_status(self) -> None:
        self._apply_status(
            {
                "available": True,
                "family": "ipv4",
                "patched": False,
                "state": "disabled",
            }
        )

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        _apply_patch_switch_status(self, status)


class C300XIpv6FirewallPatchSwitch(C300XEntity, SwitchEntity):
    """Apply or restore the persistent IPv6 API firewall patch."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "ipv6_firewall_patch"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "ipv6_firewall_patch")
        self._status: Mapping[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the IPv6 firewall patch is fully applied."""

        patched = self._status.get("patched")
        return patched if isinstance(patched, bool) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return read-only IPv6 firewall patch metadata."""

        return {
            "state": self._status.get("state"),
            "family": self._status.get("family"),
            "exists": self._status.get("exists"),
            "backup_available": self._status.get("backup_available"),
            "api_port": self._status.get("api_port"),
            "rtsp_port": self._status.get("rtsp_port"),
            "talkback_rtp_port": self._status.get("talkback_rtp_port"),
            "media_ports_enabled": self._status.get("media_ports_enabled"),
            "changed_files": self._status.get("changed_files"),
        }

    @property
    def available(self) -> bool:
        """Return true when IPv6 firewall maintenance is configurable."""

        return super().available and _supports_ipv6_firewall_switch(self._entry)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Apply the persistent IPv6 API firewall rules."""

        with _agent_action("C300X IPv6 firewall update failed"):
            await self._async_enable_maintenance_endpoint()
            status = await self._entry.runtime_data.api.async_apply_ipv6_firewall()
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Restore the original IPv6 firewall script."""

        with _agent_action("C300X IPv6 firewall restore failed"):
            status = await self._entry.runtime_data.api.async_restore_ipv6_firewall()
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh IPv6 firewall patch state through the read-only status endpoint."""

        if not _supports_ipv6_firewall_switch(self._entry):
            return
        try:
            status = await self._entry.runtime_data.api.async_ipv6_firewall_status()
        except C300XAgentApiUnsupportedError:
            if await self._async_configured_endpoint_disabled():
                self._apply_disabled_status()
                return
            self._attr_available = False
            return
        except C300XAgentApiError:
            if await self._async_configured_endpoint_disabled():
                self._apply_disabled_status()
                return
            self._attr_available = False
            return
        self._apply_status(status)

    async def _async_enable_maintenance_endpoint(self) -> None:
        """Enable IPv6 firewall maintenance before applying the explicit patch."""

        if not _supports_auth_config(self._entry):
            return
        status = (
            await self._entry.runtime_data.api.async_set_ipv6_firewall_enabled(True)
        )
        _dispatch_auth_config_status(self, status)

    async def _async_configured_endpoint_disabled(self) -> bool:
        """Return true when config says the IPv6 firewall endpoint is disabled."""

        if not _supports_auth_config(self._entry):
            return False
        try:
            status = await self._entry.runtime_data.api.async_auth_config_status()
        except C300XAgentApiError:
            return False
        _dispatch_auth_config_status(self, status)
        return (
            status.get("ipv6_firewall_enabled") is False
            or status.get("maintenance_enabled") is False
        )

    def _apply_disabled_status(self) -> None:
        self._apply_status(
            {
                "available": True,
                "family": "ipv6",
                "patched": False,
                "state": "disabled",
            }
        )

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        _apply_patch_switch_status(self, status)


class C300XNativeMqttBridgeSwitch(C300XEntity, SwitchEntity):
    """Enable or disable the native MQTT bridge."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "native_mqtt_bridge"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        # Preserve the pre-split unique ID. Older builds mislabeled the native
        # bridge as "legacy_mqtt_bridge"; reusing that unique ID keeps existing
        # HA entity customizations attached to the native bridge.
        super().__init__(entry, "legacy_mqtt_bridge")
        self._enabled: bool | None = None
        self._status: dict[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the native MQTT bridge is enabled."""

        if not self.available:
            return False
        return self._enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return non-sensitive MQTT bridge metadata."""

        return {
            "configured": self._status.get("configured"),
            "connected": self._status.get("connected"),
            "subscribed": self._status.get("subscribed"),
            "host_configured": self._status.get("host_configured"),
            "username_configured": self._status.get("username_configured"),
            "password_configured": self._status.get("password_configured"),
            "port": self._status.get("port"),
            "client_id": self._status.get("client_id"),
            "command_host": self._status.get("command_host"),
            "command_port": self._status.get("command_port"),
            "command_topic": self._status.get("command_topic"),
            "event_topic": self._status.get("event_topic"),
            "json_event_topic": self._status.get("json_event_topic"),
            "status_topic": self._status.get("status_topic"),
            "availability_topic": self._status.get("availability_topic"),
            "qos": self._status.get("qos"),
            "keepalive_seconds": self._status.get("keepalive_seconds"),
            "reconnect_initial_seconds": self._status.get(
                "reconnect_initial_seconds"
            ),
            "reconnect_max_seconds": self._status.get("reconnect_max_seconds"),
            "legacy_installed": self._status.get("legacy_installed"),
            "legacy_enabled": self._status.get("legacy_enabled"),
            "legacy_running": self._status.get("legacy_running"),
            "exclusive": self._status.get("exclusive"),
        }

    @property
    def available(self) -> bool:
        """Return true when native MQTT maintenance endpoints are advertised."""

        return super().available and _supports_native_mqtt_bridge_switch(self._entry)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the native MQTT bridge."""

        await self._set_enabled(True)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()
        _dispatch_mqtt_status_changed(self, self._status)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the native MQTT bridge."""

        await self._set_enabled(False)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()
        _dispatch_mqtt_status_changed(self, self._status)

    async def async_update(self) -> None:
        """Refresh MQTT bridge state through the maintenance API."""

        if not _supports_native_mqtt_bridge_switch(self._entry):
            return
        try:
            status = await self._entry.runtime_data.api.async_mqtt_status()
        except C300XAgentApiError:
            self._status = {}
            self._enabled = False
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        with _agent_action("C300X MQTT bridge update failed"):
            status = await self._entry.runtime_data.api.async_set_mqtt_enabled(enabled)
        self._apply_status(status)

    async def async_added_to_hass(self) -> None:
        """Subscribe to MQTT bridge state changes from the companion switch."""

        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_MQTT_CHANGED,
                self._handle_mqtt_status,
            )
        )

    @callback
    def _handle_mqtt_status(self, entry_id: str, status: dict[str, Any]) -> None:
        if entry_id != self._entry.entry_id:
            return
        native_enabled = status.get("native_enabled")
        if native_enabled is not None:
            self._enabled = native_enabled
            self._status = {**self._status, **status}
            self.async_write_ha_state()

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._status = status
        self._enabled = status.get("enabled")
        self._attr_available = bool(status.get("available", True))


class C300XLegacyMqttBridgeSwitch(C300XEntity, SwitchEntity):
    """Enable or disable the legacy TcpDump2Mqtt autostart."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "legacy_mqtt_bridge"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "legacy_tcpdump2mqtt_bridge")
        self._enabled: bool | None = None
        self._status: dict[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the legacy TcpDump2Mqtt autostart is enabled."""

        if not self.available:
            return False
        return self._enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return non-sensitive legacy MQTT patch metadata."""

        return {
            "installed": self._status.get("installed"),
            "running": self._status.get("running"),
            "backup_available": self._status.get("backup_available"),
            "native_enabled": self._status.get("native_enabled"),
            "exclusive": self._status.get("exclusive"),
            "script_path": self._status.get("script_path"),
            "init_link": self._status.get("init_link"),
            "flexisip_backup_available": self._status.get(
                "flexisip_backup_available"
            ),
            "flexisip_restart_marker": self._status.get("flexisip_restart_marker"),
            "flexisip_reference_state": self._status.get(
                "flexisip_reference_state"
            ),
            "bridge_blocked": self._status.get("bridge_blocked"),
            "watchdog": self._status.get("watchdog"),
        }

    @property
    def available(self) -> bool:
        """Return true when legacy MQTT maintenance endpoints are advertised."""

        return super().available and _supports_legacy_mqtt_bridge_switch(self._entry)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the legacy TcpDump2Mqtt autostart."""

        await self._set_enabled(True)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()
        _dispatch_mqtt_status_changed(self, self._status)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the legacy TcpDump2Mqtt autostart and stop MQTT helpers."""

        await self._set_enabled(False)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()
        _dispatch_mqtt_status_changed(self, self._status)

    async def async_update(self) -> None:
        """Refresh legacy MQTT patch state through the maintenance API."""

        if not _supports_legacy_mqtt_bridge_switch(self._entry):
            return
        try:
            status = await self._entry.runtime_data.api.async_legacy_mqtt_status()
        except C300XAgentApiError:
            self._status = {}
            self._enabled = False
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        with _agent_action("C300X legacy MQTT update failed"):
            status = await self._entry.runtime_data.api.async_set_legacy_mqtt_enabled(
                enabled
            )
        self._apply_status(status)

    async def async_added_to_hass(self) -> None:
        """Subscribe to MQTT bridge state changes from the companion switch."""

        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_MQTT_CHANGED,
                self._handle_mqtt_status,
            )
        )

    @callback
    def _handle_mqtt_status(self, entry_id: str, status: dict[str, Any]) -> None:
        if entry_id != self._entry.entry_id:
            return
        legacy_enabled = status.get("legacy_enabled")
        legacy_installed = status.get("legacy_installed")
        native_enabled = bool(status.get("enabled") or status.get("native_enabled"))
        exclusive = bool(status.get("exclusive", True))
        if legacy_enabled is not None or legacy_installed is not None:
            self._enabled = bool(
                legacy_enabled and legacy_installed and not (exclusive and native_enabled)
            )
            self._status = {**self._status, **status}
            self.async_write_ha_state()

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._status = status
        native_enabled = bool(status.get("native_enabled"))
        exclusive = bool(status.get("exclusive", True))
        self._enabled = bool(
            status.get("enabled")
            and status.get("installed")
            and not (exclusive and native_enabled)
        )
        self._attr_available = bool(status.get("available", True))


class _AuthConfigStatusEntity(C300XEntity):
    """Mixin for switches backed by the shared agent auth-config endpoint."""

    @property
    def available(self) -> bool:
        """Return true when the agent advertises auth configuration."""

        return super().available and _supports_auth_config(self._entry)

    async def async_added_to_hass(self) -> None:
        """Subscribe to shared auth-config updates."""

        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_AUTH_CONFIG_CHANGED,
                self._handle_auth_config_status,
            )
        )

    @callback
    def _handle_auth_config_status(
        self, entry_id: str, status: Mapping[str, Any]
    ) -> None:
        if entry_id != self._entry.entry_id:
            return
        self._apply_status(status)
        self.async_write_ha_state()

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        """Apply a shared auth-config status payload."""

        raise NotImplementedError


def _dispatch_auth_config_status(entity: Any, status: Mapping[str, Any]) -> None:
    hass = getattr(entity, "hass", None)
    if hass is not None:
        async_dispatcher_send(
            hass,
            SIGNAL_AUTH_CONFIG_CHANGED,
            entity._entry.entry_id,
            status,
        )


def _dispatch_mqtt_status_changed(entity: Any, status: dict[str, Any]) -> None:
    hass = getattr(entity, "hass", None)
    if hass is not None:
        async_dispatcher_send(
            hass,
            SIGNAL_MQTT_CHANGED,
            entity._entry.entry_id,
            status,
        )


class C300XNoAuthSwitch(_AuthConfigStatusEntity, SwitchEntity):
    """Enable or disable the native agent bootstrap noAuth mode."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "maintenance_no_auth"
    _uses_auth_config_status = True

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "maintenance_no_auth")
        self._enabled: bool | None = None
        self._api_token_configured: bool | None = None
        self._maintenance_token_configured: bool | None = None
        self._maintenance_no_auth_allowed: bool | None = None
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether noAuth bootstrap mode is enabled."""

        return self._enabled

    @property
    def extra_state_attributes(self) -> dict[str, bool | None]:
        """Return non-sensitive auth configuration metadata."""

        return {
            "api_token_configured": self._api_token_configured,
            "maintenance_token_configured": self._maintenance_token_configured,
            "maintenance_no_auth_allowed": self._maintenance_no_auth_allowed,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable noAuth bootstrap mode."""

        await self._set_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable noAuth bootstrap mode."""

        await self._set_enabled(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh noAuth state through the maintenance API."""

        if not _supports_auth_config(self._entry):
            return
        try:
            status = await self._entry.runtime_data.api.async_auth_config_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        with _agent_action("C300X noAuth update failed"):
            status = await self._entry.runtime_data.api.async_set_no_auth_enabled(
                enabled,
                api_token=_configured_token(self._entry, CONF_AGENT_TOKEN)
                if not enabled
                else None,
                maintenance_token=_configured_token(self._entry, CONF_MAINTENANCE_TOKEN)
                if not enabled
                else None,
                maintenance_no_auth_allowed=False if not enabled else None,
            )
        self._apply_status(status)
        _dispatch_auth_config_status(self, status)

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        self._enabled = status.get("no_auth")
        self._api_token_configured = status.get("api_token_configured")
        self._maintenance_token_configured = status.get(
            "maintenance_token_configured"
        )
        self._maintenance_no_auth_allowed = status.get("maintenance_no_auth_allowed")
        self._attr_available = True


class C300XMdnsDiscoverySwitch(_AuthConfigStatusEntity, SwitchEntity):
    """Enable bootstrap mDNS discovery while the agent has no HA connection."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "maintenance_mdns_discovery"
    _uses_auth_config_status = True

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "maintenance_mdns_discovery")
        self._enabled: bool | None = None
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether bootstrap mDNS discovery is enabled."""

        return self._enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable bootstrap mDNS discovery."""

        await self._set_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable bootstrap mDNS discovery."""

        await self._set_enabled(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh mDNS discovery config through the maintenance API."""

        if not _supports_auth_config(self._entry):
            return
        try:
            status = await self._entry.runtime_data.api.async_auth_config_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        with _agent_action("C300X mDNS discovery update failed"):
            status = await self._entry.runtime_data.api.async_set_mdns_enabled(enabled)
        self._apply_status(status)
        _dispatch_auth_config_status(self, status)

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        self._enabled = status.get("mdns_enabled")
        self._attr_available = True


class C300XMaintenanceNoAuthSwitch(_AuthConfigStatusEntity, SwitchEntity):
    """Allow noAuth requests to use maintenance endpoints."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_translation_key = "maintenance_no_auth_access"
    _uses_auth_config_status = True

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "maintenance_no_auth_access")
        self._enabled: bool | None = None
        self._no_auth: bool | None = None
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether noAuth maintenance access is allowed."""

        return self._enabled

    @property
    def extra_state_attributes(self) -> dict[str, bool | None]:
        """Return related auth state metadata."""

        return {"no_auth": self._no_auth}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Allow noAuth maintenance access."""

        await self._set_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deny noAuth maintenance access."""

        await self._set_enabled(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh noAuth maintenance access state."""

        if not _supports_auth_config(self._entry):
            return
        try:
            status = await self._entry.runtime_data.api.async_auth_config_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        with _agent_action("C300X maintenance access update failed"):
            status = await self._entry.runtime_data.api.async_set_maintenance_no_auth_allowed(
                enabled
            )
        self._apply_status(status)
        _dispatch_auth_config_status(self, status)

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        self._enabled = status.get("maintenance_no_auth_allowed")
        self._no_auth = status.get("no_auth")
        self._attr_available = True


async def _async_refresh_initial_states(entities: list[SwitchEntity]) -> None:
    """Populate switch states once during setup without enabling periodic polling."""

    auth_config_entities = [
        entity
        for entity in entities
        if isinstance(entity, _AuthConfigStatusEntity)
        and getattr(entity, "_uses_auth_config_status", False)
        and _supports_auth_config(entity._entry)
    ]
    if auth_config_entities:
        try:
            status = (
                await auth_config_entities[
                    0
                ]._entry.runtime_data.api.async_auth_config_status()
            )
        except C300XAgentApiError:
            for auth_entity in auth_config_entities:
                auth_entity._attr_available = False
        else:
            for auth_entity in auth_config_entities:
                auth_entity._apply_status(status)

    for switch_entity in entities:
        if switch_entity in auth_config_entities:
            continue
        await cast(Any, switch_entity).async_update()


def _supports_maintenance_actions(entry: BticinoC300XConfigEntry, *actions: str) -> bool:
    return all(entry_maintenance_action_is_advertised(entry, action) for action in actions)


def _apply_patch_switch_status(entity: Any, status: Mapping[str, Any]) -> None:
    entity._status = status
    entity._attr_available = bool(status.get("available", True))


def _supports_firewall_switch(entry: BticinoC300XConfigEntry) -> bool:
    return _supports_maintenance_actions(
        entry,
        "firewall_status",
        "firewall_apply",
        "firewall_restore",
    ) or _supports_auth_config(entry)


def _ipv6_firewall_hook_missing(entry: BticinoC300XConfigEntry) -> bool:
    """Return whether the agent says the station has no IPv6 firewall start script.

    Firmware 3.0.x has no /etc/network/if-pre-up.d/iptables6. Only an explicit
    answer counts; an agent that does not report it keeps the switch.
    """

    capabilities = getattr(getattr(entry, "runtime_data", None), "capabilities", None)
    return isinstance(capabilities, Mapping) and capabilities.get("ipv6_firewall_hook") is False


def _supports_ipv6_firewall_switch(entry: BticinoC300XConfigEntry) -> bool:
    if _ipv6_firewall_hook_missing(entry):
        return False
    return _supports_maintenance_actions(
        entry,
        "ipv6_firewall_status",
        "ipv6_firewall_apply",
        "ipv6_firewall_restore",
    ) or _supports_auth_config(entry)


def _supports_native_mqtt_bridge_switch(entry: BticinoC300XConfigEntry) -> bool:
    return _supports_maintenance_actions(entry, "mqtt_status", "mqtt_config")


def _supports_legacy_mqtt_bridge_switch(entry: BticinoC300XConfigEntry) -> bool:
    return _supports_maintenance_actions(
        entry,
        "legacy_mqtt_status",
        "legacy_mqtt_config",
    )


def _supports_auth_config(entry: BticinoC300XConfigEntry) -> bool:
    capabilities = getattr(entry.runtime_data, "capabilities", {})
    return auth_config_supported(capabilities)


def _configured_token(entry: BticinoC300XConfigEntry, key: str) -> str | None:
    token = str(entry_config_value(entry, key, "") or "").strip()
    return token or None


def _qml_patch_status(entry: BticinoC300XConfigEntry) -> dict[str, Any]:
    status = getattr(entry.runtime_data, "qml_patch_status", {})
    return status if isinstance(status, dict) else {}


async def _async_refresh_agent_diagnostics_if_possible(entity: C300XEntity) -> None:
    hass = getattr(entity, "hass", None)
    runtime_data = getattr(entity._entry, "runtime_data", None)
    if hass is None or not hasattr(runtime_data, "capabilities"):
        return
    await async_refresh_agent_diagnostics(hass, entity._entry)
