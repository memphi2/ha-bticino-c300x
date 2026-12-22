"""The "Save images" switch of each device that has a camera."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .agent_contracts import OutdoorUnit
from .const import SIGNAL_ACCESSORY_CAMERAS
from .entity import C300XEntity, supports_capability
from .entry_config import entry_video_enabled
from .entry_types import BticinoC300XConfigEntry
from .identity import accessory_identifier, station_id_known, station_unique_id
from .media_owner import STATION, accessory_owner, unit_owner
from .snapshots import SIGNAL_SNAPSHOT_CHANGED, get_snapshots
from .unit_entity import C300XUnitEntity, DeviceInfo, async_track_outdoor_units


class _SaveImagesSwitch(SwitchEntity):
    """Saving on: this device's images are kept and shown. Off: neither, files stay."""

    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:camera-burst"
    _attr_translation_key = "save_images"
    _entry: BticinoC300XConfigEntry
    _owner: str

    @property
    def available(self) -> bool:
        manager = get_snapshots(self.hass, self._entry.entry_id) if self.hass else None
        return manager is not None and not manager.closed

    @property
    def is_on(self) -> bool | None:
        manager = get_snapshots(self.hass, self._entry.entry_id) if self.hass else None
        return manager.saves(self._owner) if manager else None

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
            await manager.async_set_saving(self._owner, enabled)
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


class C300XSnapshotSwitch(_SaveImagesSwitch, C300XEntity):
    """The station's switch: its own captures and the cameras on its device."""

    _attr_translation_key = "stream_snapshots"
    _owner = STATION

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, "stream_snapshots")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why the last visitor image could not be taken; absent after a success.

        The frontend shows a null attribute as "Unknown", which a working
        capture is not. The codes are translated under ``state_attributes``.
        """

        manager = get_snapshots(self.hass, self._entry.entry_id) if self.hass else None
        cause = manager.capture.last_failure if manager else None
        return {"last_failure": cause} if cause else {}


class C300XUnitSaveImagesSwitch(_SaveImagesSwitch, C300XUnitEntity):
    """An outdoor unit's switch: its stills and the station images of its calls."""

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        C300XUnitEntity.__init__(self, entry, unit, "save_images")
        self._owner = unit_owner(unit.id)


class C300XAccessorySaveImagesSwitch(_SaveImagesSwitch, C300XEntity):
    """The switch of a TVCC or VDE camera on its own accessory device."""

    def __init__(self, entry: BticinoC300XConfigEntry, kind: str, address: str) -> None:
        source_id = f"{kind}_{address.replace('#', '_')}"
        C300XEntity.__init__(self, entry, f"save_images_{source_id}")
        self._attr_unique_id = station_unique_id(entry, f"save_images_{source_id}")
        self._attr_device_info = DeviceInfo(identifiers={accessory_identifier(entry, kind, address)})
        self._owner = accessory_owner(source_id)

    @property
    def device_info(self) -> DeviceInfo:
        return self._attr_device_info  # type: ignore[return-value]


def async_add_save_images_switches(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, entities: list[SwitchEntity],
    add_entities: Any,
) -> None:
    """The station's switch, one per outdoor unit and one per accessory device with a camera."""

    if not entry_video_enabled(entry) or not supports_capability(entry, "doorbell_video"):
        return
    entities.append(C300XSnapshotSwitch(entry))
    if not station_id_known(entry):
        return
    runtime = entry.runtime_data
    added: set[tuple[str, str]] = set()

    def cameras() -> list[SwitchEntity]:
        # Only where the camera catalog placed a camera on the device.
        new = sorted(set(getattr(runtime, "accessory_cameras", ())) - added)
        added.update(new)
        return [C300XAccessorySaveImagesSwitch(entry, kind, address) for kind, address in new]

    @callback
    def cameras_changed(entry_id: str) -> None:
        if entry_id == entry.entry_id and entry.runtime_data is runtime and (new := cameras()):
            add_entities(new)

    entities.extend(cameras())
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_ACCESSORY_CAMERAS, cameras_changed))

    def build(unit: OutdoorUnit) -> list[Entity]:
        return [C300XUnitSaveImagesSwitch(entry, unit)]

    async_track_outdoor_units(hass, entry, add_entities, build)
