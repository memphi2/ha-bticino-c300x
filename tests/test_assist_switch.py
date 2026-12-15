"""The Listening tone switch of a station that is an Assist satellite."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from test_switch import _FakeEntry, _FakeRuntimeData

from custom_components.bticino_c300x import assist_switch
from custom_components.bticino_c300x.assist_switch import (
    C300XAssistListeningToneSwitch,
    assist_listening_tone,
)
from custom_components.bticino_c300x.switch import async_setup_entry

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
BOTH = {"mic_capture": {"supported": True}, "announcements": {"supported": True}}


def _entry(capabilities: dict[str, Any] | None = None) -> Any:
    return _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=BOTH if capabilities is None else capabilities))


def _added(switch: C300XAssistListeningToneSwitch, last: str | None) -> list[bool | None]:
    """Add the switch after a restart that kept `last` as its state; what it wrote since."""

    wrote: list[bool | None] = []

    async def last_state() -> Any:
        return SimpleNamespace(state=last) if last is not None else None

    switch.async_get_last_state = last_state  # type: ignore[method-assign]
    switch.async_write_ha_state = lambda: wrote.append(switch.is_on)  # type: ignore[method-assign]
    asyncio.run(switch.async_added_to_hass())
    return wrote


@pytest.mark.parametrize(("capabilities", "offered"), [
    (BOTH, True),
    ({"mic_capture": {"supported": True}}, False),
    ({"announcements": {"supported": True}}, False),
    ({}, False),
])
def test_the_switch_exists_only_where_the_station_is_a_satellite(
    capabilities: dict[str, Any], offered: bool,
) -> None:
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, _entry(capabilities), entities.extend))  # type: ignore[arg-type]

    tone = [entity for entity in entities if isinstance(entity, C300XAssistListeningToneSwitch)]
    assert len(tone) == (1 if offered else 0)


def test_it_is_a_setting_of_home_assistant_that_is_on_until_switched_off() -> None:
    entry = _entry()
    # Nothing is read from or written to the station: it has no route to call.
    entry.runtime_data.api = SimpleNamespace()
    switch = C300XAssistListeningToneSwitch(entry)

    assert isinstance(switch, RestoreEntity)
    assert switch.entity_category is EntityCategory.CONFIG
    assert switch.translation_key == "assist_listening_tone"
    assert switch.should_poll is False and switch.has_entity_name
    assert switch.unique_id == "c300x-0123456789ab_assist_listening_tone"
    # First start: nothing to restore.
    wrote = _added(switch, None)
    assert switch.is_on is True

    asyncio.run(switch.async_turn_off())
    assert switch.is_on is False
    asyncio.run(switch.async_turn_on())
    assert switch.is_on is True
    assert wrote == [False, True]
    asyncio.run(switch.async_update())
    # Kept in Home Assistant: it can be set while the station is away.
    entry.runtime_data.connection_state.available = False
    assert switch.available


@pytest.mark.parametrize(("last", "on"), [
    ("off", False), ("on", True), ("unavailable", True), ("unknown", True),
])
def test_the_choice_comes_back_after_a_restart(last: str, on: bool) -> None:
    switch = C300XAssistListeningToneSwitch(_entry())

    _added(switch, last)

    assert switch.is_on is on


def test_the_satellite_finds_the_switch_by_its_unique_id(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _entry()
    switch = C300XAssistListeningToneSwitch(entry)
    registry: dict[tuple[str, str, str], str] = {}
    states: dict[str, str] = {}
    hass = SimpleNamespace(states=SimpleNamespace(
        get=lambda entity_id: SimpleNamespace(state=states[entity_id]) if entity_id in states else None,
    ))
    monkeypatch.setattr(
        assist_switch.er, "async_get",
        lambda _hass: SimpleNamespace(async_get_entity_id=lambda *key: registry.get(key)),
    )

    # Not registered, for example before the platform is loaded: the default.
    assert assist_listening_tone(hass, entry) is True  # type: ignore[arg-type]
    registry["switch", "bticino_c300x", str(switch.unique_id)] = "switch.c300x_listening_tone"
    # Registered but disabled by the user: no state, the default.
    assert assist_listening_tone(hass, entry) is True  # type: ignore[arg-type]
    states["switch.c300x_listening_tone"] = "on"
    assert assist_listening_tone(hass, entry) is True  # type: ignore[arg-type]
    states["switch.c300x_listening_tone"] = "off"
    assert assist_listening_tone(hass, entry) is False  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["strings.json", *(f"translations/{code}.json" for code in ("en", "de", "es", "fr", "it"))])
def test_the_switch_has_a_name_in_every_language(name: str) -> None:
    texts = json.loads((INTEGRATION / name).read_text(encoding="utf-8"))

    assert texts["entity"]["switch"]["assist_listening_tone"]["name"]


def test_the_switch_has_an_icon_for_on_and_off() -> None:
    icon = json.loads((INTEGRATION / "icons.json").read_text(encoding="utf-8"))["entity"]["switch"][
        "assist_listening_tone"
    ]

    assert icon["default"].startswith("mdi:") and icon["state"]["off"].startswith("mdi:")
    assert icon["default"] != icon["state"]["off"]
