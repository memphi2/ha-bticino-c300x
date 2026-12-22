"""Concurrent options and recovery updates preserve current entry settings."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.helpers.typing import UNDEFINED

from custom_components.bticino_c300x import config_flow, config_flow_auth
from custom_components.bticino_c300x.camera_media.ha_compat import (
    HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO,
)
from custom_components.bticino_c300x.config_flow_entry_update import (
    LISTENER_IGNORED_DATA_KEYS,
    async_update_reconfigured_entry,
)
from custom_components.bticino_c300x.config_flow_features import (
    current_connection_options,
)
from custom_components.bticino_c300x.config_snapshots import CONF_SNAPSHOT_RETENTION
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DEVICE_UI_ENABLED,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_MAINTENANCE_TOKEN,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_ROTATE_SHARED_SECRET,
    CONF_VIDEO_ENABLED,
)


def entry_hass():
    entry = SimpleNamespace(
        data={CONF_AGENT_HOST: "a.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "old",
              CONF_MAINTENANCE_TOKEN: "", CONF_VIDEO_ENABLED: True},
        options={}, unique_id="devicea", entry_id="entry", title="Door", runtime_data=None,
        update_listeners=[],
    )

    def update(entry=entry, **kwargs):
        changed = False
        for key, value in kwargs.items():
            if value is not UNDEFINED and getattr(entry, key) != value:
                setattr(entry, key, dict(value) if key in {"data", "options"} else value)
                changed = True
        return changed

    hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_update_entry=Mock(side_effect=update), async_get_known_entry=lambda _: entry,
        async_entry_for_domain_unique_id=lambda *_: entry, async_schedule_reload=Mock(),
    ))
    return entry, hass


def flow_for(entry, hass, route):
    flow = config_flow.BticinoC300XOptionsFlow(entry) if route == "options" else config_flow.BticinoC300XConfigFlow()
    flow.hass = hass
    flow.context = {"source": "reconfigure", "entry_id": entry.entry_id}
    flow._async_in_progress = lambda **_: []
    return flow


async def reconfigure(flow, connection):
    return await flow.async_step_reconfigure({**connection, CONF_ROTATE_SHARED_SECRET: False})


def test_stale_feature_form_cannot_restore_old_endpoint_or_credentials(monkeypatch):
    entry, hass = entry_hass()
    first = flow_for(entry, hass, "options")
    second = flow_for(entry, hass, "reconfigure")
    read = AsyncMock(return_value=({"device_id": "device-a"}, {}))
    monkeypatch.setattr(config_flow_auth, "async_validate_connection", read)

    async def exercise():
        await first.async_step_features()
        await reconfigure(second, {**current_connection_options(entry), CONF_AGENT_HOST: "new.local", CONF_AGENT_TOKEN: "new-valid"})
        connection = current_connection_options(entry)
        entry.options["unrelated"] = "concurrent"
        calls = read.await_count
        await first.async_step_features({CONF_VIDEO_ENABLED: False})
        assert current_connection_options(entry) == connection
        assert entry.options["unrelated"] == "concurrent"
        assert entry.options[CONF_VIDEO_ENABLED] is False
        assert read.await_count == calls

    asyncio.run(exercise())


@pytest.mark.parametrize("listeners", [False, True])
@pytest.mark.parametrize("changed", [False, True])
def test_recovery_reload_is_listener_aware_and_atomic(monkeypatch, listeners, changed):
    entry, hass = entry_hass()
    entry.update_listeners = [object()] if listeners else []
    flow = flow_for(entry, hass, "reconfigure")
    update = hass.config_entries.async_update_entry.side_effect

    def settings():
        return {k: v for k, v in entry.data.items() if k not in LISTENER_IGNORED_DATA_KEYS}, dict(entry.options)

    def with_listener(*args, **kwargs):
        # Like the real listener: a change of only the marker keys reloads nothing.
        before = settings()
        did_change = update(*args, **kwargs)
        if listeners and settings() != before:
            hass.config_entries.async_schedule_reload(entry.entry_id)
            entry.update_listeners.clear()
        return did_change

    hass.config_entries.async_update_entry.side_effect = with_listener
    monkeypatch.setattr(config_flow_auth, "async_validate_connection", AsyncMock(return_value=({"device_id": "device-a"}, {})))
    connection = current_connection_options(entry)
    entry.data.update(connection)
    if changed:
        entry.options[CONF_AGENT_TOKEN] = "override"
        connection[CONF_AGENT_TOKEN] = "corrected"
    result = asyncio.run(reconfigure(flow, connection))
    assert not result.get("errors")
    # Reconfigure recovers authentication even with unchanged keys.
    hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)
    assert hass.config_entries.async_update_entry.call_count <= 1


@pytest.mark.parametrize("storage", ["data", "options"])
@pytest.mark.parametrize(
    "initial,current,submitted,expected",
    [
        pytest.param((True, False), (False, False), (True, True), (False, False), id="enable-audio-after-video-disabled"),
        pytest.param((True, False), (True, True), (False, False), (False, False), id="disable-video-after-audio-enabled"),
        pytest.param((False, False), (True, True), (False, False), (True, True), id="preserve-newer-media-enabled"),
        pytest.param((True, False), (True, True), (True, False), (True, True), id="preserve-newer-audio-enabled"),
        pytest.param((True, True), (False, False), (True, True), (False, False), id="preserve-newer-media-disabled"),
        pytest.param((True, True), (True, True), (True, False), (True, False), id="explicit-audio-disabled"),
        pytest.param((True, True), (True, True), (True, True), (True, True), id="normalize-raw-unsupported-audio"),
        pytest.param((False, True), (False, True), (False, True), (False, False), id="normalize-audio-without-video"),
    ],
)
def test_concurrent_media_edits_preserve_current_values_and_native_audio_dependencies(
    storage, initial, current, submitted, expected,
):
    entry, hass = entry_hass()
    entry.data.update({CONF_VIDEO_ENABLED: initial[0], CONF_NATIVE_TWO_WAY_AUDIO: initial[1]})
    flow = flow_for(entry, hass, "options")

    async def exercise():
        await flow.async_step_features()
        getattr(entry, storage).update({
            CONF_VIDEO_ENABLED: current[0], CONF_NATIVE_TWO_WAY_AUDIO: current[1],
            CONF_AGENT_HOST: "new.local", CONF_AGENT_TOKEN: "new-valid",
        })
        entry.options["unrelated"] = "concurrent"
        result = await flow.async_step_features({
            CONF_VIDEO_ENABLED: submitted[0], CONF_NATIVE_TWO_WAY_AUDIO: submitted[1],
            CONF_SNAPSHOT_RETENTION: 21,
        })
        assert result["type"] == "menu"
        assert entry.options[CONF_VIDEO_ENABLED] is expected[0]
        assert entry.options[CONF_NATIVE_TWO_WAY_AUDIO] is (
            expected[1] and HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO
        )
        assert entry.options[CONF_SNAPSHOT_RETENTION] == 21
        assert entry.options["unrelated"] == "concurrent"
        assert current_connection_options(entry)[CONF_AGENT_HOST] == "new.local"
        assert current_connection_options(entry)[CONF_AGENT_TOKEN] == "new-valid"
        hass.config_entries.async_update_entry.assert_called_once()
        hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)

    asyncio.run(exercise())


def test_unchanged_supported_media_form_remains_a_noop():
    entry, hass = entry_hass()
    enabled = HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO
    entry.data[CONF_NATIVE_TWO_WAY_AUDIO] = enabled
    entry.data["create_homeassistant_user"] = True
    flow = flow_for(entry, hass, "options")

    async def exercise():
        await flow.async_step_features()
        result = await flow.async_step_features({
            CONF_VIDEO_ENABLED: True, CONF_NATIVE_TWO_WAY_AUDIO: enabled,
        })
        assert result["type"] == "menu"
        hass.config_entries.async_update_entry.assert_not_called()
        hass.config_entries.async_schedule_reload.assert_not_called()

    asyncio.run(exercise())


def _listener_entry_hass():
    from custom_components.bticino_c300x.runtime_manager import _entry_update_listener

    entry = SimpleNamespace(
        entry_id="e1", runtime_data=None, update_listeners=[], options={},
        data={CONF_AGENT_HOST: "192.0.2.2", CONF_AGENT_PORT: 8080, CONF_DEVICE_UI_ENABLED: True},
    )
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_reload=AsyncMock(), async_schedule_reload=Mock()))
    listener = _entry_update_listener(entry)
    entry.update_listeners.append(listener)
    calls = []

    def update_and_abort(target, *, data_updates, options):
        old = (dict(target.data), dict(target.options))
        target.data, target.options = {**target.data, **data_updates}, dict(options)
        if (target.data, target.options) != old:
            calls.append(listener(hass, target))
        return {"type": "abort", "reason": "reconfigure_successful"}

    return entry, hass, SimpleNamespace(hass=hass, async_update_and_abort=update_and_abort), calls


@pytest.mark.parametrize("host", ["192.0.2.2", "192.0.2.3"])
def test_reconfigure_reloads_once_also_when_only_the_display_mark_changed(host):
    entry, hass, flow, calls = _listener_entry_hass()

    async def run():
        async_update_reconfigured_entry(
            flow, entry,
            {CONF_AGENT_HOST: host, CONF_AGENT_PORT: 8080, CONF_DEVICE_UI_ENABLED: True,
             CONF_DISPLAY_SETTING_PENDING: True},
            frozenset({CONF_AGENT_HOST, CONF_AGENT_PORT}), force_reload=True,
        )
        await asyncio.gather(*calls)

    asyncio.run(run())
    assert entry.data[CONF_DISPLAY_SETTING_PENDING] is True
    reloads = hass.config_entries.async_reload.await_count + hass.config_entries.async_schedule_reload.call_count
    assert reloads == 1


@pytest.mark.parametrize("key", sorted(LISTENER_IGNORED_DATA_KEYS))
def test_marker_keys_match_the_keys_the_update_listener_ignores(key):
    entry, hass, flow, calls = _listener_entry_hass()

    async def run():
        flow.async_update_and_abort(entry, data_updates={key: "changed"}, options={})
        await asyncio.gather(*calls)

    asyncio.run(run())
    assert len(calls) == 1
    hass.config_entries.async_reload.assert_not_awaited()


@pytest.mark.parametrize("key", ["station_model", "station_id", "outdoor_units"])
def test_what_the_station_reports_is_in_the_one_list_of_ignored_keys(key):
    """The listener and the flows read the same list, also for the station's own answers."""

    assert key in LISTENER_IGNORED_DATA_KEYS
    entry, hass, flow, calls = _listener_entry_hass()

    async def run():
        flow.async_update_and_abort(entry, data_updates={key: "changed"}, options={})
        await asyncio.gather(*calls)

    asyncio.run(run())
    hass.config_entries.async_reload.assert_not_awaited()
    hass.config_entries.async_schedule_reload.assert_not_called()


def test_reconfigure_clears_exactly_the_options_of_the_connection_it_writes():
    from custom_components.bticino_c300x.config_flow_features import (
        RECONFIGURED_OPTION_KEYS,
    )
    from custom_components.bticino_c300x.config_flow_input import _connection_input

    connection, errors = _connection_input(
        {CONF_AGENT_HOST: "192.0.2.2", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "t"}, include_rotate=True,
    )
    assert not errors
    assert set(connection) - {CONF_ROTATE_SHARED_SECRET} == RECONFIGURED_OPTION_KEYS
