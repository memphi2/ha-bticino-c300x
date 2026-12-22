"""Transient choices for the currently expanded panel tile."""

import asyncio

from homeassistant.components.media_player import BrowseMedia, MediaPlayerEntityFeature
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er

from . import panel_timers, panel_todo
from .panel_controls import Control
from .panel_details import feature_mask, unavailable


def _supports(state, feature):
    if unavailable(state) or state.entity_id.endswith(".all"):
        return False
    flags = feature_mask(state.attributes.get("supported_features", 0))
    return flags & feature == feature


def _areas(hass, state, de):
    if not _supports(state, 16384):
        return {}
    row = er.async_get(hass).async_get(state.entity_id)
    mapping = row.options.get("vacuum", {}).get("area_mapping") if row else None
    if not isinstance(mapping, dict):
        return {}
    result = {}
    areas = ar.async_get(hass)
    for key, segments in mapping.items():
        area = areas.async_get_area(key)
        if area and segments:
            ctl = Control(
                ("Reinigen" if de else "Clean") + " / " + area.name,
                "clean_area",
                "cleaning_area_id",
                [key],
            )
            result[ctl.key] = ctl
    return result


def _group_choices(hass, leader, players):
    """Offer standalone speakers from the same configured integration."""
    grouping = MediaPlayerEntityFeature.GROUPING
    if (
        not players
        or not _supports(leader, grouping)
        or leader.state in ("off", "standby")
    ):
        return {}
    members = leader.attributes.get("group_members") or [leader.entity_id]
    if not isinstance(members, (list, tuple)) or members[0] != leader.entity_id:
        return {}
    registry = er.async_get(hass)
    owner = registry.async_get(leader.entity_id)
    if not owner or not owner.config_entry_id:
        return {}
    rows = {}
    for key in players:
        if key in members:
            continue
        row = registry.async_get(key)
        if not row or row.config_entry_id != owner.config_entry_id:
            continue
        other = hass.states.get(key)
        if not _supports(other, grouping) or other.state in ("off", "standby"):
            continue
        group = other.attributes.get("group_members")
        if group and group not in ([key], (key,)):
            continue
        ctl = Control(
            "Group with / " + other.name, "join", value=(leader.entity_id, key)
        )
        rows[ctl.key] = ctl
    return rows


class Catalog:
    """Keep provider IDs inside HA. Only send short-lived action keys and titles."""

    def __init__(self, hass, changed, de, entities=()):
        self.players = tuple(
            dict.fromkeys(k for k in entities if k.startswith("media_player."))
        )
        self.hass, self.changed, self.de = hass, changed, de
        self.jobs = set()
        self.job = None
        self.select(None)

    def select(self, key):
        if self.job:
            self.job.cancel()
        self.job = None
        self.page, self.pages = 0, 1
        self.key = key
        self.path = []
        self.items = {}
        self.rows = {}
        self.state = None
        self.generation = object()

    def paginate(self, pages):
        self.pages = pages
        if self.page >= pages:
            self.page = 0
        return self.page

    def turn(self, page):
        if 0 <= page < self.pages and abs(self.page - page) == 1:
            self.page = page
            self.changed.set()

    def update(self, state):
        if unavailable(state) or state.entity_id != self.key:
            if self.rows or self.job or self.page:
                self.select(self.key)
            return self.rows
        if state.domain in ("todo", "timer_list") and state is not self.state:
            self.state = state
            self.fetch(state)
        elif state.domain == "vacuum" and state is not self.state:
            self.state = state
            self.rows = _areas(self.hass, state, self.de)
        elif state.domain == "media_player":
            if self.path and (
                not _supports(state, 131072) or state.state in ("off", "standby")
            ):
                self.select(self.key)
            # A second speaker can change group without updating the leader.
            # Read HA's in-memory states only while the choices are on screen.
            if not self.path and (
                state is not self.state
                or _supports(state, MediaPlayerEntityFeature.GROUPING)
            ):
                self.state = state
                choices = self.player_menu(state)
                if choices != self.rows:
                    self.rows = choices
        return self.rows

    def player_menu(self, state):
        rows = {}
        if _supports(state, 131072) and state.state not in ("off", "standby"):
            rows.update(self.menu())
        rows.update(_group_choices(self.hass, state, self.players))
        return rows

    def menu(self):
        label = (
            ("Zurück" if self.de else "Back")
            if self.path
            else ("Mediathek" if self.de else "Browse media")
        )
        ctl = Control(label, "browse", value=len(self.path))
        return {ctl.key: ctl}

    def fetch(self, state):
        if self.job:
            self.job.cancel()
        self.rows = {}
        self.job = asyncio.create_task(self.load(state))
        self.jobs.add(self.job)
        self.job.add_done_callback(self.jobs.discard)
        self.changed.set()

    async def load(self, state):
        try:
            async with asyncio.timeout(6):
                if state.domain == "timer_list":
                    items = await panel_timers.load(self.hass, state)
                    if asyncio.current_task() is not self.job:
                        return
                    self.items = items
                    rows = panel_timers.choices(state, items, self.path, self.de)
                elif state.domain == "todo":
                    items = await panel_todo.load(self.hass, state, self.de)
                    if asyncio.current_task() is not self.job:
                        return
                    self.items = items
                    rows = panel_todo.choices(state, items, self.path, self.de)
                else:
                    rows = await self.browse(state)
        except Exception:  # noqa: BLE001 - provider errors cannot close the panel
            rows = {} if state.domain in ("todo", "timer_list") else self.menu()
        if asyncio.current_task() is self.job:
            if state.domain in ("todo", "timer_list") and not rows:
                self.path.clear()
                self.items = {}
                if state.domain == "timer_list":
                    rows = panel_timers.choices(state, {}, self.path, self.de)
            self.rows = rows
            self.job = None
            self.changed.set()

    async def browse(self, state):
        folder = self.path[-1]
        response = await self.hass.services.async_call(
            "media_player",
            "browse_media",
            {"entity_id": state.entity_id, **folder},
            blocking=True,
            return_response=True,
        )
        page = response[state.entity_id]
        if isinstance(page, BrowseMedia):
            page = page.as_dict()
        children = page.get("children") or []
        rows = self.menu()
        for item in children:
            if not isinstance(item, dict):
                continue
            content = {
                field: item.get(field)
                for field in ("media_content_id", "media_content_type")
            }
            title = item.get("title")
            if not all(
                isinstance(v, str) and v.strip() and len(v) <= 2048
                for v in [title, *content.values()]
            ):
                continue
            for flag, service, label in [
                ("can_expand", "folder", "Ordner" if self.de else "Folder"),
                ("can_play", "play_media", "Spielen" if self.de else "Play"),
            ]:
                if item.get(flag) is not True:
                    continue
                if service == "play_media" and not _supports(state, 512):
                    continue
                if service == "folder" and len(self.path) >= 12:
                    continue
                ctl = Control(label + " / " + title, service, value=content)
                rows[ctl.key] = ctl
        return rows

    async def edit_task(self, state, key, text):
        if (
            unavailable(state)
            or state.domain != "todo"
            or state.entity_id != self.key
            or key not in self.rows
        ):
            raise ValueError("Stale task")
        if (text is None) != (self.rows[key].service == "confirm_clear"):
            raise ValueError("Invalid task operation")
        generation = self.generation
        await panel_todo.edit(self.hass, state, self.rows[key], text)
        if self.generation is generation:
            self.path.clear()
            self.fetch(state)

    async def execute(self, state, key):
        if unavailable(state) or state.entity_id != self.key or key not in self.rows:
            raise ValueError("Stale panel choice")
        ctl = self.rows[key]
        if state.domain == "timer_list":
            if state is not self.state:
                raise ValueError("Stale timer list")
            self.page = 0
            if ctl.service in ("timer_detail", "timer_back"):
                self.path = [ctl.value] if ctl.service == "timer_detail" else []
                self.rows = panel_timers.choices(state, self.items, self.path, self.de)
                self.changed.set()
            else:
                generation = self.generation
                if ctl.service != "timer_refresh":
                    await panel_timers.execute(self.hass, state, ctl)
                if generation is self.generation and self.state is state:
                    self.fetch(state)
            return
        if state.domain == "media_player" and ctl.service == "join":
            current = _group_choices(self.hass, state, self.players).get(key)
            if not current or current.value != ctl.value:
                raise ValueError("Unavailable speaker")
            await self.hass.services.async_call(
                "media_player",
                "join",
                {"entity_id": state.entity_id, "group_members": [ctl.value[1]]},
                blocking=True,
            )
            return
        if state.domain == "todo":
            if ctl.editor:
                raise ValueError("Task input required")
            if ctl.service == "confirm_clear":
                await self.edit_task(state, key, None)
                return
            if ctl.service in ("edit_tasks", "edit_task", "todo_back", "ask_clear"):
                if state is not self.state:
                    raise ValueError("Stale task")
                self.page = 0
                if ctl.service == "todo_back":
                    self.path.pop()
                elif ctl.service == "ask_clear":
                    self.path.append(ctl.field)
                else:
                    self.path.append(ctl.value)
                self.rows = panel_todo.choices(state, self.items, self.path, self.de)
                self.changed.set()
                return
            generation = self.generation
            if (
                await panel_todo.execute(self.hass, state, key)
                and self.generation is generation
            ):
                self.fetch(state)
            return
        if state.domain == "vacuum" and key in _areas(self.hass, state, self.de):
            await self.hass.services.async_call(
                "vacuum",
                "clean_area",
                {"entity_id": state.entity_id, ctl.field: ctl.value},
                blocking=True,
            )
            return
        if (
            state.domain != "media_player"
            or not _supports(state, 131072)
            or state.state in ("off", "standby")
        ):
            raise ValueError("Unavailable panel choice")
        if ctl.service == "play_media" and _supports(state, 512):
            await self.hass.services.async_call(
                "media_player",
                "play_media",
                {"entity_id": self.key, **ctl.value},
                blocking=True,
            )
            return
        self.page = 0
        if ctl.service == "folder":
            self.path.append(ctl.value)
        elif ctl.service == "browse":
            if self.path:
                self.path.pop()
                if not self.path:
                    self.rows = self.player_menu(state)
                    self.changed.set()
                    return
            else:
                self.path.append({})
        else:
            raise ValueError("Unavailable media choice")
        self.fetch(state)

    async def close(self):
        self.select(None)
        await asyncio.gather(*self.jobs, return_exceptions=True)
