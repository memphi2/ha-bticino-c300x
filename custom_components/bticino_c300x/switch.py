"""Switches for BTicino C300X."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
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
from .assist_support import entry_assist_satellite_supported
from .assist_switch import C300XAssistListeningToneSwitch
from .capabilities import (
    auth_config_supported,
    entry_device_ui_configured,
    entry_maintenance_action_is_advertised,
    ringer_mute_supported,
)
from .const import (
    CONF_AGENT_TOKEN,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_DEVICE_UI_ENABLED,
    CONF_MAINTENANCE_TOKEN,
    CONF_SMARTPHONE_RING_HA,
    EVENT_AGENT_EVENT_RECEIVED,
    MEDIA_USER_SETUP_ENTITY_KEY,
    SIGNAL_AUTH_CONFIG_CHANGED,
    SIGNAL_FORWARDING_CHANGED,
    SIGNAL_MQTT_CHANGED,
    SIGNAL_QML_PATCH_CHANGED,
    SIGNAL_SETTING_STATE,
)
from .device_user import device_user_bootstrap_satisfied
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
from .setup_reads import AUTH_CONFIG, RINGER_STATUS, async_setup_read
from .smartphone_ring_ha import (
    async_ensure_entry_user,
    reported_ring_route,
    ring_route_mismatch,
    store_device_user_status,
)
from .switch_display import C300XTouchToneSwitch
from .switch_save_images import async_add_save_images_switches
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
    if entry_assist_satellite_supported(entry):
        entities.append(C300XAssistListeningToneSwitch(entry))
    async_add_save_images_switches(hass, entry, entities, async_add_entities)
    if ringer_mute_supported(entry.runtime_data.capabilities):
        entities.append(C300XRingerMuteSwitch(entry))
    if supports_capability(entry, "answering_machine"):
        entities.append(C300XAnsweringMachineSwitch(entry))
    if entry_video_enabled(entry) and supports_capability(entry, "device_user"):
        entities.append(C300XHomeAssistantMediaUserSetupSwitch(entry))
    entities.extend(C300XAuthConfigSwitch(entry, description) for description in AUTH_SWITCHES.values())
    entities.append(C300XMaintenanceSshSwitch(entry))
    if not _agent_has_no_display_patch(entry):
        entities.append(C300XGuiFunctionPatchSwitch(entry))
    entities.extend(
        C300XFirewallPatchSwitch(entry, description)
        for description in FIREWALL_SWITCHES.values()
        if description.family != "ipv6" or not _ipv6_firewall_hook_missing(entry)
    )
    entities.extend(C300XMqttBridgeSwitch(entry, description) for description in MQTT_SWITCHES.values())
    # No read here: a switch reads the station when Home Assistant adds it,
    # which a disabled switch never reaches.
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
            and not ring_route_mismatch(self._entry, self._status)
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
            "smartphone_ring_ha",
            "smartphone_ring_ha_supported",
            "routes_consistent",
            "media_identity_available",
            "device_routing_state",
            "device_routing_current",
            "root_writable",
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
            status = await async_ensure_entry_user(self.hass, self._entry)
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(
                "The installed C300X device agent does not support device-user setup"
            ) from err
        except C300XUnsupportedActiveRouteError as err:
            raise home_assistant_error(err.refusal, entry=self._entry) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X Home Assistant media user failed") from err
        await self._store_status(status)
        if not device_user_bootstrap_satisfied(status):
            raise HomeAssistantError("The station did not confirm Home Assistant media access")
        self._save_access(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Restore the routing/QML parts of the Home Assistant media-user setup."""

        previous = reported_ring_route(self._status)
        try:
            status = await self._entry.runtime_data.api.async_restore_homeassistant_media_user_setup()
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(
                "The installed C300X device agent does not support device-user restore"
            ) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X Home Assistant media user restore failed") from err
        await self._store_status(status)
        actual = reported_ring_route(status)
        if actual is True or (previous is True and actual is None):
            raise HomeAssistantError("The station did not confirm removal of the Smartphone ring route")
        if status.get("device_routing_applied") is not False:
            raise HomeAssistantError("The station did not confirm restoration of the original call routing")
        self._save_access(False)

    def _save_access(self, enabled: bool) -> None:
        """Keep the next entry setup from undoing a confirmed switch action."""
        options = dict(self._entry.options)
        if entry_config_value(self._entry, CONF_CREATE_HOMEASSISTANT_USER) is not enabled:
            options[CONF_CREATE_HOMEASSISTANT_USER] = enabled
        if not enabled and entry_config_value(self._entry, CONF_SMARTPHONE_RING_HA) is True:
            options[CONF_SMARTPHONE_RING_HA] = False
        if options != self._entry.options:
            self.hass.config_entries.async_update_entry(self._entry, options=options)

    async def async_update(self) -> None:
        """Refresh setup state through the agent read-only endpoint."""

        await self._async_read(follow_up=True)

    async def async_added_to_hass(self) -> None:
        """Read the state once Home Assistant uses the switch."""

        await super().async_added_to_hass()
        # The startup sync that follows the platforms reports to the Repairs.
        await self._async_read(follow_up=False)
        self.async_on_remove(async_dispatcher_connect(
            self.hass, SIGNAL_FORWARDING_CHANGED, self._routing_changed,
        ))

    @callback
    def _routing_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id and self._status is not self._entry.runtime_data.device_user_status:
            self._status = self._entry.runtime_data.device_user_status
            self.async_write_ha_state()

    async def _async_read(self, *, follow_up: bool) -> None:
        try:
            status = await self._entry.runtime_data.api.async_device_user_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        await self._store_status(status, write_state=False, follow_up=follow_up)

    async def _store_status(
        self, status: dict[str, Any], *, write_state: bool = True, follow_up: bool = True,
    ) -> None:
        self._status = status
        self._attr_available = True
        hass = getattr(self, "hass", None)
        if hass is not None:
            store_device_user_status(hass, self._entry, status)
        else:
            self._entry.runtime_data.device_user_status = status
        if hass is None or not follow_up:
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

        await self._async_read(self._entry.runtime_data.api.async_ringer_status)

    async def _async_read(self, read: Callable[[], Awaitable[dict[str, Any]]]) -> None:
        generation = self._state_generation
        try:
            status = await read()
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
        # After the subscriptions: a push during the read supersedes it. The
        # volume number starts from the same answer of the station.
        api = self._entry.runtime_data.api
        await self._async_read(
            lambda: async_setup_read(self._entry, RINGER_STATUS, api.async_ringer_status)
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

    async def async_added_to_hass(self) -> None:
        """Read the state once Home Assistant uses the switch."""

        await super().async_added_to_hass()
        await self.async_update()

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

    async def async_added_to_hass(self) -> None:
        """Read the state once Home Assistant uses the switch."""

        await super().async_added_to_hass()
        await self.async_update()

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
        if getattr(self._entry.runtime_data, "qml_patch_status_updated_at", None) is None:
            await self.async_update()
        else:
            # The setup read the status before the platforms; every later
            # read and write keeps it current in the runtime data.
            self._apply_status(_qml_patch_status(self._entry))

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


@dataclass(frozen=True, kw_only=True)
class AgentSwitchDescription(SwitchEntityDescription):
    """A configuration switch of the agent; `key` is the unique-id suffix."""

    entity_category: EntityCategory | None = EntityCategory.CONFIG
    entity_registry_enabled_default: bool = False


@dataclass(frozen=True, kw_only=True)
class FirewallSwitchDescription(AgentSwitchDescription):
    """One address family of the persistent API firewall patch."""

    family: str
    label: str
    endpoint_key: str
    supported: Callable[[BticinoC300XConfigEntry], bool]
    read: Callable[[Any], Awaitable[Mapping[str, Any]]]
    apply: Callable[[Any], Awaitable[Mapping[str, Any]]]
    restore: Callable[[Any], Awaitable[Mapping[str, Any]]]
    enable_endpoint: Callable[[Any], Awaitable[Mapping[str, Any]]]


FIREWALL_SWITCHES: dict[str, FirewallSwitchDescription] = {
    description.key: description
    for description in (
        FirewallSwitchDescription(
            key="firewall_patch",
            translation_key="firewall_patch",
            family="ipv4",
            label="IPv4",
            endpoint_key="firewall_enabled",
            supported=lambda entry: _supports_firewall_switch(entry),
            read=lambda api: api.async_firewall_status(),
            apply=lambda api: api.async_apply_firewall(),
            restore=lambda api: api.async_restore_firewall(),
            enable_endpoint=lambda api: api.async_set_firewall_enabled(True),
        ),
        # Not offered where the station has no IPv6 firewall start script (3.0.x).
        FirewallSwitchDescription(
            key="ipv6_firewall_patch",
            translation_key="ipv6_firewall_patch",
            family="ipv6",
            label="IPv6",
            endpoint_key="ipv6_firewall_enabled",
            supported=lambda entry: _supports_ipv6_firewall_switch(entry),
            read=lambda api: api.async_ipv6_firewall_status(),
            apply=lambda api: api.async_apply_ipv6_firewall(),
            restore=lambda api: api.async_restore_ipv6_firewall(),
            enable_endpoint=lambda api: api.async_set_ipv6_firewall_enabled(True),
        ),
    )
}
_FIREWALL_ATTRIBUTES = (
    "state", "family", "exists", "backup_available", "api_port", "rtsp_port",
    "talkback_rtp_port", "media_ports_enabled", "changed_files",
)


class C300XFirewallPatchSwitch(C300XEntity, SwitchEntity):
    """Apply or restore the persistent API firewall patch of one address family."""

    entity_description: FirewallSwitchDescription
    _attr_should_poll = False

    def __init__(self, entry: BticinoC300XConfigEntry, description: FirewallSwitchDescription) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description
        self._status: Mapping[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the firewall patch is fully applied."""

        patched = self._status.get("patched")
        return patched if isinstance(patched, bool) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return read-only firewall patch metadata."""

        return {key: self._status.get(key) for key in _FIREWALL_ATTRIBUTES}

    @property
    def available(self) -> bool:
        """Return true when firewall maintenance is configurable."""

        return super().available and self.entity_description.supported(self._entry)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Apply the persistent API firewall rules."""

        description = self.entity_description
        with _agent_action(f"C300X {description.label} firewall update failed"):
            await self._async_enable_maintenance_endpoint()
            status = await description.apply(self._entry.runtime_data.api)
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Restore the original firewall script."""

        description = self.entity_description
        with _agent_action(f"C300X {description.label} firewall restore failed"):
            status = await description.restore(self._entry.runtime_data.api)
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh firewall patch state through the read-only status endpoint."""

        description = self.entity_description
        if not description.supported(self._entry):
            return
        try:
            status = await description.read(self._entry.runtime_data.api)
        except C300XAgentApiError:
            if await self._async_configured_endpoint_disabled():
                self._apply_status({
                    "available": True,
                    "family": description.family,
                    "patched": False,
                    "state": "disabled",
                })
                return
            self._attr_available = False
            return
        self._apply_status(status)

    async def async_added_to_hass(self) -> None:
        """Read the state once Home Assistant uses the switch."""

        await super().async_added_to_hass()
        await self.async_update()

    async def _async_enable_maintenance_endpoint(self) -> None:
        """Enable firewall maintenance before applying the explicit patch."""

        if not _supports_auth_config(self._entry):
            return
        status = await self.entity_description.enable_endpoint(self._entry.runtime_data.api)
        _dispatch_auth_config_status(self, status)

    async def _async_configured_endpoint_disabled(self) -> bool:
        """Return true when config says the firewall endpoint is disabled."""

        if not _supports_auth_config(self._entry):
            return False
        try:
            status = await self._entry.runtime_data.api.async_auth_config_status()
        except C300XAgentApiError:
            return False
        _dispatch_auth_config_status(self, status)
        return (
            status.get(self.entity_description.endpoint_key) is False
            or status.get("maintenance_enabled") is False
        )

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        self._status = status
        self._attr_available = bool(status.get("available", True))


def _legacy_mqtt_enabled(status: Mapping[str, Any]) -> bool:
    native_enabled = bool(status.get("native_enabled"))
    exclusive = bool(status.get("exclusive", True))
    return bool(status.get("enabled") and status.get("installed") and not (exclusive and native_enabled))


def _legacy_mqtt_announced(status: Mapping[str, Any]) -> bool | None:
    legacy_enabled = status.get("legacy_enabled")
    legacy_installed = status.get("legacy_installed")
    if legacy_enabled is None and legacy_installed is None:
        return None
    native_enabled = bool(status.get("enabled") or status.get("native_enabled"))
    exclusive = bool(status.get("exclusive", True))
    return bool(legacy_enabled and legacy_installed and not (exclusive and native_enabled))


@dataclass(frozen=True, kw_only=True)
class MqttSwitchDescription(AgentSwitchDescription):
    """One of the two MQTT bridges; each hears what the other one reports."""

    error: str
    attributes: tuple[str, ...]
    supported: Callable[[BticinoC300XConfigEntry], bool]
    read: Callable[[Any], Awaitable[dict[str, Any]]]
    write: Callable[[Any, bool], Awaitable[dict[str, Any]]]
    # On or off from the bridge's own status.
    enabled: Callable[[Mapping[str, Any]], Any]
    # On or off from the other bridge's status; None when it says nothing.
    announced: Callable[[Mapping[str, Any]], Any]


MQTT_SWITCHES: dict[str, MqttSwitchDescription] = {
    # The native bridge keeps the unique id of the time before the split,
    # when it was labelled "legacy_mqtt_bridge": entity customizations stay
    # attached to it.
    "native": MqttSwitchDescription(
        key="legacy_mqtt_bridge",
        translation_key="native_mqtt_bridge",
        error="C300X MQTT bridge update failed",
        attributes=(
            "configured", "connected", "subscribed", "host_configured", "username_configured",
            "password_configured", "port", "client_id", "command_host", "command_port",
            "command_topic", "event_topic", "json_event_topic", "status_topic",
            "availability_topic", "qos", "keepalive_seconds", "reconnect_initial_seconds",
            "reconnect_max_seconds", "legacy_installed", "legacy_enabled", "legacy_running",
            "exclusive",
        ),
        supported=lambda entry: _supports_native_mqtt_bridge_switch(entry),
        read=lambda api: api.async_mqtt_status(),
        write=lambda api, enabled: api.async_set_mqtt_enabled(enabled),
        enabled=lambda status: status.get("enabled"),
        announced=lambda status: status.get("native_enabled"),
    ),
    "legacy": MqttSwitchDescription(
        key="legacy_tcpdump2mqtt_bridge",
        translation_key="legacy_mqtt_bridge",
        error="C300X legacy MQTT update failed",
        attributes=(
            "installed", "running", "backup_available", "native_enabled", "exclusive",
            "script_path", "init_link", "flexisip_backup_available", "flexisip_restart_marker",
            "flexisip_reference_state", "bridge_blocked", "watchdog",
        ),
        supported=lambda entry: _supports_legacy_mqtt_bridge_switch(entry),
        read=lambda api: api.async_legacy_mqtt_status(),
        write=lambda api, enabled: api.async_set_legacy_mqtt_enabled(enabled),
        enabled=_legacy_mqtt_enabled,
        announced=_legacy_mqtt_announced,
    ),
}


class C300XMqttBridgeSwitch(C300XEntity, SwitchEntity):
    """Enable or disable one MQTT bridge."""

    entity_description: MqttSwitchDescription
    _attr_should_poll = False

    def __init__(self, entry: BticinoC300XConfigEntry, description: MqttSwitchDescription) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description
        self._enabled: bool | None = None
        self._status: dict[str, Any] = {}
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the bridge is enabled."""

        if not self.available:
            return False
        return self._enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return non-sensitive bridge metadata."""

        return {key: self._status.get(key) for key in self.entity_description.attributes}

    @property
    def available(self) -> bool:
        """Return true when the bridge's maintenance endpoints are advertised."""

        return super().available and self.entity_description.supported(self._entry)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the bridge."""

        await self._set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the bridge."""

        await self._set_enabled(False)

    async def async_update(self) -> None:
        """Refresh the bridge state through the maintenance API."""

        if not self.entity_description.supported(self._entry):
            return
        try:
            status = await self.entity_description.read(self._entry.runtime_data.api)
        except C300XAgentApiError:
            self._status = {}
            self._enabled = False
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        with _agent_action(self.entity_description.error):
            status = await self.entity_description.write(self._entry.runtime_data.api, enabled)
        self._apply_status(status)
        await _async_refresh_agent_diagnostics_if_possible(self)
        self.async_write_ha_state()
        _dispatch_mqtt_status_changed(self, self._status)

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
        await self.async_update()

    @callback
    def _handle_mqtt_status(self, entry_id: str, status: dict[str, Any]) -> None:
        if entry_id != self._entry.entry_id:
            return
        announced = self.entity_description.announced(status)
        if announced is not None:
            self._enabled = announced
            self._status = {**self._status, **status}
            self.async_write_ha_state()

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._status = status
        self._enabled = self.entity_description.enabled(status)
        self._attr_available = bool(status.get("available", True))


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


def _async_set_no_auth(entry: BticinoC300XConfigEntry, enabled: bool) -> Awaitable[Mapping[str, Any]]:
    """Switch the bootstrap noAuth mode; leaving it hands the agent its tokens."""

    return entry.runtime_data.api.async_set_no_auth_enabled(
        enabled,
        api_token=_configured_token(entry, CONF_AGENT_TOKEN) if not enabled else None,
        maintenance_token=_configured_token(entry, CONF_MAINTENANCE_TOKEN) if not enabled else None,
        maintenance_no_auth_allowed=False if not enabled else None,
    )


@dataclass(frozen=True, kw_only=True)
class AuthSwitchDescription(AgentSwitchDescription):
    """One setting of the agent's auth configuration, which all of them share."""

    error: str
    status_key: str
    attributes: tuple[str, ...] = ()
    write: Callable[[BticinoC300XConfigEntry, bool], Awaitable[Mapping[str, Any]]]


AUTH_SWITCHES: dict[str, AuthSwitchDescription] = {
    description.key: description
    for description in (
        AuthSwitchDescription(
            key="maintenance_no_auth",
            translation_key="maintenance_no_auth",
            error="C300X noAuth update failed",
            status_key="no_auth",
            attributes=("api_token_configured", "maintenance_token_configured", "maintenance_no_auth_allowed"),
            write=_async_set_no_auth,
        ),
        AuthSwitchDescription(
            key="maintenance_no_auth_access",
            translation_key="maintenance_no_auth_access",
            error="C300X maintenance access update failed",
            status_key="maintenance_no_auth_allowed",
            attributes=("no_auth",),
            write=lambda entry, enabled: entry.runtime_data.api.async_set_maintenance_no_auth_allowed(enabled),
        ),
        AuthSwitchDescription(
            key="maintenance_mdns_discovery",
            translation_key="maintenance_mdns_discovery",
            error="C300X mDNS discovery update failed",
            status_key="mdns_enabled",
            write=lambda entry, enabled: entry.runtime_data.api.async_set_mdns_enabled(enabled),
        ),
    )
}


class C300XAuthConfigSwitch(C300XEntity, SwitchEntity):
    """Switch one setting of the shared agent auth-config endpoint."""

    entity_description: AuthSwitchDescription
    _attr_should_poll = False

    def __init__(self, entry: BticinoC300XConfigEntry, description: AuthSwitchDescription) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description
        self._status: Mapping[str, Any] = {}
        self._attr_available = True

    @property
    def available(self) -> bool:
        """Return true when the agent advertises auth configuration."""

        return super().available and _supports_auth_config(self._entry)

    @property
    def is_on(self) -> bool | None:
        """Return whether the setting is on."""

        return self._status.get(self.entity_description.status_key)

    @property
    def extra_state_attributes(self) -> dict[str, bool | None] | None:
        """Return the related, non-sensitive auth settings."""

        attributes = self.entity_description.attributes
        return {key: self._status.get(key) for key in attributes} if attributes else None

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
        # One answer serves all switches of this endpoint.
        await self._async_read(lambda: async_setup_read(
            self._entry, AUTH_CONFIG, self._entry.runtime_data.api.async_auth_config_status,
        ))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the setting on."""

        await self._set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the setting off."""

        await self._set_enabled(False)

    async def async_update(self) -> None:
        """Refresh the setting through the maintenance API."""

        await self._async_read(self._entry.runtime_data.api.async_auth_config_status)

    async def _async_read(self, read: Callable[[], Awaitable[Mapping[str, Any]]]) -> None:
        if not _supports_auth_config(self._entry):
            return
        try:
            status = await read()
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def _set_enabled(self, enabled: bool) -> None:
        with _agent_action(self.entity_description.error):
            status = await self.entity_description.write(self._entry, enabled)
        self._apply_status(status)
        _dispatch_auth_config_status(self, status)
        self.async_write_ha_state()

    @callback
    def _handle_auth_config_status(
        self, entry_id: str, status: Mapping[str, Any]
    ) -> None:
        if entry_id != self._entry.entry_id:
            return
        self._apply_status(status)
        self.async_write_ha_state()

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        self._status = status
        self._attr_available = True


def _supports_maintenance_actions(entry: BticinoC300XConfigEntry, *actions: str) -> bool:
    return all(entry_maintenance_action_is_advertised(entry, action) for action in actions)


def _supports_firewall_switch(entry: BticinoC300XConfigEntry) -> bool:
    return _supports_maintenance_actions(
        entry,
        "firewall_status",
        "firewall_apply",
        "firewall_restore",
    ) or _supports_auth_config(entry)


def _ipv6_firewall_hook_missing(entry: BticinoC300XConfigEntry) -> bool:
    """Return whether the agent does not report the IPv6 firewall start script.

    Firmware 3.0.x has no /etc/network/if-pre-up.d/iptables6. Without any
    capabilities (the agent was offline at setup) the switch stays, like the
    other maintenance switches.
    """

    capabilities = getattr(getattr(entry, "runtime_data", None), "capabilities", None)
    return (
        isinstance(capabilities, Mapping)
        and bool(capabilities)
        and capabilities.get("ipv6_firewall_hook") is not True
    )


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
