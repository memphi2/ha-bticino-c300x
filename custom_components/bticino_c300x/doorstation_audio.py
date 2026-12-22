"""Keep the agent's door level, fine adjustment and hum filter equal to the options."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from .api_errors import C300XAgentApiError
from .config_audio import (
    audio_fine_gain_db_or_default,
    door_audio_level_db_or_default,
    hum_filter_or_default,
    hum_notch,
)
from .const import (
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_DOOR_AUDIO_LEVEL_DB,
    CONF_HUM_FILTER,
    CONF_HUM_PROFILE,
    DEFAULT_AUDIO_FINE_GAIN_DB,
    DEFAULT_DOOR_AUDIO_LEVEL_DB,
    DEFAULT_HUM_FILTER,
    HUM_FILTER_LEARNED,
    HUM_FILTER_OFF,
    HUM_FILTER_STRONG,
    HUM_FILTERS,
)
from .entry_config import entry_config_value
from .setup_reads import DOORBELL_VIDEO_STATUS, async_setup_read
from .use_cases.common import ensure_current_runtime
from .value_parsing import optional_mapping

_LOGGER = logging.getLogger(__name__)

# What the agent's door sound is set to: door level, fine adjustment, the
# chip's hum filter and the learned notches (None: none).
type AudioLevel = tuple[int, int, str, dict[str, int] | None]


def door_audio_level_db(entry: Any) -> int:
    """Return the configured door level in dB (0 is stock)."""

    return door_audio_level_db_or_default(
        entry_config_value(entry, CONF_DOOR_AUDIO_LEVEL_DB, DEFAULT_DOOR_AUDIO_LEVEL_DB),
        DEFAULT_DOOR_AUDIO_LEVEL_DB,
    )


def audio_fine_gain_db(entry: Any) -> int:
    """Return the configured fine adjustment in dB."""

    return audio_fine_gain_db_or_default(
        entry_config_value(entry, CONF_AUDIO_FINE_GAIN_DB, DEFAULT_AUDIO_FINE_GAIN_DB),
        DEFAULT_AUDIO_FINE_GAIN_DB,
    )


def doorstation_hum_filter(entry: Any) -> str:
    """Return the configured hum filter: off, mild, strong or learned."""

    return hum_filter_or_default(entry_config_value(entry, CONF_HUM_FILTER, DEFAULT_HUM_FILTER), DEFAULT_HUM_FILTER)


def doorstation_hum_profile(entry: Any) -> dict[str, Any] | None:
    """Return the learned hum profile, None before one was learned."""

    profile = entry_config_value(entry, CONF_HUM_PROFILE)
    return dict(profile) if hum_notch(profile) is not None else None


def agent_audio_level(status: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the agent's `bridge.audio_level` object, empty when not reported."""

    if not isinstance(status, Mapping):
        return {}
    return dict(optional_mapping(optional_mapping(status.get("bridge")).get("audio_level")))


def agent_hum_filter_supported(status: Mapping[str, Any] | None) -> bool | None:
    """The one place that decides whether the station has the hum filter.

    Only the agent knows: it reports true on a Classe 300X with the sound chip
    and false elsewhere. None while it reported neither.
    """

    supported = agent_audio_level(status).get("hum_filter_supported")
    return supported if isinstance(supported, bool) else None


def agent_hum_notch_supported(status: Mapping[str, Any] | None) -> bool | None:
    """Whether the agent sets learned hum notches: it reports true on every model.

    None while it reported nothing.
    """

    supported = agent_audio_level(status).get("hum_notch_supported")
    return supported if isinstance(supported, bool) else None


def _learned_chip_filter(supported: bool | None) -> str:
    # The learned notches remove what is left on top of the chip's strong filter.
    return HUM_FILTER_STRONG if supported is True else HUM_FILTER_OFF


def _hum_learning_level(entry: Any, supported: bool | None) -> AudioLevel:
    # What Learned sets, without notches: what learning measures.
    return door_audio_level_db(entry), audio_fine_gain_db(entry), _learned_chip_filter(supported), None


def _desired(entry: Any, supported: bool | None) -> AudioLevel:
    hum = doorstation_hum_filter(entry)
    if hum == HUM_FILTER_LEARNED:
        door, fine, chip, _ = _hum_learning_level(entry, supported)
        return door, fine, chip, hum_notch(doorstation_hum_profile(entry))
    # A station without the filter gets off, never a choice it would refuse.
    chip = HUM_FILTER_OFF if supported is False else hum
    return door_audio_level_db(entry), audio_fine_gain_db(entry), chip, None


def _agent_matches(status: Mapping[str, Any] | None, desired: AudioLevel) -> bool:
    level = agent_audio_level(status)
    door, fine = level.get("door_level_db"), level.get("fine_gain_db")
    if type(door) is not int or type(fine) is not int or (door, fine) != desired[:2]:
        return False
    # An agent without the filter has nothing to compare it with.
    if level.get("hum_filter_supported") is True and level.get("hum_filter") != desired[2]:
        return False
    return hum_notch(level.get("hum_notch")) == desired[3]


def _note_hum_support(runtime: Any, status: Mapping[str, Any] | None) -> None:
    for name, supported in (
        ("doorstation_hum_filter_supported", agent_hum_filter_supported(status)),
        ("doorstation_hum_notch_supported", agent_hum_notch_supported(status)),
    ):
        if supported is not None:
            with suppress(AttributeError):
                setattr(runtime, name, supported)


async def _async_hum_support(entry: Any) -> tuple[bool | None, bool | None]:
    """Whether the agent reports the chip's hum filter and the learned notches.

    The answer the last level sync read counts; before one the status is read
    once, shared by the platforms while the entry sets up.
    """

    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return None, None
    known = (
        getattr(runtime, "doorstation_hum_filter_supported", None),
        getattr(runtime, "doorstation_hum_notch_supported", None),
    )
    if any(isinstance(supported, bool) for supported in known):
        return known
    status = None
    with suppress(Exception):
        status = await async_setup_read(entry, DOORBELL_VIDEO_STATUS, runtime.api.async_doorbell_video_status)
    _note_hum_support(runtime, status)
    return agent_hum_filter_supported(status), agent_hum_notch_supported(status)


async def async_hum_filter_choices(entry: Any) -> tuple[str, ...]:
    """The hum filters the options offer, none where the agent reports neither.

    All of them where the station has the chip's filter, else off and learned
    where the agent sets learned notches. An unreachable agent offers nothing,
    which leaves the saved choice.
    """

    chip, notch = await _async_hum_support(entry)
    if chip is True:
        return HUM_FILTERS
    if notch is True:
        return HUM_FILTER_OFF, HUM_FILTER_LEARNED
    return ()


async def async_hum_notch_offered(entry: Any) -> bool:
    """Whether the hum filter can be learned on this station."""

    return (await _async_hum_support(entry))[1] is True


async def async_set_hum_learning_level(entry: Any) -> None:
    """Set what learning measures with: what Learned sets, without notches."""

    chip, _ = await _async_hum_support(entry)
    await entry.runtime_data.api.async_set_doorstation_audio_level(*_hum_learning_level(entry, chip))


async def async_ensure_doorstation_audio_level(
    entry: Any,
    *,
    status: Mapping[str, Any] | None = None,
) -> None:
    """Send the door level, fine adjustment and hum filter when the agent has others.

    Best effort: a failed write must not block answering or starting the
    stream. The command that follows reaches the same agent and reports an
    unreachable agent or a rejected key itself, including the reauth flow.
    A failure is logged as a warning once per entry setup until a write or a
    matching agent level succeeds again; repeats go to the debug log.
    """

    runtime = entry.runtime_data
    ensure_current_runtime(entry, runtime)

    if status is None:
        with suppress(Exception):
            status = await runtime.api.async_doorbell_video_status()
        ensure_current_runtime(entry, runtime)

    _note_hum_support(runtime, status)
    desired = _desired(entry, agent_hum_filter_supported(status))
    if _agent_matches(status, desired):
        _set_failed(runtime, False)
        return
    try:
        await runtime.api.async_set_doorstation_audio_level(*desired)
    except C300XAgentApiError as err:
        log = _LOGGER.debug if _failed(runtime) else _LOGGER.warning
        log("Setting the C300X door audio level failed: %s", err)
        _set_failed(runtime, True)
    else:
        _set_failed(runtime, False)


async def async_sync_doorstation_audio_level(
    entry: Any, *, status: Mapping[str, Any] | None = None
) -> None:
    """Send the levels once the entry is set up, without a stream waiting.

    Saving the options reloads the entry, so this also carries a lowered door
    level to the station right away instead of at the next stream or answer.
    Never raises but for cancellation: it runs in the startup background sync.
    """

    try:
        await async_ensure_doorstation_audio_level(entry, status=status)
    except asyncio.CancelledError:
        raise
    except Exception as err:  # noqa: BLE001 - a reload or a failed status read ends it
        _LOGGER.debug("C300X door audio level was not sent after setup: %s", err)


def _failed(runtime: Any) -> bool:
    return getattr(runtime, "doorstation_audio_level_failed", False) is True


def _set_failed(runtime: Any, failed: bool) -> None:
    with suppress(AttributeError):
        runtime.doorstation_audio_level_failed = failed
