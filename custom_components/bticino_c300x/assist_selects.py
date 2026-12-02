"""The Assist settings of the station: which assistant, and when speech counts as over.

Both are the select entities of Home Assistant's pipeline component, on the
station's device. The satellite finds them by their unique ids.
"""

from __future__ import annotations

from homeassistant.components.assist_pipeline.select import (
    AssistPipelineSelect,
    VadSensitivitySelect,
)
from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant

from .assist_support import ASSIST_KEY, assist_unique_id
from .const import DOMAIN
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry


def assist_selects(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> list[SelectEntity]:
    """The two selects of a station that is an Assist satellite."""

    return [C300XAssistPipelineSelect(hass, entry), C300XAssistVadSensitivitySelect(hass, entry)]


class _SettingKeptInHomeAssistant(C300XEntity):
    """A choice Home Assistant keeps itself: readable also while the station is away."""

    @property
    def available(self) -> bool:
        return True


class C300XAssistPipelineSelect(_SettingKeptInHomeAssistant, AssistPipelineSelect):
    """The assistant the station talks to."""

    def __init__(self, hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, ASSIST_KEY)
        # Sets the unique id: the satellite's, followed by "-pipeline".
        AssistPipelineSelect.__init__(self, hass, DOMAIN, assist_unique_id(entry))


class C300XAssistVadSensitivitySelect(_SettingKeptInHomeAssistant, VadSensitivitySelect):
    """How long a pause ends what was said."""

    def __init__(self, hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, ASSIST_KEY)
        # Sets the unique id: the satellite's, followed by "-vad_sensitivity".
        VadSensitivitySelect.__init__(self, hass, assist_unique_id(entry))
