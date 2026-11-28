"""An accessory card belongs to one exact HA device, not an address suffix."""

import asyncio
from types import SimpleNamespace

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from tests.test_identity_migration_registries import NEW, OLD, _entry, _hass


def test_repair_offers_real_equipment_by_role_without_station_controls(tmp_path):
    from custom_components.bticino_c300x.card_equipment import equipment_card_targets

    async def run():
        hass = await _hass(tmp_path)
        try:
            devices, entities = dr.async_get(hass), er.async_get(hass)
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            other = _entry(hass, {CONF_STATION_ID: NEW}, 2)
            station = devices.async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(DOMAIN, OLD)}
            )
            foreign = devices.async_get_or_create(
                config_entry_id=other.entry_id, identifiers={(DOMAIN, NEW)}
            )
            keys = set()
            entry.runtime_data = SimpleNamespace(inventory_devices=keys)

            def accessory(kind, address, name, *, parent=station):
                keys.add((kind, address))
                device = devices.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    name=name,
                    via_device_id=parent.id,
                    identifiers={(DOMAIN, f"{OLD}:accessory:{kind}:{address}")},
                )
                sensor = entities.async_get_or_create(
                    "sensor",
                    DOMAIN,
                    f"{OLD}_accessory_{kind}_{address}_bus_address",
                    config_entry=entry,
                    device_id=device.id,
                    translation_key="bus_address",
                )
                return device, sensor

            intercom, handset = accessory(
                "external_intercom", "13", "Gegensprechstelle"
            )
            gate, second = accessory("vde_camera", "41", "Gartentor Kamera 2")
            yard, courtyard = accessory("tvcc", "44", "Kamera Hof")
            relay, _ = accessory("actuator", "20#2", "Gartenrelais")
            accessory("internal_intercom", "13#1", "Other parent", parent=foreign)
            _, disabled = accessory("external_intercom", "14", "Disabled")
            entities.async_update_entity(
                disabled.entity_id, disabled_by=er.RegistryEntryDisabler.USER
            )
            devices.async_update_device(intercom.id, name_by_user="Mein Telefon")
            button = entities.async_get_or_create(
                "button",
                DOMAIN,
                f"{OLD}_device_activation_station_actuator_20_2",
                config_entry=entry,
                device_id=relay.id,
            )
            hass.states.async_set(
                button.entity_id,
                "unknown",
                {
                    "activation_type": "actuator",
                    "address": "20#2",
                    "source": "station",
                    "unit": None,
                },
            )
            cards = equipment_card_targets(hass, entry)
            assert {k: (v["card_type"], v["entity"]) for k, v in cards.items()} == {
                "equipment:external_intercom:13": ("intercom", handset.entity_id),
                "equipment:vde_camera:41": ("camera", second.entity_id),
                "equipment:tvcc:44": ("camera", courtyard.entity_id),
                "equipment:actuator:20#2": ("actuator", button.entity_id),
            }
            assert cards["equipment:external_intercom:13"]["name"] == "Mein Telefon"
            assert all(
                c["entry_id"] == entry.entry_id
                and c["type"] == "custom:c300x-doorbell-call-card"
                and "mode" not in c
                and "unit_id" not in c
                for c in cards.values()
            )

            # Keep offering the equipment anchor even when an entity appears:
            # only the Repair knows whether a playable card can replace it.
            camera = entities.async_get_or_create(
                "camera",
                DOMAIN,
                f"{OLD}_camera_tvcc_44",
                config_entry=entry,
                device_id=gate.id,
            )
            hass.states.async_set(
                camera.entity_id,
                "idle",
                {"source_id": "tvcc_44", "source_type": "tvcc"},
            )
            assert "equipment:tvcc:44" in equipment_card_targets(hass, entry)
            entities.async_update_entity(camera.entity_id, device_id=yard.id)
            assert (
                equipment_card_targets(hass, entry)["equipment:tvcc:44"]["entity"]
                == courtyard.entity_id
            )
            assert "equipment:vde_camera:41" in equipment_card_targets(hass, entry)
            keys.clear()
            assert equipment_card_targets(hass, entry) == {}
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
