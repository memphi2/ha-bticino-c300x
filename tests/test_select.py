from __future__ import annotations

import asyncio
import types
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from custom_components.bticino_c300x.api import C300XAgentApiError  # noqa: E402
from custom_components.bticino_c300x.select import (  # noqa: E402
    C300XSmartphoneForwardingModeSelect,
    async_setup_entry,
)


class _FakeApi:
    def __init__(self, *, fail_status: bool = False) -> None:
        self.active_reads = 0
        self.selected: list[str] = []
        self.fail_status = fail_status

    async def async_smartphone_forwarding_status(self) -> dict[str, Any]:
        self.active_reads += 1
        if self.fail_status:
            raise C300XAgentApiError("offline")
        return {"mode": 2, "state": "blocked"}

    async def async_set_smartphone_forwarding_mode(self, mode: str) -> dict[str, Any]:
        self.selected.append(mode)
        return {"mode": 1, "state": mode}


@dataclass
class _FakeRuntimeData:
    capabilities: dict[str, Any] = field(
        default_factory=lambda: {"smartphone_forwarding": {"supported": True}}
    )
    api: _FakeApi = field(default_factory=_FakeApi)
    event_state: SimpleNamespace = field(default_factory=SimpleNamespace)
    connection_state: SimpleNamespace = field(
        default_factory=lambda: SimpleNamespace(available=True)
    )


@dataclass
class _FakeEntry:
    entry_id: str = "entry-1"
    title: str = "C300X"
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    runtime_data: _FakeRuntimeData = field(default_factory=_FakeRuntimeData)

    def __post_init__(self) -> None:
        # A set-up 3.1 entry: the config flow stored the station id.
        self.data.setdefault("station_id", "c300x-0123456789ab")


def test_smartphone_forwarding_select_refreshes_active_status() -> None:
    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entry.runtime_data.api.active_reads == 1
    assert entity.current_option == "blocked"
    assert entity.extra_state_attributes == {"mode": 2, "state": "blocked"}
    assert entry.runtime_data.event_state.smartphone_forwarding_mode == "blocked"


def test_select_setup_adds_supported_entities_after_initial_refresh() -> None:
    entry = _FakeEntry()
    added: list[list[Any]] = []

    asyncio.run(async_setup_entry("hass", entry, added.append))  # type: ignore[arg-type]

    assert len(added) == 1
    assert len(added[0]) == 1
    entity = added[0][0]
    assert isinstance(entity, C300XSmartphoneForwardingModeSelect)
    assert entry.runtime_data.api.active_reads == 1
    assert entity.current_option == "blocked"


def test_select_setup_skips_unsupported_forwarding_capability() -> None:
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities={}))
    added: list[list[Any]] = []

    asyncio.run(async_setup_entry("hass", entry, added.append))  # type: ignore[arg-type]

    assert added == []
    assert entry.runtime_data.api.active_reads == 0


def test_smartphone_forwarding_select_marks_unavailable_on_api_error() -> None:
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=_FakeApi(fail_status=True)))
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.current_option is None


def test_smartphone_forwarding_select_sets_three_state_mode() -> None:
    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_select_option("homeassistant"))

    assert entry.runtime_data.api.selected == ["homeassistant"]
    assert entity.current_option == "homeassistant"


def test_smartphone_forwarding_select_ignores_invalid_options() -> None:
    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_select_option("invalid"))

    assert entry.runtime_data.api.selected == []
    assert entity.current_option is None


def test_smartphone_forwarding_select_reports_unprovisioned_but_does_not_write() -> None:
    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]

    entity._apply_status({"mode": 3, "state": "unprovisioned"})
    asyncio.run(entity.async_select_option("unprovisioned"))

    assert entity.options == ["enabled", "homeassistant", "blocked"]
    assert entry.runtime_data.api.selected == []
    assert entity.current_option is None
    assert entity.extra_state_attributes == {"mode": 3, "state": "unprovisioned"}


def test_smartphone_forwarding_select_rejects_the_former_display_texts() -> None:
    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_select_option("Blocked"))

    assert entry.runtime_data.api.selected == []


def test_every_forwarding_option_has_a_text_in_every_language() -> None:
    import json
    from pathlib import Path

    component = Path(__file__).resolve().parents[1] / "custom_components/bticino_c300x"
    for path in [component / "strings.json", *sorted((component / "translations").glob("*.json"))]:
        states = json.loads(path.read_text(encoding="utf-8"))["entity"]["select"][
            "smartphone_forwarding_mode"
        ]["state"]
        assert list(states) == ["enabled", "homeassistant", "blocked"], path.name


def test_smartphone_forwarding_select_sets_the_smartphone_mode() -> None:
    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_select_option("enabled"))

    assert entry.runtime_data.api.selected == ["enabled"]
    assert entity.current_option == "enabled"


def test_smartphone_forwarding_event_updates_select_state() -> None:
    entity = C300XSmartphoneForwardingModeSelect(_FakeEntry())  # type: ignore[arg-type]

    entity._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": "entry-1",
                "event_type": "smartphone_forwarding_changed",
                "mode": 1,
            }
        )
    )

    assert entity.current_option == "homeassistant"
    assert entity.extra_state_attributes == {"mode": 1, "state": "homeassistant"}


def test_smartphone_forwarding_event_shows_unprovisioned_state() -> None:
    entity = C300XSmartphoneForwardingModeSelect(_FakeEntry())  # type: ignore[arg-type]

    entity._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": "entry-1",
                "event_type": "smartphone_forwarding_changed",
                "mode": 3,
            }
        )
    )

    assert entity.current_option is None
    assert entity.extra_state_attributes == {"mode": 3, "state": "unprovisioned"}


def test_smartphone_forwarding_select_subscribes_to_agent_events() -> None:
    listeners: list[tuple[str, Any]] = []
    removers: list[Any] = []
    entity = C300XSmartphoneForwardingModeSelect(_FakeEntry())  # type: ignore[arg-type]
    entity.hass = SimpleNamespace(
        bus=SimpleNamespace(
            async_listen=lambda event_type, callback: listeners.append(
                (event_type, callback)
            )
            or "unsub"
        )
    )
    entity.async_on_remove = removers.append  # type: ignore[method-assign]

    asyncio.run(entity.async_added_to_hass())

    assert listeners == [("bticino_c300x_agent_event_received", entity._handle_agent_event)]
    assert removers[0] == entity._cancel_reconnect_refresh
    assert callable(removers[1])
    assert callable(removers[2])
    assert removers[3] == "unsub"
    # The restart signal of the agent.
    assert len(removers) == 5 and callable(removers[4])


def test_smartphone_forwarding_select_ignores_unrelated_events() -> None:
    entity = C300XSmartphoneForwardingModeSelect(_FakeEntry())  # type: ignore[arg-type]

    entity._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": "other-entry",
                "event_type": "smartphone_forwarding_changed",
                "mode": 1,
            }
        )
    )
    entity._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": "entry-1",
                "event_type": "doorbell_pressed",
                "mode": 1,
            }
        )
    )
    entity._apply_status({"mode": 99, "state": "not-a-mode"})

    assert entity.current_option is None
    assert entity.extra_state_attributes == {"mode": 99, "state": "not-a-mode"}


def test_smartphone_forwarding_push_without_a_reading_keeps_the_known_state() -> None:
    """The webhook preserves the last known mode when a push cannot be parsed
    and then fires the bus event carrying mode=None. This callback runs
    synchronously on that event and writes the same store, so treating the
    resulting "unknown" as a value would undo the preservation one line later."""

    entry = _FakeEntry()
    entry.runtime_data.event_state.smartphone_forwarding_mode = "blocked"
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]
    entity.hass = "hass"  # type: ignore[assignment]
    entity.async_write_ha_state = lambda: None  # type: ignore[method-assign]

    entity._handle_agent_event(
        types.SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "smartphone_forwarding_changed",
                "mode": None,
            }
        )
    )

    # Displayed as unknown, but the shared store keeps the last real reading.
    assert entity._state == "unknown"
    assert entry.runtime_data.event_state.smartphone_forwarding_mode == "blocked"


def test_smartphone_forwarding_select_reads_again_after_an_agent_restart() -> None:
    """A restarted agent reads the mode silently; a change made on the device
    while it was down reaches Home Assistant only when it asks again."""

    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]
    tasks: list[Any] = []
    written: list[bool] = []
    entity.hass = SimpleNamespace(  # type: ignore[assignment]
        async_create_background_task=lambda coro, name: tasks.append(coro),
    )
    entity.async_write_ha_state = lambda: written.append(True)  # type: ignore[method-assign]

    entity._handle_agent_restarted("another-entry")
    assert tasks == []
    entity._handle_agent_restarted("entry-1")
    asyncio.run(tasks[0])

    assert entry.runtime_data.api.active_reads == 1
    assert entity.current_option == "blocked" and written


def test_a_forwarding_reading_tells_the_readiness_sensor(monkeypatch) -> None:
    from custom_components.bticino_c300x import select as select_module

    sent: list[tuple[Any, ...]] = []
    monkeypatch.setattr(select_module, "async_dispatcher_send", lambda *args: sent.append(args))
    entry = _FakeEntry()
    entity = C300XSmartphoneForwardingModeSelect(entry)  # type: ignore[arg-type]
    entity.hass = "hass"  # type: ignore[assignment]

    asyncio.run(entity.async_update())
    asyncio.run(entity.async_update())

    assert sent == [("hass", "bticino_c300x_forwarding_changed", "entry-1")]
