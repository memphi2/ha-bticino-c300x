"""HA Recorder and panel navigation with synthetic hourly readings."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant import bootstrap, config_entries, core, loader, setup
from homeassistant.util import dt

from custom_components.bticino_c300x import panel_history, panel_pages
from custom_components.bticino_c300x.panel_pages import ORDER, ROOMS


def test_room_order_and_slots():
    pages = {
        ROOMS: [
            {"name": "Küche", "entities": ["light.one", "lock.door"], "position": 1},
            {
                "name": "Garage",
                "entities": ["sensor.power"],
                "position": 3,
                "icon": "bolt",
            },
        ],
        ORDER: ["more", "lights"],
    }
    mapping = {0: "sensor.x", 16: "light.two", 64: "fan.office"}
    tabs, labels, custom = panel_pages.navigation(pages, mapping)
    assert list(custom) == [7, 8]
    assert tabs == [7, 4, 8, 1, 0]
    assert mapping[113] == "lock.door" and mapping[128] == "sensor.power"
    assert labels == "~7\tsofa\tKüche\n~8\tbolt\tGarage\n"
    assert panel_pages.navigation({ROOMS: pages[ROOMS]}, {})[0] == [7, 8]


@pytest.mark.parametrize(
    "changes",
    [
        {"position": 0},
        {"position": 2.5},
        {"name": "  "},
        {"name": "x" * 23},
        {"icon": "fake"},
        {"entities": ["unsupported.test"]},
        {"entities": ["light.test"] * 2},
    ],
)
def test_bad_room(changes):
    room = {"name": "Study", "entities": ["light.test"]}
    with pytest.raises(ValueError):
        panel_pages.layout({ROOMS: [room | changes]})
    with pytest.raises(ValueError):
        panel_pages.layout({ROOMS: [room, room]})


def test_visible_statistics(monkeypatch):
    async def run():
        h = SimpleNamespace(
            config=SimpleNamespace(components={"recorder"}),
            states={
                "sensor.x": core.State("sensor.x", "12"),
                "sensor.y": core.State("sensor.y", "14"),
            },
        )
        charts = panel_history.Charts(h, asyncio.Event())
        fetch = AsyncMock(return_value={})
        monkeypatch.setattr(panel_history, "fetch", fetch)
        charts.select({0: "sensor.x"})
        charts.update()
        charts.select({40: "sensor.y", 41: "light.office"})
        assert charts.update() == {40: b"#40\t-\n"}
        await charts.job
        charts.update()
        assert fetch.await_count == 1 and fetch.await_args.args[1] == {"sensor.y"}
        charts.select({0: "sensor.x"})
        fetch.side_effect = TimeoutError()
        charts.update()
        await charts.job
        assert charts.update() == {0: b"#0\t-\n"}
        await charts.close()

    asyncio.run(run())


def test_ha_statistics(tmp_path):
    pytest.importorskip("sqlalchemy")
    from homeassistant.components.recorder import get_instance, statistics
    from homeassistant.helpers.recorder import async_initialize_recorder

    async def run():
        hass = core.HomeAssistant(str(tmp_path))
        hass.config.skip_pip = True
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        assert await bootstrap.async_load_base_functionality(hass)
        async_initialize_recorder(hass)
        try:
            assert await setup.async_setup_component(hass, "recorder", {"recorder": {}})
            await hass.async_start()
            end = dt.utcnow().replace(minute=0, second=0, microsecond=0)
            for key, energy in (("sensor.meter", True), ("sensor.power", False)):
                unit = "kWh" if energy else "W"
                hass.states.async_set(key, "100", {"unit_of_measurement": unit})
                statistics.async_import_statistics(
                    hass,
                    {
                        "statistic_id": key,
                        "source": "recorder",
                        "name": None,
                        "mean_type": statistics.StatisticMeanType.NONE
                        if energy
                        else statistics.StatisticMeanType.ARITHMETIC,
                        "has_sum": energy,
                        "unit_of_measurement": unit,
                        "unit_class": "energy" if energy else "power",
                    },
                    [
                        {
                            "start": end - timedelta(hours=h),
                            **(
                                {"sum": 100 - h}
                                if energy
                                else {
                                    "mean": 10 * h,
                                    "min": 10 * h - 1,
                                    "max": 10 * h + 2,
                                }
                            ),
                        }
                        for h in (25, 24, 22, 21)
                    ],
                )
            await get_instance(hass).async_block_till_done()
            from custom_components.bticino_c300x.panel_energy import _query

            energy_data = await get_instance(hass).async_add_executor_job(
                _query, hass, end - timedelta(hours=24), end, {"sensor.meter"}
            )
            assert energy_data["sensor.meter"][0]["change"] == 1
            power_data = await get_instance(hass).async_add_executor_job(
                _query, hass, end - timedelta(hours=24), end, {"sensor.power"}, 1
            )
            assert power_data["sensor.power"][0]["mean"] == 240
            assert len(power_data["sensor.power"]) == 36
            result = await panel_history.fetch(
                hass, {"sensor.meter", "sensor.power"}, end
            )
            short = await panel_history.fetch(hass, {"sensor.power"}, end, 2)
            assert not short.get("sensor.power")
            assert result["sensor.power"][0]["max"] == 252
            assert result["sensor.power"][0]["min"] == 249
            assert panel_history.series(
                result["sensor.meter"], end, True, "kWh"
            ).endswith("1,-,-,1" + ",-" * 20)
            assert panel_history.series(
                result["sensor.power"], end, False, "W"
            ).endswith("240,-,220,210" + ",-" * 20)
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_reopen_reuses_hourly_statistics(monkeypatch):
    async def run():
        h = SimpleNamespace(
            config=SimpleNamespace(components={"recorder"}),
            states={"sensor.x": core.State("sensor.x", "12")},
        )
        charts = panel_history.Charts(h, asyncio.Event())
        end = dt.utcnow().replace(minute=0, second=0, microsecond=0)
        monkeypatch.setattr(
            panel_history.dt, "utcnow", lambda: end + timedelta(seconds=20)
        )
        fetch = AsyncMock(
            return_value={
                "sensor.x": [
                    {"start": (end - timedelta(hours=1)).timestamp(), "mean": 12}
                ]
            }
        )
        monkeypatch.setattr(panel_history, "fetch", fetch)
        for _ in range(10):
            charts.select({0: "sensor.x"})
            charts.update()
            if charts.job:
                await charts.job
            assert charts.update()[0].endswith(b",12\n")
            await charts.close()
        assert fetch.await_count == 1
        end += timedelta(hours=1)
        charts.select({0: "sensor.x"})
        charts.update()
        await charts.job
        assert fetch.await_count == 2
        await charts.close()

    asyncio.run(run())


def test_the_last_hour_waits_for_compiled_statistics(monkeypatch):
    async def run():
        h = SimpleNamespace(
            config=SimpleNamespace(components={"recorder"}),
            states={"sensor.x": core.State("sensor.x", "12")},
        )
        charts = panel_history.Charts(h, asyncio.Event())
        hour = dt.utcnow().replace(minute=0, second=0, microsecond=0)
        now = [hour + timedelta(seconds=5)]
        monkeypatch.setattr(panel_history.dt, "utcnow", lambda: now[0])
        rows = [{"start": (hour - timedelta(hours=2)).timestamp(), "mean": 7}]
        fetch = AsyncMock(return_value={"sensor.x": rows})
        monkeypatch.setattr(panel_history, "fetch", fetch)
        charts.select({0: "sensor.x"})
        charts.update()
        await charts.job
        # Five seconds past the hour the window still ends with the last
        # compiled hour.
        assert fetch.await_args.args[2] == hour - timedelta(hours=1)
        assert charts.update()[0].endswith(b",7\n")
        now[0] = hour + timedelta(seconds=20)
        charts.update()
        await charts.job
        assert fetch.await_args.args[2] == hour
        # Recorder has not written the last hour yet: ask again a minute later.
        assert charts.update()[0].endswith(b",7,-\n")
        assert fetch.await_count == 2
        loop = asyncio.get_running_loop()
        clock = loop.time
        monkeypatch.setattr(loop, "time", lambda: clock() + 61)
        rows.append({"start": (hour - timedelta(hours=1)).timestamp(), "mean": 9})
        charts.update()
        await charts.job
        assert fetch.await_count == 3
        assert charts.update()[0].endswith(b",7,9\n")
        await charts.close()

    asyncio.run(run())


def test_empty_history_waits_longer_than_a_failed_query(monkeypatch):
    async def run():
        h = SimpleNamespace(
            config=SimpleNamespace(components={"recorder"}),
            states={"sensor.x": core.State("sensor.x", "12")},
        )
        charts = panel_history.Charts(h, asyncio.Event())
        fetch = AsyncMock(side_effect=[{}, TimeoutError(), {}])
        monkeypatch.setattr(panel_history, "fetch", fetch)
        now = dt.utcnow()
        monkeypatch.setattr(panel_history.dt, "utcnow", lambda: now)
        loop = asyncio.get_running_loop()
        clock = loop.time
        elapsed = 0
        monkeypatch.setattr(loop, "time", lambda: clock() + elapsed)
        charts.select({0: "sensor.x"})
        for elapsed, count in [(0, 1), (61, 1), (901, 2), (962, 3)]:  # noqa: B007 - read by the clock lambda
            charts.update()
            await charts.job
            assert fetch.await_count == count
        await charts.close()

    asyncio.run(run())


def test_overlapping_statistics_share_pending_query(monkeypatch):
    """Charts and boards read one shared cache; a key is queried once."""

    async def run():
        end = panel_history.period_end(dt.utcnow())
        rows = [{"start": end.timestamp() - 3600, "mean": 1}]
        calls = []

        async def fetch(hass, keys, end):
            calls.append(set(keys))
            await asyncio.sleep(0)
            return dict.fromkeys(keys, rows)

        monkeypatch.setattr(panel_history, "fetch", fetch)
        cache = panel_history.Statistics(None)
        first, second = await asyncio.gather(
            cache.read({"a"}, end), cache.read({"a", "b"}, end)
        )
        assert first == {"a": rows} and second == {"a": rows, "b": rows}
        assert calls == [{"a"}, {"b"}]

    asyncio.run(run())


def test_mixed_sensor_graphs_batch_and_roll_independently(monkeypatch):
    end = panel_history.period_end(dt.utcnow())
    now = [end + timedelta(minutes=2)]
    monkeypatch.setattr(panel_history.dt, "utcnow", lambda: now[0])
    monkeypatch.setattr(panel_history.panel_jobs, "PAGE_SETTLE_SECONDS", 0)
    calls = []

    async def fetch(hass, keys, cutoff, hours=0):
        calls.append((keys, cutoff, hours))
        if hours:
            return {
                "sensor.power": [
                    {"start": cutoff.timestamp() - 300 * n, "mean": n}
                    for n in (1, 2, 4, 5, 6)
                ],
                "sensor.meter": [
                    {"start": cutoff.timestamp() - 300 * n, "sum": 100 - n}
                    for n in (1, 3, 7)
                ],
            }
        return {
            "sensor.temperature": [{"start": cutoff.timestamp() - 3600, "mean": 20}]
        }

    monkeypatch.setattr(panel_history, "fetch", fetch)

    async def run():
        visible = {0: "sensor.temperature", 1: "sensor.power", 2: "sensor.meter"}
        hass = SimpleNamespace(
            config=SimpleNamespace(components={"recorder"}),
            states={
                key: core.State(
                    key, "1", {"device_class": "energy" if index == 2 else "power"}
                )
                for index, key in visible.items()
            },
        )
        styles = {
            "sensor.power": {
                "graph_detail": "fine",
                "hours_to_show": 1,
                "graph_min": -5,
                "graph_max": 50,
                "unit": "W",
            },
            "sensor.temperature": {"hours_to_show": 2},
            "sensor.meter": {"graph_detail": "fine", "hours_to_show": 3},
            "sensor.hidden": {"graph_detail": "fine", "hours_to_show": 24},
        }
        charts = panel_history.Charts(hass, asyncio.Event())
        charts.select(visible, styles)
        charts.update()
        await charts.job
        frames = charts.update()
        assert frames[0].endswith(b"\t2\t2\t-\t-\t-,20\n")
        assert frames[1].endswith(b"\tW\t1\t6\t-5\t50\t-,-,-,5.5,-,1.5\n")
        assert frames[2].endswith(b",-,-,2\n")
        assert calls == [
            ({"sensor.temperature"}, end, 0),
            ({"sensor.power", "sensor.meter"}, end, 3),
        ]
        now[0] += timedelta(minutes=10)
        charts.update()
        await charts.job
        assert calls[2:] == [
            ({"sensor.power", "sensor.meter"}, end + timedelta(minutes=10), 3)
        ]
        charts.select({})
        assert not charts.update()
        await charts.close()

    asyncio.run(run())


def test_dense_history_renders_through_native_protocol():
    import os
    import subprocess
    from pathlib import Path

    from custom_components.bticino_c300x.smart_home import tile

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    key = "sensor.power"
    state = core.State(key, "35", {"unit_of_measurement": "watts"})
    row = tile(
        0, key, state, style={"entity": key, "features": "trend-graph", "unit": "W"}
    )
    assert row.split(b"\t")[4] == b"35 W"
    end = panel_history.period_end(dt.utcnow())
    data = [
        {"start": end.timestamp() - 300 * n, "mean": -1.2345678e-10, "sum": 500 - n}
        for n in range(1, 290)
    ]
    for energy in (False, True):
        graph = panel_history.series(
            data,
            end,
            energy,
            "W",
            panel_history.Plot(key, energy, "W", 24, True, -1, 1),
        )
        assert len(graph.split("\t")[-1].split(",")) == 144
        payload = b"!E10000000000000:0:0060\n" + row + f"#0\t{graph}\n+\n".encode()
        for mode in ("--preview", "--detail"):
            output = subprocess.run(
                [binary, mode],
                input=payload,
                capture_output=True,
                check=True,
                timeout=10,
            )
            assert output.stdout.startswith(b"P6\n1024 600\n")
