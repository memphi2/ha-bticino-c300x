"""Agent events the way the station sends them.

Each one goes through the integration's webhook handler: it feeds the call
registry on the event loop and fires the event on a real Home Assistant bus.
"""

from __future__ import annotations

import itertools
import json
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.bticino_c300x import webhook as webhook_module
from custom_components.bticino_c300x.const import (
    CONF_EVENT_WEBHOOK_TOKEN,
    HEADER_EVENT_TOKEN,
)
from custom_components.bticino_c300x.data import C300XEventState

_TOKEN = "event-token"
_IDS = itertools.count(1)


class _Content:
    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    async def read(self, size: int = -1) -> bytes:
        return self._raw if size is None or size < 0 else self._raw[:size]

    async def iter_chunked(self, size: int):  # noqa: ANN201 - aiohttp's StreamReader
        yield self._raw


class _Request:
    method = "POST"

    def __init__(self, payload: dict[str, Any]) -> None:
        self._raw = json.dumps(payload).encode()
        self.headers = {HEADER_EVENT_TOKEN: _TOKEN}
        self.content = _Content(self._raw)

    @property
    def content_length(self) -> int:
        return len(self._raw)


def connect(monkeypatch: Any, hass: HomeAssistant, entry: Any) -> None:
    """Let the entry take agent events on this Home Assistant instance."""

    entry.data[CONF_EVENT_WEBHOOK_TOKEN] = _TOKEN
    if not isinstance(getattr(entry.runtime_data, "event_state", None), C300XEventState):
        entry.runtime_data.event_state = C300XEventState()
    # A refresh the registry asks for reads the station: not here.
    entry.async_create_background_task = lambda _hass, coro, _name, *, eager_start=False: coro.close()
    monkeypatch.setattr(webhook_module, "resolve_doorbell_camera_entity_id", lambda *_: None)
    monkeypatch.setattr(webhook_module, "event_device_id", lambda *_: None)


async def agent_event(hass: HomeAssistant, entry: Any, event_type: str, data: dict[str, Any]) -> None:
    """One agent event, e.g. ``doorbell.pressed``, through the webhook handler."""

    payload = {"event_id": f"native-test-{next(_IDS)}", "type": event_type, "data": data}
    response = await webhook_module._async_handle_agent_event(
        hass, entry, entry.runtime_data.event_state, _Request(payload),  # type: ignore[arg-type]
    )
    assert response.status == 200


def view_frame(where: str, shows: str | None, shows_unit: str | None = None, **call: Any) -> dict[str, Any]:
    """The data of a view frame's doorbell.view_requested, as the agent resolved it."""

    data: dict[str, Any] = {"raw": f"*8*1#5#4#{where}*11##", **call}
    if shows is not None:
        data["shows"] = shows
    if shows_unit is not None:
        data["shows_unit"] = shows_unit
    return data
