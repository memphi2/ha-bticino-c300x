"""The station's audio codec in the settings: Speex or PCMU.

The form stages the codec. Done writes it without an immediate restart so
camera and video channel changes can take effect in the same restart.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import C300XAgentApiError
from .api_errors import C300XAgentApiAuthError, is_maintenance_busy
from .audio_codec_cache import CODECS, note_audio_codec_status
from .capabilities import entry_maintenance_action_is_advertised
from .config_flow_key_errors import async_rejected_key_errors
from .device_profile import entry_profile
from .entry_config import entry_video_enabled
from .install_pcmu import async_drop_install_pcmu
from .schema_compat import vol

AUDIO_CODEC = "audio_codec"
_NAMES = {"speex": "Speex", "pcmu": "PCMU"}


def audio_codec_offered(entry: Any) -> bool:
    """The station has the choice and its agent writes it."""

    return entry_profile(entry).has_codec_choice and entry_maintenance_action_is_advertised(
        entry, "audio_codec_apply",
    )


def _codec(value: Any) -> str | None:
    return value if value in CODECS else None


# The agent refuses the switch for the model it detected (its model check, or
# the codec switch on a C100X); nothing is written.
_BLOCKED = frozenset({
    (409, "device_model_incompatible"),
    (403, "audio_codec_apply_failed"),
    (403, "audio_codec_restore_failed"),
})
# The switch itself failed: before its first write (nothing changed), on the
# second file (the first gets its old content back), or when the read-back
# after both writes disagrees (the files may hold the new codec). The agent
# restarts the station in none of these cases.
_WRITE_FAILED = frozenset({(500, "audio_codec_apply_failed"), (500, "audio_codec_restore_failed")})


def _write_errors(err: C300XAgentApiError) -> dict[str, str]:
    """The form errors for a codec write the agent did not do."""

    answer = (getattr(err, "http_status", None), getattr(err, "agent_state", None))
    if is_maintenance_busy(err):
        # Another maintenance job runs; the agent took nothing.
        return {"base": "audio_codec_busy"}
    if answer in _BLOCKED:
        return {"base": "audio_codec_blocked"}
    if answer in _WRITE_FAILED:
        return {"base": "audio_codec_write_failed"}
    return {"base": "audio_codec_failed"}


def _schema(default: str | None) -> vol.Schema:
    key = vol.Required(AUDIO_CODEC) if default is None else vol.Required(AUDIO_CODEC, default=default)
    return vol.Schema({key: SelectSelector(SelectSelectorConfig(
        options=list(CODECS), translation_key=AUDIO_CODEC, mode=SelectSelectorMode.LIST,
    ))})


class AudioCodecOptionsStep:
    """The Audio menu and its audio codec area."""

    async def async_step_audio(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Group the audio settings and return here after saving one."""
        entry = self._config_entry
        menu = ["audio_levels"] if entry_video_enabled(entry) else []
        if audio_codec_offered(entry):
            menu.append(AUDIO_CODEC)
        if not menu:
            return cast(ConfigFlowResult, await self.async_step_init())
        self._return_step = "audio"
        return cast(ConfigFlowResult, self.async_show_menu(step_id="audio", menu_options=[*menu, "init"]))

    async def async_step_audio_codec(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the configured codec and stage the choice until Done."""
        entry = self._config_entry
        if not audio_codec_offered(entry):
            return cast(ConfigFlowResult, await self.async_step_audio())
        api = getattr(getattr(entry, "runtime_data", None), "api", None)
        problem = ""
        status: Mapping[str, Any] = {}
        try:
            if api is None:
                raise C300XAgentApiError("not connected")
            status = await api.async_audio_codec_status()
        except C300XAgentApiAuthError as err:
            problem = (await async_rejected_key_errors(self, api, err, "cannot_connect"))["base"]
        except C300XAgentApiError:
            problem = "cannot_connect"
        if not problem and status.get("supported") is not True:
            problem = "audio_codec_unsupported"
        running = _codec(status.get("running_state"))
        placeholders = {"running": _NAMES.get(running or "", "-")}
        if problem or api is None:
            # Nothing to change: the form only says why, and submitting it
            # goes back to the menu.
            if user_input is not None and not user_input:
                return cast(ConfigFlowResult, await self.async_step_audio())
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="audio_codec", data_schema=vol.Schema({}), errors={"base": problem},
                description_placeholders=placeholders,
            ))
        note_audio_codec_status(entry, status)
        configured = _codec(status.get("configured_state"))
        wanted = _codec((user_input or {}).get(AUDIO_CODEC))
        errors: dict[str, str] = {}
        if wanted is not None:
            if not self._applying_media:
                self._media_drafts[AUDIO_CODEC] = {AUDIO_CODEC: wanted}
                return cast(ConfigFlowResult, await self.async_step_audio())
            # The user's choice, also of the codec there already, wins over
            # the PCMU switch a new installation still owes: that one then
            # writes and restarts nothing.
            async_drop_install_pcmu(self.hass, entry)
            if wanted == configured and wanted != running:
                # The files hold it already; it runs only after a restart.
                self._codec_restart = self._media_restart = True
            elif wanted != configured:
                try:
                    if wanted == "pcmu":
                        result = await api.async_apply_audio_codec(reboot=False)
                    else:
                        result = await api.async_restore_audio_codec(reboot=False)
                except C300XAgentApiAuthError as err:
                    errors = await async_rejected_key_errors(self, api, err, "audio_codec_failed")
                except C300XAgentApiError as err:
                    errors = _write_errors(err)
                else:
                    note_audio_codec_status(entry, result)
                    if result.get("reboot_required") is True:
                        self._codec_restart = self._media_restart = True
            if not errors:
                return cast(ConfigFlowResult, await self.async_step_audio())
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="audio_codec", data_schema=_schema(wanted or self._media_drafts.get(AUDIO_CODEC, {}).get(AUDIO_CODEC) or configured or running), errors=errors,
            description_placeholders=placeholders,
        ))
