"""Persist entrance actions using real HA registry and service boundaries."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bticino_c300x.assignments import LINKS, assigned_actions, choices
from custom_components.bticino_c300x.call_unlock import (
    async_register_entrance_ws,
    entrance_action,
)
from custom_components.bticino_c300x.config_flow import BticinoC300XOptionsFlow
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.executor import async_unlock_door
from custom_components.bticino_c300x.services import (
    _C300XServiceHandlers,
    _register_base_services,
)
from tests.test_identity_migration_registries import _entry, _hass, _register
from tests.test_unit_camera_talk import _registry


def test_entrance_assignment_dispatch(tmp_path):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front"}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            entry.add_update_listener(AsyncMock())
            items = []
            api = AsyncMock()
            entry.runtime_data = SimpleNamespace(calls=_registry(), activations={"items": items}, api=api)
            devices, entities = dr.async_get(hass), er.async_get(hass)
            station = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "front")})
            for kind, address in (("lock", "27"), ("lock", "21"), ("stair_light", "30"), ("actuator", "33")):
                aid = "station_stair_light" if kind == "stair_light" else f"station_{kind}_{address}"
                items.append({"id": aid, "source": "station", "address": address, "type": kind, "executable": True})
                uid = "front_stair_light" if kind == "stair_light" else f"front_device_activation_{aid}"
                button = _register(entities, entry, station, "button", uid)
                hass.states.async_set(button, "unknown", {"activation_type": kind, "activation_id": aid,
                                                          "address": address, "source": "station"})
            _register_base_services(hass, _C300XServiceHandlers(hass))

            async def form(unit):
                flow = BticinoC300XOptionsFlow(entry)
                flow.hass = hass
                assert "assign_entrance" in (await flow.async_step_devices())["menu_options"]
                assert (await flow.async_step_assign_entrance())["step_id"] == "assign_entrance"
                result = await flow.async_step_assign_entrance({"entrance": unit})
                assert result["step_id"] == "assign_buttons"
                return flow

            units = entry.runtime_data.calls.units
            others = {key: units.pop(key) for key in list(units) if key != "20"}
            single = BticinoC300XOptionsFlow(entry)
            single.hass = hass
            assert (await single.async_step_assign_entrance())["step_id"] == "assign_buttons"
            units.update(others)
            assert (await single.async_step_assign_buttons({}))["reason"] == "assignments_changed"

            flow = await form("20")
            picked = {kind: next(iter(targets)) for kind, targets in choices(hass, entry, "20").items()}
            assert picked["lock"].endswith("/27")
            assert len(choices(hass, entry, "20")["lock"]) == 1
            await flow.async_step_assign_buttons(picked)
            assert entry.options[LINKS] == {"20": picked}
            second = await form("21")
            assert (await second.async_step_assign_buttons(picked))["reason"] == "assignments_changed"
            second = await form("21")
            duplicate = {kind: next(iter(targets)) for kind, targets in choices(hass, entry, "21").items()}
            assert (await second.async_step_assign_buttons(duplicate))["errors"] == {"lock": "lock_assigned"}
            assert not assigned_actions(hass, entry, "21")
            actions = assigned_actions(hass, entry, "20")["entrance_actions"]

            connection = Mock()
            connection.user.permissions.check_entity.return_value = False

            async_register_entrance_ws(hass)
            command = f"{DOMAIN}/entrance/action"
            _, validate = hass.data[websocket_api.DOMAIN][command]
            assert not hass.services.has_service(DOMAIN, "entrance_action")

            async def press(data):
                payload = validate({"type": command, "id": 13, **data})
                await entrance_action(hass, connection, payload)

            await press(actions["door_unlock"])
            connection.send_error.assert_called_once()
            api.async_run_device_activation.assert_not_awaited()
            connection.user.permissions.check_entity.return_value = True

            for target in actions.values():
                await press(target)
            api.async_stair_light.assert_awaited_once_with("30")
            assert [c.args for c in api.async_run_device_activation.await_args_list] == [
                ("station_lock_27",), ("station_actuator_33",),
            ]
            lock = actions["door_unlock"]
            for wrong in ({"unit": "21"}, {"entity_id": button}, {"entry_id": "other"}, {"reference": "auto"}):
                with pytest.raises(ServiceValidationError):
                    await press({**lock, **wrong})
            with pytest.raises(ServiceValidationError):
                await async_unlock_door(hass, entry, "20")
            api.async_unlock_outdoor_unit.assert_not_awaited()
            stale = await form("20")
            entities.async_update_entity(lock["entity_id"], new_entity_id="button.renamed")
            with pytest.raises(ServiceValidationError):
                await press(lock)
            assert (await stale.async_step_assign_buttons(picked))["reason"] == "assignments_changed"
            assert api.async_run_device_activation.await_count == 2
            flow = await form("20")
            await flow.async_step_assign_buttons(dict.fromkeys(picked, "none"))
            assert not any(assigned_actions(hass, entry, "20")["entrance_actions"].values())
            flow = await form("20")
            await flow.async_step_assign_buttons(dict.fromkeys(picked, "auto"))
            assert LINKS not in entry.options
            child = devices.async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(DOMAIN, "front:unit:20")},
                via_device_id=station.id,
            )
            door = _register(entities, entry, child, "button", "front_unit_20_door")
            hass.states.async_set(door, "unknown", {"unit_id": "20", "lock_address": "20"})
            flow = await form("20")
            await flow.async_step_assign_buttons({"lock": "front_unit_20_door/20/20",
                                                  "light": "auto", "actuator": "auto"})
            pinned = assigned_actions(hass, entry, "20")["entrance_actions"]["door_unlock"]
            await press(pinned)
            api.async_unlock_outdoor_unit.assert_awaited_once_with("20", None)
            units = entry.runtime_data.calls.units
            units["20"] = replace(units["20"], lock_where="28")
            hass.states.async_set(door, "unknown", {"unit_id": "20", "lock_address": "28"})
            assert assigned_actions(hass, entry, "20")["entrance_actions"]["door_unlock"] is None
            with pytest.raises(ServiceValidationError):
                await press(pinned)
            with pytest.raises(ServiceValidationError):
                await async_unlock_door(hass, entry, "20")
            api.async_unlock_outdoor_unit.assert_awaited_once()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
