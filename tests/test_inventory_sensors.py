"""Bus addresses describe registered accessories, independently of live station state."""

import asyncio
import logging
from datetime import timedelta
from types import MappingProxyType, SimpleNamespace

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.const import EntityCategory
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import EntityPlatform

import custom_components
from custom_components.bticino_c300x.const import (
    CONF_STATION_ID,
    DOMAIN,
    SIGNAL_CONNECTION_STATE_CHANGED,
)
from custom_components.bticino_c300x.sensor import async_setup_entry


def _sensors(station, devices, entry_id="one"):
    entry = SimpleNamespace(
        entry_id=entry_id, title="Indoor station", data={CONF_STATION_ID: station},
        options={}, runtime_data=SimpleNamespace(
            agent_info={}, capabilities={}, inventory_devices=devices,
            connection_state=SimpleNamespace(available=False),
        ),
    )
    added = []
    asyncio.run(async_setup_entry(None, entry, added.extend))
    return [sensor for sensor in added if sensor.translation_key == "bus_address"]


def test_archive_only_accessories_have_typed_read_only_address_entities():
    station = "c300x-aabbccddeeff"
    devices = {
        ("tvcc", "21#2"): "mdi:cctv", ("vde_camera", "21#2"): "mdi:cctv",
        ("internal_intercom", "13"): "mdi:phone-classic",
        ("external_intercom", "13"): "mdi:phone-classic",
        ("light", "01#2"): "mdi:lightbulb", ("thermostat", "01#2"): "mdi:thermostat",
    }
    sensors = _sensors(station, set(devices))
    assert len(sensors) == len(devices)
    for sensor, (kind, address) in zip(sensors, sorted(devices), strict=True):
        assert sensor.unique_id == f"{station}_accessory_{kind}_{address}_bus_address"
        assert sensor.device_info == DeviceInfo(
            identifiers={(DOMAIN, f"{station}:accessory:{kind}:{address}")}
        )
        assert (sensor.native_value, sensor.icon) == (address, devices[kind, address])
        assert sensor.entity_category is EntityCategory.DIAGNOSTIC
        assert sensor.has_entity_name and sensor.entity_registry_enabled_default
        assert sensor.available and not sensor.should_poll and not sensor.force_update
        assert sensor.state_class is sensor.native_unit_of_measurement is None
        assert not sensor.extra_state_attributes


def test_bus_address_ids_survive_reinstall_but_do_not_cross_stations():
    inventory = {("tvcc", "41"), ("tvcc", "44")}
    first = _sensors("station-a", inventory)
    assert len(first) == 2
    ids = {sensor.unique_id for sensor in first}
    assert len(ids) == 2
    assert ids == {s.unique_id for s in _sensors("station-a", inventory, "new-entry")}
    assert ids.isdisjoint(s.unique_id for s in _sensors("station-b", inventory))
    assert _sensors("station-a", set()) == []


def test_ha_attaches_localized_diagnostic_without_poll_or_connection_writes(tmp_path):
    async def run():
        hass = core.HomeAssistant(str(tmp_path))
        hass.config.skip_pip = True
        hass.config.language = "de"
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await bootstrap.async_load_base_functionality(hass)
        try:
            integration = await hass.async_add_executor_job(
                loader.Integration.resolve_from_root, hass, custom_components, DOMAIN
            )
            assert integration is not None
            hass.data[loader.DATA_INTEGRATIONS][DOMAIN] = integration
            entry = config_entries.ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="Station", data={
                    CONF_STATION_ID: "station-a"
                }, options={}, source="user", unique_id="station-a",
                discovery_keys=MappingProxyType({}), subentries_data=None,
            )
            hass.config_entries._entries[entry.entry_id] = entry
            devices = dr.async_get(hass)
            camera = devices.async_get_or_create(
                config_entry_id=entry.entry_id, name="Gartenkamera",
                identifiers={(DOMAIN, "station-a:accessory:tvcc:41")},
            )
            entry.runtime_data = SimpleNamespace(
                capabilities={}, inventory_devices={("tvcc", "41")},
                connection_state=SimpleNamespace(available=True),
            )
            platform = EntityPlatform(
                hass=hass, logger=logging.getLogger(__name__), domain="sensor",
                platform_name=DOMAIN, platform=None, scan_interval=timedelta(seconds=30),
                entity_namespace=None,
            )
            platform.config_entry = entry
            await platform.platform_data.async_load_translations()
            added = []
            await async_setup_entry(hass, entry, added.extend)
            await platform.async_add_entities(s for s in added if s.translation_key == "bus_address")
            [registered] = er.async_entries_for_device(er.async_get(hass), camera.id)
            state = hass.states.get(registered.entity_id)
            assert registered.entity_category is EntityCategory.DIAGNOSTIC
            assert registered.original_name == "Busadresse"
            assert (state.state, state.attributes["icon"]) == ("41", "mdi:cctv")
            assert state.attributes["friendly_name"] == "Gartenkamera Busadresse"
            assert platform._async_polling_timer is None
            reported = state.last_reported
            entry.runtime_data.connection_state.available = False
            async_dispatcher_send(hass, SIGNAL_CONNECTION_STATE_CHANGED, entry.entry_id)
            await hass.async_block_till_done()
            assert hass.states.get(registered.entity_id).last_reported == reported
            assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 1
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
