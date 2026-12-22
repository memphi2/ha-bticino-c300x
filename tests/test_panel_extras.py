"""Only selected and visible data reaches the panel."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x import panel_pages
from custom_components.bticino_c300x.panel_controls import options
from custom_components.bticino_c300x.panel_energy import Energy
from custom_components.bticino_c300x.panel_extras import Agenda
from custom_components.bticino_c300x.smart_home import dispatch, tile


def test_dynamic_rooms(monkeypatch):
    items = {}

    def add(key, area="study", hidden=None):
        items[key] = SimpleNamespace(
            domain=key.split(".")[0],
            entity_id=key,
            area_id=area,
            hidden_by=hidden,
            disabled_by=None,
            entity_category=None,
        )

    monkeypatch.setattr(
        panel_pages.er, "async_get", lambda _: SimpleNamespace(entities=items)
    )
    add("light.hidden", hidden="user")
    add("switch.other", "garage")
    for key in [
        "light.desk",
        "media_player.radio",
        "climate.office",
        "fan.office",
        "cover.office",
        "lock.front",
        "camera.drive",
    ]:
        add(key)
    config = {
        panel_pages.ROOMS: [
            {
                "name": "Study",
                "area": "study",
                "entities": ["switch.pinned", "fan.office"],
            }
        ]
    }
    mapping = {}
    panel_pages.navigation(config, mapping, object())
    assert list(mapping.values()) == [
        "switch.pinned",
        "fan.office",
        "light.desk",
        "cover.office",
        "climate.office",
        "media_player.radio",
    ]
    for i in range(10):
        add(f"sensor.test_{i}")
    assert len(mapping) == 6
    panel_pages.navigation(config, mapping, object())
    assert len(mapping) == 16
    assert (
        panel_pages.layout({panel_pages.ROOMS: [{"name": "Office", "area": "study"}]})[
            1
        ][0]["entities"]
        == []
    )


def test_energy_sign_and_units():
    states = {
        key: State(key, value, {"unit_of_measurement": unit})
        for key, value, unit in (
            ("sensor.pv", "1.5", "kW"),
            ("sensor.grid", "200", "W"),
            ("sensor.store", "-100", "W"),
            ("sensor.use", "1200", "W"),
        )
    }
    sources = [
        {"type": role, "stat_rate": "sensor." + meter}
        for role, meter in zip(
            ("solar", "grid", "battery", "home"),
            ("pv", "grid", "store", "use"),
            strict=True,
        )
    ]
    page = Energy(SimpleNamespace(states=states), asyncio.Event(), sources)
    assert page.line().startswith(b"$1500\t200\t-100\t1200\t")
    states["sensor.pv"] = State("sensor.pv", "unknown")
    states["sensor.grid"] = State("sensor.grid", "44", {"unit_of_measurement": "kWh"})
    assert page.line().startswith(b"$0\t0\t-100\t1200\t")


def test_agenda_navigation():
    async def run():
        states = {
            "calendar.work": State("calendar.work", "off"),
            "weather.here": State(
                "weather.here",
                "sunny",
                {"temperature_unit": "°C", "supported_features": 2},
            ),
        }
        call = AsyncMock(
            return_value={
                "calendar.work": {
                    "events": [
                        {
                            "start": "2027-01-03",
                            "summary": "Day\n?\toff",
                            "description": "private",
                        }
                    ]
                    * 12
                }
            }
        )
        event = asyncio.Event()
        feed = Agenda(
            SimpleNamespace(states=states, services=SimpleNamespace(async_call=call)),
            event,
            False,
        )
        feed.select("light.table")
        assert feed.update() == b""
        call.assert_not_called()
        feed.select("calendar.work")
        feed.update()
        await asyncio.wait_for(event.wait(), 1)
        row = b"=03.01.\tDay ? off\t-\n"
        assert feed.update() == b"=\n=#0/3\n" + 5 * row
        feed.turn(2)
        assert feed.update() == b"=\n=#2/3\n" + 2 * row
        for invalid in (-1, 3, 10):
            feed.turn(invalid)
            assert feed.page == 2
        call.assert_awaited_once()
        event.clear()
        call.return_value = {
            "weather.here": {
                "forecast": [
                    {
                        "datetime": "2027-01-03T10:00:00",
                        "temperature": 12,
                        "condition": "sunny",
                    }
                ]
            }
        }
        feed.select("weather.here")
        assert feed.update() == b"=\n=@22\n"
        await asyncio.wait_for(event.wait(), 1)
        assert call.await_args.args[2]["type"] == "hourly"
        assert b"Sunny" in feed.update() and b"12 deg C" in feed.update()
        call.side_effect = TimeoutError()
        event.clear()
        feed.select("calendar.work")
        feed.update()
        await asyncio.wait_for(event.wait(), 1)
        assert b"Unavailable" in feed.update()
        call.side_effect = None
        feed.select("weather.here")
        feed.update()
        feed.select(None)
        await feed.close()
        assert not feed.rows and not feed.jobs

    asyncio.run(run())


@pytest.mark.parametrize(
    ("domain", "value", "flags", "expected"),
    [
        ("vacuum", "docked", 8192 | 16, {"start", "return_to_base"}),
        ("vacuum", "cleaning", 4 | 8, {"pause", "stop"}),
        ("timer", "active", 0, {"start", "pause", "cancel", "change", "finish"}),
        ("timer", "idle", 0, {"start"}),
        ("counter", "21", 0, {"increment", "decrement", "reset", "set_value"}),
        ("todo", "3", 0, set()),
        ("person", "home", 0, set()),
    ],
)
def test_new_tiles(domain, value, flags, expected):
    key = domain + ".test"
    state = State(key, value, {"supported_features": flags})
    assert len(tile(1, key, state).split(b"\t")) == 15
    assert {c.service for c in options(state).values()} == expected
    if expected:
        first = next(iter(options(state).values()))
        call = AsyncMock()
        hass = SimpleNamespace(
            states={key: state}, services=SimpleNamespace(async_call=call)
        )
        asyncio.run(dispatch(hass, {1: key}, "1 ?" + first.key, expanded=1))
        call.assert_awaited_once_with(
            domain, first.service, {"entity_id": key}, blocking=True
        )


@pytest.mark.parametrize(
    "start,end,de,label",
    [
        ("2027-01-03", "2027-01-04", True, "Ganztägig"),
        ("2027-01-03", "2027-01-06", False, "Until 05.01."),
        ("2027-01-03T10:00:00", "2027-01-03T11:30:00", True, "Bis 11:30"),
        ("2027-01-03T23:00:00", "2027-01-04T01:00:00", False, "04.01. 01:00"),
    ],
)
def test_calendar_end_labels(start, end, de, label):
    from custom_components.bticino_c300x.panel_extras import _event

    assert _event({"start": start, "end": end}, de)[2] == label


def test_forecast_selection_cache_and_capability_change():
    async def run():
        key = "weather.test"
        states = {key: State(key, "sunny", {"supported_features": 7})}
        call = AsyncMock(return_value={key: {"forecast": []}})
        feed = Agenda(
            SimpleNamespace(states=states, services=SimpleNamespace(async_call=call)),
            asyncio.Event(),
            True,
        )
        feed.select(key)
        assert feed.update() == b"=\n=@71\n"
        await feed.job
        daily = feed.update()
        feed.choose(3)
        assert feed.update() == daily
        feed.choose(2)
        assert feed.update() == b"=\n=@72\n"
        await feed.job
        feed.choose(1)
        assert feed.update() == daily
        assert feed.job is None
        states[key] = State(key, "sunny", {"supported_features": 4})
        feed.choose(2)
        assert feed.update() == b"=\n=@44\n"
        await feed.job
        assert [c.args[2]["type"] for c in call.await_args_list] == [
            "daily",
            "hourly",
            "twice_daily",
        ]
        await feed.close()
        feed.choose(4)
        assert feed.update() == b"" and not feed.jobs and not feed.cache

    asyncio.run(run())


def test_forecast_pages_stay_local_and_reset_after_refresh():
    async def run():
        key = "weather.test"
        state = State(key, "sunny", {"supported_features": 3})
        periods = [{"temperature": n} for n in range(70)]
        call = AsyncMock(return_value={key: {"forecast": periods}})
        feed = Agenda(
            SimpleNamespace(
                states={key: state}, services=SimpleNamespace(async_call=call)
            ),
            asyncio.Event(),
            False,
        )
        feed.select(key)
        feed.update()
        await feed.job
        feed.turn(9)
        assert feed.update().startswith(b"=\n=@31\n=#9/10\n")
        assert feed.update().endswith(b"\t49\n")
        assert len(feed.rows) == 50
        call.assert_awaited_once()
        feed.choose(2)
        assert feed.update() == b"=\n=@32\n"
        await feed.job
        assert feed.update().startswith(b"=\n=@32\n=#0/10\n")
        feed.turn(8)
        del periods[1:]
        feed.until = 0
        feed.update()
        await feed.job
        assert feed.page == 0
        assert b"=#" not in feed.update()
        assert feed.update().endswith(b"\t0\n")
        await feed.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("daytime", "de", "label"),
    [
        (True, True, "Tag"),
        (False, True, "Nacht"),
        (True, False, "Day"),
        (False, False, "Night"),
        (None, False, "18:00"),
    ],
)
def test_forecast_twice_daily_labels(daytime, de, label):
    from custom_components.bticino_c300x.panel_extras import _forecast

    data = {"datetime": "2028-04-15T18:00:00", "is_daytime": daytime}
    assert _forecast(data, "°C", de, "twice_daily")[0] == "15.04. " + label
    assert _forecast(data, "°C", de, "hourly")[0] == "15.04. 18:00"


def test_forecast_range_and_probability_are_optional():
    from custom_components.bticino_c300x.panel_extras import _forecast

    data = {
        "condition": "rainy",
        "temperature": 3.5,
        "templow": -2,
        "precipitation_probability": 0,
    }
    assert _forecast(data, "°C", True, "daily")[1:] == (
        "rain",
        "-20",
        "35",
        "0%",
        "Regen",
        "3.5°C",
    )
    data.update(templow=4, precipitation_probability=105)
    assert _forecast(data, "°C", False, "hourly")[2:5] == ("-", "35", "-")
    data.update(temperature=float("nan"))
    assert _forecast(data, "°C", False, "daily")[2:5] == ("-", "-", "-")


@pytest.mark.parametrize(
    "condition",
    ["sunny", "clear-night", "rainy", "snowy-rainy", "hail", "windy", "exceptional"],
)
def test_weather_tile_header_and_forecast_share_one_symbol(condition):
    from custom_components.bticino_c300x.panel_details import details, header
    from custom_components.bticino_c300x.panel_extras import _forecast

    state = State(
        "weather.home", condition, {"temperature": 4, "temperature_unit": "°C"}
    )
    symbol = details(state)[0]
    assert header(state).split(b"\t")[2].decode() == symbol
    assert _forecast({"condition": condition}, "°C", False, "daily")[1] == symbol
    assert symbol != "partly"


def test_unknown_weather_condition_shows_the_thermometer():
    from custom_components.bticino_c300x.panel_details import details, header

    state = State("weather.home", "volcanic", {"temperature": 4})
    assert details(state)[0] == "temp"
    assert header(state).split(b"\t")[2] == b"temp"


def test_weather_preview_only_formats_its_three_visible_rows(monkeypatch):
    from unittest.mock import Mock

    from custom_components.bticino_c300x import panel_extras

    async def run():
        key = "weather.example"
        state = State(key, "sunny", {"supported_features": 1})
        rows = [{"datetime": "2026-04-15", "temperature": n} for n in range(50)]
        call = AsyncMock(return_value={key: {"forecast": rows}})
        hass = SimpleNamespace(states={key: state}, services=SimpleNamespace(async_call=call))
        feed = panel_extras.TileForecasts(hass, asyncio.Event(), False)
        formatted = Mock(wraps=panel_extras._forecast)
        monkeypatch.setattr(panel_extras, "_forecast", formatted)
        feed.preview(key, "temperature-forecast")
        await feed.feeds[key].job
        assert feed.preview(key, "temperature-forecast").count("\tW") == 3
        assert formatted.call_count == 3
        assert not feed.feeds[key].rows
        call.assert_awaited_once()
        await feed.close()

    asyncio.run(run())


def test_forecast_tile_requests_only_while_visible():
    from custom_components.bticino_c300x.panel_extras import TileForecasts

    async def run():
        key = "weather.example"
        state = State(key, "rainy", {"supported_features": 1, "temperature_unit": "°C"})
        call = AsyncMock(
            return_value={
                key: {
                    "forecast": [
                        {
                            "datetime": "2026-04-15",
                            "temperature": 17,
                            "precipitation_probability": 60,
                        }
                    ]
                }
            }
        )
        changed = asyncio.Event()
        feed = TileForecasts(
            SimpleNamespace(
                states={key: state}, services=SimpleNamespace(async_call=call)
            ),
            changed,
            False,
        )
        assert not feed.preview(key, "temperature-forecast")
        await asyncio.wait_for(changed.wait(), 1)
        assert feed.preview(key, "temperature-forecast") == "\tW15.04. 17 deg C"
        assert feed.preview(key, "precipitation-forecast") == "\tW15.04. 60%"
        call.assert_awaited_once()
        feed.select([])
        assert not feed.feeds
        blocked = asyncio.Event()
        entered = asyncio.Event()

        async def hold(*args, **kwargs):
            entered.set()
            await blocked.wait()

        call.side_effect = hold
        feed.preview(key, "temperature-forecast")
        job = feed.feeds[key].job
        await asyncio.wait_for(entered.wait(), 1)
        feed.select([])
        await feed.close()
        assert job.cancelled()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("period", "flag", "stamp"),
    [
        ("daily", 1, "15.04."),
        ("hourly", 2, "18:00"),
        ("twice_daily", 4, "15.04. Nacht"),
    ],
)
def test_forecast_selection_survives_import_preview_and_detail(
    monkeypatch, period, flag, stamp
):
    from custom_components.bticino_c300x import (
        panel_jobs,
        panel_tile_import,
        panel_tiles,
    )
    from custom_components.bticino_c300x.panel_extras import TileForecasts
    from custom_components.bticino_c300x.smart_home import PAGES

    monkeypatch.setattr(panel_jobs, "PAGE_SETTLE_SECONDS", 0)

    async def run():
        key = "weather.test"
        attrs = {
            "temperature": 17.6,
            "temperature_unit": "°C",
            "humidity": 64,
            "supported_features": 7,
        }
        state = State(key, "sunny", attrs)
        card = {
            "entity": key,
            "type": "weather-forecast",
            "forecast_type": period,
            "round_temperature": True,
            "secondary_info_attribute": "humidity",
        }
        choices = await panel_tile_import.choices(
            SimpleNamespace(
                async_load=AsyncMock(return_value={"views": [{"cards": [card]}]})
            )
        )
        (style,) = panel_tile_import.merge(
            [], choices, list(choices), PAGES["favorites"]
        )
        style["secondary"] = "precipitation-forecast"
        item = {
            "datetime": "2026-04-15T18:00:00",
            "temperature": -2.6,
            "precipitation_probability": 24,
            "is_daytime": False,
        }
        call = AsyncMock(return_value={key: {"forecast": [item]}})
        hass = SimpleNamespace(
            states={key: state}, services=SimpleNamespace(async_call=call)
        )
        changed = asyncio.Event()
        feed = TileForecasts(hass, changed, True)
        agenda = Agenda(hass, changed, True)

        def preview():
            return tile(0, key, state, style=style, de=True, forecasts=feed)

        assert b"18 deg C / 64 %" in preview()
        await feed.feeds[key].job
        row = preview().decode()
        assert f"\tW{stamp} -3 deg C" in row and f"\tW{stamp} 24%" in row
        assert call.await_args.args[2] == {"entity_id": key, "type": period}
        # The detail view opens on the tile's interval.
        feed.select([])
        agenda.select(key, style["forecast_type"])
        assert f"=@7{flag}" in agenda.update().decode()
        await agenda.job
        assert call.await_args.args[2] == {"entity_id": key, "type": period}
        await feed.close()
        await agenda.close()
        assert not panel_tiles.forecast_enabled(style, None)

    asyncio.run(run())


def test_weather_preferred_period_tracks_available_capabilities(monkeypatch):
    from custom_components.bticino_c300x import panel_jobs
    from custom_components.bticino_c300x.panel_extras import TileForecasts

    monkeypatch.setattr(panel_jobs, "PAGE_SETTLE_SECONDS", 0)

    async def run():
        key = "weather.outside"
        call = AsyncMock(return_value={key: {"forecast": []}})
        hass = SimpleNamespace(states={}, services=SimpleNamespace(async_call=call))
        feed = TileForecasts(hass, asyncio.Event(), False)
        for mask, preferred, expected in [
            (1, "hourly", "daily"),
            (3, "hourly", "hourly"),
            (3, "daily", "daily"),
        ]:
            hass.states[key] = State(key, "cloudy", {"supported_features": mask})
            feed.preview(key, "temperature-forecast", {"forecast_type": preferred})
            await feed.feeds[key].job
            assert call.await_args.args[2]["type"] == expected
        await feed.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("forecast", "expected"),
    [
        ({"temperature": 15.8, "templow": -2.7, "precipitation": 3}, "16 / -3 deg C"),
        ({"precipitation": 0, "precipitation_probability": 80}, "0 mm"),
        ({"temperature": 12, "precipitation": 1.2}, "1.2 mm"),
        ({"precipitation_probability": 65}, "58 %"),
    ],
)
def test_weather_import_summary_shares_visible_forecast(
    monkeypatch, forecast, expected
):
    from custom_components.bticino_c300x import (
        panel_jobs,
        panel_tile_import,
        panel_tiles,
    )
    from custom_components.bticino_c300x.panel_extras import TileForecasts
    from custom_components.bticino_c300x.smart_home import PAGES

    monkeypatch.setattr(panel_jobs, "PAGE_SETTLE_SECONDS", 0)

    async def run():
        key = "weather.house"
        card = {"type": "weather-forecast", "entity": key, "round_temperature": True}
        choices = await panel_tile_import.choices(
            SimpleNamespace(
                async_load=AsyncMock(return_value={"views": [{"cards": [card]}]})
            )
        )
        (style,) = panel_tile_import.merge(
            [], choices, list(choices), PAGES["favorites"]
        )
        state = State(
            key,
            "cloudy",
            {
                "temperature": 9.6,
                "humidity": 58,
                "temperature_unit": "°C",
                "precipitation_unit": "mm",
                "supported_features": 1,
            },
        )
        call = AsyncMock(return_value={key: {"forecast": [forecast]}})
        hass = SimpleNamespace(
            states={key: state}, services=SimpleNamespace(async_call=call)
        )
        feed = TileForecasts(hass, asyncio.Event(), False)

        def render(**opts):
            return (
                tile(0, key, state, style=style | opts, forecasts=feed)
                .decode()
                .split("\t")[4]
            )

        assert render(visibility="state", states=["sunny"]) == "10 deg C / 58 %"
        assert not feed.jobs
        assert render() == "10 deg C / 58 %"
        await feed.feeds[key].job
        assert render() == "10 deg C / " + expected
        if "precipitation" in forecast:
            assert (
                render(state_content=["precipitation"])
                == f"{forecast['precipitation']} mm"
            )
        # The amount travels with the preview rows only.
        assert len(feed.feeds[key].observations[0]) == 7 + ("precipitation" in forecast)
        style["features"] = "none"
        assert panel_tiles.forecast_enabled(style, state)
        assert not panel_tiles.forecast_enabled(style | {"hide_state": True}, state)
        assert render() == "10 deg C / " + expected
        call.assert_awaited_once()
        await feed.close()

    asyncio.run(run())
