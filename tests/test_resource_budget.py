from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files"],
        capture_output=True,
        check=True,
        text=True,
    )
    return [ROOT / line for line in result.stdout.splitlines() if line]


def test_native_agent_http_module_stays_within_interim_budget() -> None:
    """Keep pressure on the remaining monolithic native HTTP module."""

    path = ROOT / "native_agent" / "src" / "http.c"

    assert path.stat().st_size <= 172_000
    assert path.read_text(encoding="utf-8").count("\n") <= 4_300


def test_extracted_http_modules_have_separate_budgets() -> None:
    limits = {
        "http_runtime.h": (5_300, 150),
        "http_messages.c": (33_000, 950),
        "message_store.c": (25_000, 780),
        "http_mqtt_settings.c": (32_000, 860),
        "http_settings.c": (19_500, 450),
        "http_update.c": (16_000, 440),
        "http_video_status.c": (19_500, 480),
        "http_request.c": (7_000, 240),
        "http_response.c": (3_000, 110),
        # Reserve loopback GUI slots even when network clients fill the pool.
        "http_clients.c": (4_300, 135),
        "subscription_events.c": (3_500, 120),
        "subscription_events.h": (1_100, 35),
        "http_client_input.c": (2_000, 60),
        "callback_queue.c": (6_500, 220),
        "http_auth.c": (5_500, 165),
        "http_maintenance.c": (8_000, 220),
        "qml_recovery.c": (1_000, 30),
        "http_device_user.c": (13_000, 340),
        "http_service_commands.c": (10_000, 285),
        "http_audio_codec.c": (4_500, 110),
        # Status, apply and restore of the IPv4 and the IPv6 firewall block, one implementation.
        "firewall_routes.c": (27_500, 850),
        "http_camera_quality.c": (3_500, 85),
        "camera_quality.c": (7_500, 230),
        "camera_settings.c": (3_000, 100),
        "camera_quality_body.c": (4_000, 110),
        "announce.c": (9_500, 250),
        "http_announce.c": (3_500, 100),
        "announce_file.c": (5_500, 160),
        "announce_device.c": (4_500, 110),
        "announce_leftover.c": (2_500, 70),
        "announce_frames.c": (2_000, 50),
        "mic_capture.c": (8_500, 250),
        "mic_capture_device.c": (8_000, 220),
        "mic_capture_script.c": (7_000, 130),
        "mic_capture_leftover.c": (2_500, 70),
        "http_mic_capture.c": (3_000, 80),
        "mic_cue.c": (1_500, 45),
        "mic_cue.h": (2_500, 45),
        "device_file.c": (5_500, 210),
        "openwebnet_async.c": (6_500, 215),
        "openwebnet_waiters.c": (2_500, 95),
        "http_setup_page.c": (14_500, 95),
        "request_worker.c": (5_000, 160),
        "request_queue.c": (1_500, 55),
        "video_control.c": (5_000, 165),
        "http_media_actions.c": (7_500, 210),
        "http_ring_status.c": (4_000, 110),
        "http_identity.c": (4_500, 130),
        "proc_probe.c": (2_000, 80),
        "http_ui_preferences.c": (2_000, 45),
        "c100x_activation.c": (18_000, 440),
        "c100x_payload.c": (1_000, 30),
        "c100x_reboot_gate.c": (2_000, 60),
        "http_c100x_display.c": (3_500, 90),
        "http_c100x_display_api.c": (4_500, 100),
        "station_view_unit.c": (5_000, 130),
        "view_start_failure.c": (5_000, 130),
        "station_view_rule.c": (3_000, 70),
        "station_view_store.c": (2_500, 70),
        "station_view_status.c": (1_800, 35),
        "station_view_learn.c": (2_800, 70),
        "station_view_evidence.c": (3_000, 85),
        "media_srtp.c": (15_500, 470),
        "media_ids.c": (5_500, 200),
        "file_atomic.c": (1_600, 60),
        # One intercom call from the bus frames and the station's call state.
        "intercom_call.c": (10_500, 300),
        # The intercom bus frames the tracker reads.
        "intercom_frame.c": (2_500, 80),
        "intercom_address.c": (2_000, 55),
        "intercom_follow.c": (2_300, 65),
        # What the call route calls: a unit, the general call or the pager.
        "intercom_target.c": (3_000, 80),
        # The station calls one of its internal intercom units on request.
        "http_intercom.c": (5_500, 150),
        # The station ends its live intercom call on request.
        "http_intercom_hangup.c": (4_500, 120),
    }
    for name, (size, lines) in limits.items():
        path = ROOT / "native_agent" / "src" / name
        assert path.stat().st_size <= size, name
        assert path.read_text(encoding="utf-8").count("\n") <= lines, name


def test_live_camera_modules_have_separate_budgets() -> None:
    limits = {
        "livecam_rtsp.c": (17_000, 480),
        "livecam_sdp.c": (2_500, 70),
        "livecam_request.c": (2_000, 55),
        "livecam_rtp.c": (4_000, 125),
        "livecam_player.c": (5_500, 150),
        "livecam_feed.c": (5_500, 160),
        "livecam_plane.c": (6_500, 215),
        "livecam.c": (9_500, 240),
        "http_livecam.c": (7_000, 160),
        # The smart home panel: its session, its upload and its routes.
        "panel_host.c": (8_000, 215),
        "panel_session.c": (5_000, 135),
        "panel_reconnect.c": (4_000, 115),
        "panel_upload.c": (9_500, 270),
        "http_panel.c": (7_000, 185),
    }
    for name, (size, lines) in limits.items():
        path = ROOT / "native_agent" / "src" / name
        assert path.stat().st_size <= size, name
        assert path.read_text(encoding="utf-8").count("\n") <= lines, name


def test_native_agent_capabilities_module_stays_small() -> None:
    source = ROOT / "native_agent" / "src" / "capabilities.c"
    header = ROOT / "native_agent" / "src" / "capabilities.h"
    assert source.stat().st_size <= 11_000
    assert source.read_text(encoding="utf-8").count("\n") <= 200
    assert header.stat().st_size <= 1_500


def test_native_agent_device_profile_module_stays_small() -> None:
    source = ROOT / "native_agent" / "src" / "device_profile.c"
    header = ROOT / "native_agent" / "src" / "device_profile.h"
    assert source.stat().st_size <= 3_500
    assert source.read_text(encoding="utf-8").count("\n") <= 90
    assert header.stat().st_size <= 4_000


def test_native_mqtt_output_modules_stay_bounded() -> None:
    limits = {
        "mqtt_bridge.c": (21_000, 730),
        "mqtt_bridge.h": (2_000, 80),
        "mqtt_output.c": (3_000, 100),
        "mqtt_output.h": (1_500, 40),
    }
    for name, (size, lines) in limits.items():
        path = ROOT / "native_agent/src" / name
        assert path.stat().st_size <= size, name
        assert path.read_text(encoding="utf-8").count("\n") <= lines, name


def test_native_agent_event_payload_module_stays_small() -> None:
    """Keep the event payload extraction from growing into another HTTP module."""

    path = ROOT / "native_agent" / "src" / "event_payload.c"

    assert path.stat().st_size <= 9_000
    assert path.read_text(encoding="utf-8").count("\n") <= 300


def test_native_agent_json_util_module_stays_small() -> None:
    """Keep shared JSON helpers outside the HTTP monolith."""

    source = ROOT / "native_agent" / "src" / "json_util.c"
    header = ROOT / "native_agent" / "src" / "json_util.h"

    assert source.stat().st_size <= 7_500
    assert source.read_text(encoding="utf-8").count("\n") <= 230
    assert header.stat().st_size <= 1_500
    assert header.read_text(encoding="utf-8").count("\n") <= 40


def test_native_agent_media_bridge_stays_within_interim_budget() -> None:
    """Keep pressure on the remaining media bridge monolith."""

    path = ROOT / "native_agent" / "src" / "media_bridge.c"

    assert path.stat().st_size <= 192_000
    assert path.read_text(encoding="utf-8").count("\n") <= 4_900


def test_media_transport_and_signaling_modules_stay_focused() -> None:
    for name, size, lines in (
        ("media_ring_signaling.c", 7_700, 255),
        ("media_rtp_transport.c", 4_500, 155),
        ("media_talkback.c", 22_500, 680),
    ):
        source = ROOT / "native_agent/src" / name
        assert source.stat().st_size <= size, name
        assert source.read_text(encoding="utf-8").count("\n") <= lines, name


def test_native_agent_media_audio_module_stays_small() -> None:
    """Keep the extracted audio helper from becoming another media bridge."""

    path = ROOT / "native_agent" / "src" / "media_audio.c"

    assert path.stat().st_size <= 5_000
    assert path.read_text(encoding="utf-8").count("\n") <= 180


def test_native_agent_media_sip_module_stays_small() -> None:
    """Keep SIP/SDP parsing outside the media bridge monolith."""

    source = ROOT / "native_agent" / "src" / "media_sip.c"
    header = ROOT / "native_agent" / "src" / "media_sip.h"

    assert source.stat().st_size <= 10_000
    assert source.read_text(encoding="utf-8").count("\n") <= 330
    assert header.stat().st_size <= 2_500
    assert header.read_text(encoding="utf-8").count("\n") <= 80


def test_native_agent_device_patch_io_module_stays_small() -> None:
    source = ROOT / "native_agent" / "src" / "device_patch_io.c"
    header = ROOT / "native_agent" / "src" / "device_patch_io.h"

    assert source.stat().st_size <= 9_000
    assert source.read_text(encoding="utf-8").count("\n") <= 260
    assert header.stat().st_size <= 3_000
    assert header.read_text(encoding="utf-8").count("\n") <= 90


def test_large_python_modules_stay_within_interim_budget() -> None:
    """Catch accidental HA-side module bloat before it reaches a release."""

    oversized = [
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "custom_components" / "bticino_c300x").glob("*.py")
        if path.stat().st_size > 75_000
    ]

    assert oversized == []
    # camera.py keeps headroom: the Home Call of the station camera lives in
    # its own module, which stays a small one.
    home_call = ROOT / "custom_components" / "bticino_c300x" / "camera_media" / "home_call.py"
    assert home_call.stat().st_size <= 10_000

    # api.py only assembles the client from its _api_*.py parts and re-exports
    # their names; keep it that small so the client class does not grow back
    # into a god-object.
    api_py = ROOT / "custom_components" / "bticino_c300x" / "api.py"
    assert api_py.stat().st_size <= 5_000


def test_tracked_runtime_payload_budget_excludes_generated_archives() -> None:
    """Repository releases must not keep generated archives or device payload blobs."""

    forbidden_suffixes = {
        ".7z",
        ".apk",
        ".bin",
        ".deb",
        ".ext4",
        ".fwz",
        ".gz",
        ".img",
        ".ipk",
        ".o",
        ".rpm",
        ".so",
        ".tar",
        ".tgz",
        ".xz",
        ".zip",
    }
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in _tracked_files()
        if path.suffix.lower() in forbidden_suffixes
    ]

    assert offenders == []
