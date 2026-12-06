"""The Call button of an intercom unit is bound to the unit's device, with the registry of HA."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x.const import DOMAIN

CALL = {"supported": True, "call": True, "call_external": True, "call_peer_kind": True}


@pytest.mark.parametrize(("kind", "class_id", "address"), [
    ("internal_intercom", 10052, "18"),
    # An external unit on the public riser: its device and button keep the #2.
    ("external_intercom", 10053, "18#2"),
], ids=["internal", "external"])
def test_the_button_stays_bound_to_its_device_and_goes_with_it(tmp_path: Path, kind: str, class_id: int,
                                                               address: str) -> None:
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.bticino_c300x.const import CONF_STATION_ID
    from custom_components.bticino_c300x.intercom_call_button import (
        intercom_call_buttons,
    )
    from custom_components.bticino_c300x.inventory_devices import (
        async_register_inventory_devices,
    )
    from tests.test_identity_migration_registries import OLD, _entry, _hass

    async def run() -> None:
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            item = {"type": kind, "class_id": class_id, "name": "Kitchen", "address": address}
            inventory = {"ok": True, "archive": "ok", "partial": False, "truncated": False, "items": [item]}
            read = AsyncMock(return_value=inventory)
            entry.runtime_data = SimpleNamespace(
                api=SimpleNamespace(async_station_inventory=read), capabilities={"intercom_calls": CALL},
                connection_state=SimpleNamespace(available=True),
            )
            await async_register_inventory_devices(hass, entry)
            devices, entities = dr.async_get(hass), er.async_get(hass)
            device = devices.async_get_device_by_identifier(
                (DOMAIN, f"{OLD}:accessory:{kind}:{address}"), entry.entry_id)
            [button] = intercom_call_buttons(entry)
            entities.async_get_or_create("button", DOMAIN, button.unique_id, config_entry=entry, device_id=device.id)
            assert button.unique_id == f"{OLD}_accessory_{kind}_{address}_call"
            entities.async_get_or_create("sensor", DOMAIN, f"{OLD}_accessory_{kind}_{address}_bus_address",
                                         config_entry=entry, device_id=device.id)
            # The agent is away at the next setup: the bound button comes back.
            entry.runtime_data.connection_state.available = False
            await async_register_inventory_devices(hass, entry)
            assert [kept.unique_id for kept in intercom_call_buttons(entry)] == [button.unique_id]
            # The station no longer lists the unit: the device and its button go.
            entry.runtime_data.connection_state.available = True
            read.return_value = {**inventory, "items": []}
            await async_register_inventory_devices(hass, entry)
            assert intercom_call_buttons(entry) == []
            assert devices.async_get(device.id) is None
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
