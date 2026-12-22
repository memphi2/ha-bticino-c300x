"""Exercise C300X device triggers with HA's actual registry and event bus."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.helpers import device_registry as dr

from custom_components.bticino_c300x import device_trigger as triggers
from custom_components.bticino_c300x.const import DOMAIN, EVENT_AGENT_EVENT_RECEIVED
from custom_components.bticino_c300x.schema_compat import vol
from tests.test_identity_migration_registries import _entry, _hass


def test_station_and_child_triggers(tmp_path):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front"}, 1)
            entry.runtime_data = SimpleNamespace(capabilities={
                "doorbell_events": True, "calls": True, "locks": True, "outdoor_units": True,
                "intercom_calls": True, "stair_light": True, "display_navigation": True,
            })
            devices = dr.async_get(hass)

            def register(identifier):
                return devices.async_get_or_create(
                    config_entry_id=entry.entry_id, identifiers={(DOMAIN, identifier)},
                ).id

            station = register("front")
            unit = register("front:unit:20")
            assert not await triggers.async_get_triggers(hass, register("other"))
            choices = {t["type"]: t for t in await triggers.async_get_triggers(hass, station)}
            child = {t["type"]: t for t in await triggers.async_get_triggers(hass, unit)}
            assert {"call_missed", "door_unlock_started", "doorbell_pressed"} <= child.keys()
            assert "display_wake" in choices and "display_wake" not in child
            assert "floor_bell_pressed" not in choices
            assert "intercom_call" in choices and "intercom_call" not in child
            for kind, config in choices.items():
                fields = (await triggers.async_get_trigger_capabilities(hass, config))["extra_fields"]
                assert ("source" in fields.schema) == (kind in {
                    "call_answered", "door_unlock_started", "door_unlock_ended",
                    "stair_light_activated", "stair_light_released",
                })
            for kind, invalid in (
                ("doorbell_pressed", {"source": "agent"}), ("call_answered", {"source": "bus"}),
                ("door_closed", {"address": "20*"}), ("door_closed", {"phase": "answered"}),
                ("call_missed", {"address": "21"}), ("call_missed", {"unit_id": "*"}),
            ):
                with pytest.raises(vol.Invalid):
                    await triggers.async_validate_trigger_config(hass, choices[kind] | invalid)

            received = []

            async def action(variables, context):
                trigger = variables["trigger"]
                assert trigger["event"].context is context
                assert trigger["platform"] == "device"
                received.append(trigger["type"])

            for config, positive, negative in (
                (choices["door_unlock_started"] | {"source": "agent", "address": "20#2"},
                 {"source": "agent", "data": {"address": "20#2", "source": "activation"}},
                 [{"source": "bus"}, {"data": {"address": "20"}}]),
                (choices["stair_light_activated"] | {"address": "01"},
                 {"data": {"address": "01"}}, [{"data": {"address": "1"}}]),
                (child["door_opened"] | {"address": "20"},
                 {"data": {"where": "20"}}, [{"unit": "21"}, {"device_id": station}]),
                (choices["call_answered"] | {"source": "station"},
                 {"data": {"answered_by": "station"}}, [{"data": {"answered_by": "ha"}}]),
                (choices["call_answered"] | {"source": "display"},
                 {"data": {"answered_by": "display"}}, [{"data": {"answered_by": "app"}}]),
                (choices["call_answered"] | {"source": "app"},
                 {"data": {"answered_by": "app"}}, [{"data": {"answered_by": "display"}}]),
                (choices["intercom_call"] | {"direction": "incoming", "phase": "ringing",
                                              "peer_address": "19#2", "call_type": "external"},
                 {"data": {"phase": "ringing", "direction": "incoming", "peer": "19#2", "kind": "external"}},
                 [{"data": {"phase": "answered", "direction": "incoming", "peer": "19#2", "kind": "external"}}]),
                (child["doorbell_pressed"], {"event_type": "call_caller_identified", "ring_unit_id": "20"},
                 [{"ring_unit_id": None}, {"ring_unit_id": "21"}]),
                (choices["doorbell_pressed"], {}, [{"event_type": "call_caller_identified"}]),
                (child["call_missed"], {}, [{"unit": "21"}, {"unit": None}, {"device_id": None}]),
                (choices["call_missed"], {"unit": None}, [{"event_type": "doorbell_pressed"}]),
                (choices["call_missed"] | {"unit_id": "20"}, {}, [{"unit": "21"}]),
            ):
                remove = await triggers.async_attach_trigger(hass, config, action, {"trigger_data": {}})
                kind = config["type"]
                data = {"entry_id": entry.entry_id, "device_id": unit, "unit": "20", **positive}
                data.setdefault("event_type", kind)
                for other in [*negative, {"entry_id": "foreign"}]:
                    hass.bus.async_fire(EVENT_AGENT_EVENT_RECEIVED, data | other)
                hass.bus.async_fire(EVENT_AGENT_EVENT_RECEIVED, data | {"event_type": "call_ended"})
                await hass.async_block_till_done()
                assert not received, kind
                hass.bus.async_fire(EVENT_AGENT_EVENT_RECEIVED, data)
                await hass.async_block_till_done()
                remove()
                hass.bus.async_fire(EVENT_AGENT_EVENT_RECEIVED, data)
                await hass.async_block_till_done()
                assert received == [kind], kind
                received.clear()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
