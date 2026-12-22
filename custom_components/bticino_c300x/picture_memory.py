"""Remember the picture values the user set, per outdoor unit, and set them again.

The station applies its own brightness, contrast and saturation when a video
starts, so a value set in the card lasts only for that video. Home Assistant
keeps each value the agent confirmed, per outdoor unit, in its own store (not
in the entry options: a change there would reload the entry) and sets the
stored values again once the picture controls of the next video of that unit
are available. The values the station reported first in a video are kept in
memory, so a reset can put them back.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, NamedTuple

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .call_sync import entry_call_registry
from .camera_picture import CONTROLS, camera_picture
from .const import DOMAIN
from .exceptions import service_validation_error

DATA_PICTURE_MEMORY = "picture_memory"
_LOGGER = logging.getLogger(__name__)


def _store(hass: Any, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.picture", private=True, atomic_writes=True)


def _valid(value: Any) -> bool:
    return type(value) is int and value in range(0, 101, 10)


class _Scope(NamedTuple):
    session: object | None
    call_id: str | None
    press: int | None
    unit: str | None


class PictureMemory:
    """The stored picture values of one station, and its running video's."""

    def __init__(self, hass: Any, entry: Any) -> None:
        self.entry = entry
        self.store = _store(hass, entry.entry_id)
        # By outdoor unit id: the values the user set.
        self.values: dict[str, dict[str, int]] = {}
        # The running video: "ring" or "view", a token that changes with each
        # video, and the values the station reported first in it ({} when a
        # change came before any read).
        self.kind: str | None = None
        self.session: object | None = None
        self.start: dict[str, int] | None = None
        self._start_scope: _Scope | None = None
        self._lock = asyncio.Lock()

    async def load(self) -> None:
        data = await self.store.async_load()
        units = data.get("units") if isinstance(data, dict) else None
        for unit, saved in (units.items() if isinstance(units, dict) else ()):
            values = {key: value for key, value in saved.items()
                      if key in CONTROLS and _valid(value)} if isinstance(saved, dict) else {}
            if isinstance(unit, str) and values:
                self.values[unit] = values

    def begin(self, kind: str | None) -> object | None:
        """A video of this kind started, or (None) the video ended."""

        self.kind = kind
        self.session = object() if kind is not None else None
        self.start = None
        self._start_scope = None
        return self.session

    @property
    def scope(self) -> _Scope:
        """A new ring or view need not cause a media-state transition."""
        registry = entry_call_registry(self.entry)
        call = registry.current_call if registry else None
        unit = call.unit if call and call.kind == self.kind and call.media_unit_confirmed else None
        return _Scope(self.session, call.call_id if call else None, call.press_seq if call else None, unit)

    @asynccontextmanager
    async def transaction(self, unit: str | None, data: Mapping[str, Any]) -> AsyncIterator[_Scope]:
        """Serialize user actions with automatic restore, never across videos."""
        reset = data.get("reset")
        if reset and ("control" in data or "value" in data):
            raise service_validation_error("picture_reset_conflict")
        scope = self.scope
        if reset:
            if unit is None and scope.unit is None:
                raise service_validation_error("picture_target_mismatch")
        elif scope.session is None or (unit is not None and scope.unit != unit):
            raise service_validation_error("picture_target_mismatch")
        async with self._lock:
            if scope != self.scope:
                raise service_validation_error("picture_target_mismatch")
            yield scope

    def note(self, control: str | None, value: int | None, values: dict[str, int]) -> None:
        """A read (control None) or a change the agent confirmed."""

        if self.session is None:
            return
        scope = self.scope
        if self._start_scope != scope:
            self._start_scope = scope
            self.start = dict(values) if control is None else {}
        unit = scope.unit
        if control is None or unit is None or not _valid(value):
            return
        if self.values.get(unit, {}).get(control) == value:
            return
        self.values.setdefault(unit, {})[control] = value  # type: ignore[assignment]
        self.store.async_delay_save(self._payload, 1)

    async def async_apply(self, api: Any, session: object) -> None:
        """Set the stored values of the running video's unit; nothing is stored, nothing is sent."""

        scope = self.scope
        async with self._lock:
            saved = self.values.get(scope.unit or "")
            if saved and scope.session is session:
                await self._async_set(api, scope, saved)

    async def async_reset(self, api: Any, unit: str | None) -> dict[str, int]:
        """Forget the unit's values; in a video of it, put back the station's first values."""

        scope = self.scope
        unit = unit or scope.unit
        if unit is not None and self.values.pop(unit, None) is not None:
            self.store.async_delay_save(self._payload, 1)
        if unit != scope.unit or scope != self._start_scope or not self.start:
            return {}
        return await self._async_set(api, scope, self.start) or {}

    async def _async_set(
        self, api: Any, scope: _Scope, wanted: dict[str, int],
    ) -> dict[str, int] | None:
        """Set each wanted value that differs; a failure is only logged."""

        if self.scope != scope:
            return None
        try:
            current = await camera_picture(api, {})
        except HomeAssistantError as err:
            _LOGGER.debug("Could not read the picture values: %s", err)
            return None
        if self.scope != scope:
            return None
        self.note(None, None, current)
        for control in CONTROLS:
            value = wanted.get(control)
            if value is None or current[control] == value:
                continue
            try:
                current = await camera_picture(api, {"control": control, "value": value})
            except HomeAssistantError as err:
                _LOGGER.debug("Could not set the picture %s: %s", control, err)
            if self.scope != scope:
                return None
        return current

    def _payload(self) -> dict[str, Any]:
        return {"units": self.values}


def get_picture_memory(hass: Any, entry_id: str) -> PictureMemory | None:
    found = getattr(hass, "data", {}).get(DOMAIN, {}).get(DATA_PICTURE_MEMORY, {}).get(entry_id)
    return found if isinstance(found, PictureMemory) else None


async def async_setup_picture_memory(hass: Any, entry: Any) -> None:
    """Load the stored values once; a reload keeps the loaded memory."""

    memories = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_PICTURE_MEMORY, {})
    memory = memories.get(entry.entry_id)
    if memory is None:
        memory = PictureMemory(hass, entry)
        try:
            await memory.load()
        except Exception:  # noqa: BLE001 - an unreadable store only loses the saved picture
            _LOGGER.warning("Could not load the saved C300X picture values", exc_info=True)
        memories[entry.entry_id] = memory
    memory.entry = entry
    entry.async_on_unload(lambda: memory.begin(None))


async def async_remove_picture_memory(hass: Any, entry_id: str) -> None:
    """Remove the stored values of a removed entry."""

    memory = getattr(hass, "data", {}).get(DOMAIN, {}).get(DATA_PICTURE_MEMORY, {}).pop(entry_id, None)
    await (memory.store if isinstance(memory, PictureMemory) else _store(hass, entry_id)).async_remove()
