"""Which outdoor unit a station view frame shows, decided as the agent does."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_VIEW_FRAME = "*8*1#5#4#"


def view_frame_where(data: Mapping[str, Any]) -> str | None:
    """The address a view frame (*8*1#5#4#<where>*...##) of an agent event shows."""

    payload = data.get("data")
    raw = payload.get("raw") if isinstance(payload, Mapping) else None
    if not isinstance(raw, str) or not raw.startswith(_VIEW_FRAME):
        return None
    return raw[len(_VIEW_FRAME):].partition("*")[0] or None


def frame_unit(registry: Any, where: str) -> str:
    """The unit id the agent resolves a frame address to (outdoor_units.c note_caller).

    Its full address first; then a unit with the same plain action address
    (for a qualified frame only one whose own address is plain), the default
    unit before the others; else the address itself with '_' for '#', the id
    of a unit the agent knows or would add.
    """

    units = list(registry.units.values())
    for unit in units:
        if unit.where == where:
            return str(unit.id)
    action = where.partition("#")[0]
    qualified = action != where
    found: str | None = None
    for unit in units:
        if unit.action_where != action or (qualified and unit.where != unit.action_where):
            continue
        if unit.id == registry.default_unit:
            return str(unit.id)
        found = found or str(unit.id)
    return found or where.replace("#", "_")


def frame_shows_unit(entry: Any, unit_id: str | None, where: str) -> bool:
    """Whether a view frame shows this unit, not another unit or a camera."""

    from .call_sync import entry_call_registry

    registry = entry_call_registry(entry)
    return unit_id is not None and registry is not None and frame_unit(registry, where) == unit_id


class ViewFrameWatch:
    """The view frames the station sends while a recording runs."""

    _MAX = 16

    def __init__(self, hass: Any, entry_id: str) -> None:
        from .const import EVENT_AGENT_EVENT_RECEIVED

        self.entry_id = entry_id
        self.wheres: set[str] = set()
        self.overflow = False
        bus = getattr(hass, "bus", None)
        self._unsubscribe = bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._event) if bus is not None else None

    def _event(self, event: Any) -> None:
        from .event_payload import agent_event_key

        if event.data.get("entry_id") != self.entry_id or agent_event_key(event.data) != "doorbell_view_requested":
            return
        if (where := view_frame_where(event.data)) is not None:
            if len(self.wheres) >= self._MAX and where not in self.wheres:
                self.overflow = True
            else:
                self.wheres.add(where)

    def close(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def contradicts(self, entry: Any, unit_id: str | None) -> bool:
        """Whether the display showed something else than this unit meanwhile."""

        return self.overflow or any(not frame_shows_unit(entry, unit_id, where) for where in self.wheres)
