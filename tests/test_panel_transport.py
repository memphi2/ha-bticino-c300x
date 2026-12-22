"""The panel through the agent's HTTP routes, against a stand-in agent."""

import asyncio
import hashlib
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import aiohttp
import pytest
from homeassistant.core import State

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiAuthError,
    C300XAgentApiConnectionError,
    C300XAgentApiResponseError,
)
from custom_components.bticino_c300x.panel_agent import (
    PanelBinary,
    binary_present,
    panel_supported,
)
from custom_components.bticino_c300x.panel_options import wanted
from custom_components.bticino_c300x.panel_pages import HIDDEN, ORDER
from custom_components.bticino_c300x.panel_session import PanelSession
from custom_components.bticino_c300x.smart_home import LISTEN, OPTION

TOKEN = "agent-token"
BINARY = b"\x7fELF panel " * 64
DIGEST = hashlib.sha256(BINARY).hexdigest()


class Agent:
    """The panel routes of the device agent, one connection per request."""

    def __init__(self):
        self.held = None
        self.keep = True
        self.binary_reads = 0
        self.uploads = 0
        self.configs = []
        self.sessions = 0
        self.offline = False
        self.requests = []
        self.refuse = None
        self.answer = None
        self.received = []
        self.panel = None
        self.server = None

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    @staticmethod
    def reply(writer, status, body=b"", extra=""):
        if status >= 400 and not body:
            body = json.dumps({"ok": False, "error": f"error_{status}"}).encode()
        writer.write(
            f"HTTP/1.1 {status} X\r\nContent-Length: {len(body)}\r\n"
            f"Content-Type: application/json\r\nConnection: close\r\n{extra}\r\n".encode()
            + body
        )

    async def handle(self, reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            line, *rest = head.split("\r\n")
            method, path, _ = line.split(" ")
            headers = {
                k.strip().lower(): v.strip()
                for k, _, v in (x.partition(":") for x in rest if x)
            }
            body = await reader.readexactly(int(headers.get("content-length", 0)))
            if headers.get("authorization") != f"Bearer {TOKEN}":
                self.reply(writer, 401)
            elif path == "/api/v1/panel/binary" and method == "GET":
                self.binary_reads += 1
                self.reply(writer, 200, json.dumps({"sha256": self.held}).encode())
            elif path == "/api/v1/panel/binary" and method == "PUT":
                assert int(headers["content-length"]) == len(body) > 0
                self.uploads += 1
                digest = hashlib.sha256(body).hexdigest()
                if headers.get("x-c300x-sha256") != digest:
                    self.reply(writer, 400, b'{"error":"digest"}')
                else:
                    if self.keep:
                        self.held = digest
                    self.reply(
                        writer, 200, json.dumps({"ok": True, "sha256": digest}).encode()
                    )
            elif path == "/api/v1/panel/config" and method == "POST":
                self.configs.append(json.loads(body)["enabled"])
                state = "offline" if self.offline else "idle"
                self.reply(writer, 200, json.dumps({"ok": True, "state": state, "sha256": self.held}).encode())
            elif path in ("/api/v1/panel/session", "/api/v1/panel/resume") and method == "GET":
                self.requests.append(path.rsplit("/", 1)[-1])
                if path.endswith("/resume") and not self.offline:
                    self.reply(writer, 409, b'{"error":"panel_closed"}')
                    await writer.drain()
                    return
                self.offline = False
                await self.session(reader, writer, headers)
                return
            else:
                self.reply(writer, 404)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def session(self, reader, writer, headers):
        self.sessions += 1
        if self.answer is not None:
            writer.write(self.answer)
            await writer.drain()
            return
        if isinstance(self.refuse, str):
            body = json.dumps({"ok": False, "error": self.refuse}).encode()
            self.reply(writer, 409, body)
            await writer.drain()
            return
        if self.refuse:
            self.reply(writer, self.refuse)
            await writer.drain()
            return
        if (
            headers.get("upgrade") != "c300x-panel"
            or "upgrade" not in headers.get("connection", "").lower()
        ):
            self.reply(writer, 400)
            await writer.drain()
            return
        if headers.get("x-c300x-panel-sha256") != self.held:
            self.reply(writer, 409, b'{"error":"panel_binary_mismatch"}')
            await writer.drain()
            return
        writer.write(
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Connection: Upgrade\r\nUpgrade: c300x-panel\r\n\r\n"
        )
        await writer.drain()
        await self.panel(reader, writer)


def executor_hass(**extra):
    loop = asyncio.get_running_loop()
    return SimpleNamespace(
        async_add_executor_job=lambda f, *a: loop.run_in_executor(None, f, *a),
        is_stopping=False,
        **extra,
    )


@pytest.fixture
def binary(tmp_path):
    path = tmp_path / "c300x-panel"
    path.write_bytes(BINARY)
    return path


def test_the_capability_and_the_packaged_binary_gate_the_panel(tmp_path, binary):
    assert panel_supported({"smart_home_panel": True})
    # The agent reports a top-level boolean; nothing else counts.
    assert not panel_supported({"smart_home_panel": {"supported": True}})
    assert not panel_supported({"smart_home_panel": 1})
    assert not panel_supported({"panel": True})
    assert not panel_supported({})
    assert not panel_supported(None)
    assert binary_present(binary)
    assert not binary_present(tmp_path / "missing")
    (tmp_path / "empty").write_bytes(b"")
    assert not binary_present(tmp_path / "empty")


def test_the_binary_is_uploaded_once_and_verified(binary):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, agent.url, TOKEN)
            held = PanelBinary(executor_hass(), binary)
            assert await held.async_ensure(api) == DIGEST
            assert agent.uploads == 1 and agent.held == DIGEST
            # The agent still holds it: no second upload.
            assert await held.async_ensure(api) == DIGEST
            assert agent.uploads == 1
            # After an agent restart the RAM copy is gone.
            agent.held = None
            await held.async_ensure(api)
            assert agent.uploads == 2
            # An agent that does not keep the binary is not trusted.
            agent.held, agent.keep = None, False
            with pytest.raises(ValueError):
                await held.async_ensure(api)
            with pytest.raises(C300XAgentApiAuthError):
                await PanelBinary(executor_hass(), binary).async_ensure(
                    C300XAgentApi(http, agent.url, "wrong")
                )

    asyncio.run(run())


def test_swipe_previews_only_adjacent_pages_before_switching(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            async def panel(reader, writer):
                writer.write(b"READY\n")
                await reader.readuntil(b"0\tsensor\t")
                writer.write(b"Q x\nQ 0\nQ 99\nQ 5\n")
                preview = await reader.readuntil(b"SHOW 5\n")
                agent.received.append(preview)
                writer.write(b"V 5 0 0 -1\n")
                agent.received.append(await reader.readuntil(b"80\talarm"))
                writer.write(b"END 0\n")
                await writer.drain()

            agent.panel = panel
            alarm = "alarm_control_panel.demo"
            session = panel_session(
                C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch,
                {LISTEN: True, OPTION: {"favorites": ["sensor.x"], "alarm": [alarm]},
                 ORDER: ["favorites", "alarm"]},
            )
            session.hass.states[alarm] = State(alarm, "disarmed")
            session.requested()
            try:
                await asyncio.wait_for(session.task, 5)
                assert session.last_exit == "back"
                preview, opened = agent.received
                assert preview.count(b"SHOW ") == 1
                assert preview.count(b"PEEK ") == 1
                assert b"PEEK 80\talarm" in preview
                assert b"PEEK" not in opened
            finally:
                await session.close()

    asyncio.run(run())


def test_binary_cache_detects_same_size_replacement_with_preserved_mtime(binary, monkeypatch):
    reads = []
    read = type(binary).read_bytes

    def counted(path):
        reads.append(path)
        return read(path)

    monkeypatch.setattr(type(binary), "read_bytes", counted)

    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, agent.url, TOKEN)
            held = PanelBinary(executor_hass(), binary)
            assert await held.async_ensure(api) == DIGEST
            assert await held.async_ensure(api) == DIGEST
            assert reads == [binary]
            stamp = binary.stat().st_mtime_ns
            other = binary.with_suffix(".new")
            other.write_bytes(BINARY[::-1])
            os.utime(other, ns=(stamp, stamp))
            other.replace(binary)
            assert await held.async_ensure(api) == hashlib.sha256(BINARY[::-1]).hexdigest()
            assert reads == [binary, binary] and agent.uploads == 2

    asyncio.run(run())


def test_configure_sends_the_switch():
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, agent.url, TOKEN)
            assert await api.async_configure_panel(True) == (False, True, None)
            agent.held, agent.offline = DIGEST, True
            assert await api.async_configure_panel(False) == (True, True, DIGEST)
            assert agent.configs == [True, False]

    asyncio.run(run())


def test_the_session_knows_which_panel_the_agent_holds(binary, monkeypatch):
    """From the answers it gets anyway: the binary check and the button switch."""

    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            panel = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            panel.entry.data["device_ui_enabled"] = False
            assert not wanted(panel.entry)
            changes = []
            panel.binary = PanelBinary(panel.hass, binary, changed=lambda: changes.append(panel.binary.held))
            # Switched off, no upload: the switch's answer says what the agent holds.
            await panel._async_sync()
            assert (agent.uploads, changes) == (0, [None])
            agent.held = DIGEST
            await panel._async_sync()
            assert changes == [None, DIGEST]
            # A station restart empties its RAM; the next switch after the reconnect tells.
            agent.held = None
            await panel._async_sync()
            await panel._async_sync()
            assert changes == [None, DIGEST, None]
            # The upload is noted as soon as the agent confirms it.
            await panel.binary.async_ensure(panel.api)
            assert (agent.uploads, changes) == (1, [None, DIGEST, None, DIGEST])
            await panel.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "answer,error,status",
    [
        (401, C300XAgentApiAuthError, None),
        (409, C300XAgentApiConnectionError, 409),
        (503, C300XAgentApiConnectionError, 503),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n", C300XAgentApiConnectionError, 200),
        (b"HTTP/1.1 101 X\r\nUpgrade: websocket\r\n\r\n", C300XAgentApiConnectionError, 101),
        (b"garbage\r\n\r\n", C300XAgentApiResponseError, None),
        (b"HTTP/1.1 101", C300XAgentApiConnectionError, None),
    ],
)
def test_refused_upgrades(answer, error, status):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            agent.held = DIGEST
            if isinstance(answer, int):
                agent.refuse = answer
            else:
                agent.answer = answer
            api = C300XAgentApi(http, agent.url, TOKEN)
            with pytest.raises(error) as err:
                await api.async_open_panel_session(DIGEST)
            if status is not None:
                assert err.value.http_status == status

    asyncio.run(run())


def test_a_bad_digest_is_never_sent():
    async def run():
        api = C300XAgentApi(Mock(), "http://127.0.0.1:1", TOKEN)
        with pytest.raises(C300XAgentApiResponseError):
            await api.async_open_panel_session("not-a-digest")

    asyncio.run(run())


def panel_entry(api, options=None):
    def background(hass, coro, name):
        return asyncio.get_running_loop().create_task(coro, name=name)

    return SimpleNamespace(
        entry_id="entry",
        unique_id="station",
        data={"device_ui_enabled": True},
        options=options
        if options is not None
        else {LISTEN: True, OPTION: {"favorites": ["sensor.x"]}},
        runtime_data=SimpleNamespace(
            api=api,
            capabilities={"smart_home_panel": True},
            connection_state=SimpleNamespace(available=True),
        ),
        async_create_background_task=background,
    )


def panel_session(api, binary, monkeypatch, options=None):
    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        Mock(),
    )
    hass = executor_hass(states={"sensor.x": State("sensor.x", "21")})
    panel = PanelSession(hass, panel_entry(api, options))
    panel.binary = PanelBinary(hass, binary)
    return panel


def test_session_uses_the_upgrade_digest_and_repairs_lost_ram_once(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            async def close_panel(reader, writer):
                await reader.read()

            agent.panel = close_panel
            panel = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            await panel._async_sync()
            before = agent.binary_reads
            link = await panel._open_link()
            link.close()
            await link.wait_closed()
            assert agent.binary_reads == before
            assert (agent.sessions, agent.uploads) == (1, 1)
            agent.held = None
            link = await panel._open_link()
            link.close()
            await link.wait_closed()
            assert (agent.sessions, agent.uploads) == (3, 2)
            assert agent.held == DIGEST
            agent.refuse = "panel_busy"
            with pytest.raises(C300XAgentApiConnectionError):
                await panel._open_link()
            assert (agent.sessions, agent.uploads) == (4, 2)
            agent.refuse = "panel_binary_mismatch"
            with pytest.raises(C300XAgentApiConnectionError):
                await panel._open_link()
            assert (agent.sessions, agent.uploads) == (6, 2)
            await panel.close()

    asyncio.run(run())


@pytest.mark.parametrize("hidden", [False, True])
def test_alarm_press_only_selects_a_visible_alarm_for_this_session(binary, monkeypatch, hidden):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            async def panel(reader, writer):
                writer.write(b"READY\n")
                await writer.drain()
                while line := await reader.readline():
                    agent.received.append(line)
                    if line.startswith((b"0\t", b"80\t")):
                        break
                writer.write(b"END 0\n")
                await writer.drain()

            agent.panel = panel
            api = C300XAgentApi(http, agent.url, TOKEN)
            key = "alarm_control_panel.demo"
            options = {
                LISTEN: True,
                OPTION: {"favorites": ["sensor.x"], "alarm": [key]},
                ORDER: ["favorites", "alarm"],
                HIDDEN: ["alarm"] if hidden else [],
            }
            s = panel_session(api, binary, monkeypatch, options)
            s.hass.states[key] = State(key, "disarmed")
            for alarm in (True, False):
                agent.received.clear()
                s.requested(alarm=alarm)
                await asyncio.wait_for(s.task, 5)
                direct = alarm and not hidden
                assert (b"START 5\n" in agent.received) is direct
                assert agent.received[-1].startswith(b"80\t" if direct else b"0\tsensor\t")
                assert s.last_exit == "back"
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "code,reason",
    [
        (0, "back"),
        (16, "station_video_busy"),
        (143, "terminated"),
        (137, "killed"),
        (127, "spawn_failed"),
        (8, "input_closed"),
    ],
)
def test_the_button_opens_one_session_and_reads_its_end(
    binary, monkeypatch, code, reason
):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            seen = asyncio.Event()

            async def panel(reader, writer):
                writer.write(b"READY\n")
                await writer.drain()
                while True:
                    line = await reader.readline()
                    agent.received.append(line)
                    if line.startswith(b"0\tsensor\t"):
                        break
                seen.set()
                writer.write(f"END {code}\n".encode())
                await writer.drain()

            agent.panel = panel
            api = C300XAgentApi(http, agent.url, TOKEN)
            s = panel_session(api, binary, monkeypatch)
            s.requested()
            assert s.task is not None
            # A second press while the window is open starts nothing more.
            s.requested()
            started = s.started
            await asyncio.wait_for(s.task, 5)
            assert started.result() is True
            assert seen.is_set() and agent.sessions == 1 and agent.uploads == 1
            row = next(x for x in agent.received if x.startswith(b"0\tsensor\t"))
            assert row.split(b"\t")[4] == b"21"
            assert s.last_exit == reason
            assert s.failures == 0 and s.task is None
            await s.close()

    asyncio.run(run())


def test_closed_window_is_not_reopened_after_transport_loss(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:

            async def panel(reader, writer):
                writer.write(b"READY\n")
                await writer.drain()
                await reader.readline()

            agent.panel = panel
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert s.last_exit == "connection_lost"
            assert agent.requests == ["session", "resume"]
            await s.close()

    asyncio.run(run())


def test_successful_registration_releases_start_backoff(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            agent.refuse = 503
            for delay in (2, 5, 15, 30, 60, 60):
                s.retry_at = 0
                s.requested()
                await asyncio.wait_for(s.task, 5)
                assert 0 < s.retry_at - s.requested_at <= delay + 1
            await s._async_sync()
            assert s.enabled and not s.retry_at and not s.failures
            assert s.task is None
            s.requested()
            assert s.task is not None
            await asyncio.wait_for(s.task, 5)
            assert s.failures == 1
            await s.close()

    asyncio.run(run())


def test_a_refused_session_pauses_further_requests(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            agent.refuse = 503
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert s.failures == 1 and s.task is None
            # The next press inside the pause is ignored.
            s.requested()
            assert s.task is None and agent.sessions == 1
            s.retry_at = 0.0
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert agent.sessions == 2 and s.failures == 2
            await s.close()

    asyncio.run(run())


def test_requests_need_the_listener_and_a_ready_agent(binary, monkeypatch):
    async def run():
        api = Mock()
        s = panel_session(api, binary, monkeypatch, {"display_mode": "qml", OPTION: {"favorites": ["sensor.x"]}})
        s.requested()
        assert s.task is None
        s.entry.options = {LISTEN: True, OPTION: {"favorites": ["sensor.x"]}}
        s.entry.runtime_data.connection_state.available = False
        s.requested()
        assert s.task is None
        s.entry.runtime_data.connection_state.available = True
        s.stop()
        s.requested()
        assert s.task is None
        api.async_open_panel_session.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("alarm", [False, True])
def test_a_late_request_is_not_opened(binary, monkeypatch, alarm):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            s.requested_at = -1000.0
            await s._run(asyncio.get_running_loop().create_future(), alarm=alarm)
            assert agent.sessions == 0

    asyncio.run(run())


@pytest.mark.parametrize(
    "options,expected",
    [
        ({}, True),
        ({"display_mode": "qml"}, False),
        ({"display_mode": "renderer"}, False),
        ({LISTEN: True}, True),
        ({LISTEN: True, "smart_home_visitors": False}, False),
        ({HIDDEN: ["favorites"], "smart_home_visitors": False, OPTION: {"favorites": ["sensor.x"]}}, False),
        ({LISTEN: True, "smart_home_visitors": False, OPTION: {"favorites": ["sensor.x"]}}, True),
        ({"device_ui_enabled": False}, False),
        ({"device_ui_enabled": False, LISTEN: True, OPTION: {"favorites": ["sensor.x"]}}, False),
    ],
)
def test_sync_tells_the_agent_whether_the_button_opens_the_panel(
    binary, monkeypatch, options, expected
):
    assert wanted(panel_entry(None, options)) is expected

    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            s = panel_session(
                C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch, options
            )
            s.sync()
            await asyncio.wait_for(s._sync, 5)
            assert agent.configs == [expected]
            # Only a panel that will open is uploaded.
            assert agent.uploads == int(expected)
            assert s.enabled is expected
            # The agent forgot both after a restart: the next sync repeats them.
            agent.held = None
            s.sync()
            await asyncio.wait_for(s._sync, 5)
            assert agent.configs == [expected, expected]
            assert agent.uploads == 2 * int(expected)
            await s.close()
            s.sync()
            assert s._sync.done()

    asyncio.run(run())


def test_a_failed_sync_is_logged_once_and_not_raised(binary, monkeypatch, caplog):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            await s._async_sync()
            assert s.enabled is True
            agent.held = None
            agent.keep = False
            s.sync()
            await asyncio.wait_for(s._sync, 5)
            assert s.enabled is False and agent.configs == [True, False]
            agent.keep = True
            await s._async_sync()
            assert s.enabled is True and agent.configs == [True, False, True]
            assert "not set up on the station" in caplog.text
            agent.held = None
            agent.keep = False
            with pytest.raises(ValueError, match="not kept"):
                await s._open_link()
            assert s.enabled is False and agent.configs == [True, False, True, False]

    asyncio.run(run())


@pytest.mark.parametrize(
    "reason,busy",
    [
        ("panel_busy", True),
        ("panel_livecam_active", True),
        ("panel_video_busy", True),
        ("panel_binary_mismatch", False),
        ("panel_unsupported", False),
    ],
)
def test_refusal_reasons_tell_busy_from_broken(binary, monkeypatch, reason, busy):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, agent.url, TOKEN)
            agent.held, agent.refuse = DIGEST, reason
            with pytest.raises(C300XAgentApiConnectionError) as err:
                await api.async_open_panel_session(DIGEST)
            assert (err.value.http_status, err.value.agent_state) == (409, reason)
            s = panel_session(api, binary, monkeypatch)
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert s.last_exit == reason
            # A busy station is no fault: the next press opens at once.
            assert s.failures == int(not busy)
            assert (s.retry_at == 0.0) is busy
            await s.close()

    asyncio.run(run())


def test_an_odd_refusal_body_gives_no_reason():
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            agent.answer = (
                b"HTTP/1.1 409 X\r\nContent-Length: 20\r\n\r\n"
                b'{"error":"A B\\n"}  '
            )
            with pytest.raises(C300XAgentApiConnectionError) as err:
                await C300XAgentApi(http, agent.url, TOKEN).async_open_panel_session(
                    DIGEST
                )
            assert err.value.agent_state is None

    asyncio.run(run())


def test_short_answers_never_wait_while_the_panel_writes(binary, monkeypatch):
    from custom_components.bticino_c300x.panel_session import WRITE_BUFFER, PanelLink

    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            opened = asyncio.Event()

            async def panel(reader, writer):
                opened.set()
                await reader.read()

            agent.panel, agent.held = panel, DIGEST
            api = C300XAgentApi(http, agent.url, TOKEN)
            link = PanelLink(*await api.async_open_panel_session(DIGEST))
            await opened.wait()
            assert link._writer.transport.get_write_buffer_limits()[1] == WRITE_BUFFER
            link.close()
            await link.wait_closed()

    asyncio.run(run())


@pytest.mark.parametrize("late", [False, True])
def test_assist_on_the_panel_link_stops_on_disconnect(binary, monkeypatch, late):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            stopped = asyncio.Event()

            async def conversation(voice):
                try:
                    voice.event("stt-end", {"stt_output": {"text": "Test"}})
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

            async def panel(reader, writer):
                while (line := await reader.readline()) and line != b"+\n":
                    agent.received.append(line)
                if late:
                    assert b"ASSIST ON\n" not in agent.received
                    monkeypatch.setattr("custom_components.bticino_c300x.panel_voice.display_satellite", lambda entry: satellite)
                writer.write(b"READY\nH 1\n")
                await writer.drain()
                while line := await reader.readline():
                    agent.received.append(line)
                    if line == b"SAID 0 Test\n":
                        break

            agent.panel = panel
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            satellite = SimpleNamespace(async_panel_conversation=conversation)
            monkeypatch.setattr("custom_components.bticino_c300x.panel_voice.display_satellite", lambda entry: None if late else satellite)
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert agent.received.count(b"ASSIST ON\n") == 1
            assert agent.received.index(b"ASSIST ON\n") < agent.received.index(b"ASSIST 1 0\n")
            assert b"SAID 0 Test\n" in agent.received
            assert stopped.is_set()
            await s.close()

    asyncio.run(run())


def test_tile_navigation_resolves_the_visible_destination(binary, monkeypatch):
    from custom_components.bticino_c300x.smart_home import PAGES

    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            async def panel(reader, writer):
                while (line := await reader.readline()) and line != b"+\n":
                    agent.received.append(line)
                writer.write(b"READY\n0 gesture0\n")
                await writer.drain()
                while line := await reader.readline():
                    agent.received.append(line)
                    if line.startswith(b"JUMP "):
                        break

            agent.panel = panel
            options = {
                LISTEN: True,
                OPTION: {"favorites": ["sensor.x"], "more": ["sensor.y"]},
                "smart_home_tiles": [{"entity": "sensor.x", "tap_action": "navigate:more"}],
            }
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch, options)
            s.hass.async_create_task = asyncio.create_task
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert f"JUMP 0 {list(PAGES).index('more')}\n".encode() in agent.received
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("from_sync", [False, True])
def test_offline_panel_receives_a_fresh_snapshot_without_another_launch(
    binary, monkeypatch, from_sync
):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            async def panel(reader, writer):
                snapshot = await reader.readuntil(b"\n+\n")
                agent.received.append(snapshot)
                writer.write(b"READY\n")
                await writer.drain()
                if agent.requests[-1] == "session":
                    agent.offline = True
                    s.hass.states["sensor.x"] = State("sensor.x", "22")
                    return
                writer.write(b"END 0\n")
                await writer.drain()

            agent.panel = panel
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            if from_sync:
                agent.offline = True
                await s._async_sync()
            else:
                s.requested()
            await asyncio.wait_for(s.task, 5)
            assert agent.requests == (["resume"] if from_sync else ["session", "resume"])
            assert s.last_exit == "back"
            assert agent.uploads == 1
            assert b"0\tsensor\t" in agent.received[-1]
            if not from_sync:
                assert b"\t21\t" in agent.received[0]
                assert b"\t22\t" in agent.received[1]
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("request_line", [b"V 0 0 48 0\n", b"R 0\n"])
def test_navigation_after_layout_change_stops_instead_of_going_offline(binary, monkeypatch, request_line):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            stopped = asyncio.Event()

            async def panel(reader, writer):
                await reader.readuntil(b"\n+\n")
                s.entry.options = {**s.entry.options, OPTION: {"favorites": ["sensor.y"]}}
                writer.write(b"READY\n" + request_line)
                await writer.drain()
                while line := await reader.readline():
                    if line == b"STOP\n":
                        stopped.set()
                        break

            agent.panel = panel
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch)
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert s.last_exit == "layout_changed"
            await asyncio.wait_for(stopped.wait(), 1)
            assert agent.requests == ["session"]
            await s.close()

    asyncio.run(run())


def test_silent_wifi_timeout_resumes_the_running_panel(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            api = C300XAgentApi(http, agent.url, TOKEN)
            original = api.async_open_panel_session

            async def open_link(digest):
                reader, writer = await original(digest)
                read = reader.readline

                async def timed_read():
                    line = await read()
                    if line == b"READY\n":
                        reader.set_exception(TimeoutError("TCP_USER_TIMEOUT"))
                    return line

                monkeypatch.setattr(reader, "readline", timed_read)
                return reader, writer

            async def panel(reader, writer):
                await reader.readuntil(b"\n+\n")
                agent.offline = True
                writer.write(b"READY\nEND 0\n")
                await writer.drain()

            monkeypatch.setattr(api, "async_open_panel_session", open_link)
            agent.panel = panel
            s = panel_session(api, binary, monkeypatch)
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert agent.requests == ["session", "resume"]
            assert s.last_exit == "back"
            await s.close()

    asyncio.run(run())


def test_registration_wakes_resume_and_unload_stops_the_window(binary, monkeypatch):
    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            busy, attached, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()

            async def panel(reader, writer):
                await reader.readuntil(b"\n+\n")
                writer.write(b"READY\n")
                await writer.drain()
                if agent.requests[-1] == "session":
                    return
                attached.set()
                while line := await reader.readline():
                    if line == b"STOP\n":
                        stopped.set()
                        return

            api = C300XAgentApi(http, agent.url, TOKEN)
            original = api.async_resume_panel_session

            async def resume(digest):
                if not busy.is_set():
                    busy.set()
                    raise C300XAgentApiConnectionError("offline")
                return await original(digest)

            monkeypatch.setattr(api, "async_resume_panel_session", resume)
            monkeypatch.setattr("custom_components.bticino_c300x.panel_session.PAUSES", (60,))
            agent.panel = panel
            s = panel_session(api, binary, monkeypatch)
            s.requested()
            await asyncio.wait_for(busy.wait(), 3)
            agent.offline = True
            await s._async_sync()
            await asyncio.wait_for(attached.wait(), 3)
            await s.close()
            await asyncio.wait_for(stopped.wait(), 3)
            assert agent.requests == ["session", "resume"]

    asyncio.run(run())


@pytest.mark.parametrize("change", ["remove_page", "online_maps_off"])
def test_an_untouched_open_panel_ends_when_its_options_change(binary, monkeypatch, change):
    from custom_components.bticino_c300x.panel_pages import ROOMS
    from custom_components.bticino_c300x.smart_home import ONLINE_MAPS

    rooms = [
        {"name": "Hall", "entities": ["sensor.x"]},
        {"name": "Dial", "card": "gauge", "entities": ["sensor.x"]},
    ]

    async def run():
        async with Agent() as agent, aiohttp.ClientSession() as http:
            async def panel(reader, writer):
                snapshot = await reader.readuntil(b"\n+\n")
                agent.received.append(snapshot)
                writer.write(b"READY\n")
                await writer.drain()
                if len(agent.received) > 1:
                    writer.write(b"END 0\n")
                    await writer.drain()
                    return
                # Nobody touches the panel while the options change.
                if change == "remove_page":
                    s.entry.options = {**s.entry.options, ROOMS: rooms[:1]}
                else:
                    s.entry.options = {
                        k: v for k, v in s.entry.options.items() if k != ONLINE_MAPS
                    }
                s.refresh(None)
                while line := await reader.readline():
                    if line == b"STOP\n":
                        agent.received.append(line)
                        break

            agent.panel = panel
            options = {
                LISTEN: True,
                OPTION: {"favorites": ["sensor.x"]},
                ROOMS: rooms,
                ONLINE_MAPS: True,
            }
            s = panel_session(C300XAgentApi(http, agent.url, TOKEN), binary, monkeypatch, options)
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert s.last_exit == "layout_changed"
            assert agent.received[1] == b"STOP\n"
            assert b"\tDial\n" in agent.received[0]
            s.requested()
            await asyncio.wait_for(s.task, 5)
            assert s.last_exit == "back"
            assert (b"\tDial\n" in agent.received[2]) is (change != "remove_page")
            await s.close()

    asyncio.run(run())
