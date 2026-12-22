from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SMOKE_HA_PATH = ROOT / "scripts" / "smoke_ha.py"
PROJECT_VERSIONS_PATH = ROOT / "project-versions.json"

# smoke_ha.py imports the shared check_reporting helper as a plain top-level
# module, matching how it resolves when run directly (python scripts/foo.py
# puts its own directory on sys.path).
sys.path.insert(0, str(ROOT / "scripts"))


def _load_smoke_ha() -> ModuleType:
    spec = importlib.util.spec_from_file_location("smoke_ha_under_test", SMOKE_HA_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _RuntimeClient:
    def __init__(self, *, ha_version: str, python_version: str) -> None:
        self._ha_version = ha_version
        self._python_version = python_version

    def get_json(self, path: str) -> dict[str, Any]:
        assert path == "/api/diagnostics/config_entry/entry-1"
        return {
            "home_assistant": {
                "python_version": self._python_version,
                "version": self._ha_version,
            }
        }


class _StatesClient:
    def __init__(self, entity_ids: set[str]) -> None:
        self._entity_ids = entity_ids

    def get_json(self, path: str) -> list[dict[str, str]]:
        assert path == "/api/states"
        return [
            {"entity_id": entity_id, "state": "ok"}
            for entity_id in sorted(self._entity_ids)
        ]


def test_smoke_ha_defaults_follow_project_versions(monkeypatch: Any) -> None:
    monkeypatch.delenv("HA_EXPECTED_VERSION_PREFIXES", raising=False)
    monkeypatch.delenv("HA_EXPECTED_PYTHON_PREFIXES", raising=False)
    versions = json.loads(PROJECT_VERSIONS_PATH.read_text(encoding="utf-8"))

    smoke_ha = _load_smoke_ha()

    assert tuple(dict.fromkeys((
        versions["min_homeassistant"].rsplit(".", maxsplit=1)[0] + ".",
        versions["current_homeassistant"].rsplit(".", maxsplit=1)[0] + ".",
    ))) == smoke_ha.EXPECTED_HA_VERSION_PREFIXES
    assert (versions["python"] + ".",) == smoke_ha.EXPECTED_PYTHON_PREFIXES


@pytest.mark.parametrize("version_key", ["min_homeassistant", "current_homeassistant"])
def test_smoke_ha_runtime_check_accepts_supported_minor(
    monkeypatch: Any, version_key: str
) -> None:
    monkeypatch.delenv("HA_EXPECTED_VERSION_PREFIXES", raising=False)
    monkeypatch.delenv("HA_EXPECTED_PYTHON_PREFIXES", raising=False)
    smoke_ha = _load_smoke_ha()
    versions = json.loads(PROJECT_VERSIONS_PATH.read_text(encoding="utf-8"))
    ha_version = versions[version_key].rsplit(".", maxsplit=1)[0] + ".99"

    assert smoke_ha.check_runtime(
        _RuntimeClient(ha_version=ha_version, python_version="3.14.4"),
        "entry-1",
    ) == []


@pytest.mark.parametrize("ha_version", ["2026.5.9", "2026.6.9", "2026.7.4", "2026.8.3", "2026.9.4"])
def test_smoke_ha_runtime_check_rejects_unconfigured_minor(
    monkeypatch: Any, ha_version: str
) -> None:
    monkeypatch.delenv("HA_EXPECTED_VERSION_PREFIXES", raising=False)
    monkeypatch.delenv("HA_EXPECTED_PYTHON_PREFIXES", raising=False)
    smoke_ha = _load_smoke_ha()

    failures = smoke_ha.check_runtime(
        _RuntimeClient(ha_version=ha_version, python_version="3.14.4"),
        "entry-1",
    )

    assert failures == [f"HA version {ha_version} does not match 2026.10.*, 2026.11.*"]


def test_smoke_ha_runtime_check_accepts_a_newer_minor(monkeypatch: Any) -> None:
    monkeypatch.delenv("HA_EXPECTED_VERSION_PREFIXES", raising=False)
    monkeypatch.delenv("HA_EXPECTED_PYTHON_PREFIXES", raising=False)
    smoke_ha = _load_smoke_ha()
    for ha_version in ("2026.12.3", "2027.1.0"):
        assert smoke_ha.check_runtime(
            _RuntimeClient(ha_version=ha_version, python_version="3.14.4"), "entry-1",
        ) == []


def test_smoke_ha_finds_entities_named_after_the_station() -> None:
    smoke_ha = _load_smoke_ha()
    named = {
        "binary_sensor.bticino_c300x_cellar_home_call_active",
        "button.bticino_c300x_cellar_reboot",
        "camera.bticino_c300x_cellar_doorbell_camera",
        "event.bticino_c300x_cellar_station_ring",
        "sensor.bticino_c300x_cellar_device_agent_status",
        "camera.other_doorbell_camera",
    }
    assert smoke_ha.check_entities(_StatesClient(named)) == []
    assert smoke_ha.check_entities(_StatesClient(set(smoke_ha.REQUIRED_ENTITIES))) == []
    failures = smoke_ha.check_entities(_StatesClient(named | {"button.bticino_c300x_cellar_start_ssh"}))
    assert failures == ["redundant BTicino entity/entities still registered: button.bticino_c300x_cellar_start_ssh"]
    failures = smoke_ha.check_entities(_StatesClient(named - {"camera.bticino_c300x_cellar_doorbell_camera"}))
    assert failures == ["missing BTicino entity/entities: camera.bticino_c300x_doorbell_camera"]


def test_smoke_checks_match_the_public_actions() -> None:
    smoke = _load_smoke_ha()
    services = yaml.safe_load(
        (ROOT / "custom_components/bticino_c300x/services.yaml").read_text(encoding="utf-8")
    )
    assert smoke.REQUIRED_SERVICES.issubset(services)
    assert smoke.FORBIDDEN_SERVICES.isdisjoint(services)
    assert "stop_doorbell_video" in smoke.REQUIRED_SERVICES
    assert "button.bticino_c300x_stop_doorbell_video" in smoke.FORBIDDEN_ENTITIES
    assert smoke.REQUIRED_ENTITIES.isdisjoint(smoke.FORBIDDEN_ENTITIES)


def test_smoke_ha_does_not_require_optional_ssh_maintenance_entity() -> None:
    smoke_ha = _load_smoke_ha()

    assert "switch.bticino_c300x_ssh" not in smoke_ha.REQUIRED_ENTITIES
    assert "switch.bticino_c300x_ssh" in smoke_ha.FORBIDDEN_ENTITIES
    assert smoke_ha.check_entities(_StatesClient(set(smoke_ha.REQUIRED_ENTITIES))) == []
