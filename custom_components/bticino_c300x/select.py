"""Select entities for BTicino C300X."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import C300XAgentApiError
from .assist_support import entry_assist_satellite_supported
from .const import (
    DOMAIN,
    EVENT_AGENT_EVENT_RECEIVED,
    SIGNAL_AGENT_INFO_CHANGED,
    SIGNAL_FORWARDING_CHANGED,
    SIGNAL_SETTING_STATE,
    SMARTPHONE_FORWARDING_MODES,
)
from .entity import C300XEntity, supports_capability
from .entity import (
    async_refresh_initial_states as _async_refresh_initial_states,
)
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .forwarding import coerce_forwarding_mode_state, forwarding_state_from_value
from .select_mqtt import C300XMqttBridgeSelect, mqtt_bridge_supported

if TYPE_CHECKING:
    from homeassistant.core import Event

PARALLEL_UPDATES = 1


# The options are the agent's mode keys; their texts come from the state
# translations. "unprovisioned" -- a device with no smartphone pairing at
# all -- is a state the agent reports but not a mode that can be chosen, so
# it is not an option: the entity state is then unknown and the value is
# surfaced through extra_state_attributes and media readiness instead. Do
# not add it to the options: Home Assistant only rejects an unselectable
# option while it is absent from the list.


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up C300X select entities."""

    entities: list[SelectEntity] = []
    if supports_capability(entry, "smartphone_forwarding"):
        entities.append(C300XSmartphoneForwardingModeSelect(entry))
    if entities:
        await _async_refresh_initial_states(entities)
        async_add_entities(entities)
    if mqtt_bridge_supported(entry):
        # No read here: the select reads the station when Home Assistant adds
        # it, which a disabled select never reaches.
        async_add_entities([C300XMqttBridgeSelect(entry)])
    if entry_assist_satellite_supported(entry):
        # Loaded only where the station is an Assist satellite: the selects are
        # those of Home Assistant's pipeline component.
        from .assist_selects import assist_selects  # noqa: PLC0415

        async_add_entities(assist_selects(hass, entry))


class C300XSmartphoneForwardingModeSelect(C300XEntity, SelectEntity):
    """Select the C300X smartphone forwarding mode."""

    _attr_should_poll = False
    _attr_translation_key = "smartphone_forwarding_mode"
    _attr_options = list(SMARTPHONE_FORWARDING_MODES)

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "smartphone_forwarding_mode")
        self._mode: int | None = None
        self._state = "unknown"
        self._attr_available = True
        self._state_generation = 0

    @property
    def current_option(self) -> str | None:
        """Return the current forwarding mode."""

        return self._state if self._state in SMARTPHONE_FORWARDING_MODES else None

    @property
    def extra_state_attributes(self) -> dict[str, str | int | None]:
        """Return raw forwarding state metadata."""

        return {"mode": self._mode, "state": self._state}

    async def async_select_option(self, option: str) -> None:
        """Set the forwarding mode."""

        if option not in SMARTPHONE_FORWARDING_MODES:
            return
        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_set_smartphone_forwarding_mode(
                option
            )
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X smartphone forwarding update failed") from err
        if generation == self._state_generation:
            self._state_generation += 1
            self._apply_status(status)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh forwarding state through the active read-only endpoint."""

        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_smartphone_forwarding_status()
        except C300XAgentApiError:
            if generation == self._state_generation:
                self._attr_available = False
            return
        if generation == self._state_generation:
            self._apply_status(status)

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        """Take a reading from the agent, whether asked for or pushed."""

        mode = status.get("mode")
        state = status.get("state")
        self._mode = mode if isinstance(mode, int) else None
        self._state = state if isinstance(state, str) else "unknown"
        # The shared state store holds a real forwarding state or nothing:
        # "unknown" is this class's display sentinel for "no reading", and
        # readiness must not score it as a real non-Home-Assistant mode. It
        # must not clear a known state either -- the webhook preserves that
        # on an unparseable push, and the push callback runs synchronously
        # right afterwards on the very same store.
        forwarding_state = forwarding_state_from_value(self._state)
        event_state = self._entry.runtime_data.event_state
        if forwarding_state not in (
            None, getattr(event_state, "smartphone_forwarding_mode", None)
        ):
            event_state.smartphone_forwarding_mode = forwarding_state
            # Media readiness reads the store; a reading that did not come
            # with a device event would otherwise not reach it.
            if self.hass is not None:
                async_dispatcher_send(
                    self.hass, SIGNAL_FORWARDING_CHANGED, self._entry.entry_id
                )
        self._attr_available = forwarding_state is not None and status.get("available") is not False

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
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_AGENT_INFO_CHANGED, self._handle_agent_restarted
            )
        )

    @callback
    def _handle_agent_restarted(self, entry_id: str) -> None:
        """Ask again: a restarted agent reads the mode without reporting it.

        The read also lets the agent switch its Ring Call receiver to match.
        """

        if entry_id != self._entry.entry_id:
            return
        self._cancel_reconnect_refresh()
        self._reconnect_refresh_task = self.hass.async_create_background_task(
            self._async_refresh_after_reconnect(),
            f"{DOMAIN}_refresh_after_restart_{self._attr_unique_id}",
        )

    @callback
    def _handle_agent_event(self, event: Event) -> None:
        event_type = agent_event_key(event.data) or ""
        self._handle_setting_state(event.data.get("entry_id"), event_type, event.data)

    @callback
    def _handle_setting_state(self, entry_id: str | None, event_type: str, data: Any) -> None:
        if entry_id != self._entry.entry_id or not isinstance(data, Mapping):
            return
        if event_type != "smartphone_forwarding_changed":
            return
        status = _normalize_smartphone_forwarding_event(data)
        if data.get("available") is not False and status["state"] == "unknown":
            return
        self._state_generation += 1
        if data.get("available") is False:
            self._attr_available = False
        else:
            self._apply_status(status)
        self.async_write_ha_state()


def _normalize_smartphone_forwarding_event(
    payload: Mapping[str, Any],
) -> dict[str, str | int | None]:
    return coerce_forwarding_mode_state(payload.get("mode"), payload.get("state"))
