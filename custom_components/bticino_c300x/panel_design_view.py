"""Shared wall editor navigation, captions and current page selection."""

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant

type View = Callable[[], None]
type Row = tuple[str, object, Callable[..., None] | None, bool]


class EditorView:
    """Common state for the editor's canvas, page controls and entity picker."""

    hass: HomeAssistant
    draft: dict[str, Any]
    selectors: dict[str, Any]
    names: dict[str, str]
    de: bool
    view: View
    stack: list[tuple[View, int]]
    offset: int
    rows: list[Row]
    icons: dict[int, tuple[str, str]]
    title: str
    notice: str
    page: int | str
    special: str | None
    key: str
    query: str
    selected: list[str]
    last_pick: str | None

    def t(self, en: str, de: str) -> str:
        return de if self.de else en

    def label(self, group: str, key: str) -> str:
        if group == "return_after":
            return str(self.selectors["smart_home_return_after"]["options"][key])
        return str(
            self.selectors.get("panel_" + group, {})
            .get("options", {})
            .get(key, str(key))
        )

    def go(self, view: View) -> None:
        self.stack.append((self.view, self.offset))
        self.view, self.offset = view, 0

    @property
    def room(self) -> dict[str, Any] | None:
        if isinstance(self.page, int):
            room: dict[str, Any] = self.draft["rooms"][self.page]
            return room
        return None

    @property
    def custom_page(self) -> dict[str, Any]:
        room = self.room
        if room is None:
            raise ValueError("Select a custom page")
        return room

    @property
    def ids(self) -> list[str]:
        ids: list[str] = (
            self.room["entities"]
            if self.room
            else self.draft["pages"].get(self.page, [])
        )

        return ids

    def entity_name(self, key: str) -> str:
        state = self.hass.states.get(key)
        return state.name if state else key

    def caption(self, key: str) -> str:
        return str(self.selectors["panel_tile"]["fields"][key]["name"])

    def row(
        self,
        title: str,
        value: object,
        fn: Callable[..., None] | None,
        keyboard: bool = False,
    ) -> None:
        self.rows.append((title, value, fn, keyboard))
