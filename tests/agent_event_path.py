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


class FakeAgent:
    """The agent's call list (``GET /api/v1/calls``) as the agent keeps it.

    It sees every event the test sends, also one that never reaches Home
    Assistant (``agent_only``): as the agent sees every bus frame. Per call it
    keeps what the view frames since the call started showed, as
    native_agent/src/call_table.c does (``display_other``).
    """

    def __init__(self) -> None:
        self.calls: dict[str, dict[str, Any]] = {}
        self.display_field = True
        self.error: BaseException | None = None
        self.hang = False

    @staticmethod
    def _shown(call: dict[str, Any], unit: str | None) -> None:
        if unit is None or call["shown"] not in (None, unit):
            call["other"] = True
        else:
            call["shown"] = unit

    def _end_views(self, keep: str | None = None) -> None:
        # The station shows one view at a time (call_table.c view_started).
        for kept in self.calls.values():
            if kept["kind"] == "view" and kept["state"] == "viewing" and kept["call_id"] != keep:
                kept["state"] = "ended"

    def see(self, event_type: str, data: dict[str, Any]) -> None:
        call_id = data.get("call_id")
        call = self.calls.get(call_id) if isinstance(call_id, str) else None
        if event_type == "doorbell.pressed" and isinstance(call_id, str):
            call = self.calls.setdefault(call_id, {"call_id": call_id, "kind": "ring", "state": "ringing",
                                                   "shown": None, "other": False})
            # Each press starts without a unit (call_table.c c300x_calls_ring).
            call.update(press_seq=data.get("press_seq"), unit=None, attribution="pending")
        elif event_type == "call.caller_identified" and call is not None:
            unit, attribution = data.get("unit"), data.get("attribution")
            if attribution == "caller_frame" and (unit, attribution) != (call["unit"], call["attribution"]):
                # A caller frame names the call's unit (call_table.c name_unit).
                self._shown(call, unit)
            call.update(unit=unit, attribution=attribution, press_seq=data.get("press_seq"))
        elif event_type == "call.view_started" and isinstance(call_id, str):
            self._end_views(call_id)
            self.calls.setdefault(call_id, {"call_id": call_id, "kind": "view", "state": "viewing",
                                            "unit": data.get("unit"), "attribution": "caller_frame",
                                            "shown": None, "other": False})
        elif event_type == "call.ended" and call is not None:
            call["state"] = "ended"
        elif event_type == "doorbell.view_requested" and str(data.get("raw", "")).startswith("*8*1#5#"):
            shown = data.get("shows_unit") if data.get("shows") == "unit" else None
            if shown is not None and not any(kept["kind"] == "view" and kept["state"] == "viewing"
                                             and kept["unit"] == shown for kept in self.calls.values()):
                # The agent opens a view of that unit itself; its call.view_started
                # may never reach Home Assistant.
                self._end_views()
                view = f"fake-view-{len(self.calls) + 1}"
                self.calls[view] = {"call_id": view, "kind": "view", "state": "viewing", "unit": shown,
                                    "attribution": "caller_frame", "shown": None, "other": False}
            for kept in self.calls.values():
                if kept["state"] != "ended":
                    self._shown(kept, shown)
        elif event_type == "agent.restarted":
            self.calls.clear()

    def payload(self) -> dict[str, Any]:
        live = [call for call in self.calls.values() if call["state"] != "ended"]
        current = next((call for call in reversed(live) if call["kind"] == "ring"), live[-1] if live else None)
        listed = []
        for call in reversed(self.calls.values()):
            item = {key: value for key, value in call.items() if key not in {"shown", "other"}}
            if self.display_field:
                item["display_other"] = (call["other"] or call.get("unit") is None
                                         or call["shown"] not in (None, call.get("unit")))
            listed.append(item)
        return {"current_call_id": current["call_id"] if current else None, "calls": listed}

    async def async_calls(self) -> Any:
        import asyncio

        from custom_components.bticino_c300x._api_calls import normalize_calls

        if self.hang:
            await asyncio.Event().wait()
        if self.error is not None:
            raise self.error
        return normalize_calls(self.payload())


def fake_agent(entry: Any) -> FakeAgent:
    """The entry's fake agent, set up by connect()."""

    return entry.runtime_data.fake_agent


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
    entry.runtime_data.fake_agent = agent = FakeAgent()
    if getattr(entry.runtime_data, "api", None) is not None:
        monkeypatch.setattr(entry.runtime_data.api, "async_calls", agent.async_calls, raising=False)
    if not isinstance(getattr(entry.runtime_data, "event_state", None), C300XEventState):
        entry.runtime_data.event_state = C300XEventState()
    # A refresh the registry asks for reads the station: not here.
    entry.async_create_background_task = lambda _hass, coro, _name, *, eager_start=False: coro.close()
    monkeypatch.setattr(webhook_module, "resolve_doorbell_camera_entity_id", lambda *_: None)
    monkeypatch.setattr(webhook_module, "event_device_id", lambda *_: None)


async def agent_event(
    hass: HomeAssistant, entry: Any, event_type: str, data: dict[str, Any], *, agent_sees: bool = True,
) -> None:
    """One agent event, e.g. ``doorbell.pressed``, through the webhook handler.

    ``agent_sees=False`` leaves the fake agent's call list as it is: for a
    test of Home Assistant's own bookkeeping only.
    """

    assert event_type != "doorbell.pressed" or (
        data.get("unit") is None and data.get("attribution") in (None, "pending")
    ), "the agent sends every press pending (http_calls.c ring_fields): use ring_press"
    if agent_sees:
        agent_only(entry, event_type, data)
    payload = {"event_id": f"native-test-{next(_IDS)}", "type": event_type, "data": data}
    response = await webhook_module._async_handle_agent_event(
        hass, entry, entry.runtime_data.event_state, _Request(payload),  # type: ignore[arg-type]
    )
    assert response.status == 200


async def ring_press(
    hass: HomeAssistant, entry: Any, call_id: str, press_seq: int = 1, unit: str | None = "20", *,
    attribution: str = "caller_frame", agent_sees: bool = True,
) -> None:
    """A press as the agent sends it: pending, then the caller frame's unit (or the default's)."""

    await agent_event(hass, entry, "doorbell.pressed", {
        "raw": "*8*1#1#4#21*11##", "call_id": call_id, "press_seq": press_seq, "unit": None,
        "attribution": "pending",
    }, agent_sees=agent_sees)
    if unit is not None and attribution != "pending":
        await agent_event(hass, entry, "call.caller_identified", {
            "call_id": call_id, "press_seq": press_seq, "unit": unit, "where": unit, "action_where": unit,
            "attribution": attribution, "raw": f"*8*9#1#4*{unit}##" if attribution == "caller_frame" else None,
        }, agent_sees=agent_sees)


def agent_only(entry: Any, event_type: str, data: dict[str, Any]) -> None:
    """An event the agent saw but never delivered (its callback queue full, the post lost)."""

    agent = getattr(entry.runtime_data, "fake_agent", None)
    if agent is not None:
        agent.see(event_type, data)


def view_frame(where: str, shows: str | None, shows_unit: str | None = None, **call: Any) -> dict[str, Any]:
    """The data of a view frame's doorbell.view_requested, as the agent resolved it."""

    data: dict[str, Any] = {"raw": f"*8*1#5#4#{where}*11##", **call}
    if shows is not None:
        data["shows"] = shows
    if shows_unit is not None:
        data["shows_unit"] = shows_unit
    return data
