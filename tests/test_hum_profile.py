"""The Hum profile sensor shows when and what the station learned of its hum."""

from __future__ import annotations

# ruff: noqa: E402
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory

from custom_components.bticino_c300x.const import CONF_HUM_PROFILE
from custom_components.bticino_c300x.hum_profile import C300XHumProfileSensor
from custom_components.bticino_c300x.sensor import async_setup_entry
from tests.test_sensor import _FakeEntry, _FakeRuntimeData

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
PROFILE = {"step_mhz": 50020, "top_hz": 1450, "lines": 18, "strongest_db": -31.5, "reduction_db": 14.2,
           "learned_at": "2026-12-19T10:00:00+00:00"}


async def _resolved(value: Any) -> Any:
    return value


def _sensors(notch_supported: object, options: dict | None = None) -> list[C300XHumProfileSensor]:
    status = {"bridge": {"audio_level": {"hum_filter_supported": False, "hum_notch_supported": notch_supported}}}
    runtime = _FakeRuntimeData()
    runtime.api = SimpleNamespace(async_doorbell_video_status=lambda: _resolved(status))  # type: ignore[assignment]
    entry = _FakeEntry(options=dict(options or {}), runtime_data=runtime)
    added: list[Any] = []
    asyncio.run(async_setup_entry(SimpleNamespace(), entry, added.extend))  # type: ignore[arg-type]
    return [entity for entity in added if isinstance(entity, C300XHumProfileSensor)]


def test_the_sensor_shows_when_and_what_was_learned() -> None:
    [sensor] = _sensors(True, {CONF_HUM_PROFILE: PROFILE})

    assert sensor.unique_id == "c300x-0123456789ab_hum_profile"
    assert sensor.translation_key == "hum_profile"
    assert sensor.device_class is SensorDeviceClass.TIMESTAMP
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    assert sensor.native_value == datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    assert sensor.extra_state_attributes == {
        "fundamental_hz": 50.02, "top_hz": 1450, "lines": 18, "strongest_db": -31.5, "reduction_db": 14.2,
    }


def test_without_a_profile_the_sensor_is_unknown() -> None:
    [sensor] = _sensors(True)

    assert sensor.native_value is None
    assert sensor.extra_state_attributes is None


@pytest.mark.parametrize("supported", [False, None])
def test_the_sensor_is_created_only_where_the_agent_sets_learned_notches(supported: object) -> None:
    assert _sensors(supported, {CONF_HUM_PROFILE: PROFILE}) == []


def test_name_and_icon_exist_in_every_language() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons["entity"]["sensor"]["hum_profile"]["default"] == "mdi:sine-wave"
    for path in (COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        assert texts["entity"]["sensor"]["hum_profile"]["name"], path.name
