"""Entities whose function the current agent no longer offers are removed at the start."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bticino_c300x import (
    button,
    runtime_manager,
    sensor,
    station_call_state,
    switch,
)
from custom_components.bticino_c300x.agent_update import (
    UPDATE_STATE_UP_TO_DATE,
    UPDATE_STATE_UPDATE_AVAILABLE,
    AgentUpdateState,
)
from custom_components.bticino_c300x.capability_entities import (
    CAPABILITY_ENTITIES,
    withdrawn_capability_entity_keys,
)

# What agent 3.7.0 reported on a Classe 100X, and what the current one reports.
_C100X_OLD = {"memos": {"supported": True, "text": True, "voice": False, "delete": False, "write_text": True}}
_C100X_NOW = {"memos": {"supported": False, "text": False, "voice": False, "delete": False, "write_text": False}}


def test_a_withdrawn_memo_capability_names_the_text_memo_sensor():
    assert ("sensor", "text_memos") not in withdrawn_capability_entity_keys(_C100X_OLD)
    assert ("sensor", "text_memos") in withdrawn_capability_entity_keys(_C100X_NOW)


def test_an_agent_that_reported_nothing_withdraws_nothing():
    assert withdrawn_capability_entity_keys({}) == ()


@pytest.mark.parametrize(
    ("cls", "module"),
    [
        ("C300XTextMemosSensor", sensor), ("C300XVoiceMemosSensor", sensor),
        ("C300XVoicemailMessagesSensor", sensor), ("C300XStationCallStateSensor", station_call_state),
        ("C300XDeleteLatestTextMemoButton", button), ("C300XDeleteLatestVoiceMemoButton", button),
        ("C300XDeleteLatestVideoMessageButton", button), ("C300XAnsweringMachineSwitch", switch),
    ],
)
def test_every_listed_entity_is_the_one_its_platform_creates(cls, module):
    import inspect
    import re

    key = re.search(r'super\(\).__init__\(entry, "([a-z_]+)"\)', inspect.getsource(getattr(module, cls))).group(1)
    listed = {(platform, entity_key) for platform, entity_key, _ in CAPABILITY_ENTITIES}
    platform = module.__name__.rsplit(".", 1)[-1]
    platform = "sensor" if platform == "station_call_state" else platform
    assert (platform, key) in listed


def _manager(monkeypatch: pytest.MonkeyPatch, *, available: bool, update: str | None) -> tuple[Any, list[Any]]:
    removed: list[Any] = []
    monkeypatch.setattr(
        runtime_manager, "_async_remove_registered_entities",
        lambda _hass, _entry, keys: removed.append(tuple(keys)),
    )
    monkeypatch.setattr(runtime_manager, "station_id_known", lambda _entry: True)
    manager = object.__new__(runtime_manager.C300XRuntimeManager)
    manager.hass = SimpleNamespace()
    manager.entry = SimpleNamespace(entry_id="entry")
    manager.capabilities = _C100X_NOW
    manager.connection_state = SimpleNamespace(available=available)
    manager.agent_update_state = None if update is None else AgentUpdateState(state=update)
    return manager, removed


def test_the_start_removes_the_entities_the_current_agent_withdrew(monkeypatch):
    manager, removed = _manager(monkeypatch, available=True, update=UPDATE_STATE_UP_TO_DATE)
    manager._async_remove_withdrawn_capability_entities()
    assert removed and ("sensor", "text_memos") in removed[0]


@pytest.mark.parametrize(
    ("available", "update"),
    [(False, None), (True, UPDATE_STATE_UPDATE_AVAILABLE)],
    ids=["offline", "outdated-agent"],
)
def test_an_offline_or_outdated_agent_removes_nothing(monkeypatch, available, update):
    manager, removed = _manager(monkeypatch, available=available, update=update)
    manager._async_remove_withdrawn_capability_entities()
    assert removed == []


def test_the_start_runs_the_removal_before_the_platforms():
    import inspect

    body = inspect.getsource(runtime_manager.C300XRuntimeManager._async_prepare_runtime)
    assert body.index("_async_remove_withdrawn_capability_entities()") < body.index("async_forward_platforms()")


def test_the_display_reload_button_goes_where_the_agent_offers_no_display_restart():
    """A Classe 100X agent never offers gui_reload: no model check decides it."""

    c100x = {"maintenance": {"supported": True, "gui_reload": False, "reboot": True}}
    c300x = {"maintenance": {"supported": True, "gui_reload": True, "reboot": True}}
    assert ("button", "reload_gui") in withdrawn_capability_entity_keys(c100x)
    assert ("button", "reload_gui") not in withdrawn_capability_entity_keys(c300x)
