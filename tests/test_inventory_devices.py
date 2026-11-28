"""The real HA registry, not just the station overview."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.helpers import device_registry as dr

from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from custom_components.bticino_c300x.runtime_manager import C300XRuntimeManager
from custom_components.bticino_c300x.service_target import resolve_service_target
from tests.test_identity_migration_registries import NEW, OLD, UNITS, _entry, _hass


def test_setup_registers_configured_hardware_not_virtual_functions(tmp_path):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            rows = [
                ("tvcc", 10061, "Courtyard", "44"), ("vde_camera", 10051, "Gate", "41"),
                ("external_intercom", 10053, "Intercom", "13"),
                ("scenario", 1001, "Away", "13"), ("lock", 10050, "Door function", "20"),
                ("outdoor_unit", 10050, "Existing entrance", "20"),
                ("pager", 10059, "Page", ""), ("ip_camera", 10051, "No bus ID", ""),
            ]
            response = {"ok": True, "archive": "ok", "truncated": False, "partial": False,
                        "items": [{"type": k, "class_id": c, "name": n, "address": a} for k, c, n, a in rows]}
            read = AsyncMock(return_value=response)
            entry.runtime_data = SimpleNamespace(api=SimpleNamespace(async_station_inventory=read),
                                                 connection_state=SimpleNamespace(available=True))
            manager = C300XRuntimeManager(hass, entry)
            manager.connection_state.available = True
            devices = dr.async_get(hass)
            with patch("custom_components.bticino_c300x.media.async_setup_media_view"), patch.object(
                type(hass.config_entries), "async_forward_entry_setups", new_callable=AsyncMock
            ):
                await manager.async_forward_platforms()
                names = {d.name: d for d in dr.async_entries_for_config_entry(devices, entry.entry_id)}
                assert set(names) == {"Door", "Courtyard", "Gate", "Intercom"}
                assert entry.runtime_data.outdoor_firmware_classes == {"20": "10050"}
                assert all(names[n].via_device_id == names["Door"].id for n in ("Courtyard", "Gate", "Intercom"))
                garden = names["Courtyard"]
                assert garden.model_id == "10061" and "44" in garden.model
                devices.async_update_device(garden.id, name_by_user="My camera")
                response["items"][0]["name"] = "Patio"
                await manager.async_forward_platforms()
                assert devices.async_get(garden.id).name == "Patio"
                assert devices.async_get(garden.id).name_by_user == "My camera"
                response.update(partial=True, items=[])
                await manager.async_forward_platforms()
                assert devices.async_get(garden.id) is not None
                from custom_components.bticino_c300x.inventory_devices import registered_device_info

                assert registered_device_info(entry, "tvcc", "44") is None
                assert registered_device_info(entry, "tvcc", "44", unique_id="new_button") is None
                del response["partial"]
                await manager.async_forward_platforms()
                assert devices.async_get(garden.id) is not None
                response["partial"] = False
                await manager.async_forward_platforms()
                assert devices.async_get(garden.id) is None
                assert devices.async_get(names["Door"].id) is not None
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_duplicate_address_does_not_choose_which_equipment_owns_a_control(tmp_path):
    from custom_components.bticino_c300x.inventory_devices import (
        async_register_inventory_devices,
        registered_device_info,
    )

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            cam = {"type": "tvcc", "class_id": 10061, "name": "North", "address": "21"}
            intercom = {"type": "external_intercom", "class_id": 10053, "name": "Side", "address": "13"}
            light = {"type": "light", "class_id": 2003, "name": "Hall", "address": "11"}
            read = AsyncMock(return_value={"ok": True, "archive": "ok", "truncated": False, "partial": False,
                                           "items": [cam, {**cam, "name": "South"}, intercom,
                                                     light, {**light, "variant_id": 2004}]})
            entry.runtime_data = SimpleNamespace(api=SimpleNamespace(async_station_inventory=read),
                                                 connection_state=SimpleNamespace(available=True))
            await async_register_inventory_devices(hass, entry)
            assert registered_device_info(entry, "tvcc", "21") is None
            assert registered_device_info(entry, "light", "11") is None
            assert registered_device_info(entry, "external_intercom", "13") is not None
            assert registered_device_info(entry, "external_intercom", "13#2") is None
            read.return_value["items"] = [light]
            await async_register_inventory_devices(hass, entry)
            registry = dr.async_get(hass)
            identifier = (DOMAIN, f"{OLD}:accessory:light:11")
            assert registry.async_get_device_by_identifier(identifier, entry.entry_id)
            read.return_value["items"] = [{**light, "variant_id": 2004}]
            await async_register_inventory_devices(hass, entry)
            assert registry.async_get_device_by_identifier(identifier, entry.entry_id) is None
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_accessory_survives_a_station_identity_change(tmp_path):
    from custom_components.bticino_c300x.identity_migration import (
        async_migrate_identity,
    )

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            registry = dr.async_get(hass)
            device = registry.async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{OLD}:accessory:tvcc:44")},
            )
            async_migrate_identity(hass, entry, NEW, UNITS.units[0])
            assert registry.async_get(device.id).identifiers == {(DOMAIN, f"{NEW}:accessory:tvcc:44")}
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_inventory_device_cannot_target_the_default_door(tmp_path):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.exceptions import ServiceValidationError

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            device = dr.async_get(hass).async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{OLD}:accessory:tvcc:44")},
            )
            with pytest.raises(ServiceValidationError) as caught:
                resolve_service_target(hass, SimpleNamespace(data={"device_id": device.id}))
            assert caught.value.translation_key == "target_unsupported"
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
