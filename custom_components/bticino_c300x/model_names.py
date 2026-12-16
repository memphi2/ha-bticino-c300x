"""The model a user reads in texts: a C300X keeps its texts, a C100X gets its own.

Texts name the model through the ``{model}`` placeholder. Forms whose wording
differs beyond the name have a C100X twin step with the ``_c100x`` suffix.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigFlowResult,
)

from .const import DEFAULT_NAME
from .display_support import entry_is_c100x, setup_is_c100x
from .factory_login import login_model

MODEL = "model"
C300X = "C300X"
C100X = "C100X"
# Before the device answered, a manual setup cannot know the model.
EITHER = "C300X/C100X"
C100X_DEFAULT_NAME = "BTicino C100X"
# The C100X activates its display pages by reboot: no Display patch, no reload.
# Its Alarmo page opens from an item of the station's main menu, not from a home page button.
C100X_STEPS = frozenset({
    "user_dashboard", "reconfigure_dashboard", "dashboard", "display", "init",
    "user_dashboard_alarm", "reconfigure_dashboard_alarm", "dashboard_alarm",
})


def setup_model(setup: Any, hint: str = "") -> str:
    """Model of setup data, else the discovery hint, else both names."""

    if setup_is_c100x(setup):
        return C100X
    return login_model(setup) or hint or EITHER


def entry_model(entry: Any) -> str:
    """Model of a config entry; an entry whose agent did not answer keeps the C300X text."""

    return C100X if entry_is_c100x(entry) else C300X


def model_placeholders(model: str, placeholders: Mapping[str, str] | None = None) -> dict[str, str]:
    """Placeholders with the model; a caller's own value wins."""

    return {MODEL: model, **(placeholders or {})}


def model_step_id(step_id: str | None, model: str) -> str | None:
    """The C100X twin of a step whose wording describes the C300X mechanism."""

    return f"{step_id}_c100x" if model == C100X and step_id in C100X_STEPS else step_id


class ModelTextFlow:
    """Give every form, menu and abort of a flow the model it is about."""

    def _text_model(self) -> str:
        raise NotImplementedError

    def async_show_form(self, *, step_id: str | None = None,
                        description_placeholders: Mapping[str, str] | None = None, **kwargs: Any) -> ConfigFlowResult:
        model = self._text_model()
        return cast(ConfigFlowResult, super().async_show_form(  # type: ignore[misc]
            step_id=model_step_id(step_id, model),
            description_placeholders=model_placeholders(model, description_placeholders), **kwargs,
        ))

    def async_show_menu(self, *, step_id: str | None = None,
                        description_placeholders: Mapping[str, str] | None = None, **kwargs: Any) -> ConfigFlowResult:
        model = self._text_model()
        return cast(ConfigFlowResult, super().async_show_menu(  # type: ignore[misc]
            step_id=model_step_id(step_id, model),
            description_placeholders=model_placeholders(model, description_placeholders), **kwargs,
        ))

    def async_abort(self, *, reason: str, description_placeholders: Mapping[str, str] | None = None,
                    **kwargs: Any) -> ConfigFlowResult:
        return cast(ConfigFlowResult, super().async_abort(  # type: ignore[misc]
            reason=reason,
            description_placeholders=model_placeholders(self._text_model(), description_placeholders), **kwargs,
        ))


class ModelTextConfigFlow(ModelTextFlow):
    """Setup names the device once it answered; reconfigure and reauth name the entry's."""

    _model_hint = ""
    _proposed_name: str | None = None

    def _text_model(self) -> str:
        source = getattr(self, "context", {}).get("source")
        # A setup that installs the agent for the entry at its address is about that entry's station.
        reinstall = getattr(self, "_setup_reinstall_entry", None)
        if reinstall is not None:
            entry = self.hass.config_entries.async_get_entry(reinstall)  # type: ignore[attr-defined]
            if entry is not None:
                return entry_model(entry)
        if source in (SOURCE_RECONFIGURE, SOURCE_REAUTH):
            try:
                getter = self._get_reauth_entry if source == SOURCE_REAUTH else self._get_reconfigure_entry
                return entry_model(getter())  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - a missing entry keeps the C300X text
                return C300X
        return setup_model(getattr(self, "_setup_agent_info", None), self._model_hint)

    def _propose_name(self, base: str) -> str:
        """A default name no entry of this domain carries yet: numbered from 2 on."""

        titles = {
            getattr(entry, "title", None)
            for entry in self._async_current_entries()  # type: ignore[attr-defined]
            if getattr(entry, "source", None) != SOURCE_IGNORE
        }
        name, number = base, 2
        while name in titles:
            name, number = f"{base} {number}", number + 1
        self._proposed_name = name
        return name

    def _discovery_name(self, name: str, model: str) -> str:
        """An announced default name gets the model's default name, numbered like a manual setup."""

        if name not in (DEFAULT_NAME, C100X_DEFAULT_NAME):
            return name
        return self._propose_name(C100X_DEFAULT_NAME if model == C100X else name)

    def async_create_entry(
        self, *, title: str | None = None, data: Mapping[str, Any], **kwargs: Any,
    ) -> ConfigFlowResult:
        # A kept default name becomes the model's default name, numbered past the existing entries.
        if title is not None and title in (DEFAULT_NAME, self._proposed_name):
            title = self._propose_name(C100X_DEFAULT_NAME if self._text_model() == C100X else DEFAULT_NAME)
        return cast(ConfigFlowResult, super().async_create_entry(  # type: ignore[misc]
            title=title, data=data, **kwargs,
        ))

    async def async_step_user_dashboard_c100x(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_user_dashboard(user_input))  # type: ignore[attr-defined]

    async def async_step_reconfigure_dashboard_c100x(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_reconfigure_dashboard(user_input))  # type: ignore[attr-defined]

    async def async_step_user_dashboard_alarm_c100x(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_user_dashboard_alarm(user_input))  # type: ignore[attr-defined]

    async def async_step_reconfigure_dashboard_alarm_c100x(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_reconfigure_dashboard_alarm(user_input))  # type: ignore[attr-defined]


class ModelTextOptionsFlow(ModelTextFlow):
    """Options name the model of their entry."""

    def _text_model(self) -> str:
        return entry_model(getattr(self, "_config_entry", None))

    async def async_step_init_c100x(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_init(user_input))  # type: ignore[attr-defined]

    async def async_step_display_c100x(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_display(user_input))  # type: ignore[attr-defined]

    async def async_step_dashboard_c100x(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_dashboard(user_input))  # type: ignore[attr-defined]

    async def async_step_dashboard_alarm_c100x(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_dashboard_alarm(user_input))  # type: ignore[attr-defined]
