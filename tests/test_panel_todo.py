"""To-do actions are bound to an entity, item, title and status."""

import asyncio
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x import panel_todo as todo

ENTRY = "todo.shopping"
OPEN = {"uid": "open-uid", "summary": "Milk", "status": "needs_action"}
DONE = {"uid": "done-uid", "summary": "Milk", "status": "completed"}


def setup(items, features=5):
    state = State(ENTRY, "1", {"supported_features": features})
    service = AsyncMock(return_value={ENTRY: {"items": items}})
    hass = SimpleNamespace(
        states={ENTRY: state}, services=SimpleNamespace(async_call=service)
    )
    return hass, state, service


@pytest.mark.parametrize("done", [True, False])
def test_change(done):
    items = [DONE, OPEN]
    hass, state, call = setup(items)
    choices = asyncio.run(todo.load(hass, state, de=True))
    call.assert_awaited_once_with(
        "todo", "get_items", {"entity_id": ENTRY}, blocking=True, return_response=True
    )
    assert [c.label for c in choices.values()] == [
        "Erledigen / Milk",
        "Wieder öffnen / Milk",
    ]
    key = list(choices)[int(done)]
    assert re.fullmatch("fd[0-9a-f]{8}", key)
    items.reverse()
    assert asyncio.run(todo.execute(hass, state, key))
    assert call.await_count == 3
    call.assert_awaited_with(
        "todo",
        "update_item",
        {
            "entity_id": ENTRY,
            "item": items[int(done)]["uid"],
            "status": "needs_action" if done else "completed",
        },
        blocking=True,
    )


@pytest.mark.parametrize(
    "new",
    [
        [],
        [DONE],
        [dict(OPEN, status="completed")],
        [dict(OPEN, summary="Bread")],
        [OPEN, OPEN],
        [OPEN, dict(DONE, summary=OPEN["uid"])],
        [None],
        [{"uid": []}],
        [dict(OPEN, status="unknown")],
    ],
)
def test_stale(new):
    items = [OPEN]
    hass, state, call = setup(items)
    (key,) = asyncio.run(todo.load(hass, state))
    items[:] = new
    assert not asyncio.run(todo.execute(hass, state, key))
    assert call.await_count == 2


def test_read_only_and_invalid():
    hass, state, call = setup([OPEN], 1)
    assert not asyncio.run(todo.load(hass, state))
    assert not asyncio.run(todo.execute(hass, state, "invalid"))
    call.assert_not_awaited()


def test_long_list_and_ambiguity(monkeypatch):
    items = [dict(DONE, uid=str(i)) for i in range(80)]
    hass, state, _ = setup([*items, OPEN])
    controls = asyncio.run(todo.load(hass, state))
    assert len(controls) == len(items) + 1
    assert next(iter(controls.values())).value == OPEN["uid"]
    monkeypatch.setattr(todo, "_key", lambda *args: "fd01234567")
    assert not asyncio.run(todo.load(hass, state))


@pytest.mark.parametrize(
    ("field", "text", "expected"),
    [
        ("rename", "Bread", "Bread"),
        ("description", "Whole grain", "Whole grain"),
        ("due_date", "2028-02-29", "2028-02-29"),
        ("due_datetime", "2028-02-29 12:45", "2028-02-29T12:45:00"),
    ],
)
def test_edit_from_panel(field, text, expected):
    from custom_components.bticino_c300x.panel_catalog import Catalog
    from custom_components.bticino_c300x.smart_home import detail_rows, dispatch

    async def run():
        items = [dict(OPEN, summary="Long title " * 7)]
        hass, state, call = setup(items, 117)
        menu = Catalog(hass, asyncio.Event(), True)
        menu.select(ENTRY)
        menu.update(state)
        await menu.job
        for service in ("edit_tasks", "edit_task"):
            token = next(k for k, c in menu.rows.items() if c.service == service)
            await dispatch(hass, {0: ENTRY}, f"0 ?{token}", expanded=0, catalog=menu)
        rendered = detail_rows(state, de=True, catalog=menu)
        assert all(
            len(line.split(b"\t")[1]) <= 48 for line in rendered.splitlines()[1:]
        )
        token = next(k for k, c in menu.rows.items() if c.field == field)

        async def submit():
            await dispatch(
                hass, {0: ENTRY}, f"0 ={token} {text}", expanded=0, catalog=menu
            )

        items[0]["description"] = "Already edited"
        with pytest.raises(ValueError):
            await submit()
        items[0].pop("description")
        await submit()
        call.assert_awaited_with(
            "todo",
            "update_item",
            {"entity_id": ENTRY, "item": OPEN["uid"], field: expected},
            blocking=True,
        )
        await menu.close()

    asyncio.run(run())


def test_task_field_permissions():
    hass, state, service = setup([OPEN])
    items = asyncio.run(todo.load(hass, state))
    rows = todo.choices(state, items, [None, next(iter(items))], False)
    assert [ctl.field for ctl in rows.values() if ctl.editor] == ["rename"]
    service.assert_awaited_once()


def test_task_editors_load_current_values(monkeypatch):
    from datetime import UTC

    from custom_components.bticino_c300x import panel_entry

    monkeypatch.setattr(panel_entry.dt, "DEFAULT_TIME_ZONE", UTC)
    item = dict(
        OPEN,
        summary="Brötchen",
        description="Für morgen",
        due="2028-03-01T01:15:00+02:00",
    )
    hass, state, call = setup([item], 117)
    items = asyncio.run(todo.load(hass, state))
    rows = todo.choices(state, items, [None, next(iter(items))], True)
    seeds = {
        row.field: bytes.fromhex(
            panel_entry.metadata(state, row).split("|")[-1]
        ).decode()
        for row in rows.values()
        if row.editor
    }
    assert seeds == {
        "rename": "Brötchen",
        "description": "Für morgen",
        "due_datetime": "2028-02-29 23:15",
        "due_date": "2028-02-29 23:15",
    }
    assert call.await_count == 1


@pytest.mark.parametrize(
    ("field", "due"),
    [
        ("due_date", "2028-03-01"),
        ("due_datetime", "2028-03-01T10:15:00"),
        ("description", "2028-03-01"),
        ("item", "2028-03-01"),
    ],
)
def test_clear_task_field_requires_confirmation(field, due):
    from custom_components.bticino_c300x.panel_catalog import Catalog
    from custom_components.bticino_c300x.smart_home import dispatch

    async def run():
        items = [dict(OPEN, due=due, description="Details")]
        hass, state, call = setup(items, 119)
        menu = Catalog(hass, asyncio.Event(), True)
        menu.select(ENTRY)
        menu.update(state)
        await menu.job

        async def press(service, name=None):
            token = next(
                k
                for k, c in menu.rows.items()
                if c.service == service and (not name or c.field == name)
            )
            await dispatch(hass, {0: ENTRY}, f"0 ?{token}", expanded=0, catalog=menu)

        await press("edit_tasks")
        await press("edit_task")
        assert sum(c.service == "ask_clear" for c in menu.rows.values()) == 3
        await press("ask_clear", field)
        await press("todo_back")
        await press("ask_clear", field)
        assert call.await_count == 1
        items[0]["description"] = "Changed"
        with pytest.raises(ValueError):
            await press("confirm_clear", field)
        assert call.await_count == 2
        items[0]["description"] = "Details"
        await press("confirm_clear", field)
        data = {"entity_id": ENTRY, "item": OPEN["uid"]}
        if field != "item":
            data[field] = None
        call.assert_awaited_with(
            "todo",
            "remove_item" if field == "item" else "update_item",
            data,
            blocking=True,
        )
        await menu.close()

    asyncio.run(run())
