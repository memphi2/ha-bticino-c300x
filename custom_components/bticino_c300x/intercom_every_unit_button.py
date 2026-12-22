"""The station's General call and Pager buttons: the station calls every indoor unit.

As on the station's display: the general call rings every indoor unit of the
apartment, the pager pages them; the first unit that answers talks with the
station. Both target no single unit, so they belong to the station. The
station's ``intercom_call`` event entity follows the call with ``kind``
``general`` or ``pager`` and ``peer`` set once a unit answers.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity

from .api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XStationBusyError,
)
from .capabilities import intercom_call_every_unit_supported
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import home_assistant_error

# The agent's kind -> the button's translation key.
KINDS = {"general": "intercom_general_call", "pager": "intercom_pager_call"}
# The agent's refusal -> the translated exception.
_REFUSALS = {
    "own_where_unknown": "intercom_call_own_address_unknown",
    "station_state_unknown": "intercom_call_state_unknown",
}


def intercom_every_unit_buttons(entry: BticinoC300XConfigEntry) -> list[ButtonEntity]:
    """The station's General call and Pager buttons, each with its capability."""

    capabilities = getattr(entry.runtime_data, "capabilities", {})
    return [C300XIntercomEveryUnitButton(entry, kind) for kind in KINDS
            if intercom_call_every_unit_supported(capabilities, kind)]


class C300XIntercomEveryUnitButton(C300XEntity, ButtonEntity):
    """The station calls every indoor unit, with a general call or the pager."""

    def __init__(self, entry: BticinoC300XConfigEntry, kind: str) -> None:
        super().__init__(entry, KINDS[kind])
        self._kind = kind
        self._attr_entity_registry_enabled_default = kind != "pager"
        self._attr_translation_key = KINDS[kind]

    async def async_press(self) -> None:
        """Ask the station to call every unit; a refusal names its cause."""

        try:
            await self._entry.runtime_data.api.async_intercom_call_every_unit(self._kind)
        except C300XStationBusyError as err:
            raise home_assistant_error("intercom_call_busy", entry=self._entry) from err
        except C300XAgentApiConnectionError as err:
            key = (f"intercom_{self._kind}_not_configured" if err.agent_state == "not_configured"
                   else _REFUSALS.get(err.agent_state or "", "intercom_every_unit_failed"))
            raise home_assistant_error(key, entry=self._entry) from err
        except C300XAgentApiError as err:
            raise home_assistant_error("intercom_every_unit_failed", entry=self._entry) from err
