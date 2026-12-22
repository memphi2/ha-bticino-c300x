"""The Learn hum filter button learns the station's hum once and chooses Learned."""

from __future__ import annotations

# ruff: noqa: E402
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiConnectionError,
    C300XStationBusyError,
)
from custom_components.bticino_c300x.button import async_setup_entry
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.const import CONF_HUM_FILTER, CONF_HUM_PROFILE
from custom_components.bticino_c300x.hum_learning_button import (
    C300XLearnHumFilterButton,
)
from custom_components.bticino_c300x.use_cases import hum_learning
from custom_components.bticino_c300x.use_cases.hum_learning import HumLearningUseCase
from tests.test_api import _FakeSession
from tests.test_button import _FakeEntry, _FakeHass, _FakeRuntimeData

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
RESULT = {"step_mhz": 50000, "top_hz": 1450, "lines": 18, "strongest_db": -31.5, "reduction_db": 14.2}
RUNNING = {"state": "running", "error": None, "seconds": 20, "result": None}


def _level(chip: bool) -> dict:
    return {"bridge": {"audio_level": {
        "door_level_db": 0, "fine_gain_db": 0, "hum_filter": "off", "hum_filter_supported": chip,
        "hum_notch": None, "hum_notch_supported": True,
    }}}


class _LearnApi:
    """The agent: learning answers the polls in turn and then repeats the last one."""

    def __init__(self, *, chip: bool = True, polls: list[dict] | None = None,
                 learn_error: Exception | None = None) -> None:
        self.status = _level(chip)
        self.polls = list(polls if polls is not None else [
            RUNNING, {"state": "done", "error": None, "seconds": 20, "result": RESULT},
        ])
        self.learn_error = learn_error
        self.level_calls: list[tuple] = []
        self.learn_calls: list[int] = []
        self.learning = asyncio.Event()
        self.poll_calls = 0

    async def async_doorbell_video_status(self) -> dict:
        return self.status

    async def async_set_doorstation_audio_level(self, door: int, fine: int, hum: str, notch: dict | None) -> dict:
        self.level_calls.append((door, fine, hum, notch))
        self.status["bridge"]["audio_level"].update({
            "door_level_db": door, "fine_gain_db": fine, "hum_filter": hum,
            "hum_notch": None if notch is None else {**notch, "notches": 29},
        })
        return {"ok": True}

    async def async_learn_doorstation_hum(self, seconds: int) -> dict:
        self.learn_calls.append(seconds)
        self.learning.set()
        if self.learn_error is not None:
            raise self.learn_error
        return {"ok": True, "hum_learning": RUNNING}

    async def async_doorstation_hum_learning(self) -> dict:
        self.poll_calls += 1
        return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]


class _ConfigEntries:
    def __init__(self) -> None:
        self.updates: list[dict] = []

    def async_update_entry(self, entry: Any, *, options: dict) -> bool:
        self.updates.append(options)
        entry.options = options
        return True


def _entry(api: _LearnApi, options: dict | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="hum-entry", data={}, options=dict(options or {}),
        runtime_data=SimpleNamespace(api=api, calls=C300XCallRegistry()),
    )


def _hass() -> SimpleNamespace:
    return SimpleNamespace(config_entries=_ConfigEntries())


def _learn(entry: SimpleNamespace) -> _ConfigEntries:
    hass = _hass()
    asyncio.run(HumLearningUseCase(hass, entry).learn())  # type: ignore[arg-type]
    return hass.config_entries


def _refused(entry: SimpleNamespace) -> tuple[str, _ConfigEntries]:
    hass = _hass()
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(HumLearningUseCase(hass, entry).learn())  # type: ignore[arg-type]
    return str(raised.value.translation_key), hass.config_entries


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hum_learning, "HUM_LEARN_POLL_SECONDS", 0)


@pytest.mark.parametrize(("chip", "measured_with"), [(True, "strong"), (False, "off")], ids=["c300x", "c100x"])
def test_a_learned_profile_is_stored_and_chooses_learned(chip: bool, measured_with: str) -> None:
    api = _LearnApi(chip=chip)
    entry = _entry(api, {CONF_HUM_FILTER: "mild", "door_audio_level_db": 6})

    config_entries = _learn(entry)

    # Measured on top of what Learned sets, without notches; the reload sends the new level.
    assert api.level_calls == [(6, 0, measured_with, None)]
    assert (api.learn_calls, api.poll_calls) == ([20], 2)
    [options] = config_entries.updates
    assert options[CONF_HUM_FILTER] == "learned"
    assert options["door_audio_level_db"] == 6
    profile = options[CONF_HUM_PROFILE]
    assert {key: profile[key] for key in RESULT} == RESULT
    assert profile["learned_at"].endswith("+00:00")


def test_no_hum_found_keeps_the_options_and_sends_the_configured_level_again() -> None:
    no_hum = {**RESULT, "step_mhz": None, "top_hz": None, "lines": 0}
    api = _LearnApi(polls=[{"state": "done", "error": None, "seconds": 20, "result": no_hum}])
    entry = _entry(api, {CONF_HUM_FILTER: "mild"})

    key, config_entries = _refused(entry)

    assert key == "hum_learn_no_hum"
    assert config_entries.updates == []
    assert api.level_calls == [(0, 0, "strong", None), (0, 0, "mild", None)]


def test_a_failed_learning_sends_the_configured_level_again() -> None:
    api = _LearnApi(polls=[{"state": "failed", "error": "no_audio", "seconds": 20, "result": None}])
    profile = {**RESULT, "learned_at": "2026-12-01T10:00:00+00:00"}
    entry = _entry(api, {CONF_HUM_FILTER: "learned", CONF_HUM_PROFILE: profile})

    key, config_entries = _refused(entry)

    assert key == "hum_learn_failed"
    assert config_entries.updates == []
    assert api.level_calls == [(0, 0, "strong", None), (0, 0, "strong", {"step_mhz": 50000, "top_hz": 1450})]


def test_learning_that_does_not_end_in_time_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hum_learning, "HUM_LEARN_WAIT_SECONDS", 0.05)
    api = _LearnApi(polls=[RUNNING])
    entry = _entry(api)

    key, config_entries = _refused(entry)

    assert key == "hum_learn_failed"
    assert config_entries.updates == []
    assert api.poll_calls >= 1
    assert api.level_calls == [(0, 0, "strong", None), (0, 0, "off", None)]


def test_a_call_on_the_station_refuses_learning_before_anything_is_sent() -> None:
    api = _LearnApi()
    entry = _entry(api)
    entry.runtime_data.calls.apply_event("doorbell_pressed", {"call_id": "0badc0de-6", "unit": "20", "attribution": "caller_frame"})

    key, _ = _refused(entry)

    assert key == "station_busy"
    assert (api.level_calls, api.learn_calls) == ([], [])


def test_the_agent_refusing_learning_reports_the_busy_station_and_sends_the_level_again() -> None:
    api = _LearnApi(learn_error=C300XStationBusyError("HTTP 409"))
    entry = _entry(api)

    key, _ = _refused(entry)

    assert key == "station_busy"
    assert api.level_calls == [(0, 0, "strong", None), (0, 0, "off", None)]


def test_a_second_press_while_learning_is_refused() -> None:
    api = _LearnApi(polls=[RUNNING])
    entry = _entry(api)
    hass = _hass()

    async def both() -> list[Any]:
        first = asyncio.ensure_future(HumLearningUseCase(hass, entry).learn())  # type: ignore[arg-type]
        await api.learning.wait()
        second = await asyncio.gather(
            HumLearningUseCase(hass, entry).learn(), return_exceptions=True,  # type: ignore[arg-type]
        )
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        return second

    [error] = asyncio.run(both())
    assert isinstance(error, HomeAssistantError) and error.translation_key == "hum_learn_running"


def test_the_client_starts_learning_and_reads_its_state() -> None:
    session = _FakeSession(json.dumps({"ok": True, "hum_learning": RUNNING}))
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    asyncio.run(api.async_learn_doorstation_hum(20))
    assert session.requests[0]["args"] == (
        "POST", "http://agent.local:8080/api/v1/video/doorbell/audio/actions/learn-hum",
    )
    assert session.requests[0]["kwargs"]["json"] == {"seconds": 20}

    learning = {"state": "done", "error": None, "seconds": 20, "result": RESULT}
    session = _FakeSession(json.dumps({"ok": True, "hum_learning": learning}))
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_doorstation_hum_learning()) == learning
    assert session.requests[0]["args"] == (
        "GET", "http://agent.local:8080/api/v1/video/doorbell/audio/hum-learning",
    )


def test_the_agent_refusing_learning_is_a_busy_station() -> None:
    api = C300XAgentApi(_FakeSession("{}"), "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    path = "/api/v1/video/doorbell/audio/actions/learn-hum"

    with pytest.raises(C300XStationBusyError):
        api._raise_for_agent_status(409, '{"ok":false,"error":"hum_learn_busy"}', path)
    with pytest.raises(C300XAgentApiConnectionError) as raised:
        api._raise_for_agent_status(409, '{"ok":false,"error":"other"}', path)
    assert not isinstance(raised.value, C300XStationBusyError)


async def _resolved(value: Any) -> Any:
    return value


def _buttons(status: dict) -> list[C300XLearnHumFilterButton]:
    api = SimpleNamespace(async_doorbell_video_status=lambda: _resolved(status))
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))  # type: ignore[arg-type]
    added: list[Any] = []
    asyncio.run(async_setup_entry(_FakeHass(), entry, added.extend))  # type: ignore[arg-type]
    return [entity for entity in added if isinstance(entity, C300XLearnHumFilterButton)]


def test_the_button_is_created_only_where_the_agent_sets_learned_notches() -> None:
    [button] = _buttons(_level(False))
    assert button.unique_id == "c300x-0123456789ab_learn_hum_filter"
    assert button.entity_category is EntityCategory.CONFIG
    assert button.translation_key == "learn_hum_filter"

    unsupported = _level(True)
    unsupported["bridge"]["audio_level"]["hum_notch_supported"] = False
    assert _buttons(unsupported) == []
    assert _buttons({"bridge": {}}) == []


def test_a_press_holds_no_other_button_of_the_station() -> None:
    [button] = _buttons(_level(True))

    async def run() -> str:
        button.parallel_updates = asyncio.Semaphore(1)
        await button.parallel_updates.acquire()

        async def press() -> str:
            return "learned"

        return await asyncio.wait_for(button.async_request_call(press()), 1)

    assert asyncio.run(run()) == "learned"


def test_the_press_runs_the_learning(monkeypatch: pytest.MonkeyPatch) -> None:
    [button] = _buttons(_level(True))
    button.hass = SimpleNamespace()
    learned: list[Any] = []

    async def learn(self: HumLearningUseCase) -> None:
        learned.append(self._entry)

    monkeypatch.setattr(HumLearningUseCase, "learn", learn)
    asyncio.run(button.async_press())
    assert learned == [button._entry]


def test_name_icon_and_errors_exist_in_every_language() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons["entity"]["button"]["learn_hum_filter"]["default"] == "mdi:waveform"
    for path in (COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        name = texts["entity"]["button"]["learn_hum_filter"]["name"]
        # The hum filter's help names the button that learns it.
        assert name in texts["options"]["step"]["audio_levels"]["data_description"]["hum_filter"], path.name
        for key in ("hum_learn_running", "hum_learn_no_hum", "hum_learn_failed", "station_busy"):
            assert texts["exceptions"][key]["message"], (path.name, key)
