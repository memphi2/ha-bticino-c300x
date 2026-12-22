"""Repair discovers station-specific cards without opening cameras or calling services."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.bticino_c300x import repair_flows_frontend as flow
from custom_components.bticino_c300x.camera_media.ha_compat import CameraEntityFeature
from custom_components.bticino_c300x.card_inventory import (
    card_setup_handled,
    mark_card_setup_handled,
)
from custom_components.bticino_c300x.const import DOMAIN
from tests.test_identity_migration_registries import NEW, OLD, _entry, _hass

CARD = "custom:c300x-doorbell-call-card"


def test_three_existing_entrances_plus_three_inventory_devices_and_exact_promotion(tmp_path, monkeypatch):
    async def run():
        hass = await _hass(tmp_path)
        try:
            devices, entities = dr.async_get(hass), er.async_get(hass)
            entry = _entry(hass, {
                "station_id": OLD, "video_enabled": True, "agent_host": "station.example",
                "outdoor_units": {"default_unit": "20", "units": [
                    {"id": str(i), "where": str(i)} for i in (20, 21, 22)]},
            }, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            entry.runtime_data = SimpleNamespace(capabilities={"unit_stream": True}, inventory_devices=set(),
                                                 connection_state=SimpleNamespace(available=True))
            station = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, OLD)})

            def register(domain, key, device, owner=entry, identity=OLD):
                return entities.async_get_or_create(domain, DOMAIN, f"{identity}_{key}", config_entry=owner,
                                                    device_id=device.id).entity_id

            camera = register("camera", "doorbell_camera", station)
            existing = [{"type": CARD, "entity": camera, "mode": "auto"},
                        *({"type": CARD, "entity": camera, "unit_id": str(i)} for i in (21, 22))]
            cards = deepcopy(existing)
            dashboard = SimpleNamespace(async_load=AsyncMock(return_value={"views": [{"path": "home", "cards": cards}]}),
                                        async_save=AsyncMock())
            monkeypatch.setattr(flow, "_storage_lovelace_dashboard", lambda *_: ("family", dashboard))
            sensors, children = {}, {}
            for kind, address, name in (("external_intercom", "13", "Gegensprechstelle"), ("vde_camera", "41", "Kamera2"),
                                        ("tvcc", "44", "Hof")):
                entry.runtime_data.inventory_devices.add((kind, address))
                child = devices.async_get_or_create(config_entry_id=entry.entry_id, name=name, via_device_id=station.id,
                                                    identifiers={(DOMAIN, f"{OLD}:accessory:{kind}:{address}")})
                children[address] = child
                sensors[address] = register("sensor", f"accessory_{kind}_{address}_bus_address", child)
                hass.states.async_set(sensors[address], address)

            async def repair():
                await flow._async_setup_lovelace_cards(hass, entry, dashboard_path="family", view_path="home")

            await repair()
            assert cards[:3] == existing
            assert {(c["card_type"], c["entity"], c["name"]) for c in cards[3:]} == {
                ("intercom", sensors["13"], "Gegensprechstelle"), ("camera", sensors["41"], "Kamera2"),
                ("camera", sensors["44"], "Hof")}
            assert len(cards) == 6
            assert all(set(c) == {"type", "entity", "card_type", "name", "entry_id"}
                       and c["entry_id"] == entry.entry_id for c in cards[3:])
            await repair()
            dashboard.async_save.assert_awaited_once()

            from custom_components.bticino_c300x.card_targets import (
                card_offer,
                schedule_card_offer_sync,
            )
            from custom_components.bticino_c300x.repair_issues import (
                FRONTEND_CARD_SETUP_HINT_ISSUE,
                repair_issue_id,
            )

            before = card_offer(hass, entry)
            mark_card_setup_handled(hass, entry, before.keys)
            assert before.placeholders()["equipment_count"] == "3"
            assert all(name in before.placeholders()["target_names"] for name in ("Gegensprechstelle", "Kamera2", "Hof"))
            live = register("camera", "camera_tvcc_44", children["44"])
            attrs = {"source_id": "tvcc_44", "source_type": "tvcc", "supported_features": CameraEntityFeature.STREAM}
            hass.states.async_set(live, "idle", attrs)
            promoted = next(t for t in card_offer(hass, entry).extras if t.key.endswith("tvcc:44"))
            assert promoted.playable and promoted.diagnostic == sensors["44"]
            assert promoted.card == {"type": CARD, "entry_id": entry.entry_id, "card_type": "camera", "entity": live}
            await repair()
            assert len(cards) == 6
            dashboard.async_save.assert_awaited_once()
            assert flow._missing_extra_cards({"cards": [{"type": CARD, "entity": live}]}, (promoted,), entry.entry_id) == []
            for wrong in ({"card_type": "station"}, {"card_type": "intercom"}, {"entry_id": "another"},
                          {"unit_id": "44"}, {"device_id": children["41"].id}):
                assert flow._missing_extra_cards({"cards": [{**promoted.card, **wrong}]},
                                                 (promoted,), entry.entry_id) == [promoted.card]
            for state, changed in (("unavailable", {}), ("idle", {"supported_features": 0}),
                                   ("idle", {"restored": True}), ("idle", {"source_type": "vde_camera"})):
                hass.states.async_set(live, state, {**attrs, **changed})
                fallback = card_offer(hass, entry)
                assert fallback.keys == before.keys and fallback.placeholders() == before.placeholders()
                yard = next(t for t in fallback.extras if t.key.endswith("tvcc:44"))
                if state == "unavailable":
                    assert not flow._missing_extra_cards({"cards": [promoted.card]}, (yard,), entry.entry_id)
            hass.states.async_set(live, "idle", attrs)
            entities.async_update_entity(live, disabled_by=er.RegistryEntryDisabler.USER)
            fallback = card_offer(hass, entry)
            assert fallback.keys == before.keys and fallback.placeholders() == before.placeholders()
            assert next(t for t in fallback.extras if t.key.endswith("tvcc:44")).replaces == promoted.card
            entities.async_update_entity(live, disabled_by=None, device_id=children["41"].id)
            assert card_offer(hass, entry) == before
            other = _entry(hass, {"station_id": NEW}, 2)
            foreign_station = devices.async_get_or_create(config_entry_id=other.entry_id, identifiers={(DOMAIN, NEW)})
            foreign = register("camera", "camera_tvcc_44", foreign_station, other, NEW)
            hass.states.async_set(foreign, "idle", attrs)
            assert card_offer(hass, entry) == before

            new_live = register("camera", "camera_vde_camera_44", station)
            hass.states.async_set(new_live, "idle", {**attrs, "source_id": "vde_camera_44", "source_type": "vde_camera"})
            assert not card_setup_handled(entry, card_offer(hass, entry).keys)
            issue_id = repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
            assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
            schedule_card_offer_sync(hass, entry)
            schedule_card_offer_sync(hass, entry)
            await asyncio.sleep(0)
            assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id).is_fixable
            await repair()
            assert len(cards) == 7 and cards[-1]["entity"] == new_live
            assert cards[-1]["card_type"] == "camera" and "unit_id" not in cards[-1]
            await repair()
            assert dashboard.async_save.await_count == 2
            # On a station-owned named camera the old diagnostic cannot play.
            # Only upgrade the exact generated card, at its existing position.
            entities.async_update_entity(live, device_id=station.id)
            index = next(i for i, c in enumerate(cards) if c.get("entity") == sensors["44"])
            old = deepcopy(cards[index])
            custom = {**old, "name": "My annotated equipment card"}
            cards.insert(0, custom)
            await repair()
            assert cards[0] == {**old, "name": "My annotated equipment card"}
            assert cards[index + 1]["entity"] == live and len(cards) == 8
            mark_card_setup_handled(hass, entry, card_offer(hass, entry).keys)
            entry.runtime_data.connection_state.available = False
            assert card_offer(hass, entry) == before
            mark_card_setup_handled(hass, entry, (*before.keys, "24"))
            entry.runtime_data.connection_state.available = True
            assert card_setup_handled(entry, card_offer(hass, entry).keys)
            schedule_card_offer_sync(hass, entry)
            await asyncio.sleep(0)
            assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_only_conventional_card_entities_and_exact_typed_anchors_cover_equipment():
    from custom_components.bticino_c300x.card_targets import ExtraCard

    config = {"type": "entities", "entities": ["sensor.addr", {"entity": "button.relay"}]}
    desired = ExtraCard("equipment:actuator:4", config, "Relay")
    for row in ("button.relay", {"entity": "sensor.addr"}):
        assert flow._missing_extra_cards({"cards": [{"type": "glance", "entities": [row]}]}, (desired,), "owner") == []
    # A typed custom card does not render arbitrary entities added to its YAML.
    assert flow._missing_extra_cards({"cards": [{"type": CARD, "card_type": "station",
                                                 "entities": ["button.relay"]}]}, (desired,), "owner") == [config]


def test_repair_reconfirms_if_source_disappears_during_dashboard_load(monkeypatch):
    from custom_components.bticino_c300x.card_targets import CardOffer, ExtraCard

    entry = SimpleNamespace(entry_id="owner")
    hass = SimpleNamespace(data={}, config_entries=SimpleNamespace(async_get_entry=lambda _: entry))
    offer = CardOffer((), (ExtraCard("equipment:tvcc:4", {"type": CARD, "entity": "camera.yard"}, "Yard", True),))
    current = offer
    stored = {"views": []}

    async def load(_):
        nonlocal current
        current = CardOffer((), ())
        return stored

    dashboard = SimpleNamespace(async_load=load, async_save=AsyncMock())
    monkeypatch.setattr(flow, "card_offer", lambda *_: current)
    monkeypatch.setattr(flow, "_storage_lovelace_dashboard", lambda *_: ("family", dashboard))
    monkeypatch.setattr(flow, "_resolve_doorbell_camera_entity_id", lambda *_: None)
    monkeypatch.setattr(flow, "async_setup_frontend", AsyncMock())
    repair = flow.FrontendCardSetupRepairFlow(hass, entry.entry_id)
    monkeypatch.setattr(repair, "async_show_form", lambda **kwargs: kwargs)
    assert asyncio.run(repair.async_step_confirm())["description_placeholders"]["named_cameras"] == "1"
    refreshed = asyncio.run(repair.async_step_confirm({"view_path": "family"}))
    assert refreshed["description_placeholders"]["named_cameras"] == "0"
    dashboard.async_save.assert_not_awaited()
    assert not stored["views"]
