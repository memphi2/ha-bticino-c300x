"""The learned hum profile as a diagnostic sensor on the station device.

Its state is when the hum was learned, its attributes what learning
measured. Learning saves the profile in the options, which reloads the
entry, so the sensor reads the options and needs no update of its own.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from .doorstation_audio import async_hum_notch_offered, doorstation_hum_profile
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry


async def async_hum_profile_sensors(entry: BticinoC300XConfigEntry) -> list[SensorEntity]:
    """The sensor, where the agent sets learned hum notches."""

    if not await async_hum_notch_offered(entry):
        return []
    return [C300XHumProfileSensor(entry)]


class C300XHumProfileSensor(C300XEntity, SensorEntity):
    """When the hum filter was learned; unknown before."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False
    _attr_translation_key = "hum_profile"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "hum_profile")

    @property
    def native_value(self) -> datetime | None:
        profile = doorstation_hum_profile(self._entry)
        learned_at = profile.get("learned_at") if profile is not None else None
        return dt_util.parse_datetime(learned_at) if isinstance(learned_at, str) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The hum's fundamental and highest line, how many lines and how much learning lowered them."""

        profile = doorstation_hum_profile(self._entry)
        if profile is None:
            return None
        return {
            "fundamental_hz": profile["step_mhz"] / 1000,
            "top_hz": profile["top_hz"],
            "lines": profile.get("lines"),
            "strongest_db": profile.get("strongest_db"),
            "reduction_db": profile.get("reduction_db"),
        }
