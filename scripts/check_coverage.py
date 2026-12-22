#!/usr/bin/env python3
"""Run the Python tests and the coverage gates.

The aggregate floor is a repository rule. Home Assistant's test-coverage
rule asks for more than 95% in every integration module. Modules in
BELOW_MODULE_FLOOR do not reach the module floor yet; every other module
must. The summary names every module at or below the floor, and every
listed module that is above it now.

The suite runs on one pytest-xdist worker per logical CPU; most of its time is
spent waiting on agent processes and shell scripts, not on the
CPU. PYTEST_XDIST_AUTO_NUM_WORKERS sets another worker count, for example
on a machine that other jobs share.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MINIMUM_COVERAGE = 95
COMPONENT = "custom_components/bticino_c300x"
# Home Assistant counts a module as covered above this share, not at it.
MODULE_FLOOR = 95
BELOW_MODULE_FLOOR = frozenset({
    "__init__.py",
    "_api_brightness.py",
    "_api_mic.py",
    "_api_panel.py",
    "activation_address.py",
    "agent_restart.py",
    "alarm_state.py",
    "assignments.py",
    "audio_codec_cache.py",
    "binary_sensor.py",
    "blueprint_installer.py",
    "brightness.py",
    "call_unlock.py",
    "camera_dimensions.py",
    "camera_media/capture_binding.py",
    "camera_media/home_call.py",
    "camera_media/ring_preview_ws.py",
    "camera_media/ring_snapshot.py",
    "camera_media/rtsp_url.py",
    "camera_media/scoped_snapshot.py",
    "camera_media/scoped_source.py",
    "camera_media/webrtc_debug.py",
    "camera_media/webrtc_ice_filter.py",
    "camera_media/webrtc_session.py",
    "camera_quality_profiles.py",
    "card_equipment.py",
    "config_flow_activations.py",
    "config_flow_agent.py",
    "config_flow_display_channel.py",
    "config_flow_maintenance.py",
    "config_flow_panel.py",
    "config_flow_panel_order.py",
    "config_flow_qml.py",
    "config_flow_video_setup.py",
    "config_snapshots.py",
    "dashboard_images.py",
    "dashboard_pairing.py",
    "dashboard_select_texts.py",
    "dashboard_visitors.py",
    "device_activations.py",
    "device_ssh_login.py",
    "device_trigger.py",
    "display_settings.py",
    "ha_dashboard_renderer.py",
    "legacy_registry_identity.py",
    "logbook.py",
    "media_history.py",
    "media_history_scoped.py",
    "media_status.py",
    "media_timeline.py",
    "memory_diagnostics.py",
    "model_names.py",
    "panel_access.py",
    "panel_boards.py",
    "panel_c3x2.py",
    "panel_camera.py",
    "panel_canvas.py",
    "panel_card_flow.py",
    "panel_catalog.py",
    "panel_design.py",
    "panel_design_insert.py",
    "panel_design_pages.py",
    "panel_design_search.py",
    "panel_details.py",
    "panel_energy.py",
    "panel_entry.py",
    "panel_hls.py",
    "panel_map.py",
    "panel_map_tiles.py",
    "panel_packets.py",
    "panel_picture_clock.py",
    "panel_session.py",
    "panel_talk.py",
    "panel_tile_import.py",
    "panel_tiles.py",
    "panel_timers.py",
    "panel_todo.py",
    "panel_voice.py",
    "picture_memory.py",
    "qml_status_watch.py",
    "reception_speech.py",
    "repair_flows_frontend.py",
    "repair_station.py",
    "ring_capture.py",
    "ring_capture_ledger.py",
    "runtime_activations.py",
    "runtime_device_user.py",
    "runtime_display.py",
    "runtime_display_watchers.py",
    "runtime_manager.py",
    "scoped_camera_stills.py",
    "select_mqtt.py",
    "sensor_metric_base.py",
    "setup_reads.py",
    "snapshots.py",
    "station_maintenance.py",
    "switch_busy_tone.py",
    "switch_save_images.py",
    "use_cases/reception.py",
    "visitor_journal_media.py",
    "visitor_press.py",
})


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        report = Path(temp) / "coverage.json"
        tests = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--numprocesses=logical",
                # Work stealing keeps the long shell and sanitizer files from
                # leaving one worker running alone at the end.
                "--dist=worksteal",
                f"--cov={COMPONENT}",
                "--cov-report=term-missing:skip-covered",
                f"--cov-report=json:{report}",
                f"--cov-fail-under={MINIMUM_COVERAGE}",
                "-q",
            ],
            check=False,
            cwd=ROOT,
        ).returncode
        if not report.exists():
            return tests or 1
        files = json.loads(report.read_text(encoding="utf-8"))["files"]
    problems = module_problems(files, modules())
    write_summary(files, modules())
    for problem in problems:
        sys.stderr.write(f"{problem}\n")
    return tests or int(bool(problems))


def modules() -> list[str]:
    """Every integration module, relative to the component."""

    component = ROOT / COMPONENT
    return sorted(str(path.relative_to(component)) for path in component.rglob("*.py"))


def _counts(files: Mapping[str, object], module: str) -> tuple[int, int] | None:
    entry = files.get(f"{COMPONENT}/{module}")
    if not isinstance(entry, Mapping):
        return None
    summary = entry["summary"]
    return int(summary["covered_lines"]), int(summary["num_statements"])


def above_floor(counts: tuple[int, int] | None) -> bool:
    if counts is None:
        return False
    covered, statements = counts
    return not statements or 100 * covered > MODULE_FLOOR * statements


def module_problems(files: Mapping[str, object], names: list[str]) -> list[str]:
    """What the coverage report breaks of the module rules."""

    problems = [
        f"{module} is listed but does not exist"
        for module in sorted(BELOW_MODULE_FLOOR)
        if module not in names
    ]
    for module in names:
        counts = _counts(files, module)
        if module not in BELOW_MODULE_FLOOR and not above_floor(counts):
            problems.append(f"{module} needs more than {MODULE_FLOOR}% coverage, has {_text(counts)}")
    return problems


def listed_above_floor(files: Mapping[str, object], names: list[str]) -> list[str]:
    """Listed modules that are above the floor in this report.

    They are named, not failed: the share of covered lines depends on the
    Home Assistant version and the optional packages in the environment, so
    a module can pass here and stay below the floor in another job. Take it
    off the list once every job shows it above the floor.
    """

    return [
        module
        for module in sorted(BELOW_MODULE_FLOOR)
        if module in names and above_floor(_counts(files, module))
    ]


def _text(counts: tuple[int, int] | None) -> str:
    return "no data" if counts is None else f"{counts[0]}/{counts[1]} lines"


def write_summary(files: Mapping[str, object], names: list[str]) -> None:
    """List modules below the floor and listed ones above it, also in CI."""

    below = [module for module in names if not above_floor(_counts(files, module))]
    lines = [
        "## Home Assistant module coverage",
        f"{len(below)} of {len(names)} modules are at or below {MODULE_FLOOR}%.",
    ]
    if below:
        lines += ["", "| Module | Lines covered |", "| --- | --- |"]
        lines += [f"| `{module}` | {_text(_counts(files, module))} |" for module in below]
    if listed := listed_above_floor(files, names):
        lines += [
            "",
            f"Listed in BELOW_MODULE_FLOOR but above {MODULE_FLOOR}% now: {len(listed)}.",
            "",
            "| Module | Lines covered |",
            "| --- | --- |",
        ]
        lines += [f"| `{module}` | {_text(_counts(files, module))} |" for module in listed]
    text = "\n".join(lines) + "\n"
    sys.stdout.write(text)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as out:
            out.write(text)


if __name__ == "__main__":
    sys.exit(main())
