"""One verdict for a quiet station before every automatic restart."""

import subprocess
from pathlib import Path

from native_build import agent_archive

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
WRAPPED = (
    "c300x_call_hub_busy", "c300x_call_hub_quiet", "c300x_camera_update_media_busy", "c300x_announce_busy", "c300x_mic_capture_busy",
    "c300x_http_maintenance_busy", "c300x_monotonic_ms", "c300x_overlay_takeover_pending",
    "c300x_overlay_takeover_reboot_claim", "c100x_activation_tick", "c300x_device_identity_allows_writes",
    "c300x_stock_gui_peer", "c300x_http_send_json", "maintenance_authorized",
)


def test_every_automatic_restart_waits_for_the_same_verdict(tmp_path: Path) -> None:
    binary = tmp_path / "station-busy-test"
    subprocess.run(
        ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", "-Wall", "-Wextra", "-Werror",
         str(NATIVE / "test/station_busy_test.c"), str(agent_archive()), "-pthread", "-ldl",
         "-Wl,--gc-sections," + ",".join(f"--wrap={name}" for name in WRAPPED), "-o", str(binary)],
        check=True, timeout=120,
    )
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10, check=False)
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr


def test_the_agent_restart_for_home_assistant_uses_the_verdict() -> None:
    source = (NATIVE / "src/http.c").read_text()
    start = source.index("static void handle_restart_agent(")
    handler = source[start:source.index("\n}\n", start)]
    assert "only_if_idle && c300x_station_busy(&activity)" in handler
    assert 'error\\":\\"station_busy' in handler and "status.clients" not in handler


def test_the_call_state_is_asked_for_once_the_agent_runs() -> None:
    source = (NATIVE / "src/http_calls.c").read_text()
    tick = source[source.index("void c300x_call_hub_tick("):]
    assert tick.index("now = c300x_monotonic_ms();") < tick.index("ask_station_state_once(hub, now);") < tick.index("\n}\n")
