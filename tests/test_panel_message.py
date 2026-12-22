"""A short message from Home Assistant in the station's Smart Home panel."""

import asyncio
import unicodedata
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest
from homeassistant.components import notify as ha_notify
from homeassistant.core import Context
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import entity_component

from custom_components.bticino_c300x import display_notifications, notify, panel_session
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.panel_session import notice_text
from custom_components.bticino_c300x.schema_compat import vol
from custom_components.bticino_c300x.services import async_setup_services
from tests.test_identity_migration_registries import _hass
from tests.test_notify import monitor, notify_context
from tests.test_panel_transport import BINARY, TOKEN, Agent
from tests.test_panel_transport import panel_session as session


@pytest.fixture
def binary(tmp_path):
    path = tmp_path / "c300x-panel"
    path.write_bytes(BINARY)
    return path


@pytest.mark.parametrize(
    "message,line",
    [
        ("Pizza\tis\nhere", "Pizza is here"),
        ("  Tür\r\nauf\x07 ", "Tür auf"),
        ("Bus\x1b[31m 7:40", "Bus [31m 7:40"),
        ("Café 18°", "Cafe 18°"),
    ],
)
def test_a_message_becomes_one_panel_line(message, line):
    text = notice_text(message)
    assert text == line
    assert not any(c in text for c in "\t\r\n\x07\x1b")
    assert len(text.encode()) <= 48


def test_the_line_fits_the_panel_s_48_bytes():
    # Each umlaut takes two bytes of the panel's line; the end is cut, never a letter.
    text = notice_text("ä" * 30)
    assert text == "ä" * 24
    assert notice_text("x" * 48) == "x" * 48


@pytest.mark.parametrize("message", ["x" * 49, "", " \t\n", "\x07\x08", "😀", None])
def test_messages_the_panel_cannot_show_are_refused(message):
    with pytest.raises(ServiceValidationError) as err:
        notice_text(message)
    assert err.value.translation_key == "panel_message_invalid"


def _panel_that_reads_one_notice(agent, seen):
    async def panel(reader, writer):
        writer.write(b"READY\n")
        await writer.drain()
        while line := await reader.readline():
            agent.received.append(line)
            if line.startswith(b"0\tsensor\t"):
                seen.set()
            if line.startswith(b">"):
                break
        writer.write(b"END 0\n")
        await writer.drain()

    return panel


def test_the_open_panel_shows_the_message_as_one_line(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            seen = asyncio.Event()
            agent.panel = _panel_that_reads_one_notice(agent, seen)
            s = session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            s.requested()
            await asyncio.wait_for(seen.wait(), 5)
            assert s.shown()
            await s.notify("Parcel\tat the\ndoor\x07", False)
            await asyncio.wait_for(s.task, 5)
            notices = [x for x in agent.received if x.startswith(b">")]
            assert notices == [b">Parcel at the door\n"]
            assert s.notice is None and not s.shown()
            await s.close()

    asyncio.run(run())


def test_a_closed_panel_refuses_the_message_without_wake(binary, monkeypatch):
    async def run():
        async with aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, "http://127.0.0.1:1", TOKEN)
            api.async_open_smart_home = AsyncMock()
            s = session(api, binary, monkeypatch)
            with pytest.raises(HomeAssistantError) as err:
                await s.notify("Hello", False)
            assert err.value.translation_key == "panel_closed"
            assert s.notice is None and s.task is None
            api.async_open_smart_home.assert_not_awaited()

    asyncio.run(run())


def test_wake_opens_the_panel_like_the_display_button(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            seen = asyncio.Event()
            agent.panel = _panel_that_reads_one_notice(agent, seen)
            api = C300XAgentApi(http, agent.url, TOKEN)
            s = session(api, binary, monkeypatch)

            # The display asks the agent, whose event reaches the session.
            async def open_on_display():
                asyncio.get_running_loop().call_soon(s.requested)

            api.async_open_smart_home = AsyncMock(side_effect=open_on_display)
            await s.notify("Dinner is ready", True)
            api.async_open_smart_home.assert_awaited_once()
            await asyncio.wait_for(s.task, 5)
            assert [x for x in agent.received if x.startswith(b">")] == [
                b">Dinner is ready\n"
            ]
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("refused", [False, True])
def test_wake_reports_a_panel_that_did_not_open(binary, monkeypatch, refused):
    async def run():
        monkeypatch.setattr(panel_session, "WAKE_SECONDS", 0.05)
        async with aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, "http://127.0.0.1:1", TOKEN)
            api.async_open_smart_home = AsyncMock(
                side_effect=panel_session.C300XAgentApiError("busy") if refused else None
            )
            s = session(api, binary, monkeypatch)
            with pytest.raises(HomeAssistantError) as err:
                await s.notify("Hello", True)
            assert err.value.translation_key == "panel_not_opened"
            assert s.notice is None

    asyncio.run(run())


def test_wake_never_asks_the_display_for_a_panel_that_is_switched_off(binary, monkeypatch):
    async def run():
        async with aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, "http://127.0.0.1:1", TOKEN)
            api.async_open_smart_home = AsyncMock()
            s = session(api, binary, monkeypatch)
            s.entry.data = {"device_ui_enabled": False}
            with pytest.raises(HomeAssistantError) as err:
                await s.notify("Hello", True)
            assert err.value.translation_key == "panel_closed"
            api.async_open_smart_home.assert_not_awaited()

    asyncio.run(run())


@asynccontextmanager
async def panel_context(tmp_path, monkeypatch, *, panel=True):
    async with notify_context(tmp_path, monkeypatch) as (hass, entry):
        entry.runtime_data.smart_home = (
            SimpleNamespace(notify=AsyncMock()) if panel else None
        )
        monkeypatch.setattr(notify, "wanted", lambda _entry: True)
        yield hass, entry


def test_the_action_sends_the_message_and_wake(tmp_path, monkeypatch):
    async def run():
        async with panel_context(tmp_path, monkeypatch) as (hass, entry):
            send = entry.runtime_data.smart_home.notify
            await hass.services.async_call(
                DOMAIN, "panel_message", {"message": "  Hello  "}, blocking=True
            )
            send.assert_awaited_once_with("Hello", False)
            await hass.services.async_call(
                DOMAIN, "panel_message", {"message": "Hi", "wake": True}, blocking=True
            )
            send.assert_awaited_with("Hi", True)
            for message in ("x" * 49, "   "):
                with pytest.raises(vol.Invalid):
                    await hass.services.async_call(
                        DOMAIN, "panel_message", {"message": message}, blocking=True
                    )
            assert send.await_count == 2

    asyncio.run(run())


def test_the_action_needs_an_admin(tmp_path, monkeypatch):
    async def run():
        async with panel_context(tmp_path, monkeypatch) as (hass, entry):
            hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(
                is_admin=False, permissions=SimpleNamespace(check_entity=lambda *_: True),
            )))
            with pytest.raises(Unauthorized):
                await hass.services.async_call(
                    DOMAIN, "panel_message", {"message": "Hello"},
                    blocking=True, context=Context(user_id="controller"),
                )
            entry.runtime_data.smart_home.notify.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("panel", [False, True])
def test_the_action_without_a_panel_says_so(tmp_path, monkeypatch, panel):
    async def run():
        async with panel_context(tmp_path, monkeypatch, panel=panel) as (hass, entry):
            # Without pages the panel is switched off, even where it exists.
            monkeypatch.setattr(notify, "wanted", lambda _entry: False)
            with pytest.raises(ServiceValidationError) as err:
                await hass.services.async_call(
                    DOMAIN, "panel_message", {"message": "Hello"}, blocking=True
                )
            assert err.value.translation_key == "panel_unavailable"

    asyncio.run(run())


@pytest.mark.parametrize("panel", [False, True])
def test_the_notify_entity_exists_with_the_panel_and_opens_it(tmp_path, monkeypatch, panel):
    async def run():
        hass = await _hass(tmp_path)
        monkeypatch.setattr(
            display_notifications, "async_schedule_display_bridge_notify",
            lambda *a, **kw: None,
        )
        monkeypatch.setattr(notify, "wanted", lambda _entry: True)
        entry = monitor(hass, "front")
        entry.runtime_data.smart_home = SimpleNamespace(notify=AsyncMock()) if panel else None
        try:
            assert await ha_notify.async_setup(hass, {})
            component = hass.data[ha_notify.DATA_COMPONENT]
            await async_setup_services(hass)
            monkeypatch.setattr(
                entity_component, "async_prepare_setup_platform",
                AsyncMock(return_value=notify),
            )
            await ha_notify.async_setup_entry(hass, entry)
            notices = [
                item for item in component.entities
                if isinstance(item, notify.C300XPanelNotice)
            ]
            assert len(notices) == (1 if panel else 0)
            assert len(list(component.entities)) == (2 if panel else 1)
            if panel:
                entity = notices[0]
                assert entity.unique_id.endswith("panel_notice")
                data = {"entity_id": entity.entity_id, "message": "Hello"}
                hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(
                    is_admin=False, permissions=SimpleNamespace(check_entity=lambda *_: True),
                )))
                with pytest.raises(Unauthorized):
                    await hass.services.async_call(
                        "notify", "send_message", data, blocking=True,
                        context=Context(user_id="controller"),
                    )
                send = entry.runtime_data.smart_home.notify
                send.assert_not_awaited()
                await hass.services.async_call("notify", "send_message", data, blocking=True)
                send.assert_awaited_once_with("Hello", True)
            await ha_notify.async_unload_entry(hass, entry)
        finally:
            entry.runtime_data.resources.close()
            await hass.async_stop()

    asyncio.run(run())


def test_a_message_keeps_its_degree_sign():
    """The panel's fonts carry °; the message must not grow by " deg "."""

    from custom_components.bticino_c300x.panel_session import notice_text

    assert notice_text("Draußen 30°C, Fenster schließen!") == "Draußen 30°C, Fenster schließen!"
    assert notice_text("Draußen 30° heute") == "Draußen 30° heute"
    # 48 characters with umlauts are cut at the end without splitting one.
    cut = notice_text("Tür öffnen: Paket für Müller ist da, bitte prüfe")
    assert len(cut.encode()) <= 48 and cut.startswith("Tür öffnen: Paket für Müller")


def test_a_message_goes_to_the_panel_with_whole_umlauts():
    """The panel's fonts carry the composed letters only: "u" with a combining
    diaeresis would be drawn as "u" and an empty box."""

    decomposed = unicodedata.normalize("NFD", "Test: Paket für Zimmer 3 21°C, Größe Ä")
    assert "\u0308" in decomposed
    assert notice_text(decomposed) == "Test: Paket für Zimmer 3 21°C, Größe Ä"
