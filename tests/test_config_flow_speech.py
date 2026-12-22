"""The speech and AI area of the settings: engine and language of spoken notifications."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import homeassistant.components
import pytest

from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DEVICE_UI_ENABLED,
    CONF_VIDEO_ENABLED,
)
from custom_components.bticino_c300x.entry_config import speech_settings
from custom_components.bticino_c300x.runtime_manager import _entry_update_listener
from tests.test_config_flow_helpers import _options_flow, _options_menu_of

# The languages as two engines name them: Piper with an underscore, the cloud with a hyphen.
ENGINE_LANGUAGES = {"tts.piper": ["de_DE", "en_US"], "tts.cloud": ["de-DE", "en-US"]}
ENTITIES = {*ENGINE_LANGUAGES, "ai_task.cloud", "stt.cloud"}


def use_tts_stand_in(monkeypatch: pytest.MonkeyPatch, generate: Callable[..., str] | None = None) -> None:
    """Home Assistant's text-to-speech as far as the integration uses it."""

    stand_in = tts_stand_in(generate)
    monkeypatch.setitem(sys.modules, "homeassistant.components.tts", stand_in)
    monkeypatch.setitem(sys.modules, "homeassistant.components.tts.helper", stand_in)
    # Once a test has imported the real component (the Assist satellite's do),
    # "from homeassistant.components import tts" finds it on the package first.
    monkeypatch.setattr(homeassistant.components, "tts", stand_in, raising=False)


def tts_stand_in(generate: Callable[..., str] | None = None) -> SimpleNamespace:

    def resolve(_hass: Any, engine: str | None) -> str | None:
        # Home Assistant's default engine is the cloud one where it is set up.
        return "tts.cloud" if engine is None else engine if engine in ENGINE_LANGUAGES else None

    def instance(_hass: Any, engine: str) -> SimpleNamespace:
        return SimpleNamespace(supported_languages=ENGINE_LANGUAGES[engine])

    return SimpleNamespace(generate_media_source_id=generate, async_resolve_engine=resolve,
                           get_engine_instance=instance)


@pytest.fixture(autouse=True)
def _tts(monkeypatch: pytest.MonkeyPatch) -> None:
    use_tts_stand_in(monkeypatch)


def _entry(
    *, announcements: bool = True, display: bool = True, options: dict[str, Any] | None = None
) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry-1",
        data={CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token",
              CONF_VIDEO_ENABLED: True, CONF_DEVICE_UI_ENABLED: display},
        options=dict(options or {}),
        runtime_data=SimpleNamespace(capabilities={"announcements": {"supported": announcements}}),
    )


def _open(entry: SimpleNamespace, user_input: dict[str, Any] | None = None) -> dict[str, Any]:
    flow = _options_flow(entry)
    return asyncio.run(_ready(flow).async_step_speech_ai(user_input))


def _ready(flow: Any) -> Any:
    flow.hass.states = SimpleNamespace(get=lambda entity_id: object() if entity_id in ENTITIES else None)
    flow.hass.config = SimpleNamespace(country="DE")
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]
    return flow


def _fields(form: dict[str, Any]) -> list[str]:
    return [str(key) for key in form["data_schema"].schema]


def test_the_area_is_always_offered_and_shows_speech_only_where_the_device_can_speak() -> None:
    for entry in (_entry(), _entry(announcements=False), _entry(display=False)):
        assert "speech_ai" in _options_menu_of(entry)
    assert "speech" not in _options_menu_of(_entry()) and "ai" not in _options_menu_of(_entry())
    ai = ["transcription", "visitor_description"]

    assert _fields(_open(_entry())) == ["announcements", *ai]
    # Quick replies use the speech settings also without the Home Assistant pages on the display.
    assert _fields(_open(_entry(display=False))) == ["announcements", *ai]
    assert _fields(_open(_entry(announcements=False))) == ai


def test_without_speech_saved_speech_settings_stay_and_the_ai_ones_are_saved() -> None:
    entry = _entry(announcements=False, options={"tts_engine": "tts.piper", "tts_language": "de_DE"})

    _open(entry, {"ai_task_entity": "ai_task.cloud"})

    assert entry.options == {"tts_engine": "tts.piper", "tts_language": "de_DE", "ai_task_entity": "ai_task.cloud"}


def test_one_submit_saves_the_speech_and_ai_settings_at_once() -> None:
    entry = _entry(options={"snapshot_width": 640})
    flow = _options_flow(entry)
    saved: list[dict[str, Any]] = []
    update = flow.hass.config_entries.async_update_entry

    def count(target: Any, **kwargs: Any) -> bool:
        saved.append(dict(kwargs["options"]))
        return update(target, **kwargs)

    flow.hass.config_entries.async_update_entry = count
    _ready(flow)

    result = asyncio.run(flow.async_step_speech_ai({
        "tts_engine": "tts.piper", "tts_language": "de", "ai_task_entity": "ai_task.cloud",
        "ai_instructions": "Who is it?", "stt_entity": "stt.cloud",
    }))

    assert (result["type"], result["step_id"]) == ("menu", "init")
    assert saved == [{
        "snapshot_width": 640, "tts_engine": "tts.piper", "tts_language": "de_DE",
        "ai_task_entity": "ai_task.cloud", "ai_instructions": "Who is it?", "stt_entity": "stt.cloud",
    }]
    # Saving the same values again writes nothing.
    asyncio.run(flow.async_step_speech_ai({
        "tts_engine": "tts.piper", "tts_language": "de_DE", "ai_task_entity": "ai_task.cloud",
        "ai_instructions": "Who is it?", "stt_entity": "stt.cloud",
    }))
    assert len(saved) == 1


def test_the_form_starts_from_the_saved_engine_and_language() -> None:
    form = _open(_entry(options={"tts_engine": "tts.piper", "tts_language": "de"}))

    assert form["step_id"] == "speech_ai" and form["errors"] == {}
    suggested = {str(key): key.description["suggested_value"] for section in form["data_schema"].schema.values()
                 for key in section.schema.schema}
    assert suggested == {"tts_engine": "tts.piper", "tts_language": "de",
                         "ai_task_entity": None, "ai_instructions": None, "stt_entity": None}


def test_saving_keeps_the_other_settings_and_empty_fields_clear_the_choice() -> None:
    entry = _entry(options={"snapshot_width": 640})

    result = _open(entry, {"tts_engine": "tts.piper", "tts_language": "de_DE"})
    assert (result["type"], result["step_id"]) == ("menu", "init")
    assert entry.options == {"snapshot_width": 640, "tts_engine": "tts.piper", "tts_language": "de_DE"}
    assert speech_settings(entry) == ("tts.piper", "de_DE")

    _open(entry, {})
    assert entry.options == {"snapshot_width": 640}
    assert speech_settings(entry) == (None, None)


@pytest.mark.parametrize(("engine", "saved"), [("tts.piper", "de_DE"), ("tts.cloud", "de-DE")])
def test_a_language_is_saved_as_the_engine_names_it(engine: str, saved: str) -> None:
    # Home Assistant's language picker offers de; the engines know only de_DE or de-DE.
    entry = _entry()

    _open(entry, {"tts_engine": engine, "tts_language": "de"})

    assert speech_settings(entry) == (engine, saved)


def test_a_language_without_an_engine_is_saved_as_the_default_engine_names_it() -> None:
    entry = _entry()

    _open(entry, {"tts_language": "de"})

    assert speech_settings(entry) == (None, "de-DE")


def test_a_language_the_engine_cannot_speak_is_refused() -> None:
    entry = _entry()

    form = _open(entry, {"tts_engine": "tts.piper", "tts_language": "fr"})

    assert form["errors"] == {"tts_language": "tts_language_unsupported"}
    assert entry.options == {}


def test_an_engine_that_does_not_exist_is_refused() -> None:
    entry = _entry()

    for engine in ("tts.gone", "media_player.kitchen"):
        form = _open(entry, {"tts_engine": engine})
        assert form["errors"] == {"tts_engine": "tts_engine_missing"}
    assert entry.options == {}


def test_changing_the_speech_settings_does_not_reload_the_integration(monkeypatch: Any) -> None:
    from custom_components.bticino_c300x import runtime_manager

    reloads: list[Any] = []

    async def reload(_hass: Any, updated: Any) -> None:
        reloads.append(updated)

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
    entry = _entry()
    listener = _entry_update_listener(entry)  # type: ignore[arg-type]

    entry.options = {"tts_engine": "tts.piper", "tts_language": "de"}
    asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    assert reloads == []
    entry.options = {**entry.options, "snapshot_width": 640}
    asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    assert reloads == [entry]


def test_display_settings_from_the_station_do_not_reload(monkeypatch: pytest.MonkeyPatch) -> None:
    """A reload would drop the display registration the station is using.

    The two settings are read with every page, so the display is only told to
    read again; that also covers a change made in the options form.
    """

    from custom_components.bticino_c300x import runtime_display, runtime_manager

    reloads: list[Any] = []
    told: list[Any] = []

    async def reload(_hass: Any, updated: Any) -> None:
        reloads.append(updated)

    async def tell(updated: Any, api: Any) -> None:
        told.append((updated, api))

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
    monkeypatch.setattr(runtime_display, "async_notify_display_configuration", tell)
    entry = _entry()
    entry.runtime_data = SimpleNamespace(api="api")
    listener = _entry_update_listener(entry)  # type: ignore[arg-type]

    entry.options = {**entry.options, "dashboard_navigation": "pager"}
    asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    entry.options = {**entry.options, "dashboard_prevent_return": False}
    asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    assert reloads == [] and told == [(entry, "api"), (entry, "api")]
    asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    assert len(told) == 2
    entry.options = {**entry.options, "snapshot_width": 640}
    asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    assert reloads == [entry] and len(told) == 2
