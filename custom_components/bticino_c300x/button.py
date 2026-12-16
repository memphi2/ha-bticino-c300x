"""Buttons for BTicino C300X commands."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, ClassVar

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .agent_contracts import OutdoorUnit
from .agent_diagnostics import async_refresh_agent_diagnostics
from .api import C300XAgentApiError, C300XAgentApiUnsupportedError
from .assist_support import ASSIST_LISTEN_KEY, entry_assist_satellite_supported
from .c100x_display_activation import async_follow_c100x_display, c100x_display_status
from .capabilities import (
    answering_machine_message_delete_supported,
    entry_device_ui_enabled,
    entry_gui_function_patch_active,
    entry_maintenance_action_is_advertised,
    memo_delete_supported,
    voice_memos_supported,
)
from .const import (
    DOMAIN,
    EVENT_AGENT_EVENT_RECEIVED,
    SIGNAL_QML_PATCH_CHANGED,
)
from .device_activations import ADDRESSED_ACTIVATION_TYPES, unnamed_activation_key
from .display_activation import gui_reload_kwargs
from .display_support import entry_is_c100x
from .entity import C300XEntity, entry_video_enabled, supports_capability
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .exceptions import home_assistant_error
from .executor import async_trigger_stair_light, user_stair_light_address
from .intercom_call_button import intercom_call_buttons
from .intercom_every_unit_button import intercom_every_unit_buttons
from .intercom_hangup_button import intercom_hangup_buttons
from .inventory_devices import registered_device_info
from .memos import latest_memo_id
from .message_refresh import async_answering_machine_messages
from .qml_patch import async_refresh_qml_patch_status
from .stair_light import (
    STAIR_LIGHT_ON,
    async_refresh_stair_light_capability,
    bus_stair_light_address,
    entry_stair_light_timer,
)
from .stored_items import MEMO_ITEMS, VIDEO_MESSAGE_ITEMS, StoredItemsSpec
from .unit_entity import DeviceInfo, async_track_outdoor_units
from .unit_platforms import C300XUnitDoorButton, door_lock_unit
from .use_cases.doorbell_video import DoorbellVideoUseCase
from .video_messages import (
    latest_video_message_id,
)

PARALLEL_UPDATES = 1
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up C300X buttons."""

    entities: list[ButtonEntity] = []
    if supports_capability(entry, "stair_light"):
        entities.append(C300XStairLightButton(entry))
    if entry_video_enabled(entry) and supports_capability(entry, "doorbell_video"):
        entities.append(C300XStopDoorbellVideoButton(entry))
    capabilities = getattr(entry.runtime_data, "capabilities", {})
    if supports_capability(entry, "activations"):
        for activation in await _async_activation_items(entry):
            if activation.get("executable") is True and _station_button(entry, activation):
                entities.append(C300XDeviceActivationButton(entry, activation))
    entities.extend(intercom_call_buttons(entry))
    entities.extend(intercom_every_unit_buttons(entry))
    entities.extend(intercom_hangup_buttons(entry))
    if entry_assist_satellite_supported(entry):
        entities.append(C300XAssistListenButton(entry))
    # The C100X GUI cannot be restarted; its agent never offers gui_reload.
    entities.extend(
        C300XMaintenanceButton(entry, description)
        for description in MAINTENANCE_BUTTONS.values()
        if description.key != "reload_gui" or not entry_is_c100x(entry)
    )
    if c100x_display_status(capabilities) is not None:
        entities.append(C300XActivateDisplayPagesButton(entry))
        entities.append(C300XRestoreDisplayPagesButton(entry))
    if entry_device_ui_enabled(entry):
        if answering_machine_message_delete_supported(capabilities):
            entities.append(C300XDeleteLatestVideoMessageButton(entry))
        if memo_delete_supported(capabilities):
            entities.append(C300XDeleteLatestTextMemoButton(entry))
            if voice_memos_supported(capabilities):
                entities.append(C300XDeleteLatestVoiceMemoButton(entry))
    if entities:
        async_add_entities(entities)
    if supports_capability(entry, "locks"):

        def build(unit: OutdoorUnit) -> list[ButtonEntity]:
            return [C300XUnitDoorButton(entry, unit)]

        async_track_outdoor_units(hass, entry, async_add_entities, build)


class C300XAssistListenButton(C300XEntity, ButtonEntity):
    """Push to talk: the station listens and its Assist satellite takes what is said."""

    _attr_translation_key = "assist_listen"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, ASSIST_LISTEN_KEY)

    async def async_press(self) -> None:
        """Open the microphone and start the assistant."""

        satellite = self._entry.runtime_data.assist_satellite
        if satellite is None:
            raise home_assistant_error("assist_satellite_not_loaded", entry=self._entry)
        await satellite.async_listen()


class _StairLightStateButton(C300XEntity, ButtonEntity):
    """A momentary button that can also show the estimated state at its address."""

    def _stair_light_address(self) -> str | None:
        return None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Also without an address yet: the Stair light button can learn it later.
        if (timer := entry_stair_light_timer(self._entry)) is not None:
            self.async_on_remove(timer.subscribe(self._stair_light_changed))

    @callback
    def _stair_light_changed(self, address: str, _on: bool) -> None:
        if address == self._stair_light_address():
            self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        timer = entry_stair_light_timer(self._entry)
        address = self._stair_light_address() if timer is not None else None
        if timer is not None and address is not None:
            return {STAIR_LIGHT_ON: timer.is_on(address)}
        return None


class C300XStairLightButton(_StairLightStateButton):
    """Button that activates the C300X staircase light command."""

    _attr_translation_key = "stair_light"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "stair_light")
        self._address_read: asyncio.Task[None] | None = None

    @callback
    def _stair_light_changed(self, address: str, on: bool) -> None:
        # An agent that started before the station wrote conf.xml reported no
        # address; a press shows the station is up, so ask where it switches now.
        reading = self._address_read is not None and not self._address_read.done()
        if on and not reading and self._stair_light_address() is None:
            self._address_read = self._entry.async_create_background_task(
                self.hass, self._async_read_address(), f"{DOMAIN}_stair_light_address_{self._entry.entry_id}",
            )
        super()._stair_light_changed(address, on)

    async def _async_read_address(self) -> None:
        runtime = self._entry.runtime_data
        await async_refresh_stair_light_capability(runtime.api, runtime.capabilities)
        if self._stair_light_address() is not None:
            self.async_write_ha_state()

    def _stair_light_address(self) -> str | None:
        """The user's address, else the one the agent reports it switches without one."""
        if address := user_stair_light_address(self._entry):
            return address
        capability = self._entry.runtime_data.capabilities.get("stair_light")
        return bus_stair_light_address(capability.get("default_address")) if isinstance(capability, dict) else None

    async def async_press(self) -> None:
        """Activate the staircase light."""

        try:
            await async_trigger_stair_light(self.hass, self._entry)
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(
                "The installed C300X device agent does not support stair light"
            ) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X device-agent command failed") from err


class C300XDeviceActivationButton(_StairLightStateButton):
    """Button that runs one configured C300X device activation."""

    def __init__(self, entry: BticinoC300XConfigEntry, activation: dict[str, Any]) -> None:
        activation_id = str(activation["id"])
        super().__init__(entry, f"device_activation_{activation_id}")
        self._activation = activation
        self._activation_id = activation_id
        self._accessory_info: DeviceInfo | None = None
        kind, address = activation.get("type"), activation.get("address")
        if (
            activation.get("source") == "station"
            and activation.get("unit") is None
            and kind in ADDRESSED_ACTIVATION_TYPES
            and isinstance(address, str)
            and address
            and self._attr_unique_id is not None
            and not (kind == "stair_light" and address == user_stair_light_address(entry))
        ):
            self._accessory_info = registered_device_info(entry, kind, address, unique_id=self._attr_unique_id)
        if (key := unnamed_activation_key(activation)) is not None:
            self._attr_translation_key = key
            self._attr_translation_placeholders = {"address": str(activation["address"])}
        else:
            self._attr_name = str(activation.get("name") or activation_id)
        self._attr_icon = _activation_icon(str(activation.get("type") or "unknown"))

    @property
    def device_info(self) -> DeviceInfo:
        """Keep the verified accessory, or the usual station for an unassigned action."""
        return self._accessory_info or super().device_info

    @property
    def available(self) -> bool:
        """Return true when the activation can be executed."""

        return super().available and self._activation.get("executable") is True

    def _stair_light_address(self) -> str | None:
        if self._activation.get("type") == "stair_light":
            return bus_stair_light_address(self._activation.get("address"))
        return None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Return non-secret activation metadata."""

        return {
            **(super().extra_state_attributes or {}),
            "activation_id": self._activation_id,
            "activation_type": self._activation.get("type"),
            "address_mode": self._activation.get("address_mode"),
            "address": self._activation.get("address"),
            "source": self._activation.get("source"),
            "unit": self._activation.get("unit"),
        }

    async def async_press(self) -> None:
        """Run this configured C300X activation."""

        try:
            await self._entry.runtime_data.api.async_run_device_activation(
                self._activation_id
            )
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(
                "The installed C300X device agent does not support activations"
            ) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X device activation failed") from err


class C300XStopDoorbellVideoButton(C300XEntity, ButtonEntity):
    """Button that stops the active C300X doorbell video session."""

    _attr_translation_key = "stop_doorbell_video"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "stop_doorbell_video")

    @property
    def available(self) -> bool:
        """Return true when doorbell video can be controlled."""

        return (
            super().available
            and entry_video_enabled(self._entry)
            and supports_capability(self._entry, "doorbell_video")
        )

    async def async_press(self) -> None:
        """Stop the active doorbell video session."""

        try:
            await DoorbellVideoUseCase(self._entry).stop()
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(
                "The installed C300X device agent does not support doorbell video"
            ) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X doorbell video stop failed") from err


@dataclass(frozen=True, kw_only=True)
class MaintenanceButtonDescription(ButtonEntityDescription):
    """A button for one maintenance action of the agent; `key` is the unique-id suffix."""

    entity_category: EntityCategory | None = EntityCategory.CONFIG
    # The maintenance action the agent has to advertise.
    action: str
    press: Callable[[BticinoC300XConfigEntry], Awaitable[Any]]
    # What an agent without the action and a failed command report.
    unsupported: str
    failed: str
    # The agent goes away or restarts: its diagnostics are read again.
    refresh_diagnostics: bool = False


MAINTENANCE_BUTTONS: dict[str, MaintenanceButtonDescription] = {
    description.key: description
    for description in (
        MaintenanceButtonDescription(
            key="reboot",
            translation_key="reboot",
            action="reboot",
            press=lambda entry: entry.runtime_data.api.async_reboot(),
            unsupported="The installed C300X device agent does not support rebooting",
            failed="C300X device-agent maintenance command failed",
        ),
        MaintenanceButtonDescription(
            key="remove_agent",
            translation_key="remove_agent",
            entity_registry_enabled_default=False,
            action="agent_remove",
            press=lambda entry: entry.runtime_data.api.async_remove_agent(),
            unsupported="The installed C300X device agent does not support removal",
            failed="C300X native-agent removal command failed",
            refresh_diagnostics=True,
        ),
        MaintenanceButtonDescription(
            key="restart_agent",
            translation_key="restart_agent",
            action="agent_restart",
            press=lambda entry: entry.runtime_data.api.async_restart_agent(),
            unsupported="The installed C300X device agent does not support restarting",
            failed="C300X native-agent restart command failed",
            refresh_diagnostics=True,
        ),
        # Not offered on a C100X: its GUI cannot be restarted.
        MaintenanceButtonDescription(
            key="reload_gui",
            translation_key="reload_gui",
            action="gui_reload",
            press=lambda entry: entry.runtime_data.api.async_reload_gui(**gui_reload_kwargs(entry)),
            unsupported="The installed C300X device agent does not support Display reload",
            failed="C300X Display reload command failed",
        ),
    )
}


class C300XMaintenanceButton(C300XEntity, ButtonEntity):
    """Button backed by an advertised maintenance API action."""

    entity_description: MaintenanceButtonDescription

    def __init__(self, entry: BticinoC300XConfigEntry, description: MaintenanceButtonDescription) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Return true when the maintenance action is currently advertised."""

        return super().available and entry_maintenance_action_is_advertised(
            self._entry,
            self.entity_description.action,
        )

    async def async_press(self) -> None:
        """Run the maintenance action through the device-agent maintenance API."""

        description = self.entity_description
        try:
            await description.press(self._entry)
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(description.unsupported) from err
        except C300XAgentApiError as err:
            if description.key == "remove_agent":
                reason = getattr(err, "agent_state", None)
                if reason == "station_reboot_required":
                    raise home_assistant_error("station_reboot_required", entry=self._entry) from err
                if reason == "routing_restore_required":
                    raise home_assistant_error("routing_restore_required", entry=self._entry) from err
            raise HomeAssistantError(description.failed) from err
        if description.refresh_diagnostics:
            await async_refresh_agent_diagnostics(self.hass, self._entry)


class C300XDeleteLatestStoredItemButton(C300XEntity, ButtonEntity):
    """Button that deletes the latest device-stored item of one family."""

    _items_spec: ClassVar[StoredItemsSpec]

    def _latest_item_id(self) -> str | None:
        """Return the id of the newest deletable item."""

        raise NotImplementedError

    async def async_added_to_hass(self) -> None:
        """Subscribe to item refresh notifications."""

        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_AGENT_EVENT_RECEIVED,
                self._handle_agent_event,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self._items_spec.signal,
                self._handle_items_changed,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_QML_PATCH_CHANGED,
                self._handle_qml_patch_changed,
            )
        )

    async def async_press(self) -> None:
        """Delete the newest stored item and refresh item state."""

        spec = self._items_spec
        await _async_ensure_gui_function_patch(self._entry)

        item_id = self._latest_item_id()
        if item_id is None:
            try:
                items = await spec.fetch(self._entry, force_refresh=True)
            except C300XAgentApiError as err:
                # Only the read failed. Marking the button unavailable here
                # would stick: no poll and no signal would end it. The
                # background refresh records the failure in the store instead.
                spec.schedule_refresh(self.hass, self._entry)
                raise HomeAssistantError(spec.refresh_error) from err
            self._attr_available = bool(items.get("available", True))
            item_id = self._latest_item_id()
        if item_id is None:
            async_dispatcher_send(self.hass, spec.signal, self._entry.entry_id)
            return

        try:
            await spec.delete_item(self._entry.runtime_data.api, item_id)
        except C300XAgentApiUnsupportedError as err:
            raise HomeAssistantError(spec.unsupported_error) from err
        except C300XAgentApiError as err:
            raise HomeAssistantError(spec.delete_error) from err

        # The item is gone on the device. A failed re-read is not a failed
        # delete: say so in the log and let the background refresh fetch it.
        try:
            items = await spec.fetch(self._entry, force_refresh=True)
        except C300XAgentApiError as err:
            _LOGGER.warning("%s after a delete: %s", spec.refresh_error, type(err).__name__)
            spec.schedule_refresh(self.hass, self._entry)
        else:
            self._attr_available = bool(items.get("available", True))
        async_dispatcher_send(self.hass, spec.signal, self._entry.entry_id)
        await async_refresh_agent_diagnostics(self.hass, self._entry)

    @callback
    def _handle_items_changed(self, entry_id: str) -> None:
        if entry_id != self._entry.entry_id:
            return
        # A failed read on press marks the button unavailable. The store being
        # readable again is what ends that, there is no poll that would.
        payload = getattr(self._entry.runtime_data, self._items_spec.payload_attr, None)
        if isinstance(payload, dict) and payload.get("available", True):
            self._attr_available = True
        self.async_write_ha_state()

    @callback
    def _handle_agent_event(self, event: Event) -> None:
        if event.data.get("entry_id") != self._entry.entry_id:
            return
        if agent_event_key(event.data) == self._items_spec.agent_event_key:
            self._items_spec.schedule_refresh(self.hass, self._entry)

    @callback
    def _handle_qml_patch_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id:
            self.async_write_ha_state()


class C300XDeleteLatestMemoButton(C300XDeleteLatestStoredItemButton):
    """Button that deletes the latest local memo of one kind."""

    _items_spec = MEMO_ITEMS
    _memo_kind = ""

    def __init__(self, entry: BticinoC300XConfigEntry, key: str) -> None:
        super().__init__(entry, key)

    @property
    def available(self) -> bool:
        """Return true when the memo delete endpoint is available."""

        return (
            bool(getattr(self, "_attr_available", True))
            and _gui_required_action_available(self._entry)
            and _memo_store_available(self._entry)
        )

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Return the latest memo metadata on the delete entity."""

        memos = getattr(self._entry.runtime_data, "memos", {})
        if not isinstance(memos, dict):
            return {
                "kind": self._memo_kind,
                "has_memo": False,
                "total": None,
                "latest_memo_id": None,
            }
        memo_id = latest_memo_id(memos, self._memo_kind)
        return {
            "kind": self._memo_kind,
            "has_memo": memo_id is not None,
            "total": memos.get(f"{self._memo_kind}_total"),
            "latest_memo_id": memo_id,
        }

    def _latest_item_id(self) -> str | None:
        return latest_memo_id(self._entry.runtime_data.memos, self._memo_kind)


class C300XDeleteLatestTextMemoButton(C300XDeleteLatestMemoButton):
    """Button that deletes the latest local text memo."""

    _attr_translation_key = "delete_latest_text_memo"
    _memo_kind = "text"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "delete_latest_text_memo")


class C300XDeleteLatestVoiceMemoButton(C300XDeleteLatestMemoButton):
    """Button that deletes the latest local voice memo."""

    _attr_translation_key = "delete_latest_voice_memo"
    _memo_kind = "voice"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "delete_latest_voice_memo")


class C300XDeleteLatestVideoMessageButton(C300XDeleteLatestStoredItemButton):
    """Button that displays and deletes the latest stored video message."""

    _attr_translation_key = "delete_latest_video_message"
    _items_spec = VIDEO_MESSAGE_ITEMS

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "delete_latest_video_message")

    @property
    def available(self) -> bool:
        """Return true when the video-message delete endpoint is available."""

        return (
            bool(getattr(self, "_attr_available", True))
            and _gui_required_action_available(self._entry)
            and _video_message_store_available(self._entry)
        )

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Return the latest video message metadata on the delete entity."""

        messages = getattr(self._entry.runtime_data, "answering_machine_messages", {})
        if not isinstance(messages, dict):
            return {
                "has_message": False,
                "total": None,
                "unread": None,
                "latest_message_id": None,
            }
        message_id = latest_video_message_id(messages)
        return {
            "has_message": message_id is not None,
            "total": messages.get("total"),
            "unread": messages.get("unread"),
            "latest_message_id": message_id,
        }

    async def async_update(self) -> None:
        """Refresh message metadata on explicit HA update requests."""

        try:
            messages = await async_answering_machine_messages(
                self._entry,
                force_refresh=True,
            )
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._attr_available = bool(messages.get("available", True))

    def _latest_item_id(self) -> str | None:
        return latest_video_message_id(
            self._entry.runtime_data.answering_machine_messages
        )


async def _async_activation_items(entry: BticinoC300XConfigEntry) -> list[dict[str, Any]]:
    """Return executable activation discovery items without failing setup."""

    try:
        activations = await entry.runtime_data.api.async_activations()
    except C300XAgentApiError as err:
        _LOGGER.debug("C300X activations could not be read: %s", err)
        activations = {"enabled": False, "supported": False, "items": []}
    entry.runtime_data.activations = activations
    items = activations.get("items") if isinstance(activations, dict) else []
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _station_button(entry: BticinoC300XConfigEntry, activation: dict[str, Any]) -> bool:
    """Whether an activation gets a button of its own on the station.

    The lock of a known outdoor unit is that unit's door button. The light
    the Stair light button switches is that button: the station's item is at
    the address the agent takes without one, a configured item at the one
    the user set. A stair light at another address keeps its button.
    """

    if activation.get("type") == "lock" and supports_capability(entry, "locks"):
        return door_lock_unit(entry, activation) is None
    if activation.get("type") == "stair_light" and supports_capability(entry, "stair_light"):
        address = user_stair_light_address(entry)
        return not (activation.get("source") == "station"
                    or (address is not None and activation.get("address") == address))
    return True


def _activation_icon(activation_type: str) -> str:
    """Return an icon matching a C300X activation type."""

    if activation_type == "lock":
        return "mdi:lock-open-variant"
    if activation_type == "stair_light":
        return "mdi:lightbulb-on"
    if activation_type == "actuator":
        return "mdi:electric-switch"
    if activation_type == "scenario":
        return "mdi:play-box"
    return "mdi:gesture-tap-button"


def _connection_available(entry: BticinoC300XConfigEntry) -> bool:
    connection_state = getattr(entry.runtime_data, "connection_state", None)
    return connection_state is None or bool(connection_state.available)


def _gui_required_action_available(entry: BticinoC300XConfigEntry) -> bool:
    if not _connection_available(entry):
        return False
    return entry_device_ui_enabled(entry) and entry_gui_function_patch_active(entry)


def _memo_store_available(entry: BticinoC300XConfigEntry) -> bool:
    memos = getattr(entry.runtime_data, "memos", {})
    return not isinstance(memos, dict) or bool(memos.get("available", True))


def _video_message_store_available(entry: BticinoC300XConfigEntry) -> bool:
    messages = getattr(entry.runtime_data, "answering_machine_messages", {})
    return not isinstance(messages, dict) or bool(messages.get("available", True))


async def _async_ensure_gui_function_patch(entry: BticinoC300XConfigEntry) -> None:
    if entry_gui_function_patch_active(entry):
        return
    try:
        await async_refresh_qml_patch_status(entry)
    except C300XAgentApiError as err:
        raise HomeAssistantError("C300X Display patch status refresh failed") from err
    if not entry_gui_function_patch_active(entry):
        raise HomeAssistantError(
            "The C300X Display patch is required for this action"
        )


class C300XC100XDisplayButton(C300XEntity, ButtonEntity):
    """Activate or restore the C100X display pages; the agent reboots the station once idle."""

    _attr_entity_category = EntityCategory.CONFIG
    _key = ""
    _flag = ""

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, self._key)

    @property
    def available(self) -> bool:
        """Return true while the agent offers this action."""

        status = c100x_display_status(getattr(self._entry.runtime_data, "capabilities", {}))
        return super().available and status is not None and status.get(self._flag) is True

    async def _async_call(self) -> None:
        raise NotImplementedError

    async def async_press(self) -> None:
        """Ask the agent; it reboots the station only while it is idle."""

        try:
            await self._async_call()
        except C300XAgentApiError as err:
            raise HomeAssistantError(f"C100X display action {self._flag} was refused: {err}") from err
        async_follow_c100x_display(self.hass, self._entry)


class C300XActivateDisplayPagesButton(C300XC100XDisplayButton):
    """Install the Home Assistant pages on the C100X display."""

    _attr_translation_key = "activate_display_pages"
    _key = "activate_display_pages"
    _flag = "activate"

    async def _async_call(self) -> None:
        await self._entry.runtime_data.api.async_c100x_display_activate()


class C300XRestoreDisplayPagesButton(C300XC100XDisplayButton):
    """Bring back the original C100X display."""

    _attr_translation_key = "restore_display_pages"
    _key = "restore_display_pages"
    _flag = "restore"

    async def _async_call(self) -> None:
        await self._entry.runtime_data.api.async_c100x_display_restore()
