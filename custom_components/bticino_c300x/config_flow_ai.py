"""The AI area of the settings: which AI Task entity describes a visitor image.

The values are read when an image is described. Only choosing or clearing the
entity reloads the integration, as the description sensor comes and goes with it.
"""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector

from .const import AI_OPTION_KEYS, CONF_AI_INSTRUCTIONS, CONF_AI_TASK_ENTITY
from .entry_config import ai_settings
from .schema_compat import vol

MAX_INSTRUCTIONS = 1000


def _schema(entity: str | None, instructions: str | None) -> vol.Schema:
    return vol.Schema({
        vol.Optional(CONF_AI_TASK_ENTITY, description={"suggested_value": entity}): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="ai_task"),
        ),
        vol.Optional(CONF_AI_INSTRUCTIONS, description={"suggested_value": instructions}): selector.TextSelector(
            selector.TextSelectorConfig(multiline=True),
        ),
    })


class AiOptionsStep:
    """The AI area of the settings menu."""

    async def async_step_ai(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose the AI Task entity and what it is asked."""

        entry = self._config_entry
        entity, instructions = ai_settings(entry)
        errors: dict[str, str] = {}
        if user_input is not None:
            entity = str(user_input.get(CONF_AI_TASK_ENTITY) or "").strip() or None
            instructions = str(user_input.get(CONF_AI_INSTRUCTIONS) or "").strip() or None
            if entity is not None and (
                not entity.startswith("ai_task.") or self.hass.states.get(entity) is None
            ):
                errors[CONF_AI_TASK_ENTITY] = "ai_task_entity_missing"
            elif instructions is not None and len(instructions) > MAX_INSTRUCTIONS:
                errors[CONF_AI_INSTRUCTIONS] = "ai_instructions_too_long"
            else:
                options = {key: value for key, value in entry.options.items() if key not in AI_OPTION_KEYS}
                options.update({
                    key: value for key, value in zip(AI_OPTION_KEYS, (entity, instructions), strict=True)
                    if value is not None
                })
                if options != dict(entry.options):
                    self.hass.config_entries.async_update_entry(entry, options=options)
                return cast(ConfigFlowResult, await self.async_step_init())
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="ai", data_schema=_schema(entity, instructions), errors=errors,
        ))
