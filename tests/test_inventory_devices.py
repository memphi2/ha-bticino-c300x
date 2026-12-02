"""The real HA registry, not just the station overview."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.helpers import device_registry as dr

from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from custom_components.bticino_c300x.runtime_manager import C300XRuntimeManager
from custom_components.bticino_c300x.service_target import resolve_service_target
from custom_components.bticino_c300x.setup_reads import SetupReads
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
                                                 connection_state=SimpleNamespace(available=True),
                                                 setup_reads=SetupReads())
            manager = C300XRuntimeManager(hass, entry)
            manager.connection_state.available = True
            devices = dr.async_get(hass)
            with patch("custom_components.bticino_c300x.media.async_setup_media_view"), patch.object(
                type(hass.config_entries), "async_forward_entry_setups", new_callable=AsyncMock
            ):
                setup_reads, asked = entry.runtime_data.setup_reads, AsyncMock(return_value=1)
                await setup_reads.async_read("ringer", asked)
                await setup_reads.async_read("ringer", asked)
                assert asked.await_count == 1
                await manager.async_forward_platforms()
                # The platforms are set up: an entity added later asks the station itself.
                await setup_reads.async_read("ringer", asked)
                assert asked.await_count == 2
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
                from custom_components.bticino_c300x.inventory_devices import (
                    registered_device_info,
                )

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


@pytest.mark.parametrize(("kind", "cid", "domain", "suffix"), [
    ("tvcc", 10061, "camera", "camera_tvcc_21_2"),
    ("vde_camera", 10051, "camera", "camera_vde_camera_21_2"),
    ("actuator", 3008, "button", "device_activation_station_actuator_21_2"),
])
@pytest.mark.parametrize("reject", ["duplicate", "absent"])
def test_skipped_control_cannot_recover_rejected_link(tmp_path, kind, cid, domain, suffix, reject):
    from homeassistant.helpers import entity_registry as er

    from custom_components.bticino_c300x.identity import (
        accessory_identifier,
        station_device_identifier,
        station_unique_id,
    )
    from custom_components.bticino_c300x.inventory_devices import (
        async_register_inventory_devices as sync,
    )
    from custom_components.bticino_c300x.inventory_devices import registered_device_info

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            row = {"type": kind, "class_id": cid, "name": "North", "address": "21#2"}
            raw = {"ok": True, "archive": "ok", "partial": False, "truncated": False, "items": [row]}
            entry.runtime_data = SimpleNamespace(api=SimpleNamespace(async_station_inventory=AsyncMock(return_value=raw)),
                                                 connection_state=SimpleNamespace(available=True))
            await sync(hass, entry)
            devices, entities = dr.async_get(hass), er.async_get(hass)
            station = devices.async_get_device_by_identifier(station_device_identifier(entry), entry.entry_id)
            accessory = devices.async_get_device_by_identifier(accessory_identifier(entry, kind, "21#2"), entry.entry_id)
            sibling = devices.async_get_or_create(config_entry_id=entry.entry_id,
                                                  identifiers={(DOMAIN, f"{OLD}:unit:21")}, via_device_id=station.id)
            devices.async_update_device(accessory.id, via_device_id=sibling.id)
            uid = station_unique_id(entry, suffix)
            old = entities.async_get_or_create(domain, DOMAIN, uid, config_entry=entry, device_id=accessory.id,
                                               disabled_by=er.RegistryEntryDisabler.USER)
            old = entities.async_update_entity(old.entity_id, name="Custom", icon="mdi:home")
            foreign = _entry(hass, {CONF_STATION_ID: NEW}, 2)
            untouched = [
                entities.async_get_or_create(d, p, u, config_entry=e, device_id=accessory.id)
                for d, p, u, e in (
                    ("sensor", DOMAIN, uid, entry), (domain, "other", uid, entry),
                    (domain, DOMAIN, station_unique_id(entry, "device_activation_custom"), entry),
                    (domain, DOMAIN, station_unique_id(foreign, suffix), foreign),
                )
            ]
            raw.update(archive="empty", items=[])
            await sync(hass, entry)
            assert registered_device_info(entry, kind, "21#2", unique_id=uid) is not None
            raw.update(archive="ok", items=[row, row] if reject == "duplicate" else [])
            await sync(hass, entry)  # No platform re-add: the source/activation catalog was unavailable.
            current = entities.async_get(old.entity_id)
            assert current.device_id == station.id
            assert (current.id, current.unique_id, current.name, current.icon, current.disabled_by) == (
                old.id, uid, "Custom", "mdi:home", er.RegistryEntryDisabler.USER,
            )
            assert all(entities.async_get(member.entity_id).device_id == accessory.id for member in untouched)
            raw.update(partial=True, items=[])
            await sync(hass, entry)
            assert registered_device_info(entry, kind, "21#2", unique_id=uid) is None
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_user_activation_with_station_shaped_id_is_never_rehomed(tmp_path):
    from homeassistant.helpers import entity_registry as er

    from custom_components.bticino_c300x.const import CONF_DEVICE_ACTIVATIONS
    from custom_components.bticino_c300x.identity import (
        accessory_identifier,
        station_unique_id,
    )
    from custom_components.bticino_c300x.inventory_devices import (
        async_register_inventory_devices as sync,
    )
    from custom_components.bticino_c300x.inventory_devices import registered_device_info

    async def run():
        hass = await _hass(tmp_path)
        try:
            manual = {"id": "station_actuator_21", "type": "actuator", "address": "21", "address_mode": "manual"}
            entry = _entry(hass, {CONF_STATION_ID: OLD, CONF_DEVICE_ACTIVATIONS: [manual]}, 2)
            raw = {"ok": True, "archive": "ok", "partial": True, "truncated": False, "items": []}
            entry.runtime_data = SimpleNamespace(api=SimpleNamespace(async_station_inventory=AsyncMock(return_value=raw)),
                                                 connection_state=SimpleNamespace(available=True))
            device = dr.async_get(hass).async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={accessory_identifier(entry, "actuator", "21")})
            entities = er.async_get(hass)
            uid = station_unique_id(entry, "device_activation_station_actuator_21")
            button = entities.async_get_or_create("button", DOMAIN, uid, config_entry=entry, device_id=device.id)
            await sync(hass, entry)
            assert registered_device_info(entry, "actuator", "21", unique_id=uid) is None
            raw["partial"] = False
            await sync(hass, entry)
            assert entities.async_get(button.entity_id).device_id == device.id
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_a_camera_save_switch_does_not_keep_a_removed_device(tmp_path):
    from homeassistant.helpers import entity_registry as er

    from custom_components.bticino_c300x.identity import station_unique_id

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            response = {"ok": True, "archive": "ok", "truncated": False, "partial": False,
                        "items": [{"type": "tvcc", "class_id": 10061, "name": "Courtyard", "address": "44"}]}
            entry.runtime_data = SimpleNamespace(
                api=SimpleNamespace(async_station_inventory=AsyncMock(return_value=response)),
                connection_state=SimpleNamespace(available=True), setup_reads=SetupReads())
            manager = C300XRuntimeManager(hass, entry)
            manager.connection_state.available = True
            devices, entities = dr.async_get(hass), er.async_get(hass)
            with patch("custom_components.bticino_c300x.media.async_setup_media_view"), patch.object(
                type(hass.config_entries), "async_forward_entry_setups", new_callable=AsyncMock
            ):
                await manager.async_forward_platforms()
                [garden] = [d for d in dr.async_entries_for_config_entry(devices, entry.entry_id)
                            if d.name == "Courtyard"]
                switch = entities.async_get_or_create(
                    "switch", DOMAIN, station_unique_id(entry, "save_images_tvcc_44"),
                    config_entry=entry, device_id=garden.id)
                # The camera is gone from the station's configuration.
                response["items"] = []
                await manager.async_forward_platforms()
                assert devices.async_get(garden.id) is None
                assert entities.async_get(switch.entity_id) is None
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
