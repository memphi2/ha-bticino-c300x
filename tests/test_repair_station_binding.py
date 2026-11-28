"""Repair must not follow a reused station camera name across storage I/O."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.bticino_c300x import repair_flows_frontend as flow
from custom_components.bticino_c300x.const import DOMAIN
from tests.test_identity_migration_registries import NEW, OLD, _entry, _hass


@pytest.mark.parametrize("change", ["rename", "unit_removed", "entry_removed", "after_save"])
def test_station_and_pins_stay_with_registered_entry(tmp_path, monkeypatch, change):
    async def run():
        hass = await _hass(tmp_path)
        try:
            inventory = {"default_unit": "20", "units": [{"id": str(n), "where": str(n)} for n in (20, 21, 22)]}
            entry = _entry(hass, {"station_id": OLD, "outdoor_units": inventory}, 2)
            other = _entry(hass, {"station_id": NEW}, 2)
            entities = er.async_get(hass)
            station = entities.async_get_or_create("camera", DOMAIN, f"{OLD}_doorbell_camera", config_entry=entry)
            side = entities.async_get_or_create("camera", DOMAIN, f"{OLD}_unit_21_camera", config_entry=entry)

            def rebind():
                entities.async_update_entity(station.entity_id, new_entity_id="camera.renamed")
                foreign = entities.async_get_or_create("camera", DOMAIN, f"{NEW}_doorbell_camera", config_entry=other)
                entities.async_update_entity(foreign.entity_id, new_entity_id=station.entity_id)

            original = {"views": [{"path": "family", "cards": [{"type": "markdown", "content": "Keep"}]}]}
            config = deepcopy(original)

            async def load(_):
                if change == "rename":
                    rebind()
                elif change == "unit_removed":
                    hass.config_entries.async_update_entry(entry, data={**entry.data, "outdoor_units": {
                        **inventory, "units": inventory["units"][:2]}})
                elif change == "entry_removed":
                    del hass.config_entries._entries[entry.entry_id]
                return config

            store = SimpleNamespace(async_load=load, async_save=AsyncMock())
            monkeypatch.setattr(flow, "_storage_lovelace_dashboard", lambda *_: ("wall", store))
            monkeypatch.setattr(flow, "async_setup_frontend", AsyncMock())
            repair = flow.FrontendCardSetupRepairFlow(hass, entry.entry_id)
            monkeypatch.setattr(repair, "async_show_form", lambda **kw: {"type": "form", **kw})
            monkeypatch.setattr(repair, "async_abort", lambda **kw: {"type": "abort", **kw})
            monkeypatch.setattr(repair, "async_create_entry", lambda **kw: {"type": "done", **kw})
            await repair.async_step_confirm()
            submitted = {"dashboard_path": "wall", "view_path": "family"}
            result = await repair.async_step_confirm(submitted)
            if change == "after_save":
                assert result["type"] == "done"
                rebind()
                assert entities.async_get(station.entity_id).config_entry_id == other.entry_id
                generated = config["views"][0]["cards"][1:]
                assert [(c["card_type"], c["entity"], c.get("unit_id"), c.get("entry_id")) for c in generated] == [
                    ("station", station.entity_id, None, entry.entry_id),
                    ("outdoor_unit", side.entity_id, "21", entry.entry_id),
                    ("outdoor_unit", station.entity_id, "22", entry.entry_id),
                ]
                return
            store.async_save.assert_not_awaited()
            assert config == original
            if change == "entry_removed":
                assert result == {"type": "abort", "reason": "entry_not_loaded"}
            else:
                assert result["type"] == "form" and result["step_id"] == "confirm"
                assert result["data_schema"]({})["view_path"] == "family"
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
