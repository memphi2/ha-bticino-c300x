"""Archive type qualifiers are data about functions, never entity or action identifiers."""

import json
from pathlib import Path

import pytest

from custom_components.bticino_c300x.station_inventory import (
    archive_inventory,
    inventory_placeholders,
)


def test_known_subtypes_use_words_and_only_indistinguishable_records_need_codes():
    def record(kind, number, name, address, **extra):
        return {
            "type": kind,
            "class_id": number,
            "name": name,
            "address": address,
            **extra,
        }

    snapshot = archive_inventory(
        {
            "ok": True,
            "archive": "ok",
            "truncated": False,
            "items": [
                record("external_intercom", 10053, "Foyer", "13", uii=99999999),
                record("hvac", 4303, "North", "31"),
                record("hvac", 4305, "South", "32"),
                record("amplifier", 11001, "Lounge", "21"),
                record("amplifier", 11003, "Lounge", "21"),
                record("amplifier", 11001, "Kitchen", "41"),
                record("automation", 3000, "Door", "11", variant_id=3001),
                record("automation", True, "No code", "12", variant_id="3001"),
            ],
        }
    )
    assert (
        snapshot.configured[6].class_id == 3000
        and snapshot.configured[6].variant_id == 3001
    )
    assert (
        snapshot.configured[7].class_id is None
        and snapshot.configured[7].variant_id is None
    )
    labels = {
        "air_conditioner": "Air conditioner",
        "air_handling_unit": "Air handling unit",
    }
    assert snapshot.status == "partial"
    shown = inventory_placeholders(snapshot, [], labels)["station_records"]
    rows = [line for line in shown.splitlines() if line.startswith("- ")]
    assert (
        "Foyer · 13" in rows[0] and "10053" not in rows[0] and "99999999" not in rows[0]
    )
    assert "Air conditioner" in rows[1] and "4303" not in rows[1]
    assert "Air handling unit" in rows[2] and "4305" not in rows[2]
    assert rows[3] != rows[4] and "11001" in rows[3] and "11003" in rows[4]
    assert "11001" not in rows[5]
    assert "3000" not in rows[6] and "3001" not in rows[6]
    assert "3001" not in rows[7]


@pytest.mark.parametrize(
    ("kind", "cid", "variant", "label_key"),
    [
        ("hvac", 4303, None, "air_conditioner"),
        ("hvac", 4305, None, "air_handling_unit"),
        ("hvac", 4307, None, "underfloor_heating"),
        ("hvac", 4309, None, "variable_air_volume"),
        ("circuit_breaker", 6101, None, "stop_and_go"),
        ("circuit_breaker", 6102, None, "stop_and_go_plus"),
        ("circuit_breaker", 6103, None, "stop_and_go_btest"),
        ("energy_meter", 6105, 6106, "water_meter"),
        ("energy_meter", 6105, 6107, "gas_meter"),
        ("energy_meter", 6105, 6108, "hot_water_meter"),
        ("energy_meter", 6105, 6109, "heating_cooling_meter"),
        ("energy_meter", 6105, 6110, "custom_meter"),
        ("automation", 3000, 3001, "up_down_automation"),
        ("automation", 3012, 3017, "open_close_automation"),
        ("automation", 3012, 3019, "up_down_automation"),
    ],
)
def test_verified_variants_read_as_a_function_in_every_language(
    kind, cid, variant, label_key
):
    row = {"type": kind, "class_id": cid, "name": "Test", "address": "31"}
    if variant is not None:
        row["variant_id"] = variant
    snapshot = archive_inventory(
        {"ok": True, "archive": "ok", "truncated": False, "items": [row]}
    )
    assert snapshot.status == "ok"
    directory = (
        Path(__file__).resolve().parents[1]
        / "custom_components/bticino_c300x/translations"
    )
    for path in directory.glob("*.json"):
        labels = json.loads(path.read_text())["selector"]["inventory_text"]["options"]
        assert (
            inventory_placeholders(snapshot, [], labels)["station_records"]
            == f"- {labels[label_key]} · Test · 31"
        )
