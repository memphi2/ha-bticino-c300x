"""Check the media contracts shared by the station agent and Home Assistant."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OFFER = {
    "video": {
        "codecs": [
            "AV1/90000",
            "VP8/90000",
            "H264/90000",
            "H265/90000"
        ],
        "crypto_suites": [
            "AEAD_AES_128_GCM",
            "AES_CM_128_HMAC_SHA1_80",
            "AEAD_AES_256_GCM",
            "AES_256_CM_HMAC_SHA1_80"
        ],
        "payloads": [
            "96",
            "97",
            "98",
            "99"
        ]
    },
    "audio": {
        "codecs": [
            "opus/48000/2",
            "speex/16000",
            "speex/8000",
            "telephone-event/48000",
            "telephone-event/16000",
            "telephone-event/8000"
        ],
        "crypto_suites": [
            "AEAD_AES_128_GCM",
            "AES_CM_128_HMAC_SHA1_80",
            "AEAD_AES_256_GCM",
            "AES_256_CM_HMAC_SHA1_80"
        ],
        "payloads": [
            "96",
            "97",
            "98",
            "0",
            "8",
            "101",
            "99",
            "100"
        ]
    }
}


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


CALL_ACTION_ROUTE = 'f"/api/v1/calls/{quote(call_id, safe=\'\')}/actions/{action}"'


def collect_code_checks(mode: str, root: Path = ROOT) -> list[Check]:
    media_bridge = _read(root / "native_agent" / "src" / "media_bridge.c")
    event_payload = _read(root / "native_agent" / "src" / "event_payload.c")
    http = _read(root / "native_agent" / "src" / "http.c")
    webhook = _read(root / "custom_components" / "bticino_c300x" / "webhook.py")
    camera = _read(root / "custom_components" / "bticino_c300x" / "camera.py")
    api = _read_api_sources(root)
    const = _read(root / "custom_components" / "bticino_c300x" / "const.py")
    state_model = _read(
        root
        / "custom_components"
        / "bticino_c300x"
        / "frontend"
        / "c300x-state-model.js"
    )
    card_actions = _read(
        root
        / "custom_components"
        / "bticino_c300x"
        / "frontend"
        / "c300x-card-actions.js"
    )

    ring_invite = _section(
        media_bridge,
        "static void handle_ring_invite",
        "static bool ring_sleep_seconds",
    )
    ring_loop = _section(
        media_bridge,
        "static void ring_media_loop",
        "static void handle_ring_invite",
    )
    rtsp_body = _section(
        media_bridge,
        "static void handle_rtsp_client",
        "static int create_rtsp_listener",
    )
    signaling = _read(root / "native_agent" / "src" / "media_ring_signaling.c")
    ring_sdp = _section(signaling, "bool build_ring_sdp", "bool send_ring_response")
    answer_bridge = _section(
        media_bridge,
        "bool c300x_media_ring_call_answer",
        "void c300x_media_ring_call_hangup",
    )

    checks: list[Check] = []
    if mode in ("all", "on_demand"):
        checks.extend(_collect_on_demand_code_checks(media_bridge, root))
    if mode in ("all", "home_call"):
        checks.extend(_collect_home_call_code_checks(media_bridge, root))
    if mode not in ("all", "ring_call"):
        return checks

    checks.extend([
        Check("code.native.early_media_delay", "#define RING_EARLY_MEDIA_DELAY_MS 300" in media_bridge),
        Check("code.native.preview_audio_inactive", 'audio_active ? "" : "a=inactive\\r\\n"' in ring_sdp),
        Check("code.native.answer_recvonly", '"a=recvonly\\r\\n"' in ring_sdp),
        Check("code.native.trying_before_ringing", _ordered(ring_invite, '100, "Trying"', '180, "Ringing"')),
        Check("code.native.ringing_before_progress", _ordered(ring_invite, '180, "Ringing"', '183, "Session progress"')),
        Check("code.native.answer_response_in_ring_loop", 'send_ring_response(bridge, sip_fd, invite, 200, "Ok"' in ring_loop),
        Check("code.native.preview_not_closed_before_answer", "shutdown_ring_preview_clients_locked(bridge);" not in ring_loop),
        Check("code.native.answer_stream_sharing_allowed", "ring_answer_stream_sharing_allowed_locked(&g_bridge)" in rtsp_body),
        Check(
            "code.native.preview_not_closed_after_answer_stream_play",
            "shutdown_ring_preview_clients_except_locked" not in rtsp_body
            and "close_preview_after_play" not in rtsp_body,
        ),
        Check(
            "code.native.teardown_waits_for_client_close",
            "RTSP_TEARDOWN_CLOSE_WAIT_SECONDS" in rtsp_body
            and "teardown_seen = true;" in rtsp_body
            and "slot_index = -1;" in rtsp_body,
        ),
        Check("code.native.answer_uses_ring_request", "request_ring_answer_if_active(&g_bridge)" in answer_bridge),
        Check("code.native.silence_uses_answer_payload", "send_media_audio_silence_payload_type(" in ring_loop),
        Check(
            "code.native.ring_event_payload_module_used",
            "c300x_event_payload_build_doorbell_state" in event_payload
            and "c300x_event_payload_build_data_json(" in http,
        ),
        Check("code.event_payload.pressed_supported", 'strcmp(event_type, "doorbell.pressed") == 0' in event_payload),
        Check("code.event_payload.closed_supported", 'strcmp(event_type, "doorbell.media.closed") == 0' in event_payload),
        Check("code.event_payload.view_supported", 'strcmp(event_type, "doorbell.view_requested") == 0' in event_payload),
        Check("code.event_payload.ring_event_pending", "ring_event_pending" in event_payload),
        Check("code.event_payload.exposes_ring_media_active", '\\"ring_media_active\\":%s' in event_payload),
        Check("code.event_payload.exposes_preview_sharing", '\\"ring_preview_sharing\\":%s' in event_payload),
        Check("code.webhook.forwards_video_bridge", 'event_data["bridge"] = dict(bridge)' in webhook),
        Check("code.webhook.forwards_media_owner", '"media_owner",' in webhook),
        Check("code.camera.preview_path_available", 'DEFAULT_VIDEO_STREAM_PATH = "/doorbell-video"' in const),
        Check("code.camera.answered_path_available", '"/doorbell"' in camera),
        # 3.1.0: answer and hang-up name the call (/api/v1/calls/{call_id}/actions/...).
        Check("code.api.answer_action", CALL_ACTION_ROUTE in api and '_call_action(call_id, "answer", unit)' in api),
        Check("code.api.hangup_action", CALL_ACTION_ROUTE in api and '_call_action(call_id, "hangup", unit)' in api),
        Check("code.state_model.ring_pending_answerable", 'mediaState === "ring_pending"' in state_model),
        Check("code.state_model.preview_answerable", 'mediaState === "ring_preview_active"' in state_model),
        Check("code.card.answer_service", '"answer_call"' in card_actions),
        Check("code.card.hangup_service", '"hangup_call"' in card_actions),
    ])
    return checks


def report_checks(checks: list[Check], *, verbose: bool = False) -> None:
    failed = [check for check in checks if not check.ok]
    for check in checks:
        if verbose or not check.ok:
            suffix = f" {check.detail}" if check.detail else ""
            sys.stdout.write(f"{'ok' if check.ok else 'FAIL'} {check.name}{suffix}\n")
    sys.stdout.write(f"checks={len(checks)} failed={len(failed)}\n")


def _collect_on_demand_code_checks(media_bridge: str, root: Path) -> list[Check]:
    setup_body = _section(
        media_bridge,
        "static bool send_sip_setup",
        "static void close_home_call_fds_locked",
    )
    rtsp_body = _section(
        media_bridge,
        "static void handle_rtsp_client",
        "static int create_rtsp_listener",
    )
    api = _read_api_sources(root)
    camera = _read(root / "custom_components" / "bticino_c300x" / "camera.py")
    const = _read(root / "custom_components" / "bticino_c300x" / "const.py")
    checks = _collect_media_code_checks(
        setup_body,
        {"video": OFFER["video"]},
        prefix="code.on_demand.offer",
    )
    checks.extend(
        [
            Check(
                "code.on_demand.offer.audio.codec_switch",
                "const bool use_pcmu = bridge_audio_codec_is_pcmu(bridge);" in setup_body,
            ),
            Check(
                "code.on_demand.offer.audio.dynamic_media_line",
                '"m=audio %d RTP/SAVP %s\\r\\n"' in setup_body,
            ),
            Check(
                "code.on_demand.offer.audio.pcmu_only_speech",
                '? "0 100"' in setup_body
                and '"a=rtpmap:0 PCMU/8000\\r\\n"' in setup_body
                and '"a=rtpmap:100 telephone-event/8000\\r\\n"' in setup_body,
            ),
            Check(
                "code.on_demand.offer.audio.legacy_non_pcmu_offer",
                ': "96 97 98 0 8 101 99 100"' in setup_body
                and '"a=rtpmap:96 opus/48000/2\\r\\n"' in setup_body
                and '"a=rtpmap:97 speex/16000\\r\\n"' in setup_body
                and '"a=rtpmap:98 speex/8000\\r\\n"' in setup_body,
            ),
            Check("code.on_demand.recvonly", '"a=recvonly\\r\\n"' in setup_body),
            Check(
                "code.on_demand.instance_uuid_scope",
                'bridge_instance_uuid(bridge, bridge->ondemand_instance_uuid, "ondemand"'
                in setup_body,
            ),
            Check(
                "code.on_demand.default_preview_path",
                'DEFAULT_VIDEO_STREAM_PATH = "/doorbell-video"' in const,
            ),
            Check("code.on_demand.audio_rtsp_path", 'path = self._audio_stream_path' in camera),
            Check("code.on_demand.activate_action", "/api/v1/video/doorbell/actions/activate" in api),
            Check("code.on_demand.stop_action", "/api/v1/video/doorbell/actions/stop" in api),
            Check("code.on_demand.rtsp_teardown", 'strcmp(method, "TEARDOWN") == 0' in rtsp_body),
            Check("code.on_demand.teardown_stops_last_client", "remaining_clients == 0" in rtsp_body),
            Check(
                "code.on_demand.no_static_pcma_rtpmap",
                '"a=rtpmap:8 PCMA/8000\\r\\n"' not in setup_body,
            ),
        ]
    )
    return checks


def _collect_home_call_code_checks(media_bridge: str, root: Path) -> list[Check]:
    home_call_body = _section(
        media_bridge,
        "static bool build_home_call_sdp",
        "static bool send_home_call_register",
    )
    rtsp_body = _section(
        media_bridge,
        "static void handle_rtsp_client",
        "static int create_rtsp_listener",
    )
    api = _read_api_sources(root)
    camera = _read(root / "custom_components" / "bticino_c300x" / "camera.py")
    checks = _collect_media_code_checks(
        home_call_body,
        {"audio": OFFER["audio"]},
        prefix="code.home_call.offer",
    )
    checks.extend(
        [
            Check("code.home_call.audio_only", '"m=video' not in home_call_body),
            Check(
                "code.home_call.instance_uuid_scope",
                "bridge_instance_uuid(bridge, bridge->home_call_instance_uuid"
                in media_bridge,
            ),
            Check(
                "code.home_call.state_events",
                "dispatch_home_call_state_event" in media_bridge
                and "home_call.started" in media_bridge
                and "home_call.answered" in media_bridge
                and "home_call.ended" in media_bridge,
            ),
            Check("code.home_call.start_action", "/api/v1/calls/home/actions/start" in api),
            Check("code.home_call.stop_action", "/api/v1/calls/home/actions/stop" in api),
            Check("code.home_call.audio_rtsp_path", "async_prepare_home_call_rtsp_stream" in camera),
            Check("code.home_call.rtsp_media_request", "request_home_call_media_if_active" in rtsp_body),
            Check("code.home_call.rtsp_teardown", 'strcmp(method, "TEARDOWN") == 0' in rtsp_body),
        ]
    )
    return checks


def _collect_media_code_checks(
    body: str,
    expected: dict[str, Any],
    *,
    prefix: str,
) -> list[Check]:
    checks: list[Check] = []
    for kind, expected_media in expected.items():
        payloads = " ".join(expected_media["payloads"])
        checks.append(
            Check(
                f"{prefix}.{kind}.media_line",
                f'"m={kind} %d RTP/SAVP {payloads}\\r\\n"' in body,
            )
        )
        for codec in expected_media["codecs"]:
            checks.append(
                Check(
                    f"{prefix}.{kind}.codec.{codec}",
                    '"a=rtpmap:' in body and f" {codec}\\r\\n" in body,
                )
            )
        for index, suite in enumerate(expected_media["crypto_suites"], start=1):
            checks.append(
                Check(
                    f"{prefix}.{kind}.crypto.{suite}",
                    f'"a=crypto:{index} {suite} inline:%s\\r\\n"' in body,
                )
            )
    return checks


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_api_sources(root: Path) -> str:
    # The client class is split across api.py + its domain mixin modules; scan
    # them together so endpoint checks find methods wherever they now live.
    api_dir = root / "custom_components" / "bticino_c300x"
    parts = ["api.py", "_api_media.py", "_api_maintenance.py", "_api_device.py", "_api_content.py"]
    return "".join(_read(api_dir / name) for name in parts)


def _section(text: str, start: str, end: str) -> str:
    start_index = text.index(start)
    return text[start_index : text.index(end, start_index)]


def _ordered(text: str, first: str, second: str) -> bool:
    return first in text and second in text and text.index(first) < text.index(second)


if __name__ == "__main__":
    checks = collect_code_checks("all")
    report_checks(checks)
    raise SystemExit(int(any(not check.ok for check in checks)))
