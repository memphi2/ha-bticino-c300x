"""Track estimated stair light state from OpenWebNet press events."""

from __future__ import annotations

import re
from asyncio import TimerHandle
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)

from .api_errors import C300XAgentApiError
from .const import CONF_STAIR_LIGHT_ON_TIME, DOMAIN
from .entry_config import entry_config_value

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .api import C300XAgentApi
    from .entry_types import BticinoC300XConfigEntry

MAX_STAIR_LIGHT_ON_TIME = 3600
STAIR_LIGHT_ON = "stair_light_on"
STAIR_LIGHT_RETRIGGER_EVENT = "stair_light.retriggered"
# The native event parser accepts WHERE through C300X_MAX_ADDRESS_LEN - 1.
_BUS_ADDRESS_RE = re.compile(r"[0-9#]{1,31}")


def stair_light_seconds(value: object) -> int | None:
    """Return whole seconds in range, or None for invalid settings."""
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value <= MAX_STAIR_LIGHT_ON_TIME
        and value == int(value)
    ):
        return int(value)
    return None


def configured_stair_light_seconds(entry: BticinoC300XConfigEntry) -> int:
    """Return the duration configured for all stair light addresses on this station."""
    return stair_light_seconds(entry_config_value(entry, CONF_STAIR_LIGHT_ON_TIME)) or 0


def bus_stair_light_address(value: object) -> str | None:
    """Keep the exact WHERE segment; never infer a different address."""
    return value if isinstance(value, str) and _BUS_ADDRESS_RE.fullmatch(value) else None


async def async_refresh_stair_light_capability(api: C300XAgentApi, capabilities: dict[str, Any]) -> None:
    """Read again where the agent switches the stair light without an address."""
    try:
        setup = await api.async_validate_setup()
    except C300XAgentApiError:
        return
    capability = setup.get("capabilities", {}).get("stair_light")
    if isinstance(capability, dict) and isinstance(capabilities.get("stair_light"), dict):
        capabilities["stair_light"] = capability


class StairLightTimer:
    """One monotonic, retriggerable timer per active address, owned by the webhook."""

    def __init__(self, hass: HomeAssistant, entry_id: str, seconds: int) -> None:
        self._hass = hass
        self._signal = f"{DOMAIN}_stair_light_timer_{entry_id}"
        self._seconds = seconds
        self._pending: dict[str, TimerHandle] = {}

    def is_on(self, address: str) -> bool:
        return address in self._pending

    @callback
    def subscribe(self, target: Callable[[str, bool], None]) -> Callable[[], None]:
        return async_dispatcher_connect(self._hass, self._signal, target)

    @callback
    def pulse(self, address: str) -> None:
        previous = self._pending.pop(address, None)
        if previous is not None:
            previous.cancel()
        self._pending[address] = self._hass.loop.call_later(self._seconds, self._expire, address)
        if previous is None:
            async_dispatcher_send(self._hass, self._signal, address, True)

    @callback
    def _expire(self, address: str) -> None:
        self._pending.pop(address)
        async_dispatcher_send(self._hass, self._signal, address, False)

    @callback
    def close(self) -> None:
        for timer in self._pending.values():
            timer.cancel()
        self._pending.clear()


def entry_stair_light_timer(entry: BticinoC300XConfigEntry) -> StairLightTimer | None:
    """Find the tracker for this entry's current runtime, if enabled."""
    runtime = getattr(entry, "runtime_data", None)
    return getattr(getattr(runtime, "event_state", None), "stair_light_timer", None)
