#!/usr/bin/env python3
"""Smoke-test the installed integration against a supported HA test host."""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from check_reporting import report_failures

DOMAIN = "bticino_c300x"
ROOT = Path(__file__).resolve().parents[1]
PROJECT_VERSIONS_PATH = ROOT / "project-versions.json"
PROJECT_VERSIONS = json.loads(PROJECT_VERSIONS_PATH.read_text(encoding="utf-8"))


def _version_minor_prefix(version: str) -> str:
    return version.rsplit(".", maxsplit=1)[0] + "."


def _dedupe_prefixes(prefixes: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(prefixes))


def _expected_ha_version_prefixes() -> tuple[str, ...]:
    return _dedupe_prefixes((
        _version_minor_prefix(str(PROJECT_VERSIONS["min_homeassistant"])),
        _version_minor_prefix(str(PROJECT_VERSIONS["current_homeassistant"])),
    ))


def _expected_python_prefixes() -> tuple[str]:
    return (str(PROJECT_VERSIONS["python"]) + ".",)


EXPECTED_HA_VERSION_PREFIXES = _dedupe_prefixes(tuple(
    prefix.strip()
    for prefix in os.environ.get(
        "HA_EXPECTED_VERSION_PREFIXES",
        ",".join(_expected_ha_version_prefixes()),
    ).split(",")
    if prefix.strip()
))
EXPECTED_PYTHON_PREFIXES = tuple(
    prefix.strip()
    for prefix in os.environ.get(
        "HA_EXPECTED_PYTHON_PREFIXES",
        ",".join(_expected_python_prefixes()),
    ).split(",")
    if prefix.strip()
)
REQUIRED_SERVICES = {
    "activate_doorbell_video",
    "stop_doorbell_video",
    "answer_call",
    "hangup_call",
    "send_alert",
    "play_message",
    "start_home_call",
    "stop_home_call",
}
FORBIDDEN_SERVICES = {
    "start_ssh", "unlock_door", "stair_light", "reboot", "reload_gui",
    "alarm_command", "run_action", "entrance_action", "list_video_sources",
    "play_latest_voice_memo", "play_latest_video_message",
}
# Entity ids carry the station's device name after the integration prefix
# (camera.bticino_c300x_<station>_doorbell_camera); these are their endings.
REQUIRED_ENTITIES = {
    "binary_sensor.bticino_c300x_home_call_active",
    "button.bticino_c300x_reboot",
    "camera.bticino_c300x_doorbell_camera",
    "event.bticino_c300x_station_ring",
    "sensor.bticino_c300x_device_agent_status",
}
FORBIDDEN_ENTITIES = {
    "button.bticino_c300x_stop_doorbell_video",
    "button.bticino_c300x_start_ssh",
    "switch.bticino_c300x_ssh",
}
BAD_STATES = {"disconnected", "unavailable", "unknown"}


def main() -> int:
    base_url = os.environ.get("HA_TEST_URL", "").rstrip("/")
    token = os.environ.get("HA_TEST_ACCESS_TOKEN", "")
    if not base_url or not token:
        sys.stderr.write("FAIL: HA_TEST_URL and HA_TEST_ACCESS_TOKEN are required\n")
        return 2

    client = HaClient(base_url, token)
    failures: list[str] = []

    entry_id = find_config_entry_id(client)
    if not entry_id:
        failures.append("BTicino C300X/C100X config entry is missing")
    else:
        failures.extend(check_runtime(client, entry_id))

    failures.extend(check_services(client))
    failures.extend(check_entities(client))

    if failures:
        return report_failures(failures)

    sys.stdout.write(
        "HA smoke passed: supported Home Assistant/Python runtime, "
        "BTicino C300X/C100X entities/services OK\n"
    )
    return 0


class HaClient:
    """Small stdlib-only HA REST client for CI/local smoke checks."""

    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def get_json(self, path: str) -> Any:
        request = urllib.request.Request(
            f"{self._base_url}{path}",
            headers=self._headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raise RuntimeError(f"{path} returned HTTP {err.code}") from err
        except urllib.error.URLError as err:
            raise RuntimeError(f"{path} request failed") from err


def find_config_entry_id(client: HaClient) -> str | None:
    data = client.get_json("/api/config/config_entries/entry")
    entries = data if isinstance(data, list) else data.get("entries", [])
    for entry in entries:
        if isinstance(entry, dict) and entry.get("domain") == DOMAIN:
            entry_id = entry.get("entry_id")
            return str(entry_id) if entry_id else None
    return None


def _minor(version: str) -> tuple[int, int] | None:
    parts = version.split(".")
    try:
        return int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return None


def _supported_ha(version: str) -> bool:
    """A configured minor, or one newer than the oldest supported."""

    if version.startswith(EXPECTED_HA_VERSION_PREFIXES):
        return True
    if "HA_EXPECTED_VERSION_PREFIXES" in os.environ:
        return False
    found, oldest = _minor(version), _minor(str(PROJECT_VERSIONS["min_homeassistant"]))
    return found is not None and oldest is not None and found >= oldest


def check_runtime(client: HaClient, entry_id: str) -> list[str]:
    data = client.get_json(f"/api/diagnostics/config_entry/{entry_id}")
    home_assistant = data.get("home_assistant", {})
    version = str(home_assistant.get("version", ""))
    python_version = str(home_assistant.get("python_version", ""))
    failures: list[str] = []
    if not _supported_ha(version):
        failures.append(
            f"HA version {version or '<missing>'} does not match "
            f"{', '.join(f'{prefix}*' for prefix in EXPECTED_HA_VERSION_PREFIXES)}"
        )
    if not python_version.startswith(EXPECTED_PYTHON_PREFIXES):
        failures.append(
            f"HA Python {python_version or '<missing>'} does not match "
            f"{', '.join(f'{prefix}*' for prefix in EXPECTED_PYTHON_PREFIXES)}"
        )
    return failures


def check_services(client: HaClient) -> list[str]:
    service_payload = client.get_json("/api/services")
    services = {
        item.get("domain"): set((item.get("services") or {}).keys())
        for item in service_payload
        if isinstance(item, dict)
    }
    domain_services = services.get(DOMAIN, set())
    failures: list[str] = []
    missing = sorted(REQUIRED_SERVICES - domain_services)
    if missing:
        failures.append(f"missing BTicino service(s): {', '.join(missing)}")
    forbidden = sorted(FORBIDDEN_SERVICES & domain_services)
    if forbidden:
        failures.append(f"redundant BTicino service(s) still registered: {', '.join(forbidden)}")
    return failures


def _matching(wanted: str, entity_ids: list[str]) -> list[str]:
    """Entity ids of this integration with the wanted ending, with or without a station name."""

    domain, name = wanted.split(".", 1)
    ending = name.removeprefix(DOMAIN + "_")
    pattern = re.compile(rf"{re.escape(domain)}\.{DOMAIN}_(?:[a-z0-9_]+_)?{re.escape(ending)}")
    return [entity_id for entity_id in entity_ids if pattern.fullmatch(entity_id)]


def check_entities(client: HaClient) -> list[str]:
    states: dict[str, dict[str, Any]] = {
        item["entity_id"]: item
        for item in client.get_json("/api/states")
        if isinstance(item, dict) and isinstance(item.get("entity_id"), str)
    }
    ids = sorted(states)
    failures: list[str] = []
    missing = sorted(wanted for wanted in REQUIRED_ENTITIES if not _matching(wanted, ids))
    if missing:
        failures.append(f"missing BTicino entity/entities: {', '.join(missing)}")
    present_forbidden = sorted(found for wanted in FORBIDDEN_ENTITIES for found in _matching(wanted, ids))
    if present_forbidden:
        failures.append(
            "redundant BTicino entity/entities still registered: "
            + ", ".join(present_forbidden)
        )
    for wanted in sorted(REQUIRED_ENTITIES):
        if wanted.startswith("button."):
            continue
        for entity_id in _matching(wanted, ids):
            state = str(states[entity_id].get("state", ""))
            if state in BAD_STATES:
                failures.append(f"{entity_id} is {state}")
    return failures


if __name__ == "__main__":
    sys.exit(main())
