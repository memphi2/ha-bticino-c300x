"""Learn the hum of the door station's sound once, for the hum filter Learned.

The agent opens the door sound itself, measures the hum lines for a while
and ends the sound again. It measures on top of what Learned sets without
notches: the chip's strong filter where the station has it. A profile it
found becomes the entry's hum profile and the hum filter Learned; saving it
reloads the entry, whose start sends the new level. Without a profile the
configured level is sent again and the options stay as they are.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from contextlib import suppress
from time import monotonic
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from ..call_sync import entry_call_registry
from ..config_audio import hum_notch
from ..const import CONF_HUM_FILTER, CONF_HUM_PROFILE, HUM_FILTER_LEARNED
from ..doorstation_audio import (
    async_ensure_doorstation_audio_level,
    async_set_hum_learning_level,
)
from ..entry_locks import entry_lock
from ..exceptions import home_assistant_error
from .common import ensure_current_runtime, raise_agent_command_failed

_LOGGER = logging.getLogger(__name__)

HUM_LEARN_SECONDS = 20
HUM_LEARN_POLL_SECONDS = 1.0
# The measuring time plus the start and end of the door sound on the station.
HUM_LEARN_WAIT_SECONDS = 60.0
_PROFILE_FIELDS = ("step_mhz", "top_hz", "lines", "strongest_db", "reduction_db")


class HumLearningUseCase:
    """Learn the station's hum and make the hum filter Learned remove it."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        self._hass = hass
        self._entry = entry

    async def learn(self) -> None:
        """Measure the hum; store the profile and choose Learned, else raise why not."""

        lock = entry_lock(self._entry.entry_id, "hum_learning")
        if lock.locked():
            raise home_assistant_error("hum_learn_running")
        async with lock:
            registry = entry_call_registry(self._entry)
            if registry is not None and registry.current_call is not None:
                raise home_assistant_error("station_busy")
            runtime = self._entry.runtime_data
            try:
                result = await self._async_measure()
                if hum_notch(result) is None:
                    raise home_assistant_error("hum_learn_no_hum")
            except Exception:
                await self._async_restore_level()
                raise
            ensure_current_runtime(self._entry, runtime)
            self._hass.config_entries.async_update_entry(self._entry, options={
                **self._entry.options,
                CONF_HUM_PROFILE: {
                    **{key: result.get(key) for key in _PROFILE_FIELDS},
                    "learned_at": dt_util.utcnow().isoformat(),
                },
                CONF_HUM_FILTER: HUM_FILTER_LEARNED,
            })

    async def _async_measure(self) -> Mapping[str, Any]:
        entry = self._entry
        api = entry.runtime_data.api
        await raise_agent_command_failed(async_set_hum_learning_level(entry), entry=entry)
        await raise_agent_command_failed(api.async_learn_doorstation_hum(HUM_LEARN_SECONDS), entry=entry)
        deadline = monotonic() + HUM_LEARN_WAIT_SECONDS
        while monotonic() < deadline:
            await asyncio.sleep(HUM_LEARN_POLL_SECONDS)
            learning = await raise_agent_command_failed(api.async_doorstation_hum_learning(), entry=entry)
            state = learning.get("state")
            if state == "done":
                result = learning.get("result")
                return result if isinstance(result, Mapping) else {}
            if state != "running":
                _LOGGER.warning("Learning the C300X hum filter ended %s: %s", state, learning.get("error"))
                raise home_assistant_error("hum_learn_failed")
        _LOGGER.warning("Learning the C300X hum filter did not end within %.0f s", HUM_LEARN_WAIT_SECONDS)
        raise home_assistant_error("hum_learn_failed")

    async def _async_restore_level(self) -> None:
        # Best effort: the error that ended learning is what the press reports.
        with suppress(Exception):
            await async_ensure_doorstation_audio_level(self._entry)
