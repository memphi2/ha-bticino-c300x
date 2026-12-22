"""Timer list navigation through the panel protocol."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x.panel_catalog import Catalog
from custom_components.bticino_c300x.panel_controls import options
from custom_components.bticino_c300x.smart_home import detail_rows, dispatch


@pytest.mark.parametrize(
    ("status", "service"),
    [
        ("active", "pause_timer"),
        ("paused", "unpause_timer"),
        ("paused", "cancel_timer"),
        ("active", "finish_timer"),
        ("paused", "add_time"),
        ("active", "subtract_time"),
        ("finished", "remove_timer"),
        ("cancelled", "remove_timer"),
    ],
)
def test_timer_target(status, service):
    async def run():
        state = State("timer_list.demo", "1", {"supported_features": 63})
        key = state.entity_id
        item = {
            "timer_id": "private-uid",
            "status": status,
            "remaining": 145,
            "name": "Tea",
        }
        timers = [item]
        call = AsyncMock(return_value={key: {"timers": timers}})
        hass = SimpleNamespace(
            states={key: state}, services=SimpleNamespace(async_call=call)
        )
        menu = Catalog(hass, asyncio.Event(), True)
        menu.select(key)
        menu.update(state)
        await menu.job
        menu.update(state)
        call.assert_awaited_once_with(
            "timer_list",
            "get_timers",
            {"entity_id": key},
            blocking=True,
            return_response=True,
        )
        detail = detail_rows(state, de=True, catalog=menu)
        assert b"Tea" in detail and b"private-uid" not in detail

        async def tap(name):
            token = next(k for k, c in menu.rows.items() if c.service == name)
            await dispatch(hass, {0: key}, "0 ?" + token, expanded=0, catalog=menu)

        await tap("timer_detail")
        actions = detail_rows(state, catalog=menu)
        assert b"private-uid" not in actions and "Zurück / Tea".encode() in actions
        timers.insert(0, dict(item, timer_id="other"))
        await tap(service)
        data = {"entity_id": key, "timer_id": "private-uid"}
        if service in ("add_time", "subtract_time"):
            data["duration"] = 60
        call.assert_any_await("timer_list", service, data, blocking=True)
        await menu.job
        timers.pop()
        with pytest.raises(ValueError):
            await tap(service)
        assert sum(c.args[1] != "get_timers" for c in call.await_args_list) == 1
        await menu.close()

    asyncio.run(run())


def test_timer_creation_and_limits():
    state = State("timer_list.kitchen", "0", {"supported_features": 1})
    (editor,) = options(state).values()
    assert editor.typed(state, "120") == ("create_timer", {"duration": 120})
    for invalid in ("0", "-1", "86401", "abc"):
        with pytest.raises(ValueError):
            editor.typed(state, invalid)
    assert not options(State(state.entity_id, "0"))
    assert not options(State("timer_list.all", "0", state.attributes))
