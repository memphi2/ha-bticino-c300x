"""Wi-Fi sensors, the power save switch and their agent contract."""

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from test_sensor import _FakeEntry as _SensorEntry
from test_sensor import _FakeHass, _FakeRuntimeData
from test_switch import _FakeEntry as _SwitchEntry
from test_switch import _FakeRuntimeData as _SwitchRuntimeData

from custom_components.bticino_c300x import device_installer
from custom_components.bticino_c300x._api_device import _ApiDeviceMixin
from custom_components.bticino_c300x._api_normalize import (
    normalize_system_metrics,
    normalize_wifi,
)
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiError,
    C300XAgentApiResponseError,
)
from custom_components.bticino_c300x.sensor import (
    async_setup_entry as async_setup_sensors,
)
from custom_components.bticino_c300x.sensor_wifi import (
    C300XWifiLinkRateSensor,
    C300XWifiSignalSensor,
    wifi_band,
)
from custom_components.bticino_c300x.switch import (
    async_setup_entry as async_setup_switches,
)
from custom_components.bticino_c300x.switch_wifi import C300XWifiPowerSaveSwitch

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

STATUS = {
    "ok": True, "power_save_setting": True, "connected": True, "power_save": True,
    "signal_dbm": -61, "tx_bitrate_mbps": 86.6, "rx_bitrate_mbps": 65.0, "frequency_mhz": 2437,
}
SAMPLE = {
    "instance_id": "a" * 32, "sample_sequence": 1, "sample_age_ms": 0,
    "sample_interval_ms": 30000, "sample_interval_seconds": 30, "heartbeat_seconds": 600,
}
METRICS = {
    **SAMPLE, "cpu_count": 1, "wifi_connected": True, "wifi_power_save": False, "wifi_signal_dbm": -67,
    "wifi_tx_bitrate_mbps": 72.2, "wifi_rx_bitrate_mbps": 65.0, "wifi_frequency_mhz": 5180,
}
CAPABILITIES = {
    "system_metrics": {"supported": True, "cpu": True},
    "wifi": {"supported": True, "power_save": True},
}


def test_normalizers_keep_link_facts_and_reject_a_missing_setting() -> None:
    assert normalize_wifi(STATUS) == {key: value for key, value in STATUS.items() if key != "ok"}
    for bad in (None, [], {"ok": False}, {"ok": True}, {"ok": True, "power_save_setting": "on"}):
        with pytest.raises(C300XAgentApiResponseError):
            normalize_wifi(bad)
    # Unexpected values read as unknown instead of dropping the whole snapshot.
    metrics = normalize_system_metrics({**METRICS, "wifi_signal_dbm": "x", "wifi_power_save": 1})
    assert metrics["wifi_signal_dbm"] is None and metrics["wifi_power_save"] is None
    assert normalize_system_metrics(METRICS)["wifi_frequency_mhz"] == 5180
    assert normalize_system_metrics({**SAMPLE, "cpu_count": 1})["wifi_connected"] is None


def test_api_reads_and_writes_the_power_save_setting() -> None:
    api = object.__new__(_ApiDeviceMixin)
    api._request_json = AsyncMock(return_value=STATUS)
    assert asyncio.run(api.async_wifi_status())["signal_dbm"] == -61
    api._request_json.assert_awaited_with("GET", "/api/v1/wifi")
    api._request_json.return_value = {**STATUS, "power_save_setting": False, "power_save": False}
    assert asyncio.run(api.async_set_wifi_power_save(False))["power_save_setting"] is False
    api._request_json.assert_awaited_with("POST", "/api/v1/wifi", json_data={"power_save": False})


def test_sensors_follow_the_capability_and_read_the_metrics_snapshot() -> None:
    async def _setup(capabilities: dict[str, Any]) -> list[Any]:
        entry = _SensorEntry(runtime_data=_FakeRuntimeData(capabilities=capabilities))
        entities: list[Any] = []
        await async_setup_sensors(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]
        return entities

    without = asyncio.run(_setup({"system_metrics": {"supported": True, "cpu": True}}))
    assert not any(type(entity).__name__.startswith("C300XWifi") for entity in without)
    entities = asyncio.run(_setup(CAPABILITIES))
    kinds = {type(entity) for entity in entities}
    assert {C300XWifiSignalSensor, C300XWifiLinkRateSensor} <= kinds

    entry = _SensorEntry(runtime_data=_FakeRuntimeData(capabilities=CAPABILITIES))
    entry.runtime_data.system_metrics = normalize_system_metrics(METRICS)
    signal = C300XWifiSignalSensor(entry)  # type: ignore[arg-type]
    rate = C300XWifiLinkRateSensor(entry)  # type: ignore[arg-type]
    for entity in (signal, rate):
        assert entity.entity_category is EntityCategory.DIAGNOSTIC
    assert signal.device_class is SensorDeviceClass.SIGNAL_STRENGTH
    assert signal.native_value == -67
    assert signal.extra_state_attributes == {"frequency_mhz": 5180, "band": "5 GHz"}
    assert rate.native_value == 72.2
    assert rate.entity_registry_enabled_default is False
    assert "receive_rate_mbps" in rate._unrecorded_attributes
    entry.runtime_data.system_metrics = normalize_system_metrics({**SAMPLE, "cpu_count": 1})
    assert signal.native_value is None and rate.native_value is None


def test_power_save_is_shown_by_the_switch_alone() -> None:
    """The switch shows power save; no sensor repeats it next to signal and rate."""

    sensor_entry = _SensorEntry(runtime_data=_FakeRuntimeData(capabilities=CAPABILITIES))
    sensors: list[Any] = []
    asyncio.run(async_setup_sensors(_FakeHass(), sensor_entry, sensors.extend))  # type: ignore[arg-type]
    switch_entry, _ = _switch()
    switches: list[Any] = []
    asyncio.run(async_setup_switches(None, switch_entry, switches.extend))  # type: ignore[arg-type]

    wifi_sensors = {entity.translation_key for entity in sensors if "wifi" in str(entity.translation_key)}
    wifi_switches = {entity.translation_key for entity in switches if "wifi" in str(entity.translation_key)}
    assert wifi_sensors == {"wifi_signal", "wifi_link_rate"}
    assert wifi_switches == {"wifi_power_save"}
    assert not any("power_save" in str(entity.unique_id) for entity in sensors)


@pytest.mark.parametrize(("frequency", "band"), [
    (2412, "2.4 GHz"), (2484, "2.4 GHz"), (5180, "5 GHz"), (5955, "6 GHz"),
    (None, None), (True, None), (900, None),
])
def test_band_names(frequency: Any, band: str | None) -> None:
    assert wifi_band(frequency) == band


def _switch() -> tuple[Any, C300XWifiPowerSaveSwitch]:
    entry = _SwitchEntry(runtime_data=_SwitchRuntimeData(capabilities=CAPABILITIES))
    api = entry.runtime_data.api
    api.async_wifi_status = AsyncMock(return_value=normalize_wifi(STATUS))
    api.async_set_wifi_power_save = AsyncMock(
        return_value=normalize_wifi({**STATUS, "power_save_setting": False, "power_save": False})
    )
    return entry, C300XWifiPowerSaveSwitch(entry)  # type: ignore[arg-type]


def test_switch_is_offered_with_the_capability_and_shows_the_saved_setting() -> None:
    entry, switch = _switch()
    entities: list[Any] = []
    asyncio.run(async_setup_switches(None, entry, entities.extend))  # type: ignore[arg-type]
    assert any(isinstance(entity, C300XWifiPowerSaveSwitch) for entity in entities)
    entry.runtime_data.capabilities = {}
    entities = []
    asyncio.run(async_setup_switches(None, entry, entities.extend))  # type: ignore[arg-type]
    assert not any(isinstance(entity, C300XWifiPowerSaveSwitch) for entity in entities)

    assert switch.entity_category is EntityCategory.CONFIG
    assert switch.should_poll is False
    asyncio.run(switch.async_update())
    assert switch.is_on is True and switch.available


def test_switch_writes_the_setting_and_reports_a_failed_write() -> None:
    entry, switch = _switch()
    switch.async_write_ha_state = lambda: None  # type: ignore[method-assign]
    asyncio.run(switch.async_turn_off())
    entry.runtime_data.api.async_set_wifi_power_save.assert_awaited_with(False)
    assert switch.is_on is False
    entry.runtime_data.api.async_set_wifi_power_save.side_effect = C300XAgentApiError("offline")
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(switch.async_turn_on())
    assert raised.value.translation_key == "wifi_power_save_failed"
    assert switch.is_on is False
    entry.runtime_data.api.async_wifi_status.side_effect = C300XAgentApiError("offline")
    asyncio.run(switch.async_update())
    assert switch.available is False


def test_switch_shows_a_setting_saved_while_the_worker_is_down() -> None:
    """503 wifi_worker_unavailable: saved on the station and applied later."""

    from custom_components.bticino_c300x.api import C300XAgentApi

    client = C300XAgentApi(object(), "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    try:
        client._raise_for_agent_status(503, '{"ok":false,"error":"wifi_worker_unavailable"}', "/api/v1/wifi")
    except C300XAgentApiError as err:
        unavailable = err
    entry, switch = _switch()
    written: list[bool | None] = []
    switch.async_write_ha_state = lambda: written.append(switch.is_on)  # type: ignore[method-assign]
    asyncio.run(switch.async_update())
    assert switch.is_on is True
    entry.runtime_data.api.async_set_wifi_power_save.side_effect = unavailable
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(switch.async_turn_off())
    assert raised.value.translation_key == "wifi_power_save_pending"
    assert switch.is_on is False and written == [False]
    # Any other failure saved nothing: the switch keeps its state.
    entry.runtime_data.api.async_set_wifi_power_save.side_effect = C300XAgentApiError("offline")
    with pytest.raises(HomeAssistantError) as failed:
        asyncio.run(switch.async_turn_on())
    assert failed.value.translation_key == "wifi_power_save_failed"
    assert switch.is_on is False and written == [False]


def test_agent_update_keeps_the_saved_power_save_setting() -> None:
    template = device_installer._device_config_json(
        api_token="new-api", maintenance_token="new-maint", agent_port=8089
    ).encode()
    merged = json.loads(device_installer._merge_existing_device_config(
        template, {"wifi": {"powerSave": False}}, station_id="c300x-0003504a1b2c",
    ))
    assert merged["wifi"] == {"powerSave": False}
