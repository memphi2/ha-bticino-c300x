"""Exercises dynamic panel choices without sending commands to real devices."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.calendar import CREATE_EVENT_SCHEMA
from homeassistant.components.media_player import (
    BrowseError,
    BrowseMedia,
    MediaClass,
    MediaType,
)
from homeassistant.core import State

from custom_components.bticino_c300x import panel_catalog as catalog
from custom_components.bticino_c300x.smart_home import detail_rows, dispatch


class chimes:
    """A media player's browse tree with folders and 15 tracks."""

    TONES = [f"chime:{i}" for i in range(1, 16)]
    RINGS = [f"ring:{i}" for i in range(8, 15)]

    @staticmethod
    def browse(media_id, language):
        de = language.startswith("de")
        root = "Stationsgongs" if de else "Station chimes"
        folders = {
            "rings": "Zugeordnete Ruftöne" if de else "Assigned ringtones",
            "chimes": "Gong auswählen" if de else "Choose a chime",
        }
        if media_id in (None, "", "station_sounds"):
            media_id = "station_sounds"
            items = folders
        elif media_id == "rings":
            names = (
                ("Ruf 1", "Ruf 2", "Ruf 3", "Ruf 4", "Intercom C", "Intercom F", "Tür")
                if de
                else (
                    "Call 1",
                    "Call 2",
                    "Call 3",
                    "Call 4",
                    "Intercom C",
                    "Intercom F",
                    "Door",
                )
            )
            items = dict(zip(chimes.RINGS, names, strict=True))
        elif media_id == "chimes":
            items = {
                key: ("Gong " if de else "Chime ") + key.split(":")[1] for key in chimes.TONES
            }
        else:
            raise BrowseError("Unknown station sound folder")
        directory = media_id == "station_sounds"
        kind = MediaClass.DIRECTORY if directory else MediaClass.TRACK
        return BrowseMedia(
            media_class=MediaClass.DIRECTORY,
            media_content_id=media_id,
            media_content_type=MediaClass.DIRECTORY,
            title=folders.get(media_id, root),
            can_play=False,
            can_expand=True,
            children_media_class=kind,
            children=[
                BrowseMedia(
                    media_class=kind,
                    media_content_id=key,
                    media_content_type=MediaClass.DIRECTORY
                    if directory
                    else MediaType.MUSIC,
                    title=title,
                    can_play=not directory,
                    can_expand=directory,
                )
                for key, title in items.items()
            ],
        )

def scene(entity, flags):
    state = State(entity, "idle", {"supported_features": flags})
    hass = NS(states={entity: state}, services=NS(async_call=AsyncMock()))
    menu = catalog.Catalog(hass, asyncio.Event(), False)
    menu.select(entity)
    menu.update(state)

    async def tap(key, index=0):
        await dispatch(hass, {0: entity}, f"0 ?{key}", expanded=index, catalog=menu)
        if menu.job:
            await menu.job

    return state, hass.services.async_call, menu, tap


def test_chime_folders():
    async def run():
        state, call, menu, tap = scene("media_player.station", 131072 | 512 | 4096)

        async def service(domain, action, data, **kw):
            if action == "browse_media":
                return {
                    state.entity_id: chimes.browse(data.get("media_content_id"), "en")
                }

        call.side_effect = service
        assert not call.called
        root = next(iter(menu.rows))
        with pytest.raises(ValueError):
            await tap(root, 1)
        await tap(root)
        assert len(menu.rows) == 3
        folder = list(menu.rows)[2]
        await tap(folder)
        assert len(menu.rows) == 16
        rendered = detail_rows(state, catalog=menu)
        assert b"Chime 15" not in rendered and b"?^0 2" in rendered
        menu.turn(1)
        rendered = detail_rows(state, catalog=menu)
        assert b"Chime 15" in rendered and b"chime:" not in rendered
        track = list(menu.rows)[-1]
        await tap(track)
        call.assert_awaited_with(
            "media_player",
            "play_media",
            {
                "entity_id": state.entity_id,
                "media_content_id": "chime:15",
                "media_content_type": "music",
            },
            blocking=True,
        )
        await tap(next(iter(menu.rows)))
        with pytest.raises(ValueError):
            await tap(track)
        await menu.close()

    asyncio.run(run())


def test_catalog_navigation_cancels_read():
    async def run():
        _state, call, menu, _tap = scene("todo.list", 5)
        wait = asyncio.Event()

        async def read(*args, **kwargs):
            await wait.wait()

        call.side_effect = read
        await asyncio.sleep(0)
        job = menu.job
        menu.select(None)
        await menu.close()
        assert job.cancelled() and not menu.rows

    asyncio.run(run())


def test_vacuum_areas(monkeypatch):
    mapping = {"office": ["segment"]}
    entry = NS(options={"vacuum": {"area_mapping": mapping}})
    monkeypatch.setattr(
        catalog.er, "async_get", lambda h: NS(async_get=lambda key: entry)
    )
    monkeypatch.setattr(
        catalog.ar,
        "async_get",
        lambda h: NS(async_get_area=lambda key: NS(name="Office")),
    )

    async def run():
        state, call, menu, tap = scene("vacuum.house", 16384)
        key = next(iter(menu.rows))
        assert b"Clean / Office" in detail_rows(state, catalog=menu)
        await tap(key)
        call.assert_awaited_once_with(
            "vacuum",
            "clean_area",
            {"entity_id": state.entity_id, "cleaning_area_id": ["office"]},
            blocking=True,
        )
        mapping.clear()
        with pytest.raises(ValueError):
            await tap(key)
        await menu.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("which", "value", "field", "end"),
    [
        (1, "2028-02-29 23:30 Flight", "end_date_time", "2028-03-01T00:30:00"),
        (2, "2028-02-29 Trip", "end_date", "2028-03-01"),
        (3, "2028-02-29 13:15 14:45 Lunch", "end_date_time", "2028-02-29T14:45:00"),
        (3, "2028-12-31 23:00 01:15 Party", "end_date_time", "2029-01-01T01:15:00"),
    ],
)
def test_calendar(which, value, field, end):
    state, call, menu, _ = scene("calendar.test", 1)
    token = detail_rows(state).decode().splitlines()[which].split()[0][1:]

    def submit(text):
        asyncio.run(
            dispatch(menu.hass, {0: state.entity_id}, f"0 ={token} {text}", expanded=0)
        )

    with pytest.raises(ValueError):
        submit("2027-02-29 Trip")
    if which == 3:
        for suffix in ("24:01 Event", "10:00 Event", "12:00", "1:30 Event"):
            with pytest.raises(ValueError):
                submit("2028-02-29 10:00 " + suffix)
        call.assert_not_awaited()
    submit(value)
    domain, action, data = call.await_args.args
    assert (domain, action) == ("calendar", "create_event")
    assert data[field] == end
    CREATE_EVENT_SCHEMA(data)


def test_group_only_selected_available_speakers(monkeypatch):
    async def run():
        keys = [
            "media_player." + name for name in ("lead", "second", "other", "hidden")
        ]
        lead, second, other, hidden = keys
        flags = {"supported_features": 524288}
        states = {k: State(k, "idle", flags) for k in keys}
        registry = {k: NS(config_entry_id="b" if k == other else "a") for k in keys}
        monkeypatch.setattr(
            catalog.er, "async_get", lambda _: NS(async_get=registry.get)
        )
        call = AsyncMock()
        hass = NS(states=states, services=NS(async_call=call))
        menu = catalog.Catalog(hass, asyncio.Event(), True, [lead, second, other])
        menu.select(lead)
        initial = menu.update(states[lead])
        (token,) = initial
        assert menu.update(states[lead]) is initial
        assert b"Gruppieren mit" in detail_rows(states[lead], de=True, catalog=menu)
        states[second] = State(
            second, "idle", {**flags, "group_members": [hidden, second]}
        )
        with pytest.raises(ValueError):
            await menu.execute(states[lead], token)
        call.assert_not_awaited()
        assert not menu.update(states[lead])
        states[second] = State(second, "idle", flags)
        assert menu.update(states[lead]) == initial
        await menu.execute(states[lead], token)
        call.assert_awaited_once_with(
            "media_player",
            "join",
            {"entity_id": lead, "group_members": [second]},
            blocking=True,
        )
        await menu.close()

    asyncio.run(run())


def test_browse_many_tracks_without_reloading_folder():
    async def run():
        state, call, menu, tap = scene("media_player.music", 131072 | 512)
        children = [
            {
                "title": f"Title {i}",
                "can_play": True,
                "media_content_type": "music",
                "media_content_id": f"private-{i}",
            }
            for i in range(90)
        ]
        call.return_value = {state.entity_id: {"children": children}}
        await tap(next(iter(menu.rows)))
        for page in range(12):
            menu.turn(page)
            data = detail_rows(state, catalog=menu)
            assert b"private-" not in data
            assert data.splitlines()[1] == f"?^{page} 12".encode()
        call.assert_awaited_once()
        assert b"Title 89" in data
        await tap(data.splitlines()[-1][1:11].decode())
        assert call.await_args.args[2]["media_content_id"] == "private-89"
        await menu.close()

    asyncio.run(run())
