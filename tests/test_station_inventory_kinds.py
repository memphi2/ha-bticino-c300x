"""Firmware-defined inventory functions stay read-only, including addressless records."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.station_inventory import (
    async_read_inventory,
    inventory_placeholders,
)

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components/bticino_c300x"
EXTRA_KINDS = (
    "pager",
    "general_intercom",
    "switchboard",
    "connected_lock",
    "light",
    "light_group",
    "dimmer",
    "dimmer_100",
    "automation",
    "automation_group",
    "contact",
    "scenario",
    "scenario_module",
    "scheduled_scenario",
    "alarm_zone",
    "alarm_scenario",
    "alarm_auxiliary",
    "gateway",
    "amplifier",
    "amplifier_group",
    "power_amplifier",
    "radio_source",
    "auxiliary_source",
    "multimedia_source",
    "energy_meter",
    "load_control",
    "load_monitor",
    "circuit_breaker",
    "thermostat",
    "temperature_probe",
    "hvac",
    "hvac_command",
    "hvac_scenario",
    "media_link",
)


def test_installer_functions_outside_the_camera_and_lock_catalog_survive():
    async def run():
        api = AsyncMock(spec=C300XAgentApi)
        api.async_station_inventory.return_value = {
            "ok": True,
            "archive": "ok",
            "partial": False,
            "truncated": False,
            "items": [
                {"type": kind, "name": f"Test {i}", "address": ""}
                for i, kind in enumerate(EXTRA_KINDS)
            ],
        }
        api.async_outdoor_units.return_value.raw = {"units": []}
        snapshot = await async_read_inventory(api)
        assert snapshot.status == "ok"
        assert [row.kind for row in snapshot.configured] == list(EXTRA_KINDS)
        assert all(row.address == "" for row in snapshot.configured)
        for path in sorted((COMPONENT / "translations").glob("*.json")):
            labels = json.loads(path.read_text())["selector"]["inventory_text"][
                "options"
            ]
            shown = inventory_placeholders(snapshot, [], labels)
            for kind in EXTRA_KINDS:
                assert labels[kind] in shown["station_records"]
            assert shown["station_records"].count(labels["no_individual_address"]) == 2
            assert labels["no_manual"] == shown["manual_records"]
        assert [
            call[0]
            for call in api.mock_calls
            if not call[0].startswith("async_outdoor_units()")
        ] == [
            "async_station_inventory",
            "async_outdoor_units",
        ]

    asyncio.run(run())


def test_intercom_name_cannot_expose_a_sip_identity():
    async def run():
        api = AsyncMock(spec=C300XAgentApi)
        api.async_station_inventory.return_value = {
            "ok": True,
            "archive": "ok",
            "truncated": False,
            "items": [
                {
                    "type": "external_intercom",
                    "name": "sips:sample:private@example.invalid",
                    "address": "13",
                }
            ],
        }
        api.async_outdoor_units.return_value.raw = {"units": []}
        snapshot = await async_read_inventory(api)
        assert snapshot.configured[0].name == ""
        assert snapshot.configured[0].address == "13"

    asyncio.run(run())
