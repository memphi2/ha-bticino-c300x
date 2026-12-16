"""Device-captured ring sequences, replayed against the real agent code.

The binary runs the agent's event loop, video state and media bridge with a
fake flexisip/station on loopback and fake bus frames; see
native_agent/test/ring_replay_test.c.
"""

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive, sources_naming

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
WRAPPED = (
    "c300x_device_user_smartphone_ring_ha", "c300x_device_user_route_revision",
    "c300x_device_user_media_identity", "c300x_device_media_takeover",
    "c300x_device_media_start", "c300x_device_media_stop", "c300x_device_media_local_high",
    "c300x_audio_codec_device_is_pcmu", "c300x_monotonic_ms",
    "dlopen", "dlsym", "dlclose", "bind", "c300x_mqtt_publish_event",
    "c300x_video_bridge_station_busy", "c300x_media_gop_reset", "c300x_media_sip_send_bye",
    "send_rtsp_response", "c300x_video_bridge_client_disconnected", "c300x_video_bridge_media_starting",
    "c300x_media_sip_poll_message", "c300x_media_sip_send_all", "c300x_openwebnet_send",
)
CASES = {
    "smartphone_ring_route": 0, "ring_receiver_unregister": 0,
    "scoped_unknown": 0,
    "scoped_default_alias": 1, "scoped_default_station_joins": 1, "scoped_default_changed": 0, "scoped_other_qualified": 1,
    **{f"scoped_archive_{kind}": 0 for kind in (
        "comment", "cdata", "nested", "malformed", "nul", "changed", "learned", "conf_comment", "conf_real",
    )},
    **{f"scoped_default_deny_{why}": 0 for why in (
        "sibling", "duplicate", "camera", "override", "seen", "conf", "missing", "partial", "overflow",
    )},
    "scoped_video_timeout": 1, "scoped_generation_revoked": 0, "scoped_busy": 0,
    "scoped_sip_register_403": 0, "scoped_sip_answer_486": 1, "scoped_sip_answer_timeout": 1,
    "scoped_retry_after_refusal": 3,
    "scoped_bad_audio_suite": 1, "scoped_bad_video_suite": 1, "scoped_bad_video_tag": 1,
    "scoped_bad_video_key": 1,
    "scoped_neg_first_audio_declined": 1, "scoped_neg_first_audio_accepted": 1,
    "scoped_neg_late_listener": 1, "scoped_neg_late_camera": 1,
    "ring_preview_neg_audio": 0,
    "scoped_auth": 0, "scoped_disappears": 0,
    "scoped_bus_switch": 1,
    "scoped_ring_talkback": 1, "scoped_ring_talkback_unit": 1, "scoped_talk": 1,
    "scoped_ring_register": 0, "scoped_ring_admit": 1,
    "scoped_after_unanswered_ring": 1, "scoped_after_ring_preview_left": 1,
    "scoped_after_home_call_station_hangup": 2, "scoped_after_home_call_ha_hangup": 2,
    "scoped_sip_change": 1,
    "generic_unusable_answer": 1, "scoped_gate": 2, "scoped_audio": 2, "scoped_audio_unit": 2, "scoped_audio_unit_camera": 1, "ring_audio_unit": 0, "ring_audio_invite": 0, "ring_video_invite": 0, "audio_unit_other_indoor": 0, "scoped_tvcc": 1, "scoped_vde": 1,
    "scoped_join_fixed": 1, "scoped_station_audio_once": 1, "scoped_view_bye": 1, "scoped_direct_pull": 1, "scoped_direct_pull_other": 1,
    "scoped_station_takes_unit": 2, "scoped_station_takes_camera": 2, "scoped_station_joins_default": 1, "scoped_join_shared": 1,
    "scoped_takeover_parked": 2, "scoped_join_video_only": 1, "scoped_join_starting": 1,
    "scoped_snapshot_gate": 2, "scoped_snapshot_tvcc": 1,
    "named_camera": 1,
    "camera_archive_reappears": 0,
    "display_answer": 0, "display_answer_end_lost": 1, "unanswered": 0, "display_other_mid_ring": 0, "caller_changes_mid_press": 0, "ha_answer": 0, "two_units": 0,
    "lifecycle_unanswered": 0, "lifecycle_ha_answer_ha_hangup": 0, "ha_answered_call_kept": 0,
    "ring_preview_exact": 0,
    "sip_high_ring": 0, "ring_low_flip_on": 0, "unit_view_low": 1, "unit_view_high": 1,
    "ring_answer_three_rtsp_clients": 0,
    "ring_answer_takes_the_entrance_preview_place": 0,
    "lifecycle_station_answer_station_hangup": 0, "lifecycle_ha_answer_station_hangup": 0,
    "lifecycle_ondemand_view": 1, "live_quality_kept": 1, "ondemand_units": 4, "refused_answer_then_station": 0,
    "call_id_lengths": 0, "pending_unit_video": 1, "boot_id_at_start": 0,
    "capture_answer_checks_press": 0,
    "capture_without_caller_frame": 0,
    "ignored_caller_units": 0,
    **{f"ring_audio_invite_{case}": 0 for case in ("repeat", "conflict", "video_caller", "retired", "plain", "qualified")},
    "ring_preview_teardown_after_cancel": 0,
    "pending_unit_repeat_press": 0,
    "display_answer_without_preview": 0, "app_answer_end_frame_first": 0,
    "display_answer_end_lost_call": 0, "answer_before_caller": 0,
    "abandoned_answer_then_station": 0, "view_is_current": 1,
    "station_busy_bus_end": 2, "station_busy_timeout": 2,
    "station_freed_before_486": 2, "station_freed_after_486": 2,
    "station_unit_default_answers": 1, "station_unit_fallback": 4, "scoped_station_heard": 4,
    "station_unit_fallback_fails": 2, "station_unit_conf_default": 1, "view_wait_ring": 1,
    "station_unit_default_listed": 1, "station_unit_default_rang": 1, "scoped_station_ring_ends": 3,
    "view_unit_no_answer": 2, "view_unit_retry_wait": 3, "scoped_station_wait": 3, "scoped_start_failure_kept": 4,
    "door_contacts": 0, "intercom_calls": 0, "audio_unit_frames": 0, "unit_switch_during_play": 2, "unviewable_unit_during_view": 1,
    "lost_first_register": 0, "view_during_bus_ring": 1, "agent_answer_is_ha": 0, "own_ring_answer_is_ha": 0,
    "view_close_keeps_ring": 1, "display_view_end_keeps_ring": 0, "display_view_hangup": 0,
    "unanswered_bus_ring_end_frame": 0, "display_answered_hangup": 0, "bus_ring_hangup_during_view": 1, "view_state6_during_bus_ring": 1,
}


def ring_register_timing() -> tuple[int, int]:
    """The ring leg's wait for the REGISTER answer and its retry pause, in seconds."""
    source = (NATIVE / "src/media_bridge.c").read_text(encoding="utf-8")
    registration = source[source.index("static bool send_ring_registration("):]
    registration = registration[:registration.index("\n}\n")]
    reply = re.findall(r"read_message\(fd, response, sizeof\(response\), (\d+)\)", registration)
    retry = re.findall(r"^#define RING_RETRY_SECONDS (\d+)$", source, re.MULTILINE)
    assert len(reply) == 1 and len(retry) == 1, "ring REGISTER timing moved in media_bridge.c"
    return int(reply[0]), int(retry[0])


def build_replay(directory: Path, sanitize: bool, *, local_profile: bool = False) -> Path:
    """Build the replay binary and the station files its cases read into directory."""
    reply_seconds, retry_seconds = ring_register_timing()
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    binary = directory / "ring-replay"
    camera_station = binary.parent / "camera-station"
    camera_station.mkdir()
    archive = camera_station / "cameras.xml"
    archive.write_text('<archive><obj cid="10061" dev="2"><ist where="1#2" descr="Side &amp; rear"/>'
                       '<ist where="96" descr="Out of range"/><ist cid="10060" where="3"/></obj>'
                       '<obj cid="10051" dev="2"><ist where="4" descr="Path"/></obj>'
                       '<!-- <obj cid="10061" dev="2"><ist where="9"/></obj> --></archive>')
    identity = binary.parent / "identity.xml"
    identity.write_text("<root><webserver_type>C300X</webserver_type><ver_webserver>1.7.19</ver_webserver></root>")
    if local_profile:
        identity = Path("identity.xml")
        flags.extend(['-DC300X_C100X_DISPLAY_MARKER="adapter"', '-DC300X_QT5_DISPLAY_MARKER="qt5"',
                      '-DC300X_VIEW_MODULES_PATH="modules.json"'])
    build = subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g",
            '-DC300X_CAMERA_ARCHIVE_PATH="cameras.xml"', f'-DC300X_DEVICE_INFO_XML="{identity}"',
            '-DC300X_ARCHIVE_XML_PATH="doors.xml"', '-DC300X_CONF_XML_PATH="station.xml"',
            f'-DC300X_FIRMWARE_INFO_XML="{identity}"',
            "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
            "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
            f"-DAGENT_RING_REPLY_SECONDS={reply_seconds}", f"-DAGENT_RING_RETRY_SECONDS={retry_seconds}",
            *(f"-Wl,--wrap={name}" for name in WRAPPED), *flags,
            str(NATIVE / "test/ring_replay_test.c"),
            *sources_naming("C300X_CAMERA_ARCHIVE_PATH", "C300X_DEVICE_INFO_XML", "C300X_ARCHIVE_XML_PATH",
                            "C300X_CONF_XML_PATH", "C300X_FIRMWARE_INFO_XML", "C300X_VIEW_MODULES_PATH", exclude=("http",)),
            str(agent_archive(sanitize=sanitize, exclude=("http",))),
            "-pthread", "-ldl", "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=180,
    )
    assert build.returncode == 0, build.stderr
    return binary


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def replay_binary(request, tmp_path_factory):
    return build_replay(tmp_path_factory.mktemp("ring-replay"), request.param)


@pytest.mark.parametrize(("case", "invites"), CASES.items())
def test_ring_replay(replay_binary, case, invites, tmp_path):
    cwd = replay_binary.parent / "camera-station" if case in {"named_camera", "camera_archive_reappears"} else replay_binary.parent
    # A case that writes its own station files runs in its own directory.
    if case.startswith(("scoped_", "ring_audio_invite")) or case in {
        "unit_view_low", "ring_audio_unit", "audio_unit_other_indoor", "ring_video_invite", "ignored_caller_units",
    }:
        cwd = tmp_path
        (cwd / "cameras.xml").write_bytes((replay_binary.parent / "camera-station/cameras.xml").read_bytes())
    if case in {"scoped_gate", "scoped_audio", "scoped_talk", "scoped_ring_talkback_unit", "scoped_join_fixed", "scoped_station_audio_once", "scoped_view_bye", "scoped_join_shared",
                "scoped_direct_pull", "scoped_direct_pull_other", "scoped_after_unanswered_ring", "scoped_after_ring_preview_left",
                "scoped_after_home_call_station_hangup", "scoped_after_home_call_ha_hangup",
                "scoped_station_takes_unit", "scoped_station_takes_camera", "scoped_station_joins_default", "scoped_snapshot_gate",
                "scoped_takeover_parked", "scoped_join_video_only", "scoped_join_starting", "scoped_station_wait", "scoped_start_failure_kept",
                "unit_view_low"}:
        (cwd / "doors.xml").write_text("<archive/>")
        (cwd / "station.xml").write_text("<configuratore><setup><vdes><communication><p_default><dev>2</dev>"
                                       "<address>0</address></p_default></communication></vdes></setup></configuratore>")
    if case.startswith("scoped_neg_") or case in {
        "scoped_audio_unit", "scoped_audio_unit_camera", "ring_audio_unit", "audio_unit_other_indoor", "scoped_retry_after_refusal",
    }:
        # A tester's C300X 1.7.x: three units, "Scala A" at 23 without a camera.
        (cwd / "doors.xml").write_text('<archive><obj id="10050" cid="10050" dev="2"><ist where="0" descr="Esterna"/>'
                                       '<ist where="1" descr="Atrio"/><ist where="3" descr="Scala A"/></obj></archive>')
        # The station itself at 112 (dev 1, address 12), as in its view frames.
        default = 3 if case == "scoped_neg_late_listener" else 0
        (cwd / "station.xml").write_text("<configuratore><setup><vdes><communication><dev>1</dev><address>12</address>"
                                       f"<p_default><dev>2</dev><address>{default}</address></p_default>"
                                       "</communication></vdes></setup></configuratore>")
        if case in {"scoped_audio_unit_camera", "scoped_neg_late_camera"}:
            (cwd / "outdoor-units-media").write_text("23 0\n")
    if case.startswith("ring_audio_invite") or case == "ring_video_invite":
        # The same units; this station's default unit is 23, without a camera.
        side = ('<ist where="1#2"/><ist where="1#3"/>' if case.endswith(("_plain", "_qualified"))
                else '<ist where="1" descr="Atrio"/>')
        (cwd / "doors.xml").write_text('<archive><obj id="10050" cid="10050" dev="2"><ist where="0" descr="Esterna"/>'
                                       f'{side}<ist where="3" descr="Scala A"/></obj></archive>')
        (cwd / "station.xml").write_text("<configuratore><setup><vdes><communication><dev>1</dev><address>12</address>"
                                       "<p_default><dev>2</dev><address>3</address></p_default>"
                                       "</communication></vdes></setup></configuratore>")
    if case == "intercom_calls":
        # The owner's station: where 11 (dev 1, address 1), its default unit 20.
        cwd = tmp_path
        (cwd / "station.xml").write_text("<configuratore><setup><vdes><communication><dev>1</dev><address>1</address>"
                                         "<p_default><dev>2</dev><address>0</address></p_default>"
                                         "</communication></vdes></setup></configuratore>")
    if case.startswith("station_unit_") or case in {"scoped_station_heard", "scoped_station_ring_ends"}:
        cwd = tmp_path
        listed = case not in {"station_unit_conf_default", "scoped_station_heard"}
        both = '<ist where="0"/>' if case == "station_unit_default_listed" else ""
        rows = f'<obj id="10050" cid="10050" dev="2">{both}<ist where="1"/></obj>' if listed else ""
        (cwd / "doors.xml").write_text(f"<archive>{rows}</archive>")
        default = 1 if case == "station_unit_conf_default" else 0
        (cwd / "station.xml").write_text("<configuratore><setup><vdes><communication><p_default><dev>2</dev>"
                                       f"<address>{default}</address></p_default></communication></vdes></setup></configuratore>")
        if case == "scoped_station_heard":
            (cwd / "outdoor-units-seen").write_text("21 21\n")
    if case.startswith("scoped_archive_"):
        kind = case.removeprefix("scoped_archive_")
        row = '<ist where="1#3" descr="Gate > path"/>'
        commented = f"<!--{row}-->"
        wrap = '<archive><obj cid="10050" dev="2">{}</obj></archive>'
        replacement = {"cdata": f"<![CDATA[{row}]]>", "nested": f"<wrapper>{row}</wrapper>"}
        archive = wrap.format(row if kind in {"changed", "malformed", "nul"} else replacement.get(kind, commented))
        if kind == "malformed":
            archive += "<trailing"
        if kind == "nul":
            archive += "\0junk"
        (cwd / "doors.xml").write_text(archive)
        (cwd / "changed.xml").write_text(wrap.format(commented))
        if kind == "learned":
            (cwd / "outdoor-units-seen").write_text("21_3 21#3\n")
        if kind.startswith("conf_"):
            default = "<p_default><dev>2</dev><address>1</address></p_default>"
            if kind == "conf_comment":
                default = f"<!--{default}-->"
            (cwd / "station.xml").write_text(
                f"<configuratore><setup><vdes><communication>{default}</communication></vdes></setup></configuratore>"
            )
    if case.startswith("scoped_default_") or case == "scoped_other_qualified":
        default = "<p_default><dev>2</dev><address>0</address></p_default>"
        conf = f"<configuratore><setup><vdes><communication>{default}</communication></vdes></setup></configuratore>"
        if case.endswith("_conf"):
            conf = conf.replace(default, f"<!--{default}--><wrapper>{default}</wrapper>")
        if not case.endswith("_missing"):
            (cwd / "station.xml").write_text(conf)
        rows = '<ist where="0#2"/><ist where="0" cid="10060"/><ist where="1#3"/>'
        if case.endswith("_sibling"):
            rows += '<ist where="0#3"/>'
        if case.endswith("_duplicate"):
            rows += '<ist where="0#2"/>'
        if case.endswith("_overflow"):
            rows += '<ist where="7"/>' * 130
        extra = '<obj id="10061" cid="10061" dev="2"><ist where="0" descr="Other"/></obj>' if case.endswith("_camera") else ""
        if case.endswith("_partial"):
            extra = '<obj id="99999"><ist where="0"/></obj>'
        archive = f'<archive><obj id="10050" cid="10050" dev="2">{rows}</obj>{extra}</archive>'
        (cwd / "doors.xml").write_text(archive)
        (cwd / "changed.xml").write_text(archive.replace('where="0#2"', 'where="0#3"'))
        if case.endswith("_seen"):
            (cwd / "outdoor-units-seen").write_text("20 20#4\n")
    result = subprocess.run([str(replay_binary), case], cwd=cwd, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"ondemand_invites={invites}" in result.stdout
    if (case.startswith("scoped_snapshot_") or case in {"sip_high_ring", "unit_view_low", "unit_view_high"}) and shutil.which("ffmpeg"):
        frame = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(cwd / "snapshot.h264"), "-frames:v", "1",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True, capture_output=True, timeout=10,
        ).stdout
        assert len(frame) == 16 * 16 * 3
        assert all(r > 245 and g < 8 and b < 8 for r, g, b in zip(frame[::3], frame[1::3], frame[2::3], strict=True))


def test_the_idle_ring_leg_sleeps_until_its_next_keepalive(replay_binary):
    """The ring leg woke every second to look at two timers: 250 wake-ups in
    250 idle seconds, on a station that idles nearly always. It waits until
    the next keepalive (10 s) or REGISTER (240 s) is due; a stop shuts its
    socket down and a ring makes it readable, so neither waits for a timer."""
    result = subprocess.run([str(replay_binary), "ring_leg_idle"], cwd=replay_binary.parent,
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    seen = {key: int(value) for key, value in re.findall(r"(\w+)=(-?\d+)", result.stdout)}
    assert seen["idle_seconds"] == 250
    # Simulated time, exact on any host: a wake-up per keepalive, both intervals kept.
    assert seen["keepalives"] == 24 and seen["wakeups"] == 25, seen
    assert seen["longest_wait_ms"] == 10_000 and seen["register_after_ms"] == 240_000, seen
    # Real time: what ended the leg's long wait, not how fast the host was.
    assert seen["ring_wait_ms"] > 1000 and seen["stop_wait_result"] < 0, seen
    assert seen["stop_ms"] < ring_register_timing()[0] * 1000, seen
    assert seen["ondemand_invites"] == 0


# One ring at a one-unit station (bus ring, a ring copy, the caller frame,
# HA's answer, the station's frames, an unlock, the station's BYE): the
# events without the call fields the agent adds since 3.1.0. Produced by
# running the same case on work/3.0.0 (659b32a9).
SINGLE_UNIT_TYPES_3_0_0 = [
    "doorbell.pressed", "doorbell.view_requested", "doorbell.view_requested",
    "door_unlock.started", "door_unlock.ended", "doorbell.media.closed",
]
SINGLE_UNIT_SHA256_3_0_0 = "3a01987cc2670aae10c0a63a66bee1677941c8390e72e87acf332801686574a6"


def test_a_one_unit_station_gets_the_events_of_3_0_0(replay_binary):
    result = subprocess.run([str(replay_binary), "single_unit_as_3_0_0"], capture_output=True, text=True,
                            timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = [line for line in result.stdout.splitlines() if line.startswith("event ")]
    assert [line.split(" ", 2)[1] for line in lines] == SINGLE_UNIT_TYPES_3_0_0
    bridges = [json.loads(line.split(" ", 2)[2]).get("video", {}).get("bridge", {}) for line in lines]
    assert [bridge.get("max_clients") for bridge in bridges] == [1, 3, 3, None, None, 1]
    assert [bridge.get("ring_preview_sharing") for bridge in bridges] == [
        False, True, True, None, None, False,
    ]
    # A ring is no view a connection could join: bridge.view, new since 3.1.0, is null.
    assert [bridge.get("view", "absent") for bridge in bridges] == [None, None, None, "absent", "absent", None]
    # Keep the 3.0.0 fingerprint intact except for the verified client limit and the view.
    legacy_lines = [
        (line.replace('"max_clients":3', '"max_clients":2', 1) if bridge.get("ring_preview_sharing") else line)
        .replace('"view":null,', "", 1)
        for line, bridge in zip(lines, bridges, strict=True)
    ]
    digest = hashlib.sha256("".join(line + "\n" for line in legacy_lines).encode()).hexdigest()
    assert digest == SINGLE_UNIT_SHA256_3_0_0, "\n".join(lines)
