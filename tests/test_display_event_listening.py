"""Dashboard changes are not reported to a station where no page shows them."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from custom_components.bticino_c300x import display_bridge_notify
from custom_components.bticino_c300x import webhook as webhook_module
from custom_components.bticino_c300x.const import (
    CONF_SHARED_SECRET,
    HEADER_SHARED_SECRET,
)
from custom_components.bticino_c300x.data import BticinoC300XRuntimeData


class _Hass:
    """Runs a scheduled job as a task, as Home Assistant does."""

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task] = []

    def add_job(self, target, *args) -> None:
        self.tasks.append(asyncio.ensure_future(target(*args)))

    async def settle(self) -> None:
        while self.tasks:
            await self.tasks.pop()


class _Request:
    method = "POST"
    headers = {HEADER_SHARED_SECRET: "secret"}
    content_length = None

    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode()
        self.content = self

    async def read(self, size: int = -1) -> bytes:
        return self._raw

    async def iter_chunked(self, size: int):
        yield self._raw

    async def json(self) -> dict:
        return json.loads(self._raw)


def _station(listening):
    """A runtime whose agent answers each event with the next value of `listening`."""

    posted: list[str] = []
    answers = iter(listening)

    async def post(topic, *, unread=None):
        posted.append(topic)
        return {"ok": True, "revision": len(posted), "topic": topic, "listening": next(answers)}

    runtime = SimpleNamespace(
        api=SimpleNamespace(async_notify_display_bridge_event=post),
        capabilities={}, resources=SimpleNamespace(closed=False, display_bridge_registration_pending=False),
        display_bridge_alarm_notify_pending=False, display_bridge_notify_dirty=False,
        display_bridge_notify_messages=False, display_notifications=None,
        display_bridge_alarm_unheard=False, display_bridge_requests=0,
    )
    entry = SimpleNamespace(entry_id="front", runtime_data=runtime, data={CONF_SHARED_SECRET: "secret"}, options={})
    return entry, runtime, posted


async def _change(hass, entry, **kwargs) -> None:
    display_bridge_notify.async_schedule_display_bridge_notify(hass, entry, **kwargs)
    await hass.settle()


async def _display_request(hass, entry, monkeypatch) -> None:
    async def status(_hass, _entry):
        return {"ok": True}

    monkeypatch.setattr(webhook_module, "async_status", status)
    response = await webhook_module._async_handle_webhook(hass, entry, _Request({"type": "status"}))
    assert response.status == 200


def test_runtime_data_starts_reporting() -> None:
    fields = BticinoC300XRuntimeData.__dataclass_fields__
    assert fields["display_bridge_alarm_unheard"].default is False
    assert fields["display_bridge_requests"].default == 0


def test_changes_stop_while_no_page_listens_and_resume_with_a_display_request(monkeypatch) -> None:
    async def run() -> None:
        hass = _Hass()
        entry, runtime, posted = _station([True, False, True, True])
        # A page shows the dashboard: every change is reported.
        await _change(hass, entry)
        assert posted == ["alarm"] and not runtime.display_bridge_alarm_unheard
        # The page was left. The station says so with the next report...
        await _change(hass, entry)
        assert posted == ["alarm"] * 2 and runtime.display_bridge_alarm_unheard
        # ...and a hundred changes later nothing more was sent to it.
        for _ in range(100):
            await _change(hass, entry)
        assert posted == ["alarm"] * 2
        # What the home page shows is always reported.
        await _change(hass, entry, notifications=True)
        assert posted == ["alarm"] * 2 + ["notifications"] and runtime.display_bridge_alarm_unheard
        # A page opens: its request ends the pause before it is answered.
        await _display_request(hass, entry, monkeypatch)
        assert not runtime.display_bridge_alarm_unheard and runtime.display_bridge_requests == 1
        await _change(hass, entry)
        assert posted[-1] == "alarm" and len(posted) == 4

    asyncio.run(run())


def test_a_display_request_during_the_report_keeps_reporting(monkeypatch) -> None:
    async def run() -> None:
        hass = _Hass()
        entry, runtime, posted = _station([False])
        reporting = asyncio.Event()
        release = asyncio.Event()
        post = runtime.api.async_notify_display_bridge_event

        async def slow(topic, *, unread=None):
            reporting.set()
            await release.wait()
            return await post(topic, unread=unread)

        runtime.api.async_notify_display_bridge_event = slow
        display_bridge_notify.async_schedule_display_bridge_notify(hass, entry)
        await reporting.wait()
        # The page asked while the station's "nobody listens" was on its way:
        # that answer describes the time before the request.
        await _display_request(hass, entry, monkeypatch)
        release.set()
        await hass.settle()
        assert posted == ["alarm"] and not runtime.display_bridge_alarm_unheard

    asyncio.run(run())

