"""The speech and AI area of the settings.

Which text-to-speech engine the station speaks with, where the agent can play
sound; which AI Task entity describes a visitor image and what it is asked;
which speech-to-text entity transcribes recordings.

The values are read when they are used. Only choosing or clearing the AI Task
entity reloads the integration, as the description sensor comes and goes with it.
"""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector

from .capabilities import capability_is_supported
from .const import (
    AI_OPTION_KEYS,
    CONF_AI_INSTRUCTIONS,
    CONF_AI_TASK_ENTITY,
    CONF_STT_ENTITY,
    CONF_TTS_ENGINE,
    CONF_TTS_LANGUAGE,
    SPEECH_OPTION_KEYS,
)
from .entry_config import ai_settings, speech_settings, stt_entity
from .notify_speech import engine_language
from .panel_options import grouped, unpack
from .schema_compat import vol

MAX_INSTRUCTIONS = 1000


def speech_offered(entry: Any) -> bool:
    """Offer the speech fields where the agent can play sound.

    Spoken notifications and quick replies use them. Quick replies work
    without the Home Assistant pages on the display.
    """

    capabilities = getattr(getattr(entry, "runtime_data", None), "capabilities", {})
    return capability_is_supported(capabilities, "announcements")


def _suggested(key: str, value: str | None) -> vol.Optional:
    return vol.Optional(key, description={"suggested_value": value})


def _schema(values: dict[str, str | None], speech: bool) -> vol.Schema:
    fields: dict[Any, Any] = {}
    if speech:
        fields[_suggested(CONF_TTS_ENGINE, values[CONF_TTS_ENGINE])] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="tts"),
        )
        fields[_suggested(CONF_TTS_LANGUAGE, values[CONF_TTS_LANGUAGE])] = selector.LanguageSelector()
    fields[_suggested(CONF_AI_TASK_ENTITY, values[CONF_AI_TASK_ENTITY])] = selector.EntitySelector(
        selector.EntitySelectorConfig(domain="ai_task"),
    )
    fields[_suggested(CONF_AI_INSTRUCTIONS, values[CONF_AI_INSTRUCTIONS])] = selector.TextSelector(
        selector.TextSelectorConfig(multiline=True),
    )
    fields[_suggested(CONF_STT_ENTITY, values[CONF_STT_ENTITY])] = selector.EntitySelector(
        selector.EntitySelectorConfig(domain="stt"),
    )
    return vol.Schema(fields)


def _entity_missing(hass: Any, entity: str | None, domain: str) -> bool:
    return entity is not None and (not entity.startswith(f"{domain}.") or hass.states.get(entity) is None)


GROUPS = {
    "announcements": {CONF_TTS_ENGINE, CONF_TTS_LANGUAGE},
    "transcription": {CONF_STT_ENTITY},
    "visitor_description": {CONF_AI_TASK_ENTITY, CONF_AI_INSTRUCTIONS},
}


class SpeechAiOptionsStep:
    """The speech and AI area of the settings menu."""

    async def async_step_speech_ai(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose the speech engine and language, the AI Task entity, its instructions and speech-to-text."""

        entry = self._config_entry
        user_input = unpack(user_input, *GROUPS)
        speech = speech_offered(entry)
        engine, language = speech_settings(entry)
        entity, instructions = ai_settings(entry)
        values: dict[str, str | None] = {
            CONF_TTS_ENGINE: engine, CONF_TTS_LANGUAGE: language,
            CONF_AI_TASK_ENTITY: entity, CONF_AI_INSTRUCTIONS: instructions, CONF_STT_ENTITY: stt_entity(entry),
        }
        keys = (*(SPEECH_OPTION_KEYS if speech else ()), *AI_OPTION_KEYS)
        errors: dict[str, str] = {}
        if user_input is not None:
            for key in keys:
                values[key] = str(user_input.get(key) or "").strip() or None
            engine, language = values[CONF_TTS_ENGINE], values[CONF_TTS_LANGUAGE]
            instructions = values[CONF_AI_INSTRUCTIONS]
            spoken = None
            if speech and _entity_missing(self.hass, engine, "tts"):
                errors[CONF_TTS_ENGINE] = "tts_engine_missing"
            elif speech and language is not None and (spoken := engine_language(self.hass, engine, language)) is None:
                errors[CONF_TTS_LANGUAGE] = "tts_language_unsupported"
            elif _entity_missing(self.hass, values[CONF_AI_TASK_ENTITY], "ai_task"):
                errors[CONF_AI_TASK_ENTITY] = "ai_task_entity_missing"
            elif instructions is not None and len(instructions) > MAX_INSTRUCTIONS:
                errors[CONF_AI_INSTRUCTIONS] = "ai_instructions_too_long"
            elif _entity_missing(self.hass, values[CONF_STT_ENTITY], "stt"):
                errors[CONF_STT_ENTITY] = "stt_entity_missing"
            else:
                if spoken is not None:
                    # Saved as the engine names it.
                    values[CONF_TTS_LANGUAGE] = spoken
                options = {key: value for key, value in entry.options.items() if key not in keys}
                options.update({key: values[key] for key in keys if values[key] is not None})
                if options != dict(entry.options):
                    self.hass.config_entries.async_update_entry(entry, options=options)
                return cast(ConfigFlowResult, await self.async_step_init())
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="speech_ai", data_schema=grouped(_schema(values, speech), GROUPS, errors), errors=errors,
        ))
