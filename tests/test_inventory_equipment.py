"""Archive records are addressed endpoints, not grants to operate them."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x.inventory_equipment import is_addressed_device
from custom_components.bticino_c300x.station_inventory import Row, async_read_inventory


@pytest.mark.parametrize(("kind", "cid", "variant", "address"), [
    ("external_intercom", 10053, None, "13"),
    ("internal_intercom", 10052, None, "19"),
    ("switchboard", 10054, None, "37"),
    ("vde_camera", 10051, None, "41"),
    ("tvcc", 10061, None, "44"),
    ("tvcc", 10061, None, "21#2"),
    ("vde_camera", 10051, None, "21#2"),
    ("actuator", 3008, None, "21"),
    ("light", 2003, None, "11"),
    ("automation", 3002, 3008, "11"),
    ("automation", 3000, 3001, "11"),
    ("automation", 3007, 3000, "11"),
    ("automation", 3012, 3017, "11"),
    ("automation", 3013, 3019, "11"),
    ("amplifier", 11029, None, "11"),
    ("contact", 3004, 3013, "11"),
    ("energy_meter", 6105, 6109, "51"),
    ("hvac", 4305, None, "1"),
])
def test_individually_addressed_records(kind, cid, variant, address):
    assert is_addressed_device(Row(kind, "", address, class_id=cid, variant_id=variant))


@pytest.mark.parametrize(("kind", "cid", "variant", "address"), [
    ("light", 2003, 2004, "11"),
    ("dimmer", 2001, 2004, "11"),
    ("dimmer_100", 2002, 2004, "11"),
    ("automation", 3002, 3015, "11"),
    ("automation", 3000, 3014, "11"),
    ("automation", 3007, 3016, "11"),
    ("automation", 3012, 3018, "11"),
    ("automation", 3013, 3020, "11"),
    ("automation", 3002, None, "11"),
    ("amplifier", 11003, None, "11"),
    ("amplifier", 11035, None, "11"),
    ("hvac", 4302, None, "11"),
    ("thermostat", 8001, None, "11"),
    ("multimedia_source", 16006, None, "11"),
    ("automation_group", 3014, 3022, "11"),
    ("pager", 10059, None, "41"),
    ("general_intercom", 10052, None, "41"),
    ("internal_intercom", 10052, None, "4"),
    ("ip_camera", 10051, None, ""),
    ("ip_camera", 10061, None, "61"),
    ("tvcc", 10061, None, "61"),
    ("outdoor_unit", 10050, None, "20#2"),
    ("lock", 10050, 10060, "20"),
    ("stair_light", 2009, None, "11"),
    ("tvcc", 10051, None, "41"),
    ("vde_camera", None, None, "41"),
    ("tvcc", 10061, 10060, "44"),
    ("automation", 3002, True, "11"),
    ("energy_meter", 6105, 9999, "51"),
])
def test_functions_ambiguous_classes_and_invalid_pairs(kind, cid, variant, address):
    assert not is_addressed_device(Row(kind, "Same name", address, class_id=cid, variant_id=variant))


@pytest.mark.parametrize("address", ["", "#21", "21#", "21##2", "2#2", "21#x", "2１", "2" * 24])
def test_address_must_match_the_complete_native_route(address):
    assert not is_addressed_device(Row("tvcc", "", address, class_id=10061))


def test_unknown_variant_snapshot_is_not_complete_for_registration():
    data = {
        "ok": True, "archive": "ok", "partial": False, "truncated": False,
        "items": [{"type": "automation", "class_id": 3002, "variant_id": 9999,
                   "name": "Unknown", "address": "11"}],
    }
    api = SimpleNamespace(async_station_inventory=AsyncMock(return_value=data),
                          async_outdoor_units=AsyncMock(return_value=None))
    result = asyncio.run(async_read_inventory(api))
    assert result.status == "partial"
    assert not is_addressed_device(result.configured[0])
