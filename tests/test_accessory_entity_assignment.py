"""Registration of previously disabled entities on verified station accessories."""

import asyncio
import logging
from datetime import timedelta
from types import MappingProxyType, SimpleNamespace

import pytest
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import EntityPlatform

from custom_components.bticino_c300x.button import C300XDeviceActivationButton
from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from custom_components.bticino_c300x.named_camera_entities import _NamedCamera


@pytest.mark.parametrize(
    ("domain", "kind"), [("camera", "tvcc"), ("button", "actuator")]
)
def test_disabled_entity_keeps_its_registry_entry_and_moves_to_the_accessory(
    tmp_path, domain, kind
):
    async def run():
        hass = core.HomeAssistant(str(tmp_path))
        hass.config.skip_pip = True
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await bootstrap.async_load_base_functionality(hass)
        try:
            entry = config_entries.ConfigEntry(
                version=2,
                minor_version=1,
                domain=DOMAIN,
                title="Station",
                data={CONF_STATION_ID: "front"},
                options={},
                source="user",
                unique_id=None,
                discovery_keys=MappingProxyType({}),
                subentries_data=None,
            )
            hass.config_entries._entries[entry.entry_id] = entry  # noqa: SLF001
            entry.runtime_data = SimpleNamespace(
                inventory_devices={(kind, "21#2")}, capabilities={}
            )
            devices, registry = dr.async_get(hass), er.async_get(hass)
            station = devices.async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(DOMAIN, "front")}
            )
            accessory = devices.async_get_or_create(
                config_entry_id=entry.entry_id,
                via_device_id=station.id,
                identifiers={(DOMAIN, f"front:accessory:{kind}:21#2")},
                name="Garden",
            )
            if domain == "camera":
                entity = _NamedCamera(
                    SimpleNamespace(entry=entry),
                    {
                        "type": "tvcc",
                        "where": "21#2",
                        "id": "tvcc_21_2",
                        "name": "Garden",
                        "executable": True,
                    },
                )
            else:
                entity = C300XDeviceActivationButton(
                    entry,
                    {
                        "type": "actuator",
                        "address": "21#2",
                        "id": "station_actuator_21_2",
                        "name": "Garden",
                        "executable": True,
                        "source": "station",
                        "unit": None,
                        "address_mode": "manual",
                    },
                )
            old = registry.async_get_or_create(
                domain,
                DOMAIN,
                entity.unique_id,
                config_entry=entry,
                suggested_object_id="my_garden",
                device_id=station.id,
                disabled_by=er.RegistryEntryDisabler.USER,
            )
            platform = EntityPlatform(
                hass=hass,
                logger=logging.getLogger(__name__),
                domain=domain,
                platform_name=DOMAIN,
                platform=None,
                scan_interval=timedelta(seconds=30),
                entity_namespace=None,
            )
            platform.config_entry = entry
            await platform.async_add_entities([entity])
            current = registry.async_get(old.entity_id)
            assert current.id == old.id and current.device_id == accessory.id
            assert current.disabled_by == er.RegistryEntryDisabler.USER
            assert hass.states.get(old.entity_id) is None
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
