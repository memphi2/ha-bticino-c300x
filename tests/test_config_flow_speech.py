"""The speech area of the settings: engine and language of spoken notifications."""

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
    flow.hass.states = SimpleNamespace(get=lambda entity_id: object() if entity_id in ENGINE_LANGUAGES else None)
    flow.hass.config = SimpleNamespace(country="DE")
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]
    return asyncio.run(flow.async_step_speech(user_input))


def test_the_area_is_offered_only_where_the_device_can_speak() -> None:
    assert "speech" in _options_menu_of(_entry())
    assert "speech" not in _options_menu_of(_entry(announcements=False))
    # Its settings are for spoken notifications, and the Notify action comes
    # with the Home Assistant pages on the display.
    assert "speech" not in _options_menu_of(_entry(display=False))


def test_the_form_starts_from_the_saved_engine_and_language() -> None:
    form = _open(_entry(options={"tts_engine": "tts.piper", "tts_language": "de"}))

    assert form["step_id"] == "speech" and form["errors"] == {}
    suggested = {str(key): key.description["suggested_value"] for key in form["data_schema"].schema}
    assert suggested == {"tts_engine": "tts.piper", "tts_language": "de"}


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

    async def no_reapply(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
    monkeypatch.setattr(runtime_manager, "_async_reapply_display_patch_for_home_page", no_reapply)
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

    from custom_components.bticino_c300x import runtime_manager

    reloads: list[Any] = []
    told: list[Any] = []

    async def reload(_hass: Any, updated: Any) -> None:
        reloads.append(updated)

    async def no_reapply(*_args: Any, **_kwargs: Any) -> None:
        reloads.append("reapply")

    async def tell(updated: Any, api: Any) -> None:
        told.append((updated, api))

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
    monkeypatch.setattr(runtime_manager, "_async_reapply_display_patch_for_home_page", no_reapply)
    monkeypatch.setattr(runtime_manager, "_async_notify_display_configuration", tell)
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
    assert reloads == ["reapply", entry] and len(told) == 2
