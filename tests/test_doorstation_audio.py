from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from custom_components.bticino_c300x import runtime_device_user, runtime_manager
from custom_components.bticino_c300x.api_errors import C300XAgentApiError
from custom_components.bticino_c300x.const import (
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_DOOR_AUDIO_LEVEL_DB,
    CONF_HUM_FILTER,
    CONF_HUM_PROFILE,
    RETIRED_AUDIO_OPTION_KEYS,
)
from custom_components.bticino_c300x.doorstation_audio import (
    agent_audio_level,
    async_ensure_doorstation_audio_level,
    async_hum_filter_choices,
    async_hum_notch_offered,
    async_sync_doorstation_audio_level,
    audio_fine_gain_db,
    door_audio_level_db,
    doorstation_hum_filter,
)


class _FakeApi:
    def __init__(self, status: dict | None = None, *, fail: bool = False) -> None:
        self.status = status
        self.fail = fail
        self.status_calls = 0
        self.level_calls: list[tuple[int, int, str, dict | None]] = []

    async def async_doorbell_video_status(self) -> dict:
        self.status_calls += 1
        return self.status or {"bridge": {}}

    async def async_set_doorstation_audio_level(
        self, door_level_db: int, fine_gain_db: int, hum_filter: str, hum_notch: dict | None,
    ) -> dict:
        self.level_calls.append((door_level_db, fine_gain_db, hum_filter, hum_notch))
        if self.fail:
            raise C300XAgentApiError("HTTP 400")
        return {"ok": True}


def _entry(options: dict | None = None, *, status: dict | None = None, fail: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        data={},
        options=dict(options or {}),
        runtime_data=SimpleNamespace(api=_FakeApi(status, fail=fail)),
    )


def _status(door: object, fine: object) -> dict:
    return {"bridge": {"audio_level": {"door_level_db": door, "fine_gain_db": fine}}}


def test_defaults_are_door_level_stock_and_no_fine_adjustment() -> None:
    entry = _entry()

    assert door_audio_level_db(entry) == 0
    assert audio_fine_gain_db(entry) == 0


def test_an_entry_with_the_retired_keys_reads_the_defaults() -> None:
    entry = _entry(dict.fromkeys(RETIRED_AUDIO_OPTION_KEYS, 15.5))

    assert (door_audio_level_db(entry), audio_fine_gain_db(entry)) == (0, 0)
    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_status(6, 0)))
    assert entry.runtime_data.api.level_calls == [(0, 0, "off", None)]


def test_invalid_stored_values_fall_back_to_the_defaults() -> None:
    entry = _entry({CONF_DOOR_AUDIO_LEVEL_DB: 5, CONF_AUDIO_FINE_GAIN_DB: "loud"})

    assert (door_audio_level_db(entry), audio_fine_gain_db(entry)) == (0, 0)


def test_sends_the_configured_levels_when_the_agent_has_others() -> None:
    entry = _entry({CONF_DOOR_AUDIO_LEVEL_DB: 12, CONF_AUDIO_FINE_GAIN_DB: -3}, status=_status(6, 0))

    asyncio.run(async_ensure_doorstation_audio_level(entry))

    assert entry.runtime_data.api.status_calls == 1
    assert entry.runtime_data.api.level_calls == [(12, -3, "off", None)]


def test_skips_matching_agent_levels() -> None:
    entry = _entry({CONF_DOOR_AUDIO_LEVEL_DB: 0, CONF_AUDIO_FINE_GAIN_DB: 4})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_status(0, 4)))

    assert entry.runtime_data.api.status_calls == 0
    assert entry.runtime_data.api.level_calls == []


def test_sends_when_the_agent_reports_no_level() -> None:
    for status in ({"bridge": {}}, {"bridge": {"audio_level": None}}, _status(6.0, 0), None):
        entry = _entry()
        asyncio.run(async_ensure_doorstation_audio_level(entry, status=status))
        assert entry.runtime_data.api.level_calls == [(0, 0, "off", None)]


def test_a_rejected_write_does_not_block_the_stream() -> None:
    entry = _entry(status=_status(6, 0), fail=True)

    asyncio.run(async_ensure_doorstation_audio_level(entry))

    assert entry.runtime_data.api.level_calls == [(0, 0, "off", None)]


def test_agent_audio_level_reads_only_the_bridge_object() -> None:
    assert agent_audio_level(None) == {}
    assert agent_audio_level({"bridge": "x"}) == {}
    assert agent_audio_level(_status(3, 1)) == {"door_level_db": 3, "fine_gain_db": 1}


def test_a_failing_write_warns_once_until_one_succeeds(caplog) -> None:
    entry = _entry({CONF_DOOR_AUDIO_LEVEL_DB: 9}, status=_status(0, 0), fail=True)

    def warnings() -> int:
        return sum(record.levelno == logging.WARNING for record in caplog.records)

    with caplog.at_level(logging.DEBUG):
        for _ in range(3):
            asyncio.run(async_ensure_doorstation_audio_level(entry))
        assert warnings() == 1
        entry.runtime_data.api.fail = False
        asyncio.run(async_ensure_doorstation_audio_level(entry))
        entry.runtime_data.api.fail = True
        asyncio.run(async_ensure_doorstation_audio_level(entry))

    assert warnings() == 2
    assert len(entry.runtime_data.api.level_calls) == 5


def test_the_sync_after_setup_sends_a_lowered_level() -> None:
    entry = _entry({CONF_DOOR_AUDIO_LEVEL_DB: 0}, status=_status(12, 0))

    asyncio.run(async_sync_doorstation_audio_level(entry))

    assert entry.runtime_data.api.level_calls == [(0, 0, "off", None)]


@pytest.mark.parametrize("error", [C300XAgentApiError("offline"), RuntimeError("closed")])
def test_the_sync_after_setup_never_raises(error: Exception) -> None:
    entry = _entry(status=_status(12, 0))

    async def fail(*_args: object) -> None:
        raise error

    entry.runtime_data.api.async_set_doorstation_audio_level = fail
    asyncio.run(async_sync_doorstation_audio_level(entry))

    async def cancelled(*_args: object) -> None:
        raise asyncio.CancelledError

    entry.runtime_data.api.async_set_doorstation_audio_level = cancelled
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(async_sync_doorstation_audio_level(entry))


def test_the_startup_sync_sends_the_levels_before_the_later_steps(monkeypatch) -> None:
    """Setup and every options save (which reloads the entry) reach the agent."""

    entry = _entry({CONF_DOOR_AUDIO_LEVEL_DB: 0}, status=_status(9, 0))
    entry.runtime_data.resources = SimpleNamespace(closed=False)
    manager = runtime_manager.C300XRuntimeManager(SimpleNamespace(), entry)
    manager.api = entry.runtime_data.api

    async def no_display(*_args: object, **_kwargs: object) -> None:
        return None

    async def later_step_fails(*_args: object) -> None:
        raise RuntimeError("device user")

    monkeypatch.setattr(manager, "_async_refresh_display_registration", no_display)
    monkeypatch.setattr(runtime_device_user, "async_sync_device_user", later_step_fails)

    with pytest.raises(RuntimeError, match="device user"):
        asyncio.run(manager.async_sync_device_state())

    assert entry.runtime_data.api.level_calls == [(0, 0, "off", None)]


def test_saving_only_a_new_door_level_reloads_the_entry(monkeypatch) -> None:
    """The reload is what runs the startup sync after an options save."""

    entry = _entry({CONF_DOOR_AUDIO_LEVEL_DB: 9})
    reloads: list[object] = []

    async def reload(_hass: object, updated: object) -> None:
        reloads.append(updated)

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
    listener = runtime_manager._entry_update_listener(entry)
    entry.options = {CONF_DOOR_AUDIO_LEVEL_DB: 0}
    asyncio.run(listener(None, entry))

    assert reloads == [entry]


def _hum_status(hum: object, supported: object, door: int = 0, fine: int = 0) -> dict:
    status = _status(door, fine)
    status["bridge"]["audio_level"].update({"hum_filter": hum, "hum_filter_supported": supported})
    return status


def test_the_hum_filter_defaults_to_off_and_ignores_unknown_values() -> None:
    assert doorstation_hum_filter(_entry()) == "off"
    assert doorstation_hum_filter(_entry({CONF_HUM_FILTER: "strong"})) == "strong"
    assert doorstation_hum_filter(_entry({CONF_HUM_FILTER: "loud"})) == "off"


def test_sends_the_hum_filter_when_only_it_differs_on_the_agent() -> None:
    entry = _entry({CONF_HUM_FILTER: "mild"}, status=_hum_status("off", True))

    asyncio.run(async_ensure_doorstation_audio_level(entry))

    assert entry.runtime_data.api.level_calls == [(0, 0, "mild", None)]
    assert entry.runtime_data.doorstation_hum_filter_supported is True


def test_skips_a_matching_hum_filter() -> None:
    entry = _entry({CONF_HUM_FILTER: "strong"})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_hum_status("strong", True)))

    assert entry.runtime_data.api.level_calls == []


def test_a_station_without_the_filter_gets_off_and_is_not_rewritten() -> None:
    entry = _entry({CONF_HUM_FILTER: "strong"})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_hum_status("off", False)))
    assert entry.runtime_data.api.level_calls == []
    assert entry.runtime_data.doorstation_hum_filter_supported is False

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_hum_status("off", False, door=6)))
    assert entry.runtime_data.api.level_calls == [(0, 0, "off", None)]


def test_an_agent_that_reports_no_hum_filter_is_not_rewritten_for_it() -> None:
    entry = _entry({CONF_HUM_FILTER: "mild"})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_status(0, 0)))
    assert entry.runtime_data.api.level_calls == []

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_status(3, 0)))
    assert entry.runtime_data.api.level_calls == [(0, 0, "mild", None)]


def _notch_status(hum: object, chip: object, notch: object, door: int = 0) -> dict:
    status = _hum_status(hum, chip, door)
    status["bridge"]["audio_level"].update({"hum_notch": notch, "hum_notch_supported": True})
    return status


PROFILE = {"step_mhz": 50000, "top_hz": 1450, "lines": 18, "strongest_db": -31.5, "reduction_db": 14.2,
           "learned_at": "2026-12-19T10:00:00+00:00"}
NOTCH = {"step_mhz": 50000, "top_hz": 1450}


def test_learned_sets_strong_and_the_profile_notches_where_the_station_has_the_chip_filter() -> None:
    entry = _entry({CONF_HUM_FILTER: "learned", CONF_HUM_PROFILE: PROFILE})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_notch_status("off", True, None)))

    assert entry.runtime_data.api.level_calls == [(0, 0, "strong", NOTCH)]
    assert entry.runtime_data.doorstation_hum_notch_supported is True


def test_learned_sets_only_the_notches_where_the_station_has_no_chip_filter() -> None:
    entry = _entry({CONF_HUM_FILTER: "learned", CONF_HUM_PROFILE: PROFILE})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_notch_status("off", False, None)))

    assert entry.runtime_data.api.level_calls == [(0, 0, "off", NOTCH)]


def test_learned_without_a_profile_sends_no_notches() -> None:
    entry = _entry({CONF_HUM_FILTER: "learned"})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_notch_status("off", True, {**NOTCH, "notches": 29})))

    assert entry.runtime_data.api.level_calls == [(0, 0, "strong", None)]


@pytest.mark.parametrize("hum", ["off", "mild", "strong"])
def test_the_other_filters_clear_the_notches(hum: str) -> None:
    entry = _entry({CONF_HUM_FILTER: hum, CONF_HUM_PROFILE: PROFILE})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_notch_status(hum, True, {**NOTCH, "notches": 29})))

    assert entry.runtime_data.api.level_calls == [(0, 0, hum, None)]


def test_skips_matching_notches_and_sends_other_ones() -> None:
    entry = _entry({CONF_HUM_FILTER: "learned", CONF_HUM_PROFILE: PROFILE})

    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_notch_status("strong", True, {**NOTCH, "notches": 29})))
    assert entry.runtime_data.api.level_calls == []

    other = {"step_mhz": 49980, "top_hz": 1450, "notches": 29}
    asyncio.run(async_ensure_doorstation_audio_level(entry, status=_notch_status("strong", True, other)))
    assert entry.runtime_data.api.level_calls == [(0, 0, "strong", NOTCH)]


def test_a_stored_profile_without_valid_notches_counts_as_none() -> None:
    for profile in ({**PROFILE, "step_mhz": None}, {**PROFILE, "top_hz": 0}, "x"):
        entry = _entry({CONF_HUM_FILTER: "learned", CONF_HUM_PROFILE: profile})
        asyncio.run(async_ensure_doorstation_audio_level(entry, status=_notch_status("strong", True, None)))
        assert entry.runtime_data.api.level_calls == []


ALL = ("off", "mild", "strong", "learned")


@pytest.mark.parametrize(("known", "status", "choices", "reads"), [
    ((True, True), None, ALL, 0),
    ((False, True), None, ("off", "learned"), 0),
    ((False, False), _hum_status("off", True), (), 0),
    ((None, None), _notch_status("off", True, None), ALL, 1),
    ((None, None), _notch_status("off", False, None), ("off", "learned"), 1),
    ((None, None), _hum_status("off", False), (), 1),
    ((None, None), _status(0, 0), (), 1),
], ids=["synced-c300x", "synced-c100x", "synced-none", "read-c300x", "read-c100x", "read-none", "old-agent"])
def test_the_options_offer_the_hum_filters_the_agent_reports(known, status, choices, reads) -> None:
    entry = _entry(status=status)
    entry.runtime_data.doorstation_hum_filter_supported, entry.runtime_data.doorstation_hum_notch_supported = known

    assert asyncio.run(async_hum_filter_choices(entry)) == choices
    assert entry.runtime_data.api.status_calls == reads
    assert asyncio.run(async_hum_notch_offered(entry)) is ("learned" in choices)


def test_an_unreachable_agent_offers_no_hum_filter() -> None:
    entry = _entry()

    async def offline() -> dict:
        raise C300XAgentApiError("offline")

    entry.runtime_data.api.async_doorbell_video_status = offline
    assert asyncio.run(async_hum_filter_choices(entry)) == ()
    assert asyncio.run(async_hum_notch_offered(entry)) is False
    assert getattr(entry.runtime_data, "doorstation_hum_filter_supported", None) is None
    assert getattr(entry.runtime_data, "doorstation_hum_notch_supported", None) is None


def test_the_platforms_share_one_status_read_while_the_entry_sets_up() -> None:
    from custom_components.bticino_c300x.setup_reads import SetupReads

    entry = _entry(status=_notch_status("off", True, None))
    entry.runtime_data.setup_reads = SetupReads()

    async def both() -> tuple:
        return await asyncio.gather(async_hum_notch_offered(entry), async_hum_notch_offered(entry))

    assert asyncio.run(both()) == [True, True]
    assert entry.runtime_data.api.status_calls == 1
