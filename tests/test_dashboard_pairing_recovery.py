"""Pairing is repeatable without replacing another session's assignment or settings."""

import asyncio
import logging
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x import dashboard_pairing as p
from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from tests.test_dashboard_pairing import ID, PROJECT, TARGET, URL

ADMIN = "a" * 64
OTHER = p.Target("192.0.2.21", "c300x-abcdef123456", TARGET.addon)


class _Renderer:
    def __init__(self):
        self.options = {"touch_enabled": True, "fps": 15}
        self.url = PROJECT
        self.state = "started"
        self.addons = SimpleNamespace(
            addon_info=AsyncMock(side_effect=self.info),
            set_addon_options=AsyncMock(side_effect=self.set_options),
            restart_addon=AsyncMock(),
        )
        self.hass = SimpleNamespace(data={})
        self.agent = SimpleNamespace(async_check_dashboard_touch=AsyncMock())

    def info(self, slug):
        assert slug == TARGET.addon.slug
        return SimpleNamespace(options=self.options.copy(), url=self.url, repository="local", state=self.state,
                               schema=[{"name": "touch_psk"}], network={"8566/tcp": 8566})

    def set_options(self, slug, posted):
        assert slug == TARGET.addon.slug
        self.options = posted.config.copy()

    async def pair(self, target=TARGET):
        await p.configure_touch(self.hass, target, ADMIN, self.agent)


@pytest.fixture
def renderer(monkeypatch):
    renderer = _Renderer()
    monkeypatch.setitem(sys.modules, "homeassistant.components.hassio", SimpleNamespace(
        get_supervisor_client=lambda _: renderer))
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models.addons", SimpleNamespace(AddonsOptions=SimpleNamespace))
    return renderer


@pytest.mark.parametrize("stage", ["write_ack", "restart", "check"])
@pytest.mark.parametrize("owned", [False, True])
def test_unsuccessful_changes_restore_only_previous_pair_and_allow_retry(renderer, stage, owned):
    async def run():
        if owned:
            renderer.options.update(touch_station=ID, touch_psk="old-key")
        before = renderer.options.copy()

        def fail(*_args):
            renderer.options["fps"] = 20  # a concurrent Supervisor edit
            raise RuntimeError("failed pairing")

        if stage == "write_ack":
            def lost_ack(slug, posted):
                renderer.set_options(slug, posted)
                renderer.addons.set_addon_options.side_effect = renderer.set_options
                fail()

            renderer.addons.set_addon_options.side_effect = lost_ack
        elif stage == "restart":
            renderer.addons.restart_addon.side_effect = [RuntimeError("failed pairing"), None]
        else:
            renderer.agent.async_check_dashboard_touch.side_effect = fail
        with pytest.raises(RuntimeError, match="failed pairing"):
            await renderer.pair()
        assert renderer.options == (before if stage == "restart" else {**before, "fps": 20})
        assert renderer.addons.restart_addon.await_count == (0 if stage == "write_ack" else 2)

        renderer.addons.restart_addon.side_effect = None
        renderer.agent.async_check_dashboard_touch.side_effect = None
        if owned:
            with pytest.raises(p.RendererAssigned):
                await renderer.pair(OTHER)
        target = TARGET if owned else OTHER
        await renderer.pair(target)
        assert renderer.options["touch_station"] == target.identity
        assert renderer.options["touch_psk"] == p.touch_psk(ADMIN, target.identity, URL)

    asyncio.run(run())


@pytest.mark.parametrize("replacement", ["owner", "key", "project", "stopped"])
def test_rollback_cannot_overwrite_reassigned_credentials_or_start_a_stopped_app(renderer, replacement):
    async def run():
        def replace_then_fail(*_args):
            if replacement == "owner":
                renderer.options["touch_station"] = OTHER.identity
            elif replacement == "key":
                renderer.options["touch_psk"] = "replacement-key"
            elif replacement == "project":
                renderer.url = "https://example.invalid/another"
            else:
                renderer.state = "stopped"
            raise RuntimeError

        renderer.agent.async_check_dashboard_touch.side_effect = replace_then_fail
        with pytest.raises(RuntimeError):
            await renderer.pair()
        assert renderer.addons.set_addon_options.await_count == (2 if replacement == "stopped" else 1)
        renderer.addons.restart_addon.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("status", [502, 403, 409])
def test_persisted_key_not_running_can_restart_once_without_rewriting_credentials(renderer, status):
    async def run():
        renderer.options.update(touch_station=ID, touch_psk=p.touch_psk(ADMIN, ID, URL))
        refused = C300XAgentApiConnectionError("check refused", http_status=status)
        renderer.agent.async_check_dashboard_touch.side_effect = [refused, None]
        if status == 502:
            await renderer.pair()
            renderer.addons.restart_addon.assert_awaited_once_with(TARGET.addon.slug)
            assert renderer.agent.async_check_dashboard_touch.await_count == 2
        else:
            with pytest.raises(C300XAgentApiConnectionError):
                await renderer.pair()
            renderer.addons.restart_addon.assert_not_awaited()
        renderer.addons.set_addon_options.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("during", ["write", "check"])
def test_cancellation_releases_first_claim_before_next_session(renderer, during):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold_write(slug, posted):
            renderer.addons.set_addon_options.side_effect = renderer.set_options
            entered.set()
            await release.wait()
            renderer.set_options(slug, posted)

        async def hold_check(*_args):
            renderer.agent.async_check_dashboard_touch.side_effect = None
            entered.set()
            await release.wait()

        if during == "write":
            renderer.addons.set_addon_options.side_effect = hold_write
        else:
            renderer.agent.async_check_dashboard_touch.side_effect = hold_check

        async with asyncio.timeout(3):
            first = asyncio.create_task(renderer.pair())
            await entered.wait()
            first.cancel()
            second = asyncio.create_task(renderer.pair(OTHER))
            await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await first
            await second
        assert renderer.options["touch_station"] == OTHER.identity
        writes = renderer.addons.set_addon_options.await_args_list
        assert [call.args[1].config.get("touch_station") for call in writes] == [ID, None, OTHER.identity]

    asyncio.run(run())


def test_cancelled_release_restart_restores_running_pair(renderer):
    async def run():
        renderer.options.update(touch_station=ID, touch_psk="key", media_psk="media")
        previous = renderer.options.copy()
        running = previous.copy()
        started, finish = asyncio.Event(), asyncio.Event()

        async def restart(_slug):
            started.set()
            await finish.wait()
            running.clear()
            running.update(renderer.options)

        renderer.addons.restart_addon.side_effect = restart
        task = asyncio.create_task(p.release_touch(renderer.hass, TARGET))
        async with asyncio.timeout(3):
            await started.wait()
            task.cancel()
            finish.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert renderer.options == previous
        assert running == previous

    asyncio.run(run())


def test_cancelled_release_write_keeps_assignment_retryable(renderer):
    async def run():
        renderer.options.update(touch_station=ID, touch_psk="key", media_psk="media")
        previous = renderer.options.copy()
        written, ack = asyncio.Event(), asyncio.Event()

        async def hold(slug, payload):
            renderer.set_options(slug, payload)
            renderer.addons.set_addon_options.side_effect = renderer.set_options
            written.set()
            await ack.wait()

        renderer.addons.set_addon_options.side_effect = hold
        task = asyncio.create_task(p.release_touch(renderer.hass, TARGET))
        async with asyncio.timeout(3):
            await written.wait()
            task.cancel()
            ack.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert renderer.options == previous
        await p.release_touch(renderer.hass, TARGET)
        renderer.addons.restart_addon.assert_awaited_once()

    asyncio.run(run())


def test_rollback_failure_does_not_log_credentials_or_mask_original_error(renderer, caplog):
    async def run():
        derived = p.touch_psk(ADMIN, ID, URL)

        def refuse(*_args):
            renderer.addons.set_addon_options.side_effect = RuntimeError(f"Supervisor options: {derived} {ADMIN}")
            raise ValueError("confirmation refused")

        renderer.agent.async_check_dashboard_touch.side_effect = refuse
        with pytest.raises(ValueError, match="confirmation refused"):
            await renderer.pair()
        assert renderer.addons.set_addon_options.await_count == 2
        assert derived not in caplog.text and ADMIN not in caplog.text

    caplog.set_level(logging.DEBUG)
    asyncio.run(run())


@pytest.mark.parametrize("operation", ["save", "restore"])
@pytest.mark.parametrize("change", ["page", "remove"])
def test_stale_success_does_not_claim_renderer_for_superseded_entry(renderer, monkeypatch, operation, change):
    from custom_components.bticino_c300x import (
        config_flow_ha_dashboard,
        ha_dashboard_renderer,
        reinstall_dashboard_touch,
    )
    from custom_components.bticino_c300x.const import CONF_HA_DASHBOARD_PAGE
    from tests.test_ha_dashboard_renderer import _entry, _flow, _step

    addresses = {"stream_url": "rtsp://192.0.2.10:8564/dash", "still_url": "http://192.0.2.10:8565/still",
                 "touch_url": URL}
    page = {"enabled": True, **addresses}
    entry = _entry()
    entry.data.update(station_id=ID, maintenance_token=ADMIN)
    entry.runtime_data.api = renderer.agent
    flow = _flow(entry)
    before = renderer.options.copy()
    addon = p.RendererAddon("Renderer", TARGET.addon.host, addresses, True, TARGET.addon.slug)
    module = config_flow_ha_dashboard if operation == "save" else ha_dashboard_renderer
    monkeypatch.setattr(module, "async_renderer_addon", AsyncMock(return_value=addon))

    def replace(*_args):
        if change == "page":
            entry.options = {**entry.options, CONF_HA_DASHBOARD_PAGE: {"enabled": False}}
        else:
            flow.hass.config_entries.async_get_entry = lambda _: None

    renderer.agent.async_check_dashboard_touch.side_effect = replace
    if operation == "save":
        _step(flow, "dashboard_page_list")
        result = _step(flow, "ha_dashboard_page", page)
        assert result["errors"] == {"base": "dashboard_pair_failed"}
    else:
        entry.options[CONF_HA_DASHBOARD_PAGE] = page
        monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", lambda _: None)
        monkeypatch.setattr(reinstall_dashboard_touch, "C300XAgentApi", lambda *_args: renderer.agent)
        asyncio.run(reinstall_dashboard_touch.async_restore_touch(flow.hass, entry, ADMIN, install_verified=True))
    renderer.agent.async_check_dashboard_touch.assert_awaited_once()
    assert renderer.options == before
    if change == "page":
        assert entry.options[CONF_HA_DASHBOARD_PAGE] == {"enabled": False}


def test_successful_check_of_old_runtime_cannot_approve_reassigned_app(renderer):
    async def run():
        renderer.agent.async_check_dashboard_touch.side_effect = lambda *_: renderer.options.update(touch_station=OTHER.identity)
        with pytest.raises(p.RendererAssigned):
            await renderer.pair()
        renderer.addons.set_addon_options.assert_awaited_once()
        renderer.addons.restart_addon.assert_awaited_once()
        assert renderer.options["touch_station"] == OTHER.identity

    asyncio.run(run())


def test_stale_entry_during_startup_stops_transient_probe_retries(renderer, monkeypatch):
    async def run():
        current = True
        target = p.Target(TARGET.station, ID, TARGET.addon, current=lambda: current)

        def busy(*_args):
            nonlocal current
            current = False
            renderer.agent.async_check_dashboard_touch.side_effect = None
            raise C300XAgentApiConnectionError("busy", http_status=409)

        renderer.agent.async_check_dashboard_touch.side_effect = busy
        with pytest.raises(ValueError, match="configuration changed"):
            await renderer.pair(target)
        renderer.agent.async_check_dashboard_touch.assert_awaited_once()
        assert "touch_station" not in renderer.options

    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    asyncio.run(run())
