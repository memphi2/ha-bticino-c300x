"""HA electricity sources, missing statistics and subscription lifetime."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.core import State
from homeassistant.util import dt

from custom_components.bticino_c300x import panel_energy as energy


def test_energy_balance_and_separate_directions():
    sources = [
        {"type": "grid", "stat_energy_from": "in", "stat_energy_to": "out"},
        {"type": "solar", "stat_energy_from": "pv"},
        {"type": "battery", "stat_energy_from": "use", "stat_energy_to": "charge"},
        {"type": "solar", "stat_energy_from": "pv2"},
    ]
    start = dt.start_of_local_day()
    end = start + energy.timedelta(hours=2)
    data = {
        key: [{"start": start.timestamp(), "change": value}]
        for key, value in dict(
            pv=2, pv2=1, out=1, use=0.1, charge=0.3, **{"in": 0.5}
        ).items()
    }
    assert (
        energy.daily(sources, data, start, end)
        == [3000, 500, 1000, 100, 300, 2300, 2300] + [None] * 23
    )
    data.pop("pv2")
    assert energy.daily(sources, data, start, end)[5] is None
    sources.append({"type": "home", "stat_energy_to": "main"})
    data["main"] = [{"start": start.timestamp(), "change": 0.45}]
    assert energy.daily(sources, data, start, end)[5:7] == [450, 450]


def test_daily_read_only_for_visible_page(monkeypatch):
    async def run():
        from homeassistant.components import energy as ha_energy

        hass = SimpleNamespace(
            config=SimpleNamespace(components={"energy", "recorder"}),
            states={
                "sensor.grid": State(
                    "sensor.grid", "0.5", {"unit_of_measurement": "kW"}
                )
            },
        )
        manager = SimpleNamespace(data=None)
        monkeypatch.setattr(
            ha_energy, "async_get_manager", AsyncMock(return_value=manager)
        )
        event = asyncio.Event()
        assert (
            energy.Energy(hass, event, await energy.sources(hass)).line() == b"$empty\n"
        )
        manager.data = {
            "energy_sources": [
                {
                    "type": "grid",
                    "stat_rate": "sensor.grid",
                    "stat_energy_from": "input",
                },
                {"type": "water", "stat_rate": "sensor.water"},
            ]
        }
        recorder = SimpleNamespace(async_add_executor_job=AsyncMock(return_value={}))
        monkeypatch.setattr(energy, "get_instance", lambda _: recorder)
        page = energy.Energy(hass, event, await energy.sources(hass))
        assert page.keys == {"sensor.grid"}
        assert page.line(visible=False).startswith(b"$-\t500\t-\t500\t")
        assert page.job is None
        page.line()
        await page.job
        assert event.is_set()
        page.line()
        recorder.async_add_executor_job.assert_awaited_once()
        page.stop()

    asyncio.run(run())


def test_live_uses_configured_power_while_daily_requires_meter_data():
    hass = SimpleNamespace(
        states={"grid": State("sensor.grid", "120", {"unit_of_measurement": "W"})}
    )
    sources = [
        {"type": "grid", "stat_rate": "grid", "stat_energy_from": "in"},
        {"type": "solar", "stat_energy_from": "pv"},
        {"type": "battery", "stat_rate": "battery"},
    ]
    assert (
        energy.Energy(hass, None, sources[:2])
        .line(visible=False)
        .startswith(b"$-\t120\t-\t120\t")
    )
    start = dt.start_of_local_day()
    data = {k: [{"start": start.timestamp(), "change": 1}] for k in ("in", "pv")}
    assert (
        energy.daily(sources, data, start, start + energy.timedelta(hours=1))[5] is None
    )


def test_power_units_keep_fractions_until_the_total():
    states = {
        "sensor.a": State("sensor.a", "0.4", {"unit_of_measurement": "W"}),
        "sensor.b": State("sensor.b", "0.4", {"unit_of_measurement": "W"}),
        "sensor.pv": State("sensor.pv", "0.0000005", {"unit_of_measurement": "GW"}),
    }
    sources = [
        {"type": "grid", "stat_rate": "sensor.a"},
        {"type": "grid", "stat_rate": "sensor.b"},
        {"type": "solar", "stat_rate": "sensor.pv"},
    ]
    line = energy.Energy(SimpleNamespace(states=states), None, sources).line(
        visible=False
    )
    assert line.startswith(b"$500\t1\t")
    assert energy._field(999999999.6) == "-"
    assert energy._field(-999999999.4) == "-999999999"


def test_live_dashboard_uses_resolved_grid_and_directional_battery(monkeypatch):
    from homeassistant.components import energy as ha_energy

    sources = [
        {
            "type": "grid",
            "stat_rate": "sensor.net",
            "power_config": {"stat_rate_inverted": "sensor.raw"},
        },
        {"type": "grid", "stat_energy_to": "meter"},
        {"type": "solar", "stat_rate": "sensor.pv"},
        {"type": "solar", "stat_rate": "sensor.night"},
        {
            "type": "battery",
            "stat_rate": "sensor.combined",
            "stat_energy_from_solar": "charge",
            "stat_energy_to_home": "use",
            "power_config": {
                "stat_rate_from_solar": "sensor.charge",
                "stat_rate_to_home": "sensor.discharge",
            },
        },
        {"type": "home", "stat_rate": "sensor.main"},
    ]
    manager = SimpleNamespace(data={"energy_sources": sources})
    monkeypatch.setattr(ha_energy, "async_get_manager", AsyncMock(return_value=manager))
    states = {}
    for name, value, unit in (
        ("net", "-0.1", "kW"),
        ("pv", "600", "W"),
        ("night", "-10", "W"),
        ("charge", "140", "W"),
        ("discharge", "40", "W"),
        ("main", "unavailable", "W"),
    ):
        key = f"sensor.{name}"
        states[key] = State(key, value, {"unit_of_measurement": unit})
    hass = SimpleNamespace(states=states, config=SimpleNamespace(components={"energy"}))
    page = energy.Energy(hass, None, asyncio.run(energy.sources(hass)))
    assert page.keys == set(states)
    assert page.line(visible=False).startswith(b"$600\t-100\t-100\t400\t")
    states["sensor.main"] = State("sensor.main", "215", {"unit_of_measurement": "W"})
    assert page.line(visible=False).startswith(b"$600\t-100\t-100\t215\t")
    del states["sensor.main"], states["sensor.net"]
    assert page.line(visible=False).startswith(b"$600\t0\t-100\t500\t")


def test_grid_counter_without_power_does_not_blank_the_live_meter():
    states = {"sensor.net": State("sensor.net", "0.5", {"unit_of_measurement": "kW"})}
    sources = [
        {"type": "grid", "stat_rate": "sensor.net"},
        {"type": "grid", "stat_energy_to": "meter"},
    ]
    page = energy.Energy(SimpleNamespace(states=states), None, sources)
    assert page.line(visible=False).startswith(b"$-\t500\t-\t500\t")
    sources.append({"type": "grid", "stat_rate": "sensor.second"})
    states["sensor.second"] = State(
        "sensor.second", "-100", {"unit_of_measurement": "W"}
    )
    page = energy.Energy(SimpleNamespace(states=states), None, sources)
    assert page.line(visible=False).startswith(b"$-\t400\t-\t400\t")


def test_daily_counts_directional_battery_meters():
    src = [
        {"type": "solar", "stat_energy_from": "pv"},
        {
            "type": "battery",
            "stat_energy_from_solar": "charge",
            "stat_energy_to_home": "use",
        },
        {"type": "grid", "stat_energy_from": "draw", "stat_energy_to": "feed"},
    ]
    start = dt.start_of_local_day()
    ts = start.timestamp()
    data = {
        key: [{"start": ts + i * 3600, "change": v} for i, v in enumerate(values)]
        for key, values in {
            "pv": [4, 0],
            "charge": [2, 0],
            "use": [0, 1],
            "draw": [0, 2],
            "feed": [1, 0],
        }.items()
    }
    today = energy.daily(src, data, start, start + energy.timedelta(hours=2))
    assert today[:6] == [4000, 2000, 1000, 1000, 2000, 4000]
    assert energy.Energy(None, None, src).stats == {"pv", "charge", "use", "draw", "feed"}


def test_grid_without_export_meter_shows_zero_export():
    page = energy.Energy(
        SimpleNamespace(states={}), None, [{"type": "grid", "stat_energy_from": "in"}]
    )
    page.today = [None, 1000] + [None] * 28
    page.day = dt.as_utc(dt.start_of_local_day())
    assert page.line(visible=False).startswith(b"$-\t-\t-\t-\t-\t1000\t0\t")


def test_profile_uses_power_and_keeps_gaps(monkeypatch):
    async def run():
        now = dt.as_utc(dt.start_of_local_day()) + energy.timedelta(hours=3)
        monkeypatch.setattr(energy.dt, "utcnow", lambda: now)
        data = {"sensor.grid": [{"start": now.timestamp() - 300, "mean": 600}]}
        recorder = AsyncMock(return_value=data)
        monkeypatch.setattr(
            energy,
            "get_instance",
            lambda _: SimpleNamespace(async_add_executor_job=recorder),
        )
        page = energy.Energy(
            SimpleNamespace(config=SimpleNamespace(components={"recorder"}), states={}),
            asyncio.Event(),
            [{"type": "grid", "stat_rate": "sensor.grid"}],
        )
        page.configure(
            {"smart_home_energy_start": "profile", "smart_home_energy_balance": False},
            True,
        )
        assert not page.select(3) and not page.select(1, 1)
        assert page.extras() == b"$V7\t1\n$C\n"
        page.line()
        await page.job
        assert recorder.call_args.args[-2] == 1
        rows = page.extras().splitlines()
        assert len(rows) == 25 and all(len(row) < 1024 for row in rows)
        assert rows[7].split(b"\t")[37] == b"600"
        assert rows[19].split(b"\t")[37] == b"600"
        assert rows[19].split(b"\t")[36] == b"-"
        page.select(2)
        page.line()
        page.select(1)
        page.line()
        recorder.assert_awaited_once()
        await page.close()

    asyncio.run(run())


def test_energy_devices_are_only_watched_on_flow(monkeypatch):
    states = {
        "sensor.plug": State(
            "sensor.plug", "0.2", {"unit_of_measurement": "kW", "friendly_name": "TV"}
        )
    }
    devices = [
        {"type": "device", "stat_consumption": "meter", "stat_rate": "sensor.plug"},
        {
            "type": "device",
            "stat_consumption": "child",
            "stat_rate": "sensor.nested",
            "included_in_stat": "meter",
        },
    ]
    mock = SimpleNamespace(async_get=lambda _: None)
    monkeypatch.setattr(energy.er, "async_get", lambda _: mock)
    monkeypatch.setattr(energy.ar, "async_get", lambda _: mock)
    page = energy.Energy(SimpleNamespace(states=states), None, devices)
    assert not page.watched()
    assert page.select(2)
    assert page.watched() == {"sensor.plug"}
    assert page.flow() == "$F0\t-\t200\t1\t200\tNo area\n"
    assert not page.select(2, 2)
    assert page.select(2, 1) and page.flow() == "$F1\tNo area\t200\t0\t200\tTV\n"
    assert page.select(0) and not page.watched()


def test_balance_traces_solar_through_the_battery():
    src = [
        {"type": "solar", "stat_energy_from": "pv"},
        {
            "type": "battery",
            "stat_energy_from_solar": "charge",
            "stat_energy_to_home": "use",
        },
        {"type": "grid", "stat_energy_from": "draw", "stat_energy_to": "feed"},
    ]
    start = dt.start_of_local_day()
    ts = start.timestamp()
    data = {
        key: [{"start": ts + i * 3600, "change": v} for i, v in enumerate(values)]
        for key, values in {
            "pv": [4, 0],
            "charge": [2, 0],
            "use": [0, 1],
            "draw": [0, 2],
            "feed": [1, 0],
        }.items()
    }
    today = energy.daily(src, data, start, start + energy.timedelta(hours=2))
    carbon = [{"start": ts, "mean": 80}, {"start": ts + 3600, "mean": 25}]
    net, solar, autonomy, clean = energy.panel_power_stats.balance(
        src, data, carbon, today
    )
    assert (net, round(solar), autonomy, clean) == (1000, 67, 50, 90)
    assert energy.panel_power_stats.balance(src, {}, None, [None] * 6) == (None,) * 4
