"""Speak a notification over the device speaker with Home Assistant's text-to-speech."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import language as language_util

from .const import DOMAIN
from .entity import entry_entity_unique_id, supports_capability
from .entry_config import speech_settings
from .entry_types import BticinoC300XConfigEntry
from .identity import station_id_known


@dataclass(frozen=True)
class Speech:
    """A message ready to be spoken: the speaker and the speech of the engine."""

    entity_id: str
    media_id: str


def engine_language(hass: HomeAssistant, engine: str | None, language: str) -> str | None:
    """The language as the engine names it, or None when it cannot speak it.

    A language picked in Home Assistant is often named differently by the
    engine, for example de for Piper's de_DE. Where the engine cannot be
    asked, the language stays as it is and the engine itself decides.
    """

    try:
        # Loaded only when used: text-to-speech is an optional part of Home Assistant.
        from homeassistant.components import tts  # noqa: PLC0415
        from homeassistant.components.tts.helper import (
            get_engine_instance,  # noqa: PLC0415
        )

        resolved = tts.async_resolve_engine(hass, engine)
        instance = get_engine_instance(hass, resolved) if resolved is not None else None
    except (ImportError, KeyError):
        return language
    supported = list(getattr(instance, "supported_languages", None) or [])
    if not supported or language in supported:
        return language
    found = language_util.matches(language, supported, hass.config.country)
    return found[0] if found else None


class SpeechUnavailableError(Exception):
    """Text-to-speech cannot say a message.

    ``language`` names a language the engine cannot speak; else the cause is
    the engine's own error.
    """

    def __init__(self, language: str | None = None) -> None:
        super().__init__(language)
        self.language = language


def speech_media_id(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, message: str, *,
    engine: str | None = None, language: str | None = None,
) -> str:
    """The media source of the spoken message.

    An engine named in the call speaks in the language of the call or its
    own; otherwise the engine and language of the settings are used, and
    without any, Home Assistant's default engine.
    """

    if engine is None:
        saved_engine, saved_language = speech_settings(entry)
        engine, language = saved_engine, language or saved_language
    if language is not None:
        spoken = engine_language(hass, engine, language)
        if spoken is None:
            raise SpeechUnavailableError(language)
        language = spoken
    try:
        # Loaded only when used: text-to-speech is an optional part of Home Assistant.
        from homeassistant.components import tts  # noqa: PLC0415

        return tts.generate_media_source_id(hass, message, engine=engine, language=language)
    except (HomeAssistantError, KeyError, ImportError) as err:
        raise SpeechUnavailableError from err


def prepare_speech(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, message: str, *,
    engine: str | None = None, language: str | None = None,
) -> Speech:
    """Check everything that can be checked before anything is shown or spoken.

    An engine named in the call speaks in the language of the call or its
    own; otherwise the engine and language of the settings are used, and
    without any, Home Assistant's default engine.
    """

    if not supports_capability(entry, "announcements"):
        raise ServiceValidationError(
            "The station does not report that it can speak: it has no announcement "
            "support, or its agent was not reachable when the integration started. "
            "Reload the integration once the agent is reachable."
        )
    entity_id = er.async_get(hass).async_get_entity_id(
        "media_player", DOMAIN, entry_entity_unique_id(entry, "speaker"),
    ) if station_id_known(entry) else None
    state = hass.states.get(entity_id) if entity_id is not None else None
    if entity_id is None or state is None:
        raise ServiceValidationError("The C300X speaker entity is missing or disabled")
    if state.state == STATE_UNAVAILABLE:
        raise ServiceValidationError("The C300X speaker is unavailable; nothing was shown or spoken")
    try:
        media_id = speech_media_id(hass, entry, message, engine=engine, language=language)
    except SpeechUnavailableError as err:
        if err.language is not None:
            raise ServiceValidationError(
                f"The text-to-speech engine cannot speak the language {err.language!r}; "
                "choose another under Speech and AI in the C300X settings or name it in language"
            ) from err
        raise ServiceValidationError(
            f"The text-to-speech engine cannot say the C300X notification ({err.__cause__}); "
            "choose an engine and language under Speech and AI in the C300X settings "
            "or name them in tts_engine and language"
        ) from err.__cause__
    return Speech(entity_id, media_id)


async def async_speak(hass: HomeAssistant, speech: Speech) -> None:
    """Play the speech on the speaker; it waits for a sound that is still playing."""

    await hass.services.async_call(
        "media_player", "play_media",
        {"entity_id": speech.entity_id, "media_content_id": speech.media_id,
         "media_content_type": "music", "announce": True},
        blocking=True,
    )
