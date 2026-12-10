"""The AI area of the settings: which entities describe a visitor image and transcribe recordings.

The values are read when they are used. Only choosing or clearing the AI Task
entity reloads the integration, as the description sensor comes and goes with it.
"""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector

from .const import (
    AI_OPTION_KEYS,
    CONF_AI_INSTRUCTIONS,
    CONF_AI_TASK_ENTITY,
    CONF_STT_ENTITY,
)
from .entry_config import ai_settings, stt_entity
from .schema_compat import vol

MAX_INSTRUCTIONS = 1000


def _schema(entity: str | None, instructions: str | None, stt: str | None) -> vol.Schema:
    return vol.Schema({
        vol.Optional(CONF_AI_TASK_ENTITY, description={"suggested_value": entity}): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="ai_task"),
        ),
        vol.Optional(CONF_AI_INSTRUCTIONS, description={"suggested_value": instructions}): selector.TextSelector(
            selector.TextSelectorConfig(multiline=True),
        ),
        vol.Optional(CONF_STT_ENTITY, description={"suggested_value": stt}): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="stt"),
        ),
    })


class AiOptionsStep:
    """The AI area of the settings menu."""

    async def async_step_ai(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose the AI Task entity, what it is asked, and the speech-to-text entity."""

        entry = self._config_entry
        entity, instructions = ai_settings(entry)
        stt = stt_entity(entry)
        errors: dict[str, str] = {}
        if user_input is not None:
            entity = str(user_input.get(CONF_AI_TASK_ENTITY) or "").strip() or None
            instructions = str(user_input.get(CONF_AI_INSTRUCTIONS) or "").strip() or None
            stt = str(user_input.get(CONF_STT_ENTITY) or "").strip() or None
            if entity is not None and (
                not entity.startswith("ai_task.") or self.hass.states.get(entity) is None
            ):
                errors[CONF_AI_TASK_ENTITY] = "ai_task_entity_missing"
            elif instructions is not None and len(instructions) > MAX_INSTRUCTIONS:
                errors[CONF_AI_INSTRUCTIONS] = "ai_instructions_too_long"
            elif stt is not None and (not stt.startswith("stt.") or self.hass.states.get(stt) is None):
                errors[CONF_STT_ENTITY] = "stt_entity_missing"
            else:
                options = {key: value for key, value in entry.options.items() if key not in AI_OPTION_KEYS}
                options.update({
                    key: value for key, value in zip(AI_OPTION_KEYS, (entity, instructions, stt), strict=True)
                    if value is not None
                })
                if options != dict(entry.options):
                    self.hass.config_entries.async_update_entry(entry, options=options)
                return cast(ConfigFlowResult, await self.async_step_init())
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="ai", data_schema=_schema(entity, instructions, stt), errors=errors,
        ))
