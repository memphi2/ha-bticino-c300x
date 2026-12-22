"""Only visible panel pages should consume HA resources."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from homeassistant.core import State
from homeassistant.util import dt
from test_panel_camera import view
from test_smart_home import session

from custom_components.bticino_c300x import (
    panel_energy,
    panel_extras,
    panel_history,
    panel_jobs,
    panel_pages,
    panel_session,
)


def test_picture_detail_includes_unvisited_banks_without_opening_them(monkeypatch):
    async def run():
        s = session()
        keys = [f"camera.c{i}" for i in range(4)] + ["image.last"]
        s.entry.options[panel_session.OPTION] = {"cameras": keys}
        s._layout()
        for key in keys:
            s.hass.states[key] = State(key, "idle")
        monkeypatch.setattr(panel_session, "async_track_state_change_event", Mock())
        select = Mock()
        monkeypatch.setattr(panel_session.panel_camera.CameraView, "select", select)
        reader, writes = asyncio.StreamReader(), asyncio.Queue()
        proc = SimpleNamespace(stdout=reader, stdin=SimpleNamespace(
            write=writes.put_nowait, drain=AsyncMock()
        ))

        async def snapshot():
            async with asyncio.timeout(2):
                while not (data := await writes.get()).endswith(b"+\n"):
                    pass
                return data

        ready = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(s.exchange(proc, ready))
        try:
            reader.feed_data(b"READY\n")
            assert b"100\timage\t" not in await snapshot()
            reader.feed_data(b"V 6 0 48 99\n")
            assert b"100\timage\t" in await snapshot()
            select.assert_called_with({99: keys[3]}, 99, play=False)
            reader.feed_data(b"V 6 4 48 100\n")
            assert b"96\tcamera\t" in await snapshot()
            select.assert_called_with({100: keys[4]}, 100, play=False)
        finally:
            reader.feed_data(b"END 0\n")
            await task

    asyncio.run(run())


def test_swiping_past_a_page_starts_no_provider(monkeypatch):
    async def run():
        monkeypatch.setattr(panel_jobs, "PAGE_SETTLE_SECONDS", 60)
        camera = view({})
        camera._run = AsyncMock()
        camera.preview_allowed = lambda _: True
        camera.select({96: "camera.x"}, -1)
        forecast = panel_extras.Agenda(camera.hass, asyncio.Event(), False, preview=True)
        forecast.select("weather.home")
        weather = AsyncMock()
        monkeypatch.setattr(panel_extras, "agenda", weather)
        forecast.update()
        recorder = Mock()
        monkeypatch.setattr(panel_energy, "get_instance", recorder)
        camera.hass.config.components.add("recorder")
        energy = panel_energy.Energy(camera.hass, asyncio.Event(), [{"type": "grid", "stat_energy_from": "in"}])
        energy.line()
        await asyncio.sleep(0)
        camera.select({96: "camera.x"}, 96)
        await asyncio.wait_for(camera.task, 1)
        await forecast.close()
        await energy.close()
        await camera.close()
        camera._run.assert_awaited_once_with({96: "camera.x"}, 96)
        weather.assert_not_called()
        recorder.assert_not_called()
        assert not energy.jobs and not forecast.jobs and not camera.jobs

    asyncio.run(run())


def test_overlapping_statistics_keep_only_complete_data(monkeypatch):
    async def run():
        end = panel_history.period_end(dt.utcnow())
        latest = [{"start": end.timestamp() - 3600, "mean": 0}]
        fetch = AsyncMock(side_effect=[{"a": latest, "b": []}, {"c": latest}, {"a": latest}])
        monkeypatch.setattr(panel_history, "fetch", fetch)
        stats = panel_history.Statistics(None)
        await stats.read({"a", "b"}, end)
        assert await stats.read({"a", "b", "c"}, end) == {"a": latest, "c": latest}
        assert fetch.await_args.args[1] == {"b", "c"}
        stats.until = 0
        await stats.read({"a"}, end)
        assert fetch.await_count == 3

    asyncio.run(run())


def test_energy_is_lazy_and_reused_between_windows(monkeypatch):
    async def run():
        s = session()
        s.entry.options[panel_session.POWER] = True
        s._layout()
        s.hass.config = SimpleNamespace(components={"recorder"})
        sources = AsyncMock(return_value=[{"type": "grid", "stat_energy_from": "grid"}])
        monkeypatch.setattr(panel_energy, "sources", sources)
        monkeypatch.setattr(panel_session, "async_track_state_change_event", Mock())
        recorder = SimpleNamespace(async_add_executor_job=AsyncMock(return_value={}))
        monkeypatch.setattr(panel_energy, "get_instance", lambda _: recorder)
        for turn in range(2):
            reader = asyncio.StreamReader()
            writes = asyncio.Queue()
            proc = SimpleNamespace(stdout=reader, stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()))
            ready = asyncio.get_running_loop().create_future()
            task = asyncio.create_task(s.exchange(proc, ready))
            try:
                reader.feed_data(b"READY\n")
                await asyncio.wait_for(ready, 1)
                assert sources.await_count == turn
                reader.feed_data(f"V {panel_pages.ENERGY} 0 48 -1\n".encode())
                async with asyncio.timeout(2):
                    while b"$" not in await writes.get():
                        pass
                if s.energy.job:
                    await s.energy.job
            finally:
                reader.feed_data(b"END 0\n")
                await task
        recorder.async_add_executor_job.assert_awaited_once()

    asyncio.run(run())


def test_unchanged_cover_only_redraws_when_area_changes(monkeypatch):
    async def run():
        s = session()
        s.mapping[0] = "cover.office"
        s.hass.states["cover.office"] = State("cover.office", "open")
        monkeypatch.setattr(panel_session, "async_track_state_change_event", Mock())
        area = Mock(return_value="Office")
        monkeypatch.setattr(panel_session, "_area", area)
        draw = Mock(wraps=panel_session.tile)
        monkeypatch.setattr(panel_session, "tile", draw)
        reader = asyncio.StreamReader()
        proc = SimpleNamespace(stdout=reader, stdin=SimpleNamespace(write=Mock(), drain=AsyncMock()))
        ready = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(s.exchange(proc, ready))
        try:
            reader.feed_data(b"READY\n")
            await asyncio.wait_for(ready, 1)
            for value in ("Office", "Office", "Hall"):
                area.return_value = value
                s.refresh(None)
                await asyncio.sleep(.02)
            assert [c.args[4] for c in draw.call_args_list] == ["Office", "Hall"]
        finally:
            reader.feed_data(b"END 0\n")
            await task

    asyncio.run(run())
