"""Selected HA controls, lifecycle and the local window protocol."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x.panel_session import (
    PanelSession,
    _exit_reason,
)
from custom_components.bticino_c300x.smart_home import (
    OPTION,
    describe,
    dispatch,
    slots,
    tile,
)


@pytest.mark.parametrize(
    "ids", [["unsupported.sample"], ["switch.a"] * 2, ["sensor.a"] * 9, "light.a"]
)
def test_invalid(ids):
    with pytest.raises(ValueError):
        slots({"favorites": ids})


def test_tiles():
    assert slots({"lights": ["switch.a"], "favorites": ["sensor.x"]}) == {
        0: "sensor.x",
        16: "switch.a",
    }
    assert tile(0, "sensor.x", None).startswith(
        b"0\tsensor\t0\tsensor.x\tUnavailable\t"
    )
    assert tile(
        0,
        "sensor.x",
        State(
            "sensor.x",
            "22",
            {"friendly_name": "Küche\nÜ\t", "unit_of_measurement": "°C"},
        ),
    ).startswith("0\tsensor\t0\tKüche Ü\t22 deg C\t".encode())
    assert describe(State("light.a", "on", {"brightness": 255}))[1]["more"] == (
        "turn_on",
        {"brightness_pct": 100},
    )
    assert describe(State("cover.a", "open", {"supported_features": 8}))[1] == {
        "stop": ("stop_cover", {})
    }
    assert describe(
        State(
            "climate.a",
            "heat",
            {
                "temperature": 25,
                "min_temp": 18,
                "max_temp": 25,
                "supported_features": 1,
            },
        )
    )[1] == {"less": ("set_temperature", {"temperature": 24.5})}


def test_only_selected_actions():
    async def run():
        call = AsyncMock()
        hass = SimpleNamespace(
            states={"switch.a": State("switch.a", "off")},
            services=SimpleNamespace(async_call=call),
        )
        mapping = {1: "switch.a"}
        for line in ("0 power", "1 turn_on", "1 open", "1 power\n", "1 power extra"):
            with pytest.raises(ValueError):
                await dispatch(hass, mapping, line)
        call.assert_not_called()
        await dispatch(hass, mapping, "1 power")
        call.assert_awaited_once_with(
            "switch", "turn_on", {"entity_id": "switch.a"}, blocking=True
        )

    asyncio.run(run())


def session():
    runtime = SimpleNamespace(
        api=Mock(),
        connection_state=SimpleNamespace(available=True),
        capabilities={"smart_home_panel": True},
    )
    entry = SimpleNamespace(
        entry_id="test",
        options={OPTION: {"favorites": ["sensor.x"]}},
        unique_id="example",
        runtime_data=runtime,
    )
    return PanelSession(
        SimpleNamespace(is_stopping=False, states={"sensor.x": State("sensor.x", "2")}),
        entry,
    )


def test_the_panel_needs_a_connected_agent_that_offers_it():
    s = session()
    assert s.idle()
    s.entry.runtime_data.connection_state.available = False
    assert not s.idle()
    s.entry.runtime_data.connection_state.available = True
    s.entry.runtime_data.capabilities = {}
    assert not s.idle()
    s.entry.runtime_data.capabilities = {"smart_home_panel": True}
    assert s.idle()
    s.task = Mock()
    s.stop()
    s.task.cancel.assert_called_once()
    assert not s.idle()


def test_exchange(monkeypatch):
    subscribe = Mock()
    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        subscribe,
    )

    async def run():
        s = session()
        s.failures = 3
        s.mapping.update({1: "sensor.y", 16: "light.office"})
        started = asyncio.get_running_loop().create_future()
        pipe = asyncio.StreamReader()
        proc = SimpleNamespace(
            stdout=pipe, stdin=SimpleNamespace(write=Mock(), drain=AsyncMock())
        )
        task = asyncio.create_task(s.exchange(proc, started))
        pipe.feed_data(b"READY\n")
        assert await asyncio.wait_for(started, 1)
        # An open window ends the series of failed starts.
        assert s.failures == 0
        await asyncio.sleep(0.01)
        assert proc.stdin.write.call_args_list[1].args[0].split(b"\t")[4] == b"2"
        s.hass.states["sensor.x"] = State("sensor.x", "3")
        s.refresh(None)
        await asyncio.sleep(0.01)
        assert proc.stdin.write.call_args_list[-1].args[0].split(b"\t")[4] == b"3"
        assert set(subscribe.call_args.args[1]) == {"sensor.x", "sensor.y"}
        pipe.feed_data(b"V 0 0 48 1\n")
        await asyncio.sleep(0.01)
        assert subscribe.call_args.args[1] == ["sensor.y"]
        proc.stdin.write.reset_mock()
        s.hass.states["sensor.x"] = State("sensor.x", "7")
        s.refresh(None)
        await asyncio.sleep(0.01)
        proc.stdin.write.assert_not_called()
        pipe.feed_data(b"V 1 0 48 -1\n")
        await asyncio.sleep(0.01)
        assert subscribe.call_args.args[1] == ["light.office"]
        pipe.feed_data(b"V 0 0 48 -1\n")
        await asyncio.sleep(0.01)
        assert any(
            c.args[0].startswith(b"0\tsensor\t0\tsensor.x\t7\t")
            for c in proc.stdin.write.call_args_list
        )
        pipe.feed_data(b"END 5\n")
        pipe.feed_eof()
        await asyncio.wait_for(task, 1)
        assert s.last_exit == "idle_timeout"
        assert s.last_seconds >= 0

    asyncio.run(run())


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        (b"END 0\n", "back"),
        (b"END 1\n", "start_failed"),
        # Neither the panel nor the agent ends a session with these codes.
        (b"END 3\n", "exit_3"),
        (b"END 12\n", "exit_12"),
        (b"END 14\n", "exit_14"),
        (b"END 7\n", "heartbeat_timeout"),
        (b"END 9\n", "display_not_ready"),
        (b"END 142\n", "panel_stalled"),
        (b"END 139\n", "segmentation_fault"),
        (b"END unknown\n", "invalid_exit"),
        (b"V 0 0 48 2\n", None),
    ],
)
def test_panel_exit_reason(line, reason):
    assert _exit_reason(line) == reason


def test_panel_entities_and_colors():
    from custom_components.bticino_c300x.panel_details import accent, details, header

    assert slots({"more": ["media_player.radio", "alarm_control_panel.home"]}) == {
        64: "media_player.radio",
        65: "alarm_control_panel.home",
    }
    assert header(
        State("weather.example", "sunny", {"temperature": 8, "temperature_unit": "°C"})
    ).endswith("\tsun\t8 °C\n".encode())
    assert header(State("sensor.example", "4", {"unit_of_measurement": "kW"})).endswith(
        b"\t-\n"
    )
    light = State(
        "light.table",
        "on",
        {"icon": "mdi:sofa", "color_temp_kelvin": 2700, "brightness": 191},
    )
    assert details(light)[:2] == ("sofa", "Warm white")
    assert accent(light) == "ffd17c"
    assert accent(State("light.table", "off")) != accent(light)
    assert (
        accent(
            State("light.table", "on", {"color_mode": "rgb", "rgb_color": [255, 0, 0]})
        )
        == "ff6e6e"
    )
    assert accent(State("climate.a", "auto", {"hvac_action": "cooling"})) == "86dbfa"
    assert details(State("cover.a", "open"), "Office")[1] == "Office"
    assert details(State("binary_sensor.door", "off", {"device_class": "garage_door"}))[
        :2
    ] == ("garage", "Door closed")
    assert details(State("alarm_control_panel.a", "disarmed"))[2] != "All closed"
    assert (
        details(State("alarm_control_panel.a", "disarmed", {"open_sensors": []}))[2]
        == "All closed"
    )


def test_adjustment_contract():
    from custom_components.bticino_c300x.panel_details import adjust

    assert adjust(
        State("light.a", "off", {"supported_color_modes": ["brightness"]}), 520
    ) == ("turn_on", {"brightness_pct": 52})
    assert adjust(
        State("cover.a", "open", {"supported_features": 4, "current_position": 40}), 600
    ) == ("set_cover_position", {"position": 60})
    assert adjust(
        State(
            "climate.a",
            "auto",
            {
                "supported_features": 1,
                "temperature": 20,
                "min_temp": 16,
                "max_temp": 26,
                "target_temp_step": 0.5,
            },
        ),
        573,
    ) == ("set_temperature", {"temperature": 21.5})
    for state in [
        State("light.a", "off"),
        State("cover.a", "open"),
        State("climate.a", "off"),
        State("sensor.a", "3"),
        None,
    ]:
        with pytest.raises(ValueError):
            adjust(state, 500)
    for value in [-1, 1001]:
        with pytest.raises(ValueError):
            adjust(State("light.a", "on", {"brightness": 100}), value)
    assert describe(State("media_player.a", "playing", {"supported_features": 1}))[
        1
    ] == {"media": ("media_pause", {})}
    assert describe(State("media_player.a", "paused", {"supported_features": 16384}))[
        1
    ] == {"media": ("media_play", {})}


@pytest.mark.parametrize("kind", ["slow", "failing", "outdated"])
def test_an_action_neither_closes_the_window_nor_is_cut_off(monkeypatch, kind):
    from custom_components.bticino_c300x import panel_session as panel

    async def run():
        monkeypatch.setattr(panel, "async_track_state_change_event", Mock())
        monkeypatch.setattr(panel, "ACTION_SECONDS", 0.01)
        s = session()
        s.mapping = {0: "switch.a"}
        s.hass.states["switch.a"] = State("switch.a", "off")
        done = []

        async def call(*args, **kwargs):
            if kind == "failing":
                raise RuntimeError
            await asyncio.sleep(0.05)
            done.append(args[1])

        s.hass.services = SimpleNamespace(async_call=call)
        s.hass.async_create_task = asyncio.create_task
        pipe = asyncio.StreamReader()
        proc = SimpleNamespace(
            stdout=pipe, stdin=SimpleNamespace(write=Mock(), drain=AsyncMock())
        )
        started = asyncio.get_running_loop().create_future()
        pipe.feed_data(
            b"READY\n" + (b"0 open\n" if kind == "outdated" else b"0 power\n")
        )
        task = asyncio.create_task(s.exchange(proc, started))
        await asyncio.sleep(0.03)
        assert not task.done()
        pipe.feed_data(b"END 0\n")
        await asyncio.wait_for(task, 1)
        assert s.last_exit == "back"
        await asyncio.sleep(0.05)
        assert done == (["turn_on"] if kind == "slow" else [])

    asyncio.run(run())


def test_quick_controls_follow_live_capabilities():
    asyncio.run(_check_quick_controls())


async def _check_quick_controls():
    states = {
        "fan.room": State(
            "fan.room", "on", {"percentage": 60, "supported_features": 1}
        ),
        "media_player.room": State(
            "media_player.room", "paused", {"supported_features": 48}
        ),
    }
    call = AsyncMock()
    hass = SimpleNamespace(states=states, services=SimpleNamespace(async_call=call))
    mapping = dict(enumerate(states))
    assert tile(0, mapping[0], states[mapping[0]]).split(b"\t")[8] == b"600"
    await dispatch(hass, mapping, "0 set 370")
    call.assert_awaited_once_with(
        "fan",
        "set_percentage",
        {"entity_id": mapping[0], "percentage": 37},
        blocking=True,
    )
    for action, service in (
        ("less", "media_previous_track"),
        ("more", "media_next_track"),
    ):
        await dispatch(hass, mapping, f"1 {action}")
        call.assert_awaited_with(
            "media_player", service, {"entity_id": mapping[1]}, blocking=True
        )
    states[mapping[1]] = State(mapping[1], "off", {"supported_features": 48})
    for attrs in (
        {"percentage": 30},
        {"supported_features": 1},
        {"percentage": 101, "supported_features": 1},
    ):
        states[mapping[0]] = State(mapping[0], "on", attrs)
        with pytest.raises(ValueError):
            await dispatch(hass, mapping, "0 set 350")
    with pytest.raises(ValueError):
        await dispatch(hass, mapping, "1 more")
    assert call.await_count == 3


@pytest.mark.parametrize("failure", ["blocked", "failed", "none"])
def test_panel_heartbeat_diagnostics(monkeypatch, failure):
    from custom_components.bticino_c300x import panel_session as panel

    async def run():
        s = session()
        monkeypatch.setattr(panel, "async_track_state_change_event", Mock())
        draining = asyncio.Event()

        async def drain():
            draining.set()
            if failure == "failed":
                raise ValueError("private data")
            if failure == "blocked":
                await asyncio.Event().wait()

        pipe = asyncio.StreamReader()
        proc = SimpleNamespace(
            stdout=pipe, stdin=SimpleNamespace(write=Mock(), drain=drain)
        )
        started = asyncio.get_running_loop().create_future()
        pipe.feed_data(b"READY\n")
        task = asyncio.create_task(s.exchange(proc, started))
        await asyncio.wait_for(draining.wait(), 1)
        pipe.feed_data(b"END 7\n")
        await asyncio.wait_for(task, 1)
        assert s.last_exit == "heartbeat_timeout"
        report = s.last_heartbeat
        assert report["phase"] == ("waiting" if failure == "none" else "draining")
        assert report["sender"] == ("ValueError" if failure == "failed" else "running")
        assert "private" not in str(report)
        assert (report["seconds_since_drain"] is None) == (failure != "none")

    asyncio.run(run())


def test_lost_agent_diagnostic_survives_panel_exit():
    from time import monotonic

    from custom_components.bticino_c300x.panel_camera import CameraView

    s = session()
    camera = s._camera = CameraView(s.hass, s.entry, None)
    camera.report = {"source": "c300x", "packets_forwarded": 1}
    camera.started = monotonic()
    s.entry.runtime_data.connection_state.available = False
    s.check()
    camera.ended("panel_exit")
    assert camera.report["end"] == "station_not_idle"


@pytest.mark.parametrize("navigate", [False, True])
def test_custom_page_exchange(monkeypatch, navigate):
    from custom_components.bticino_c300x import panel_pages, panel_session

    monkeypatch.setattr(panel_session, "async_track_state_change_event", Mock())

    async def run():
        s = session()
        s.entry.options = {
            panel_pages.ROOMS: [
                {"name": "Power", "card": "gauge", "entities": ["sensor.x"]}
            ],
            panel_session.VISITORS: False,
        }
        if navigate:
            # A page card entry follows the tile's tap action.
            from custom_components.bticino_c300x import panel_tiles

            s.entry.options[panel_session.VISITORS] = True
            s.entry.options[panel_tiles.TILES] = [
                {"entity": "sensor.x", "tap_action": "navigate:visitors"}
            ]
            s.hass.async_create_task = asyncio.create_task
        s._layout()
        s.hass.async_add_executor_job = asyncio.to_thread
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )

        async def receive(prefix):
            async with asyncio.timeout(2):
                while True:
                    line = await writes.get()
                    if line.startswith(prefix):
                        return line

        task = asyncio.create_task(
            s.exchange(proc, asyncio.get_running_loop().create_future())
        )
        try:
            pipe.feed_data(b"READY\n")
            await receive(b"BOARD 7\n")
            await receive(b"%112 B 988 424 1 ")
            pipe.feed_data(b"B 0 200 200\nB 1 200 200\n")
            if navigate:
                await receive(b"JUMP 7 13\n")
                return
            await receive(b"OPEN 112 ROW\n")
            pipe.feed_data(b"V 7 0 48 112\n")
            await receive(b"112\tsensor\t")
            pipe.feed_data(b"V 7 0 48 -1\n")
            await receive(b"%112 B 988 424 2 ")
        finally:
            pipe.feed_data(b"END 3\n")
            pipe.feed_eof()
            await asyncio.wait_for(task, 1)

    asyncio.run(run())


def test_last_grid_page_and_high_slot(monkeypatch):
    from custom_components.bticino_c300x import panel_pages, panel_session

    subscribe = Mock()
    monkeypatch.setattr(panel_session, "async_track_state_change_event", subscribe)

    async def run():
        s = session()
        keys = [f"switch.office_{k}" for k in range(16)]
        rooms = [
            {"name": str(i), "entities": keys, "columns": 2, "rows": 3}
            for i in range(5)
        ]
        s.entry.options = {panel_pages.ROOMS: rooms, panel_session.VISITORS: False}
        s.hass.states = {k: State(k, "off") for k in keys}
        s.hass.services = SimpleNamespace(async_call=AsyncMock())
        s.hass.async_create_task = asyncio.create_task
        s._layout()
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )
        task = asyncio.create_task(
            s.exchange(proc, asyncio.get_running_loop().create_future())
        )
        try:
            pipe.feed_data(b"READY\n")
            async with asyncio.timeout(2):
                assert b"GRID 11 2 3\n" in await writes.get()
                assert b"112\tswitch" in await writes.get()
                assert set(subscribe.call_args.args[1]) == set(keys[:6])
                pipe.feed_data(b"Q 7 12\nQ 7 6\n")
                preview = await writes.get()
                assert preview.startswith(b"PEEK 118\tswitch")
                assert preview.count(b"PEEK ") == 6 and preview.endswith(b"SHOW 7 6\n")
                assert set(subscribe.call_args.args[1]) == set(keys[:6])
                pipe.feed_data(b"V 11 12 48 -1\n")
                data = await writes.get()
                assert data.startswith(b"188\tswitch") and b"191\tswitch" in data
                assert set(subscribe.call_args.args[1]) == set(keys[12:])
                pipe.feed_data(b"191 power\nV 11 12 48 191\n")
                assert b"191\tswitch" in await writes.get()
                assert subscribe.call_args.args[1] == keys[-1:]
                s.hass.services.async_call.assert_awaited_once_with(
                    "switch", "turn_on", {"entity_id": keys[-1]}, blocking=True
                )
        finally:
            pipe.feed_data(b"END 3\n")
            pipe.feed_eof()
            await asyncio.wait_for(task, 1)

    asyncio.run(run())


def test_alarm_extra_is_scoped_to_the_visible_alarm():
    from custom_components.bticino_c300x.panel_options import ALARM_ACTION
    from custom_components.bticino_c300x.panel_pages import ALARM, first_slot

    async def run():
        s = session()
        call = AsyncMock()
        s.hass.services = SimpleNamespace(async_call=call)
        i = first_slot(ALARM)
        key = "alarm_control_panel.home"
        s.hass.states[key] = State(key, "disarmed")
        s.entry.options[ALARM_ACTION] = "script.leave"
        s.hass.states["script.leave"] = State("script.leave", "off")
        await s._act({0: key}, "EXTRA", 0)
        await s._act({i: key}, "EXTRA", -1)
        call.assert_not_awaited()
        await s._act({i: key}, "EXTRA", i)
        s.hass.states["script.leave"] = State("script.leave", "on")
        await s._act({i: key}, "EXTRA", i)
        s.entry.options[ALARM_ACTION] = key
        await s._act({i: key}, "EXTRA", i)
        call.assert_awaited_once_with(
            "script", "turn_on", {"entity_id": "script.leave"}, blocking=True
        )

    asyncio.run(run())


@pytest.mark.parametrize(("setting", "enabled"), [(None, True), (False, False), (True, True)])
def test_wall_design_exchange(monkeypatch, setting, enabled):
    from custom_components.bticino_c300x.smart_home import WALL_EDIT

    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        Mock(),
    )

    async def run():
        s = session()
        if setting is not None:
            s.entry.options[WALL_EDIT] = setting
        s.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda fn, *args: fn(*args)
        )
        s.hass.async_create_task = Mock()
        s.hass.config_entries = Mock()
        pipe = asyncio.StreamReader()
        proc = SimpleNamespace(
            stdout=pipe, stdin=SimpleNamespace(write=Mock(), drain=AsyncMock())
        )
        started = asyncio.get_running_loop().create_future()
        pipe.feed_data(b"READY\nD OPEN\n0 power\nD 1 0\nEND 0\n")
        await s.exchange(proc, started)
        writes = b"".join(call.args[0] for call in proc.stdin.write.call_args_list)
        assert (b"DESIGN ON\n" in writes) is enabled
        assert (b"DESIGN SHOW\n" in writes) is enabled
        assert s.last_exit == ("back" if enabled else "invalid_message")
        s.hass.async_create_task.assert_not_called()
        s.hass.config_entries.async_update_entry.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("second_bank", [False, "room", "lights", "shades"])
def test_wall_save_refreshes_open_panel_in_place(monkeypatch, second_bank):
    """Drive the connected native UI through a save and a second edit."""
    import os
    from pathlib import Path

    from custom_components.bticino_c300x.panel_tiles import TILES
    from custom_components.bticino_c300x.smart_home import WALL_EDIT

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        Mock(),
    )

    async def run():
        s = session()
        # The options changed while the launcher was waiting.
        s.hass.states["sensor.y"] = State("sensor.y", "3")
        s.entry.options = {WALL_EDIT: True, OPTION: {"favorites": ["sensor.y"]}}
        edited = "sensor.y"
        apply = b"APPLY 0\n"
        if second_bank in ("lights", "shades"):
            domain, page = ("light", 1) if second_bank == "lights" else ("cover", 2)
            keys = [f"{domain}.item{i}" for i in range(16)]
            for key in keys:
                s.hass.states[key] = State(key, "off" if page == 1 else "closed")
            s.entry.options[OPTION] = {second_bank: keys}
            edited = keys[8]
            apply = f"APPLY {page} 8\n".encode()
        elif second_bank:
            apply = b"APPLY 7 1\n"
            from custom_components.bticino_c300x.panel_pages import ROOMS

            s.entry.options = {
                WALL_EDIT: True,
                ROOMS: [
                    {
                        "name": "Room",
                        "entities": ["sensor.x", "sensor.y"],
                        "columns": 1,
                        "rows": 1,
                    }
                ],
            }
        s.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda fn, *args: fn(*args)
        )
        s.hass.config_entries = Mock()
        s.hass.config_entries.options.async_progress_by_handler.return_value = []
        s.hass.config_entries.async_update_entry.side_effect = lambda entry, options: (
            setattr(entry, "options", options)
        )
        child = await asyncio.create_subprocess_exec(
            binary,
            "--design-input",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        pipe = asyncio.StreamReader()
        frames = asyncio.Queue()

        def write(data):
            child.stdin.write(data)
            frames.put_nowait(data)

        proc = SimpleNamespace(
            stdout=pipe, stdin=SimpleNamespace(write=write, drain=child.stdin.drain)
        )
        started = asyncio.get_running_loop().create_future()

        async def frame(suffix):
            while True:
                data = await frames.get()
                if data.endswith(suffix):
                    return data

        async def tap(x, y, expect=True):
            write(f"TOUCH {x} {y} {x} {y}\n".encode())
            if expect:
                command = await child.stdout.readline()
                assert command.startswith(b"D ")
                pipe.feed_data(command)

        task = asyncio.create_task(s.exchange(proc, started))
        try:
            async with asyncio.timeout(6):
                await frame(b"+\n")
                pipe.feed_data(b"READY\n")
                assert await started
                for iteration in range(3):
                    await tap(440, 38)
                    grid = await frame(b"DESIGN SHOW\n")
                    if second_bank:
                        if not iteration:
                            await tap(955, 38)
                            grid = await frame(b"DESIGN SHOW\n")
                        assert b" 2 2\t" in grid
                    await tap(110, 125)
                    await frame(b"DESIGN SHOW\n")
                    await tap(110, 125)
                    await frame(b"DESIGN SHOW\n")
                    await tap(110, 125, False)
                    await tap(60, 270, False)
                    await tap(900, 533)
                    await frame(b"DESIGN SHOW\n")
                    await tap(90, 550)
                    await frame(b"DESIGN SHOW\n")
                    await tap(665, 38)
                    await frame(b"DESIGN SHOW\n")
                    await tap(704, 120)
                    await frame(b"DESIGN SAVED\n")
                    assert apply in await frame(apply)
                    snapshot = await frame(b"+\n")
                    if second_bank == "room":
                        assert (
                            b"113\tsensor" in snapshot
                            and b"112\tsensor" not in snapshot
                        )
                    write(b"RENDER\n")
                    ack = await child.stdout.readline()
                    assert ack == b"APPLIED\n"
                    pipe.feed_data(ack)
                pipe.feed_data(b"END 0\n")
                await task
                assert s.last_exit == "back"
                assert s.entry.options[TILES][0]["entity"] == edited
                assert s.entry.options[TILES][0]["name"] == "qqq"
                assert s.hass.config_entries.async_update_entry.call_count == 3
                s.hass.config_entries.async_schedule_reload.assert_not_called()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            child.stdin.close()
            await child.wait()

    asyncio.run(run())


def test_wall_editor_cancel_restores_current_snapshot(monkeypatch):
    from custom_components.bticino_c300x.smart_home import WALL_EDIT

    subscribe = Mock()
    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        subscribe,
    )

    async def run():
        s = session()
        s.entry.options[WALL_EDIT] = True
        s.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda fn, *args: fn(*args)
        )
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )
        started = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(s.exchange(proc, started))

        async def receive(end):
            async with asyncio.timeout(1):
                while True:
                    data = await writes.get()
                    if data.endswith(end):
                        return data

        try:
            pipe.feed_data(b"READY\n")
            await started
            assert b"0\tsensor" in await receive(b"+\n")
            pipe.feed_data(b"D OPEN\n")
            await receive(b"DESIGN SHOW\n")
            subscribe.return_value.assert_called_once_with()
            s.refresh(None)
            await receive(b".\n")
            pipe.feed_data(b"D 1 0\n")
            await receive(b"DESIGN END\n")
            assert subscribe.call_count == 2
            assert b"0\tsensor" in await receive(b"+\n")
        finally:
            pipe.feed_data(b"END 0\n")
            await task

    asyncio.run(run())


def test_open_panel_rejects_replaced_controls():
    from custom_components.bticino_c300x.panel_tiles import TILES

    async def run():
        s = session()
        s.hass.states["switch.a"] = State("switch.a", "off")
        s.entry.options = {OPTION: {"favorites": ["switch.a"]}}
        s._layout()
        s.hass.services = SimpleNamespace(async_call=AsyncMock())
        s.entry.options = {
            **s.entry.options,
            TILES: [{"entity": "switch.a", "tap_action": "toggle"}],
        }
        await s._act({0: "switch.a"}, "0 power", -1)
        s.hass.services.async_call.assert_not_awaited()
        s._layout()
        s.entry.options = {**s.entry.options, "unrelated": True}
        await s._act({0: "switch.a"}, "0 power", -1)
        s.hass.services.async_call.assert_awaited_once()
        s.entry.options = {OPTION: {"favorites": ["sensor.x"]}}
        await s._act({0: "switch.a"}, "0 power", -1)
        s.hass.services.async_call.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("slow", [False, True])
def test_confirmed_lock_action_during_revocation_or_slow_service(monkeypatch, slow):
    from custom_components.bticino_c300x.panel_access import ACCESS

    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        Mock(),
    )

    async def run():
        s = session()
        key = "lock.demo"
        s.entry.options = {OPTION: {"favorites": [key]}, ACCESS: [key]}
        s.hass.states[key] = State(key, "locked")
        s.hass.services = SimpleNamespace(async_call=AsyncMock())
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )
        started = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(s.exchange(proc, started))
        try:
            async with asyncio.timeout(2):
                pipe.feed_data(b"READY\n")
                await started
                pipe.feed_data(b"V 0 0 48 0\n")
                while b"&" not in (frame := await writes.get()):
                    pass
                token = frame.split(b"&", 1)[1].split(b"\t", 1)[0]
                assert len(token) == 16 and b"unlock" in frame
                command = b"A " + token + b" unlock 0 \n"
                if slow:
                    started_service, release = asyncio.Event(), asyncio.Event()

                    async def unlock(*args, **kwargs):
                        started_service.set()
                        await release.wait()

                    s.hass.async_create_task = asyncio.create_task
                    s.hass.services.async_call.side_effect = unlock
                    pipe.feed_data(command)
                    try:
                        await started_service.wait()
                        pipe.feed_data(command + b"END 0\n")
                        await asyncio.wait_for(asyncio.shield(task), 1)
                        assert s.last_exit == "back"
                        s.hass.services.async_call.assert_awaited_once()
                    finally:
                        release.set()
                    return
                s.entry.options = {OPTION: {"favorites": [key]}}
                pipe.feed_data(command)
                # The revoked access ends the window before anything is unlocked.
                while b"STOP\n" not in (await writes.get()):
                    pass
                s.hass.services.async_call.assert_not_awaited()
        finally:
            pipe.feed_data(b"END 0\n")
            await task
        assert s.last_exit == "layout_changed"

    asyncio.run(run())


def test_discard_after_external_save_resolves_room_by_name(monkeypatch):
    from custom_components.bticino_c300x.panel_pages import ROOMS
    from custom_components.bticino_c300x.smart_home import WALL_EDIT

    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        Mock(),
    )

    async def run():
        s = session()
        room = {"name": "Room", "entities": ["sensor.x"]}
        s.entry.options = {WALL_EDIT: True, ROOMS: [room]}
        s.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda fn, *args: fn(*args)
        )
        s.hass.config_entries = Mock()
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )
        started = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(s.exchange(proc, started))
        try:
            async with asyncio.timeout(2):
                pipe.feed_data(b"READY\nD OPEN\nD 1 22\nD 2 6:Draft\n")
                while b"Draft" not in await writes.get():
                    pass
                s.entry.options = {
                    WALL_EDIT: True,
                    ROOMS: [{"name": "Other", "entities": ["sensor.y"]}, room],
                }
                pipe.feed_data(b"D 3 0\nD 4 7\n")
                while b"APPLY 8\n" not in await writes.get():
                    pass
                assert b"128\tsensor" in await writes.get()
                pipe.feed_data(b"APPLIED\n")
        finally:
            pipe.feed_data(b"END 0\n")
            await task
        assert s.last_exit == "back"
        s.hass.config_entries.async_update_entry.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("enabled,empty", [(True, True), (True, False), (False, True)])
def test_empty_page_direct_insert(enabled, empty, monkeypatch):
    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        Mock(),
    )
    from custom_components.bticino_c300x.panel_pages import ROOMS
    from custom_components.bticino_c300x.smart_home import WALL_EDIT

    async def run():
        s = session()
        s.entry.options = {
            WALL_EDIT: enabled,
            ROOMS: [{"name": "Office", "entities": [] if empty else ["sensor.x"]}],
        }
        s.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda fn, *args: fn(*args)
        )
        s.hass.config_entries = Mock()
        pipe = asyncio.StreamReader()
        proc = SimpleNamespace(
            stdout=pipe, stdin=SimpleNamespace(write=Mock(), drain=AsyncMock())
        )
        started = asyncio.get_running_loop().create_future()
        pipe.feed_data(b"READY\nD ADD\nEND 0\n")
        await s.exchange(proc, started)
        writes = b"".join(call.args[0] for call in proc.stdin.write.call_args_list)
        assert (b"DESIGN 6\tBy entity\t" in writes) is (enabled and empty)
        assert (b"DESIGN 7\tBy card\t" in writes) is (enabled and empty)
        assert s.last_exit == ("back" if enabled and empty else "invalid_message")
        s.hass.config_entries.async_update_entry.assert_not_called()

    asyncio.run(run())


def test_ignored_press_logs_no_typed_value(monkeypatch, caplog):
    import logging

    from custom_components.bticino_c300x import panel_session as panel

    async def refuse(*_args, **_kwargs):
        raise ValueError("time data 'typed-secret' does not match format")

    async def run():
        s = session()
        s.hass.states["switch.a"] = State("switch.a", "off")
        s.entry.options = {OPTION: {"favorites": ["switch.a"]}}
        s._layout()
        monkeypatch.setattr(panel, "dispatch", refuse)
        with caplog.at_level(logging.DEBUG, logger=panel.__name__):
            await s._act({0: "switch.a"}, "0 =when typed-secret", 0)

    asyncio.run(run())
    assert "typed-secret" not in caplog.text
    assert "Smart Home press ignored (ValueError, entry)" in caplog.text


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("3 =key typed", "entry"),
        ("3 !key", "inline"),
        ("3 ^key", "style"),
        ("3 gesture1", "gesture"),
        ("3 range 40", "range"),
        ("3 press", "press"),
        ("3 step+", "step+"),
        ("3 typed text", "other"),
    ],
)
def test_press_kind_names_no_value(message, kind):
    from custom_components.bticino_c300x.panel_session import _press_kind

    assert _press_kind(message) == kind


def test_panel_options_have_no_dead_busy_guard():
    from custom_components.bticino_c300x import panel_design, panel_options

    assert not hasattr(panel_options, "busy")
    assert "Station busy" not in Path(panel_design.__file__).read_text()


@pytest.mark.parametrize("action", [None, "script.leave"])
def test_alarm_extra_line_follows_the_option(monkeypatch, action):
    from custom_components.bticino_c300x.panel_options import ALARM_ACTION

    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_session.async_track_state_change_event",
        Mock(),
    )

    async def run():
        s = session()
        key = "alarm_control_panel.home"
        s.hass.states[key] = State(key, "disarmed")
        s.hass.states["script.leave"] = State(
            "script.leave", "off", {"friendly_name": "Leave"}
        )
        s.entry.options = {OPTION: {"favorites": ["sensor.x"], "alarm": [key]}}
        if action:
            s.entry.options[ALARM_ACTION] = action
        started = asyncio.get_running_loop().create_future()
        pipe = asyncio.StreamReader()
        proc = SimpleNamespace(
            stdout=pipe, stdin=SimpleNamespace(write=Mock(), drain=AsyncMock())
        )
        task = asyncio.create_task(s.exchange(proc, started, alarm=True))
        pipe.feed_data(b"READY\n")
        await asyncio.wait_for(started, 1)
        await asyncio.sleep(0.02)
        written = b"".join(c.args[0] for c in proc.stdin.write.call_args_list)
        pipe.feed_data(b"END 3\n")
        pipe.feed_eof()
        await asyncio.wait_for(task, 1)
        return [line for line in written.split(b"\n") if line.startswith(b"EXTRA ")]

    # Without an action the panel is told to show none, so a removed one goes.
    assert asyncio.run(run()) == ([b"EXTRA Leave"] if action else [b"EXTRA -"])


def test_visitor_scroll_only_moves_the_photo_window(monkeypatch):
    from custom_components.bticino_c300x import panel_session, panel_visitors

    async def run():
        s = session()
        records = [
            {"id": str(n), "at": 1800000000 + n, "outcome": "missed"} for n in range(11)
        ]
        journal = SimpleNamespace(closed=False, items=Mock(return_value=records))
        monkeypatch.setattr(
            panel_visitors,
            "_manager",
            lambda *_: SimpleNamespace(journal=journal, closed=False),
        )
        monkeypatch.setattr(panel_visitors, "_current", lambda _, key: records[int(key)])
        s._layout()
        monkeypatch.setattr(panel_session, "async_track_state_change_event", Mock())
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )
        started = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(s.exchange(proc, started))
        try:
            async with asyncio.timeout(2):
                pipe.feed_data(b"READY\n")
                await started
                pipe.feed_data(
                    f"W 2\nV {panel_session.VISITOR_PAGE} 0 48 -1\n".encode()
                )
                while b"VISITS 11" not in (frame := await writes.get()):
                    assert b"VISIT_ROW" not in frame
                for target in (2, 8, 0):
                    pipe.feed_data(f"W 1\nW 10\nW {target}\n".encode())
                    frame = await writes.get()
                    assert frame.startswith(b"VISIT_ROW\n")
                    assert frame.endswith(b"+\n")
                    assert frame.count(b"\tvisit\t") == 8
                    assert b"VISITS " not in frame and b"@\t" not in frame
                journal.items.assert_called_once()
        finally:
            pipe.feed_data(b"END 0\n")
            await task

    asyncio.run(run())


def test_light_drag_coalesces_only_the_same_control():
    from custom_components.bticino_c300x.panel_session import _LightDrag

    async def run():
        s = session()
        s.hass.async_create_task = asyncio.create_task
        s.hass.states["light.test"] = State(
            "light.test", "on", {"supported_color_modes": ["hs"], "brightness": 128}
        )
        started = asyncio.Event()
        release = asyncio.Event()
        sent = []

        async def service(domain, action, data, *, blocking):
            assert domain == "light" and action == "turn_on" and blocking
            sent.append(data)
            started.set()
            await release.wait()

        s.hass.services = SimpleNamespace(async_call=service)
        drag = _LightDrag(s)
        mapping = {0: "light.test", 1: "fan.test"}
        assert await drag.submit(mapping, "0 set 320", 0)
        await asyncio.wait_for(started.wait(), 1)
        for value in (400, 650, 810):
            assert await drag.submit(mapping, f"0 set {value}", 0)
        assert len(sent) == 1
        release.set()
        assert await drag.submit(mapping, "0 hs 120 50", 0)
        assert not await drag.submit(mapping, "1 set 360", 1)
        assert not await drag.submit(mapping, "0 power", 0)
        assert sent == [
            {"entity_id": "light.test", "brightness_pct": 32},
            {"entity_id": "light.test", "brightness_pct": 81},
            {"entity_id": "light.test", "hs_color": [120, 50]},
        ]
        assert await drag.submit(mapping, "0 set 900", 0)
        s.entry.runtime_data.connection_state.available = False
        await drag.flush()
        assert len(sent) == 3

    asyncio.run(run())


def test_person_opens_current_location(monkeypatch):
    from custom_components.bticino_c300x import panel_session

    async def run():
        s = session()
        key = "person.demo"
        s.entry.options = {OPTION: {"favorites": [key]}}
        s.hass.states = {key: State(key, "home", {"latitude": 1, "longitude": 2})}
        s.hass.async_add_executor_job = asyncio.to_thread
        s._layout()
        monkeypatch.setattr(panel_session, "async_track_state_change_event", Mock())
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )
        started = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(s.exchange(proc, started))
        try:
            async with asyncio.timeout(3):
                pipe.feed_data(b"READY\n")
                await started
                pipe.feed_data(b"V 0 0 48 0\n")
                while b"MAP 0\t" not in (frame := await writes.get()):
                    assert not task.done()
                for serial in (1, 2):
                    while b"%0 B " not in frame:
                        assert b"BOARD_ERROR" not in frame
                        frame = await writes.get()
                    assert f"%0 B 988 424 {serial} ".encode() in frame
                    if serial == 1:
                        pipe.feed_data(b"M 1 0 460 212 30 0\n")
                        frame = b""
                pipe.feed_data(b"V 0 0 48 -1\n")
                while b"\tperson\t" not in (frame := await writes.get()):
                    assert b"MAP " not in frame
        finally:
            pipe.feed_data(b"END 0\n")
            await task

    asyncio.run(run())


@pytest.mark.parametrize("secondary", [True, False])
def test_conditional_page_reappears_without_a_new_session(monkeypatch, secondary):
    from custom_components.bticino_c300x import panel_pages, panel_session

    subscribe = Mock()
    monkeypatch.setattr(panel_session, "async_track_state_change_event", subscribe)

    async def run():
        s = session()
        key = "binary_sensor.gate"
        s.hass.states[key] = State(key, "off")
        s.entry.options = {
            **s.entry.options,
            panel_session.VISITORS: False,
            panel_pages.ROOMS: [
                {
                    "name": "Conditional",
                    "card": "conditional",
                    "entities": ["sensor.x", key] if secondary else [key],
                    "settings": {
                        "entity": "sensor.x",
                        "above": "0",
                        "rules": [{"entity": key, "operator": "state", "value": "on"}],
                    }
                    if secondary
                    else {"entity": key, "state": "on"},
                }
            ],
        }
        s._layout()
        pipe = asyncio.StreamReader()
        writes = asyncio.Queue()
        proc = SimpleNamespace(
            stdout=pipe,
            stdin=SimpleNamespace(write=writes.put_nowait, drain=AsyncMock()),
        )
        task = asyncio.create_task(
            s.exchange(proc, asyncio.get_running_loop().create_future())
        )
        try:
            async with asyncio.timeout(3):
                pipe.feed_data(b"READY\n")
                for value, expected in (
                    ("off", b"TABS 0\n"),
                    ("on", b"TABS 07\n"),
                    ("off", b"TABS 0\n"),
                ):
                    if value != s.hass.states[key].state:
                        assert key in subscribe.call_args.args[1]
                        s.hass.states[key] = State(key, value)
                        subscribe.call_args.args[2](None)
                    while expected not in await writes.get():
                        pass
        finally:
            pipe.feed_data(b"END 0\n")
            await asyncio.wait_for(task, 1)

    asyncio.run(run())
