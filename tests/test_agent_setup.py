"""The start of an entry and a Repair take the agent's setup answer the same way."""

from __future__ import annotations

import asyncio
from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x import agent_update, repairs, runtime_manager
from custom_components.bticino_c300x.const import (
    CONF_DEVICE_UI_ENABLED,
    CONF_VIDEO_ENABLED,
)
from custom_components.bticino_c300x.device_profile import STATION_MODEL
from custom_components.bticino_c300x.display_support import DISPLAY_SUPPORTED

# A C100X whose pages the agent confirmed: the display is supported and its
# setting follows, as when the pages were just activated.
_SETUP = {
    "model": "C100X", "display_kind": "qt5_ondisk", "version": "2.9.1",
    "capabilities": {
        "c100x_display": {"confirmed": True},
        "display_bridge": {"supported": True},
        "doorbell_video": {"supported": True},
    },
}


def _entry() -> Any:
    return SimpleNamespace(
        entry_id="entry", data={}, options=MappingProxyType({CONF_VIDEO_ENABLED: False}), update_listeners=[],
        runtime_data=SimpleNamespace(agent_info={}, capabilities={}),
    )


def _hass() -> Any:
    def update(entry: Any, *, data: Any = None, options: Any = None) -> None:
        if data is not None:
            entry.data = data
        if options is not None:
            entry.options = MappingProxyType(dict(options))

    return SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=update))


async def _bundle(_hass: Any) -> dict[str, Any]:
    return {}


def _started(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(agent_update, "async_load_packaged_bundle_metadata", _bundle)
    entry = _entry()
    manager = runtime_manager.C300XRuntimeManager(_hass(), entry)
    manager.api = SimpleNamespace(async_validate_setup=AsyncMock(return_value=dict(_SETUP)))
    asyncio.run(manager.async_validate_agent())
    return entry, manager.capabilities


def _repaired(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(repairs, "async_load_packaged_bundle_metadata", _bundle)
    monkeypatch.setattr(repairs, "async_dispatcher_send", lambda *_args: None)
    entry = _entry()
    asyncio.run(repairs._async_apply_repaired_agent_setup(_hass(), entry, dict(_SETUP)))
    return entry, entry.runtime_data.capabilities


@pytest.mark.parametrize("path", [_started, _repaired], ids=["start", "repair"])
def test_the_agent_setup_is_taken_the_same_way(monkeypatch: pytest.MonkeyPatch, path: Any) -> None:
    entry, capabilities = path(monkeypatch)
    assert entry.data[STATION_MODEL] == "C100X"
    assert entry.data[DISPLAY_SUPPORTED] is True
    assert entry.options[CONF_DEVICE_UI_ENABLED] is True
    # Video is off in this entry: its capabilities are gated the same way.
    assert capabilities["doorbell_video"] == {"supported": False}
    assert capabilities["home_call"] is False
