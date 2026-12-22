"""The speech and AI area of the settings: the entities that describe a visitor image and transcribe recordings.

The entry here cannot play sound, so the area shows only the AI fields.
"""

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
    stt_configured,
    stt_entity,
    visitor_ai_configured,
)
from custom_components.bticino_c300x.runtime_manager import _entry_update_listener
from tests.test_config_flow_helpers import _options_flow, _options_menu_of

ENTITIES = {"ai_task.local_vision", "ai_task.cloud", "tts.piper", "stt.faster_whisper", "stt.cloud"}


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
    return asyncio.run(flow.async_step_speech_ai(user_input))


def test_the_area_is_always_offered() -> None:
    assert "speech_ai" in _options_menu_of(_entry())
    assert "speech_ai" in _options_menu_of(_entry(display=False))


def test_the_form_starts_from_the_saved_entity_and_instructions() -> None:
    form = _open(_entry(options={
        "ai_task_entity": "ai_task.cloud", "ai_instructions": "Who is it?", "stt_entity": "stt.cloud",
    }))

    assert form["step_id"] == "speech_ai" and form["errors"] == {}
    suggested = {str(key): key.description["suggested_value"] for section in form["data_schema"].schema.values()
                 for key in section.schema.schema}
    assert suggested == {
        "ai_task_entity": "ai_task.cloud", "ai_instructions": "Who is it?", "stt_entity": "stt.cloud",
    }
    sections = form["data_schema"].schema
    entity, instructions = sections["visitor_description"].schema.schema.values()
    stt = sections["transcription"].schema.schema["stt_entity"]
    assert entity.config["domain"] == ["ai_task"]
    assert instructions.config["multiline"] is True
    assert stt.config["domain"] == ["stt"]
    assert form["data_schema"]({})["transcription"] == {"stt_entity": "stt.cloud"}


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
    suggested = {str(key): key.description["suggested_value"] for section in form["data_schema"].schema.values()
                 for key in section.schema.schema}
    assert suggested == {"ai_task_entity": entity, "ai_instructions": "Who is it?", "stt_entity": None}


def test_instructions_are_bounded() -> None:
    entry = _entry()

    form = _open(entry, {"ai_task_entity": "ai_task.cloud", "ai_instructions": "x" * 1001})
    assert form["errors"] == {"ai_instructions": "ai_instructions_too_long"}
    assert entry.options == {}

    _open(entry, {"ai_task_entity": "ai_task.cloud", "ai_instructions": "x" * 1000})
    assert ai_settings(entry) == ("ai_task.cloud", "x" * 1000)


def test_the_speech_to_text_entity_is_saved_and_cleared_beside_the_ai_task_settings() -> None:
    entry = _entry(options={"snapshot_width": 640, "ai_task_entity": "ai_task.cloud"})
    assert stt_entity(entry) is None and not stt_configured(entry)

    result = _open(entry, {"ai_task_entity": "ai_task.cloud", "stt_entity": " stt.faster_whisper "})
    assert (result["type"], result["step_id"]) == ("menu", "init")
    assert entry.options == {
        "snapshot_width": 640, "ai_task_entity": "ai_task.cloud", "stt_entity": "stt.faster_whisper",
    }
    assert stt_entity(entry) == "stt.faster_whisper" and stt_configured(entry)

    # Transcription alone, without a description.
    _open(entry, {"stt_entity": "stt.cloud"})
    assert entry.options == {"snapshot_width": 640, "stt_entity": "stt.cloud"}
    assert stt_configured(entry) and not visitor_ai_configured(entry)

    _open(entry, {})
    assert entry.options == {"snapshot_width": 640}
    assert not stt_configured(entry)


@pytest.mark.parametrize("entity", ["stt.gone", "tts.piper", "ai_task.cloud"])
def test_an_entity_that_is_no_speech_to_text_entity_is_refused(entity: str) -> None:
    entry = _entry()

    form = _open(entry, {"ai_task_entity": "ai_task.cloud", "stt_entity": entity})

    assert form["errors"] == {"stt_entity": "stt_entity_missing"}
    assert entry.options == {}
    suggested = {str(key): key.description["suggested_value"] for section in form["data_schema"].schema.values()
                 for key in section.schema.schema}
    assert suggested == {"ai_task_entity": "ai_task.cloud", "ai_instructions": None, "stt_entity": entity}


@pytest.mark.parametrize("options", [{"stt_entity": ""}, {"stt_entity": "  "}, {"stt_entity": 7}, {}])
def test_without_a_speech_to_text_entity_the_transcription_is_off(options: dict[str, Any]) -> None:
    assert not stt_configured(_entry(options=options))
    assert not stt_configured(SimpleNamespace(options=None))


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

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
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
    # The speech-to-text entity is read when a recording is transcribed.
    save(ai_task_entity="ai_task.local_vision", stt_entity="stt.cloud")
    save(ai_task_entity="ai_task.local_vision", stt_entity="stt.faster_whisper")
    save(ai_task_entity="ai_task.local_vision")
    assert len(reloads) == 1
    save()
    assert len(reloads) == 2
    save(snapshot_width=640)
    assert len(reloads) == 3


@pytest.mark.parametrize("name", ["strings.json", "translations/de.json", "translations/en.json",
                                  "translations/es.json", "translations/fr.json", "translations/it.json"])
def test_every_language_names_the_speech_to_text_entity_and_says_where_the_sound_goes(name: str) -> None:
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
    options = json.loads((root / name).read_text(encoding="utf-8"))["options"]
    step = options["step"]["speech_ai"]
    sections = step["sections"]
    assert list(sections) == ["announcements", "transcription", "visitor_description"]
    for group in sections.values():
        assert list(group["data_description"]) == list(group["data"])
        assert all(group["data"].values()) and all(group["data_description"].values())
    # The area says that the sound leaves Home Assistant only with an entity, possibly to a cloud.
    assert "cloud" in step["description"].lower() or "nube" in step["description"].lower()
    assert all(section["description"] for section in sections.values())
    assert options["error"]["stt_entity_missing"]
