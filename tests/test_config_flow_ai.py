"""The AI area of the settings: the AI Task entity that describes a visitor image."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DEVICE_UI_ENABLED,
    CONF_VIDEO_ENABLED,
)
from custom_components.bticino_c300x.entry_config import (
    ai_settings,
    visitor_ai_configured,
)
from custom_components.bticino_c300x.runtime_manager import _entry_update_listener
from tests.test_config_flow_helpers import _options_flow, _options_menu_of

ENTITIES = {"ai_task.local_vision", "ai_task.cloud", "tts.piper"}


def _entry(*, options: dict[str, Any] | None = None, display: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry-1",
        data={CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token",
              CONF_VIDEO_ENABLED: True, CONF_DEVICE_UI_ENABLED: display},
        options=dict(options or {}),
        runtime_data=SimpleNamespace(capabilities={}),
    )


def _open(entry: SimpleNamespace, user_input: dict[str, Any] | None = None) -> dict[str, Any]:
    flow = _options_flow(entry)
    flow.hass.states = SimpleNamespace(get=lambda entity_id: object() if entity_id in ENTITIES else None)
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]
    return asyncio.run(flow.async_step_ai(user_input))


def test_the_area_is_always_offered() -> None:
    assert "ai" in _options_menu_of(_entry())
    assert "ai" in _options_menu_of(_entry(display=False))


def test_the_form_starts_from_the_saved_entity_and_instructions() -> None:
    form = _open(_entry(options={"ai_task_entity": "ai_task.cloud", "ai_instructions": "Who is it?"}))

    assert form["step_id"] == "ai" and form["errors"] == {}
    suggested = {str(key): key.description["suggested_value"] for key in form["data_schema"].schema}
    assert suggested == {"ai_task_entity": "ai_task.cloud", "ai_instructions": "Who is it?"}
    entity, instructions = form["data_schema"].schema.values()
    assert entity.config["domain"] == ["ai_task"]
    assert instructions.config["multiline"] is True
    # Both are optional: an empty form switches the description off.
    assert form["data_schema"]({}) == {}


def test_saving_keeps_the_other_settings_and_empty_fields_clear_the_choice() -> None:
    entry = _entry(options={"snapshot_width": 640})
    assert ai_settings(entry) == (None, None) and not visitor_ai_configured(entry)

    result = _open(entry, {"ai_task_entity": "ai_task.local_vision", "ai_instructions": "  Who is\nit?  "})
    assert (result["type"], result["step_id"]) == ("menu", "init")
    assert entry.options == {
        "snapshot_width": 640, "ai_task_entity": "ai_task.local_vision", "ai_instructions": "Who is\nit?",
    }
    assert ai_settings(entry) == ("ai_task.local_vision", "Who is\nit?") and visitor_ai_configured(entry)

    _open(entry, {"ai_task_entity": "ai_task.local_vision"})
    assert entry.options == {"snapshot_width": 640, "ai_task_entity": "ai_task.local_vision"}

    _open(entry, {"ai_instructions": "   "})
    assert entry.options == {"snapshot_width": 640}
    assert not visitor_ai_configured(entry)


@pytest.mark.parametrize("entity", ["ai_task.gone", "tts.piper", "conversation.assistant"])
def test_an_entity_that_is_no_ai_task_entity_is_refused(entity: str) -> None:
    entry = _entry()

    form = _open(entry, {"ai_task_entity": entity, "ai_instructions": "Who is it?"})

    assert form["errors"] == {"ai_task_entity": "ai_task_entity_missing"}
    assert entry.options == {}
    # What was typed stays in the form.
    suggested = {str(key): key.description["suggested_value"] for key in form["data_schema"].schema}
    assert suggested == {"ai_task_entity": entity, "ai_instructions": "Who is it?"}


def test_instructions_are_bounded() -> None:
    entry = _entry()

    form = _open(entry, {"ai_task_entity": "ai_task.cloud", "ai_instructions": "x" * 1001})
    assert form["errors"] == {"ai_instructions": "ai_instructions_too_long"}
    assert entry.options == {}

    _open(entry, {"ai_task_entity": "ai_task.cloud", "ai_instructions": "x" * 1000})
    assert ai_settings(entry) == ("ai_task.cloud", "x" * 1000)


@pytest.mark.parametrize("options", [{"ai_task_entity": ""}, {"ai_task_entity": "  "}, {"ai_task_entity": 7},
                                     {"ai_instructions": "only instructions"}])
def test_without_an_entity_the_description_is_off(options: dict[str, Any]) -> None:
    assert not visitor_ai_configured(_entry(options=options))
    assert not visitor_ai_configured(SimpleNamespace(options=None))


def test_only_choosing_or_clearing_the_entity_reloads_the_integration(monkeypatch: pytest.MonkeyPatch) -> None:
    """The description sensor exists only while an entity is chosen; the rest is read when used."""

    from custom_components.bticino_c300x import runtime_manager

    reloads: list[Any] = []

    async def reload(_hass: Any, updated: Any) -> None:
        reloads.append(dict(updated.options))

    async def no_reapply(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
    monkeypatch.setattr(runtime_manager, "_async_reapply_display_patch_for_home_page", no_reapply)
    entry = _entry()
    listener = _entry_update_listener(entry)  # type: ignore[arg-type]

    def save(**options: Any) -> None:
        entry.options = options
        asyncio.run(listener(None, entry))  # type: ignore[arg-type]

    save(ai_instructions="Who is it?")
    assert reloads == []
    save(ai_task_entity="ai_task.cloud", ai_instructions="Who is it?")
    assert len(reloads) == 1
    save(ai_task_entity="ai_task.local_vision", ai_instructions="Who is it?")
    save(ai_task_entity="ai_task.local_vision", ai_instructions="What do you see?")
    save(ai_task_entity="ai_task.local_vision")
    assert len(reloads) == 1
    save()
    assert len(reloads) == 2
    save(snapshot_width=640)
    assert len(reloads) == 3
