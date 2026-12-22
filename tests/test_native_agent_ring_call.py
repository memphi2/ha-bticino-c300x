from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read_ring_signaling() -> str:
    return (ROOT / "native_agent/src/media_ring_signaling.c").read_text()


def _read_talkback() -> str:
    src = ROOT / "native_agent/src"
    return (src / "media_talkback.c").read_text() + (src / "media_talkback.h").read_text()


def _read_media_bridge() -> str:
    return (ROOT / "native_agent" / "src" / "media_bridge.c").read_text(
        encoding="utf-8"
    )


def _read_media_audio() -> str:
    return (ROOT / "native_agent" / "src" / "media_audio.c").read_text(
        encoding="utf-8"
    )


def test_native_agent_ring_receiver_matches_captured_sip_media_flow() -> None:
    media_bridge = _read_media_bridge()
    media_audio = _read_media_audio()
    video_rtsp = (ROOT / "native_agent" / "src" / "video_rtsp.c").read_text(
        encoding="utf-8"
    )
    ring_invite_body = media_bridge[
        media_bridge.index("static void handle_ring_invite") :
        media_bridge.index("static bool ring_sleep_seconds")
    ]
    ring_thread_body = media_bridge[
        media_bridge.index("static void *ring_receiver_thread") :
        media_bridge.index("static void *sip_monitor_thread")
    ]
    ring_media_loop_body = media_bridge[
        media_bridge.index("static void ring_media_loop") :
        media_bridge.index("static void handle_ring_invite")
    ]
    ring_preview_share_body = media_bridge[
        media_bridge.index("static bool ring_preview_sharing_allowed_locked") :
        media_bridge.index("static void sync_rtsp_audio_enabled_locked")
    ]
    talkback = _read_talkback()
    ring_talkback_body = talkback[
        talkback.index("static bool forward_ring_talkback_packet") :
        talkback.index("static bool forward_home_call_talkback_packet")
    ]
    talkback_proxy_body = talkback[
        talkback.index("void *talkback_proxy_thread") :
    ]

    ports = (ROOT / "native_agent/src/media_ring_signaling.h").read_text()
    assert "#define RING_AUDIO_RTP_PORT 17030" in ports
    assert "#define RING_AUDIO_RTCP_PORT 17031" in ports
    assert "#define RING_VIDEO_RTP_PORT 16718" in ports
    assert "#define RING_VIDEO_RTCP_PORT 16719" in ports
    assert "#define RING_AUDIO_PAYLOAD_TYPE 96" in talkback
    assert "#define RING_EARLY_MEDIA_DELAY_MS 300" in media_bridge
    assert "#define RING_TALKBACK_SILENCE_GRACE_MS (MEDIA_AUDIO_PACKET_MS * 2)" in talkback
    assert "#define RING_UNANSWERED_MEDIA_IDLE_TIMEOUT_MS 300000" in media_bridge
    assert "#define RING_ANSWERED_MEDIA_IDLE_TIMEOUT_MS 30000" in media_bridge
    assert "#define PCMU_PAYLOAD_TYPE 0" in (ROOT / "native_agent/src/media_audio_out.c").read_text()
    assert '#define C300X_RTSP_AUDIO_CODEC "PCMU/8000"' in (
        ROOT / "native_agent" / "src" / "video_rtsp.h"
    ).read_text(encoding="utf-8")
    assert "bridge->ring_call_active" in ring_preview_share_body
    assert "bridge->ring_media_active" in ring_preview_share_body
    assert "!bridge->ring_audio_active" in ring_preview_share_body
    assert "!bridge->ring_answered" in ring_preview_share_body
    assert "!bridge->ring_call_stop" in ring_preview_share_body
    assert "static bool ring_answer_stream_sharing_allowed_locked" in ring_preview_share_body
    assert "(bridge->ring_answer_requested || bridge->ring_answered)" in ring_preview_share_body
    assert "static bool rtsp_client_sharing_allowed_locked" in ring_preview_share_body
    assert "strstr(message, \"sip:alluser@\")" in ring_thread_body
    assert ring_invite_body.index('100, "Trying"') < ring_invite_body.index(
        '180, "Ringing"'
    )
    assert ring_invite_body.index('180, "Ringing"') < ring_invite_body.index(
        '183, "Session progress"'
    )
    assert ring_invite_body.index('183, "Session progress"') < ring_invite_body.index(
        "ring_media_loop("
    )
    assert ring_invite_body.index("bridge->ring_call_active = true;") < (
        ring_invite_body.index('100, "Trying"')
    )
    assert ring_invite_body.index("bridge->ring_media_active = false;") < (
        ring_invite_body.index('183, "Session progress"')
    )
    assert ring_invite_body.index('183, "Session progress"') < (
        ring_invite_body.index("bridge->ring_media_active = true;")
    )
    assert ring_invite_body.index('183, "Session progress"') < (
        ring_invite_body.index("c300x_video_bridge_ring_media_started(bridge->video, 0)")
    )
    ring_media_started_body = video_rtsp[
        video_rtsp.index("void c300x_video_bridge_ring_media_started") :
        video_rtsp.index("void c300x_video_bridge_media_stopped")
    ]
    assert "c300x_video_dispatch_event(video, \"doorbell.pressed\", \"{}\", 0);" in (
        ring_media_started_body
    )
    assert "if (!include_audio)" in ring_media_started_body
    assert ring_media_started_body.index("if (!include_audio)") < (
        ring_media_started_body.index(
            "c300x_video_dispatch_event(video, \"doorbell.pressed\", \"{}\", 0);"
        )
    )
    assert ring_media_started_body.index(
        "pthread_mutex_unlock(&video->mutex);"
    ) < ring_media_started_body.index(
        "c300x_video_dispatch_event(video, \"doorbell.pressed\", \"{}\", 0);"
    )
    assert "build_ring_sdp(sdp_early" in ring_invite_body
    assert "build_ring_sdp(sdp_answer" in ring_invite_body
    assert "bridge->ring_srtp_state = srtp_ready ? &srtp : NULL;" in ring_invite_body
    assert "start_talkback_proxy(bridge)" in ring_invite_body
    # The ring must not wait for a session start that holds the lifecycle lock.
    assert "media_lifecycle_mutex" not in ring_invite_body
    signaling = _read_ring_signaling()
    # Ring answer is codec-configurable: the audio m-line payload is %s
    # (speex "96" by default, PCMU "0" opt-in), the speex rtpmap+fmtp are one
    # literal, and PCMU has its own rtpmap.
    assert '"m=audio %d RTP/SAVP %s 101\\r\\n"' in signaling
    assert 'use_pcmu ? "0" : "96"' in signaling
    assert '"a=rtpmap:96 speex/8000\\r\\na=fmtp:96 vbr=on\\r\\n"' in signaling
    assert '"a=rtpmap:0 PCMU/8000\\r\\n"' in signaling
    assert '"a=inactive\\r\\n"' in signaling
    assert '"m=video %d RTP/SAVP 96\\r\\n"' in signaling
    assert '"a=recvonly\\r\\n"' in signaling
    assert "c300x_media_sip_parse_sdp_sdes_key(invite, \"\\r\\nm=audio \"" in ring_invite_body
    assert "c300x_media_sip_parse_sdp_sdes_key(invite, \"\\r\\nm=video \"" in ring_invite_body
    assert "media_srtp_init_inbound(&srtp" in ring_invite_body
    assert "srtp_unprotect" in media_bridge
    assert "speex_decode_audio_frame(" in media_bridge
    assert "c300x_audio_level_to_pcmu(samples, pcmu_payload, RTSP_AUDIO_FRAME_SAMPLES, door_level)" in media_bridge
    assert "unsigned char c300x_pcmu_encode(" in media_audio
    assert "payload_type == RING_AUDIO_PAYLOAD_TYPE" in media_bridge
    assert "payload_type == MEDIA_AUDIO_PAYLOAD_TYPE" in media_bridge
    assert "payload_type == C300X_TALKBACK_RTP_PAYLOAD_TYPE" not in media_bridge[
        media_bridge.index("static bool rtsp_audio_payload_is_speex_8khz") :
        media_bridge.index("static bool forward_rtsp_audio_pcmu_packet")
    ]
    assert "if (answer_requested && !answered)" in ring_media_loop_body
    assert "shutdown_ring_preview_clients_locked(bridge);" not in ring_media_loop_body
    assert 'send_ring_response(bridge, sip_fd, invite, 200, "Ok"' in ring_media_loop_body
    assert ring_media_loop_body.index('send_ring_response(bridge, sip_fd, invite, 200, "Ok"') < (
        ring_media_loop_body.index("bridge->ring_answered = true;")
    )
    assert "bridge->ring_audio_active = true;" in ring_media_loop_body
    assert "pthread_cond_broadcast(&bridge->ready_cond);" in ring_media_loop_body
    assert "c300x_video_bridge_ring_media_started(bridge->video, 1)" in ring_media_loop_body
    assert "long long last_inbound_activity = started_at;" in ring_media_loop_body
    assert "rtsp_clients = rtsp_client_count_locked(bridge);" in ring_media_loop_body
    assert ring_media_loop_body.count("last_inbound_activity = c300x_monotonic_ms();") >= 5
    assert "RING_ANSWERED_MEDIA_IDLE_TIMEOUT_MS" in ring_media_loop_body
    assert "RING_UNANSWERED_MEDIA_IDLE_TIMEOUT_MS" in ring_media_loop_body
    assert "(!answered || rtsp_clients <= 0)" in ring_media_loop_body
    assert ring_media_loop_body.index("now - last_inbound_activity") < (
        ring_media_loop_body.index("if (now >= next_sip_keepalive)")
    )
    assert "send_media_audio_silence_payload_type(" in ring_media_loop_body
    assert "bridge->ring_srtp_state == srtp" in ring_media_loop_body
    assert "send_queued_talkback_payload_locked(" in ring_media_loop_body
    assert ") && !ring_talkback_recent_locked(bridge, now)" in ring_media_loop_body
    assert "RING_AUDIO_PAYLOAD_TYPE" in ring_media_loop_body
    assert "bridge->ring_last_talkback_ms = 0;" in ring_invite_body
    assert "bridge->ring_last_talkback_ms = c300x_monotonic_ms();" in ring_talkback_body
    assert "return ring_active;" in ring_talkback_body
    assert "protect_and_send_srtp(" in ring_talkback_body
    assert "TALKBACK_TARGET_PORT" not in ring_talkback_body
    assert talkback_proxy_body.index("udp_talkback_peer_allowed") < (
        talkback_proxy_body.index("!forward_ring_talkback_packet")
    )
    assert "sendto(target_fd" not in talkback_proxy_body


def test_native_agent_allows_compatible_ondemand_audio_rtsp_start_sharing() -> None:
    media_bridge = _read_media_bridge()
    rtsp_clients_header = (
        ROOT / "native_agent" / "src" / "media_rtsp_clients.h"
    ).read_text(encoding="utf-8")
    guard_header = (ROOT / "native_agent" / "src" / "media_session_guard.h").read_text(
        encoding="utf-8"
    )
    register_body = media_bridge[
        media_bridge.index("static bool register_rtsp_client_locked") :
        media_bridge.index("static void rtsp_note_request")
    ]
    describe_body = media_bridge[
        media_bridge.index('if (strcmp(method, "DESCRIBE") == 0)') :
        media_bridge.index('} else if (strcmp(method, "SETUP") == 0)')
    ]
    sharing_body = media_bridge[
        media_bridge.index("static bool ondemand_audio_stream_sharing_allowed_locked") :
        media_bridge.index("static bool rtsp_client_sharing_allowed_locked")
    ]

    assert "active_clients > 0 && !rtsp_client_sharing_allowed_locked" not in register_body
    assert "active_clients >= C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS" in register_body
    assert "evict_parked_rtsp_client_locked(bridge)" in register_body
    assert "ondemand_audio_stream_sharing_allowed_locked(&g_bridge)" in describe_body
    assert "rtsp_existing_clients_compatible_locked(" in describe_body
    assert "if (!slot->described)" in rtsp_clients_header
    assert "slot->described = true;" in describe_body
    assert "&& wants_audio" in describe_body
    assert "&& !preview_path" in describe_body
    assert "&& !recorder" in describe_body
    assert "&& compatible_shared_path" in describe_body
    assert "ondemand_audio_stream_sharing_active_locked" in sharing_body
    assert "&& (bridge->media_active || bridge->media_starting)" in sharing_body
    assert "&& bridge->rtsp_audio_enabled" in sharing_body
    assert "c300x_media_session_guard_blocks_start(&bridge->ondemand_guard)" in sharing_body
    assert "c300x_media_session_guard_t" in guard_header


def test_native_agent_ring_mode_is_separate_from_on_demand_streaming() -> None:
    media_bridge = _read_media_bridge()
    device_media = (ROOT / "native_agent" / "src" / "device_media.c").read_text(
        encoding="utf-8"
    )
    setup_body = media_bridge[
        media_bridge.index("static bool send_sip_setup") :
        media_bridge.index("static void close_home_call_fds_locked")
    ]
    start_pos = media_bridge.index(
        "static bool start_media_session(media_bridge_t *bridge) {"
    )
    start_body = media_bridge[
        start_pos : media_bridge.index("static void stop_media_session", start_pos)
    ]
    stop_pos = media_bridge.index(
        "static void stop_media_session(bool close_client, bool explicit_stop) {"
    )
    stop_body = media_bridge[
        stop_pos : media_bridge.index("static bool stop_ring_session", stop_pos)
    ]
    rtsp_body = media_bridge[
        media_bridge.index("static void handle_rtsp_client") :
        media_bridge.index("static int create_rtsp_listener")
    ]

    media_ids = (ROOT / "native_agent" / "src" / "media_ids.c").read_text(encoding="utf-8")
    signaling = _read_ring_signaling()
    assert "RING_APP_INSTANCE_UUID" not in media_bridge + signaling + media_ids
    assert re.search(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        media_bridge + signaling + media_ids,
    ) is None
    assert '"ha-bticino-c300x:sip-instance:"' in media_ids
    assert "c300x_sha256_strings3(MEDIA_INSTANCE_UUID_NAMESPACE, mode, seed, digest)" in media_ids
    assert 'bridge_instance_uuid(bridge, bridge->ondemand_instance_uuid, "ondemand"' in media_bridge
    assert 'bridge_instance_uuid(bridge, bridge->ring_instance_uuid, "ring"' in signaling
    assert 'bridge_instance_uuid(bridge, bridge->home_call_instance_uuid, "home_call"' in media_bridge
    assert "ring_forwarding_allows_registration" not in setup_body
    assert "ring_forwarding_allows_registration" not in start_body
    assert "bridge_instance_uuid(bridge, bridge->ondemand_instance_uuid" in setup_body
    assert '"m=audio %d RTP/SAVP %s\\r\\n"' in setup_body
    assert '? "0 100"' in setup_body
    assert '"m=video %d RTP/SAVP 96 97 98 99\\r\\n"' in setup_body
    assert 'scoped ? "m=video %d RTP/SAVP 98\\r\\n"' in setup_body
    assert 'a=rtpmap:96 AV1/90000\\r\\n' in setup_body
    assert setup_body.count('"a=crypto:1 AEAD_AES_128_GCM inline:%s\\r\\n"') >= 2
    assert setup_body.count('"a=crypto:2 AES_CM_128_HMAC_SHA1_80 inline:%s\\r\\n"') >= 2
    assert setup_body.count('"a=crypto:3 AEAD_AES_256_GCM inline:%s\\r\\n"') >= 2
    assert setup_body.count('"a=crypto:4 AES_256_CM_HMAC_SHA1_80 inline:%s\\r\\n"') >= 2
    assert "c300x_device_media_start(bridge->config, quality)" in media_bridge
    assert "c300x_device_media_takeover(bridge->config, quality, wait_for_ondemand_video, &video_wait)" in start_body
    assert start_body.index("if (!start_talkback_proxy(bridge))") < start_body.index(
        "if (!c300x_device_media_takeover(bridge->config, quality, wait_for_ondemand_video, &video_wait))"
    )
    ondemand_media_body = media_bridge[
        media_bridge.index("static void *ondemand_media_thread") :
        media_bridge.index("static bool send_sip_setup")
    ]
    assert "c300x_device_media_stop();" not in ondemand_media_body
    assert "c300x_device_media_takeover" not in ondemand_media_body
    takeover_body = device_media[
        device_media.index("bool c300x_device_media_takeover") :
    ]
    # The takeover waits for the station's stream, never for a fixed time and
    # never with a media stop; its timing is pinned by
    # test_native_device_media_deadline.py and test_native_media_takeover.py.
    assert "SETTLE" not in device_media
    assert "c300x_device_media_stop" not in takeover_body
    assert "nanosleep" not in takeover_body
    assert "wait_video(context," in takeover_body
    assert '#include "media_base64.h"' in media_bridge
    assert '#include "time_util.h"' in media_bridge
    assert "static bool base64_encode(" not in media_bridge
    assert "static long long monotonic_ms" not in media_bridge
    assert stop_body.index("c300x_media_sip_send_bye(") < stop_body.index("if (relay_started)")
    assert stop_body.index("c300x_media_sip_send_bye(") < stop_body.index(
        "c300x_device_media_stop(g_bridge.config, media_quality);"
    )
    assert "request_ring_answer_if_active" not in start_body
    assert "sdp_audio_video" in rtsp_body
    assert "sdp_ring_audio_video" in rtsp_body
    assert "sdp_home_call_audio" in rtsp_body
    assert '"m=audio 0 RTP/AVP 0\\r\\n"' in rtsp_body
    assert '"a=rtpmap:0 PCMU/8000\\r\\n"' in rtsp_body
    assert '"m=audio 0 RTP/AVP 8 0\\r\\n"' in rtsp_body
    assert '"a=rtpmap:8 PCMA/8000\\r\\n"' in rtsp_body
    assert '"a=rtpmap:0 PCMU/8000\\r\\n"' in rtsp_body
    assert '"a=control:streamid=2\\r\\n"' in rtsp_body
    backchannel_sdp = (
        '"m=audio 0 RTP/AVP 8 0\\r\\n"\n'
        '                "a=rtpmap:8 PCMA/8000\\r\\n"\n'
        '                "a=rtpmap:0 PCMU/8000\\r\\n"\n'
        '                "a=control:streamid=2\\r\\n"\n'
        '                "a=sendonly\\r\\n"'
    )
    # The station path, the answered ring (with and without video), the Home Call.
    assert media_bridge.count(backchannel_sdp) == 4
    assert "ring_no_video ? sdp_ring_audio" in rtsp_body
    assert "c300x_media_rtsp_read(" in rtsp_body
    assert "handle_rtsp_backchannel_frame(" in rtsp_body
    assert "slot->backchannel_enabled = true;" in rtsp_body
    assert (
        rtsp_body.count(
            '"a=fmtp:96 profile-level-id=42801F;packetization-mode=1\\r\\n"'
        )
        >= 3
    )
    assert rtsp_body.count('"a=rtcp-fb:* trr-int 5000\\r\\n"') >= 3
    assert rtsp_body.count('"a=rtcp-fb:* ccm tmmbr\\r\\n"') >= 3
    assert rtsp_body.count('"a=rtcp-fb:96 nack pli\\r\\n"') >= 3
    assert rtsp_body.count('"a=rtcp-fb:96 ccm fir\\r\\n"') >= 3
    assert '"m=audio 0 RTP/AVP 96\\r\\n"' not in rtsp_body
    assert "bool home_call_audio = home_call_active_locked(&g_bridge);" in rtsp_body
    assert "sdp = home_call_audio" in rtsp_body
    assert "request_home_call_media_if_active" in rtsp_body
    assert "wait_for_ring_session_active(&g_bridge, 1500)" in rtsp_body
    assert "send_rtsp_response(writer, fd, 503, cseq, NULL, NULL);" in rtsp_body
    assert "if (!ring_session && !home_call_session && joined != C300X_VIEW_JOIN_FIXED) {" in rtsp_body
    assert "c300x_media_session_stop_in_progress(g_bridge.video)" in rtsp_body
    assert "c300x_media_session_guard_blocks_start(&g_bridge.ondemand_guard)" in rtsp_body
    assert rtsp_body.index("c300x_media_session_stop_in_progress") < rtsp_body.index(
        "start_media_session(&g_bridge)"
    )
    assert rtsp_body.index("c300x_media_session_guard_blocks_start") < rtsp_body.index(
        "start_media_session(&g_bridge)"
    )
    assert rtsp_body.index("start_media_session(&g_bridge)") < rtsp_body.index(
        'rtsp_note_play_failure(&g_bridge, "media_start_failed")'
    )
    assert 'rtsp_note_play_failure(&g_bridge, "explicit_stop_guard")' in rtsp_body
    assert "return bridge->ring_call_active && !bridge->ring_call_stop;" in media_bridge
    assert "return (bridge->home_call_started || bridge->home_call_active) && !bridge->home_call_stop;" in media_bridge
    assert "ring_session_active(&g_bridge)" in rtsp_body
    assert "request_ring_answer_if_active(&g_bridge, g_bridge.rtsp_audio_enabled)" not in rtsp_body
    answer_request_body = media_bridge[
        media_bridge.index("static bool request_ring_answer_if_active") :
        media_bridge.index("static bool stop_ring_call_if_active")
    ]
    assert "active = ring_call_active_locked(bridge);" in answer_request_body
    assert "active && !bridge->ring_answered" in answer_request_body
    assert "bridge->ring_answer_requested = true;" in media_bridge
    assert rtsp_body.index("request_home_call_media_if_active") < rtsp_body.index(
        "ring_session_active"
    )
    assert "if (preview_path && !ring_session && !home_call_session)" not in rtsp_body
    assert "if (recorder && !ring_session && !home_call_session)" in rtsp_body
    assert rtsp_body.index("ring_session_active") < rtsp_body.index(
        "if (recorder && !ring_session && !home_call_session)"
    )
    assert rtsp_body.index(
        "if (recorder && !ring_session && !home_call_session)"
    ) < rtsp_body.index("if (!ring_session && !home_call_session && joined != C300X_VIEW_JOIN_FIXED) {")
    assert "if (!ring_session && !home_call_session && joined != C300X_VIEW_JOIN_FIXED) {" in rtsp_body
    assert "media_started = !ring_session && !home_call_session && joined != C300X_VIEW_JOIN_FIXED" in rtsp_body


def test_native_agent_ring_receiver_follows_smartphone_forwarding_state() -> None:
    media_bridge = _read_media_bridge()
    media_bridge_header = (ROOT / "native_agent" / "src" / "media_bridge.h").read_text(
        encoding="utf-8"
    )
    video = (ROOT / "native_agent" / "src" / "video_rtsp.c").read_text(
        encoding="utf-8"
    )
    video_header = (ROOT / "native_agent" / "src" / "video_rtsp.h").read_text(
        encoding="utf-8"
    )
    http = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    ring_thread_body = media_bridge[
        media_bridge.index("static void *ring_receiver_thread") :
        media_bridge.index("static void *sip_monitor_thread")
    ]
    forwarding_start = http.index("static int smartphone_forwarding_allows_ring_receiver")
    forwarding_body = http[
        forwarding_start : http.index(
            "static void sync_ring_receiver_for_forwarding",
            forwarding_start,
        )
    ]

    assert "RING_FORWARDING_CHECK_SECONDS" not in media_bridge
    assert 'c300x_openwebnet_send(config, "*#8**37##"' not in media_bridge
    assert "next_forwarding_check" not in media_bridge
    assert "ring_forwarding_known" not in media_bridge
    assert "ring_forwarding_enabled" not in media_bridge
    assert "ring_wait_for_forwarding_enabled" not in media_bridge
    assert "c300x_media_ring_forwarding_update" not in media_bridge
    assert "c300x_media_ring_forwarding_update" not in media_bridge_header
    assert "c300x_video_set_ring_forwarding_enabled" not in video_header
    assert "c300x_video_set_ring_forwarding_enabled" not in video
    assert "void c300x_video_set_ring_receiver_enabled" in video_header
    assert "c300x_video_set_ring_receiver_enabled(" in video
    assert "static void sync_ring_receiver_for_forwarding" in http
    assert "runtime->smartphone_forwarding_mode_code == 0" not in forwarding_body
    assert "runtime->forwarding_state.last_valid == 1" in forwarding_body
    assert "c300x_video_set_ring_receiver_enabled(" in http
    assert "remember_smartphone_forwarding_mode(runtime, code, reply)" in http
    assert "refresh_smartphone_forwarding_mode(config, runtime)" in http
    assert "sync_ring_receiver_for_forwarding(runtime);" in http
    assert (
        "send_ring_registration(bridge, fd, domain, from_aor, cseq, 0)"
        in _read_ring_signaling()
    )
    assert "send_ring_unregister(bridge, fd, domain, from_aor, register_cseq++)" in (
        ring_thread_body
    )


def test_native_agent_home_call_tracks_flexisip_rtp_proxy_without_video_mode() -> None:
    media_bridge = _read_media_bridge()
    home_call_body = media_bridge[
        media_bridge.index("static bool build_home_call_sdp") :
        media_bridge.index("static void *rtp_relay_thread")
    ]
    home_call_thread = media_bridge[
        media_bridge.index("static void *home_call_thread_func") :
        media_bridge.index("static void *rtp_relay_thread")
    ]
    talkback = _read_talkback()
    home_call_talkback_body = talkback[
        talkback.index("static bool forward_home_call_talkback_packet") :
        talkback.index("static bool forward_ondemand_talkback_packet")
    ]
    drain_home_call_body = media_bridge[
        media_bridge.index("static void drain_home_call_srtp_socket") :
        media_bridge.index("static void dispatch_home_call_state_event")
    ]
    rtsp_body = media_bridge[
        media_bridge.index("static void handle_rtsp_client") :
        media_bridge.index("static int create_rtsp_listener")
    ]
    rtsp_home_call_sdp = rtsp_body[
        rtsp_body.index("const char *sdp_home_call_audio") :
        rtsp_body.index("const char *sdp_video")
    ]

    assert "#define HOME_CALL_AUDIO_RTP_PORT 45544" in media_bridge
    assert "#define HOME_CALL_AUDIO_RTCP_PORT 45545" in media_bridge
    assert "#define HOME_CALL_TALKBACK_SILENCE_GRACE_MS (MEDIA_AUDIO_PACKET_MS * 2)" in talkback
    assert "HOME_CALL_APP_INSTANCE_UUID" not in media_bridge
    assert "HOME_CALL_APP_INSTANCE_UUID" not in (ROOT / "native_agent" / "src" / "media_ids.c").read_text(encoding="utf-8")
    assert "bridge->home_call_instance_uuid" in media_bridge
    assert "INVITE sip:%s SIP/2.0\\r\\n" in media_bridge
    assert '"m=audio %d RTP/SAVP 96 97 98 0 8 101 99 100\\r\\n"' in home_call_body
    assert '"a=crypto:1 AEAD_AES_128_GCM inline:%s\\r\\n"' in home_call_body
    assert '"a=crypto:2 AES_CM_128_HMAC_SHA1_80 inline:%s\\r\\n"' in home_call_body
    assert '"a=crypto:3 AEAD_AES_256_GCM inline:%s\\r\\n"' in home_call_body
    assert '"a=crypto:4 AES_256_CM_HMAC_SHA1_80 inline:%s\\r\\n"' in home_call_body
    assert '"m=video' not in home_call_body
    assert '"s=BTicino Home Call\\r\\n"' in rtsp_home_call_sdp
    assert '"m=audio 0 RTP/AVP 0\\r\\n"' in rtsp_home_call_sdp
    assert '"a=rtpmap:0 PCMU/8000\\r\\n"' in rtsp_home_call_sdp
    assert '"m=audio 0 RTP/AVP 8 0\\r\\n"' in rtsp_home_call_sdp
    assert '"a=control:streamid=2\\r\\n"' in rtsp_home_call_sdp
    assert '"a=sendonly\\r\\n"' in rtsp_home_call_sdp
    assert '"m=video' not in rtsp_home_call_sdp
    assert '"Session: %s\\r\\nRTP-Info: url=%s/streamid=%d;seq=0;rtptime=0\\r\\n"' in rtsp_body
    assert "home_call_session ? 0 : play_track" in rtsp_body
    assert (
        'target_audio_port = c300x_media_sip_parse_sdp_media_port(message, "\\r\\nm=audio ", 7078);'
        in home_call_body
    )
    assert "bridge->home_call_rtp_proxy = target_audio_port != 7078;" in home_call_body
    # Silence keepalive is now codec-aware via the payload-type variant.
    assert "send_media_audio_silence_payload_type(" in home_call_body
    assert "talkback_output_payload_type(bridge, MEDIA_AUDIO_PAYLOAD_TYPE)" in home_call_body
    assert "send_srtcp_receiver_report(audio_rtcp_fd, target_audio_port + 1" in home_call_body
    assert "c300x_device_media_start" not in home_call_body
    assert "c300x_device_media_takeover" not in home_call_body
    assert "bridge->home_call_srtp_state = &srtp;" in home_call_thread
    assert "start_talkback_proxy(bridge)" in home_call_thread
    assert "home_call_talkback_recent_locked(bridge, now)" in home_call_thread
    # Calls with the home keep their level: no door level or fine adjustment.
    assert "forward_rtsp_audio_pcmu_packet(bridge, packet, packet_len, false, 0, 0);" in drain_home_call_body
    assert "MEDIA_AUDIO_PAYLOAD_TYPE" in home_call_talkback_body
    assert "bridge->home_call_target_audio_port" in home_call_talkback_body
    assert "bridge->home_call_last_talkback_ms = c300x_monotonic_ms();" in home_call_talkback_body


def test_native_agent_rtsp_backchannel_transcodes_pcm_to_existing_talkback_path() -> None:
    media_bridge = _read_media_bridge()
    media_audio = _read_media_audio()
    talkback = _read_talkback()
    backchannel_body = talkback[
        talkback.index("bool forward_rtsp_backchannel_packet") :
        talkback.index("bool udp_talkback_peer_allowed_locked")
    ]
    pcm_body = talkback[
        talkback.index("static bool forward_pcm_backchannel_packet") :
        talkback.index("bool forward_rtsp_backchannel_packet")
    ]
    media_srtp = (ROOT / "native_agent" / "src" / "media_srtp.c").read_text(encoding="utf-8")
    speex_body = media_srtp[
        media_srtp.index("c300x_speex_api_t *speex_api") :
        media_srtp.index("static int create_srtp_session")
    ]

    assert "#define RTSP_BACKCHANNEL_PCMA_PAYLOAD_TYPE 8" in talkback
    assert "#define RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE 0" in talkback
    state = (ROOT / "native_agent/src/media_bridge_state.h").read_text()
    assert "#define RTSP_AUDIO_FRAME_SAMPLES 160" in state
    assert "#define RTSP_BACKCHANNEL_FRAME_SAMPLES RTSP_AUDIO_FRAME_SAMPLES" in state
    assert "#define RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES 12" in state
    assert "#define RTSP_BACKCHANNEL_TALKBACK_PAYLOAD_MAX 256" in state
    assert media_bridge.count('"a=control:streamid=2\\r\\n"') == 4
    assert media_bridge.count('"a=sendonly\\r\\n"') == 4
    assert 'dlopen("libspeex.so.1", RTLD_NOW | RTLD_LOCAL)' in speex_body
    assert "speex_encode_int" in speex_body
    # The per-sample G.711 handling lives in its own module; a PCMU device
    # gets PCMU input copied, everything else is decoded for the encoder.
    talkback_g711 = (ROOT / "native_agent" / "src" / "talkback_g711.c").read_text(
        encoding="utf-8"
    )
    assert "c300x_talkback_g711_store(" in pcm_body
    assert "payload + offset, take, pcma, pcmu && !pcma" in pcm_body
    assert "c300x_talkback_g711_pcmu(" in pcm_body
    assert "c300x_pcma_decode(input[index])" in talkback_g711
    assert ": copy ? input[index] : c300x_pcmu_decode(input[index]);" in talkback_g711
    assert "int16_t c300x_pcma_decode(" in media_audio
    assert "int16_t c300x_pcmu_decode(" in media_audio
    assert "while (offset < payload_len)" in pcm_body
    assert "RTSP_BACKCHANNEL_FRAME_SAMPLES - bridge->talkback_pcm_count" in pcm_body
    assert "bridge->talkback_pcm_seq_initialized" in pcm_body
    assert "bridge->talkback_pcm_next_seq = (uint16_t)(sequence + 1);" in pcm_body
    assert "bridge->talkback_pcm_buffer + bridge->talkback_pcm_count" in pcm_body
    assert "bridge->talkback_pcm_count = 0;" in pcm_body
    assert "queue_talkback_payload_locked(" in pcm_body
    assert "send_queued_talkback_payload_locked(" in media_bridge
    assert "pop_talkback_payload_locked(" in talkback
    assert "c300x_rtp_payload_offset(packet, (int)packet_len, &header_len)" in backchannel_body
    assert "queue_speex_backchannel_packet(" in backchannel_body
    assert "RTSP_BACKCHANNEL_PCMA_PAYLOAD_TYPE" in backchannel_body
    assert "RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE" in backchannel_body


def test_native_agent_rtsp_audio_pcma_downstream_chunks_without_truncation() -> None:
    media_bridge = _read_media_bridge()
    media_audio = _read_media_audio()
    audio_body = media_bridge[
        media_bridge.index("static bool forward_rtsp_audio_pcmu_packet") :
        media_bridge.index("static void drain_ring_srtp_socket")
    ]

    assert "payload_type == RTSP_BACKCHANNEL_PCMA_PAYLOAD_TYPE" in audio_body
    assert "payload_type == RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE" in audio_body
    assert "payload_type == RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE && !door_level" in audio_body
    assert "while (offset < payload_len)" in audio_body
    assert "payload_len = RTSP_AUDIO_FRAME_SAMPLES" not in audio_body
    assert "c300x_pcma_decode(packet[payload_offset + offset + index])" in audio_body
    assert "memcpy(pcmu_payload, packet + payload_offset + offset, take);" in audio_body
    assert "c300x_audio_level_pcmu(pcmu_payload, take, door_level);" in audio_body
    assert "c300x_audio_level_to_pcmu(samples, pcmu_payload, take, door_level);" in audio_body
    assert "unsigned char c300x_pcmu_encode(" in media_audio
    assert "offset + take >= payload_len && marker" in audio_body
    assert "forward_rtsp_audio_pcmu_payload(" in audio_body


def test_native_agent_rtsp_audio_downstream_uses_monotonic_output_clock() -> None:
    media_bridge = _read_media_bridge()
    talkback = _read_talkback()
    reset_body = talkback[
        talkback.index("void reset_backchannel_talkback_locked") :
        talkback.index("static bool queue_talkback_payload_locked")
    ]
    payload_body = media_bridge[
        media_bridge.index("static bool forward_rtsp_audio_pcmu_payload") :
        media_bridge.index("static bool forward_rtsp_audio_pcmu_packet")
    ]
    audio_out = (ROOT / "native_agent/src/media_audio_out.c").read_text()
    state = (ROOT / "native_agent/src/media_bridge_state.h").read_text()
    play = (ROOT / "native_agent/src/media_scoped_play.h").read_text()

    # The shared clients and the fixed view each number their own output.
    assert "struct c300x_audio_out rtsp_audio_out;" in state
    assert "struct c300x_audio_out scoped_audio_out;" in state
    assert "c300x_audio_out_reset(&bridge->rtsp_audio_out);" in reset_body
    assert "c300x_audio_out_reset(&b->scoped_audio_out);" in play
    assert "c300x_audio_out_send(&bridge->rtsp_audio_out, &bridge->mutex" in payload_body
    assert "out->seq = (uint16_t)((source_packet[2] << 8) | source_packet[3]);" in audio_out
    assert "uint16_t seq = out->seq++;" in audio_out
    assert "out->timestamp += (uint32_t)take;" in audio_out
    assert "store16(packet + 2, seq);" in audio_out
    assert "store32(packet + 4, timestamp);" in audio_out
    assert "forward_rtsp_packet(bridge, packet, packet_len, true)" not in payload_body


def test_native_agent_ondemand_relay_prioritizes_video_over_audio_work() -> None:
    media_bridge = _read_media_bridge()
    relay_start = media_bridge.index("static void *rtp_relay_thread")
    relay_body = media_bridge[
        relay_start : media_bridge.index("bool c300x_media_ring_talkback_peer_ready", relay_start)
    ]
    create_socket_body = media_bridge[
        media_bridge.index("static bool create_rtp_socket") :
        media_bridge.index("static bool start_media_session")
    ]

    assert "#define MEDIA_VIDEO_RTP_RECV_BUFFER_BYTES (512 * 1024)" in media_bridge
    assert "#define MEDIA_VIDEO_RELAY_DRAIN_BURST 64" in media_bridge
    transport = (ROOT / "native_agent/src/media_rtp_transport.c").read_text()
    assert "setsockopt(fd, SOL_SOCKET, SO_RCVBUF" in transport
    assert (
        "set_socket_receive_buffer(video_fd, MEDIA_VIDEO_RTP_RECV_BUFFER_BYTES);"
        in create_socket_body
    )
    assert "drain_relay_video_packets(bridge, rtp_fd)" in relay_body
    assert "drain_relay_audio_packet(bridge, audio_rtp_fd);" in relay_body
    assert relay_body.index("drain_relay_video_packets(bridge, rtp_fd)") < relay_body.index(
        "drain_relay_audio_packet(bridge, audio_rtp_fd);"
    )
    assert relay_body.count("drain_relay_video_packets(bridge, rtp_fd)") >= 2


def test_native_agent_ondemand_rtsp_client_receives_media_after_play_response() -> None:
    media_bridge = _read_media_bridge()
    rtsp_clients = (ROOT / "native_agent" / "src" / "media_rtsp_clients.h").read_text(
        encoding="utf-8"
    )
    send_targets_body = rtsp_clients[
        rtsp_clients.index("static inline size_t c300x_rtsp_client_slots_send_targets") :
        rtsp_clients.index("#endif")
    ]
    play_body = media_bridge[
        media_bridge.index('} else if (strcmp(method, "PLAY") == 0) {') :
        media_bridge.index('} else if (strcmp(method, "GET_PARAMETER") == 0) {')
    ]

    assert "|| !slot->played" in send_targets_body
    assert "slot->played = false;" in play_body
    assert "slot->played = true;" in play_body
    assert play_body.index("slot->played = false;") < play_body.index(
        "start_media_session(&g_bridge)"
    )
    assert "send_rtsp_response(writer, fd, 200, cseq, headers, NULL);" in play_body
    assert play_body.index("send_rtsp_response(writer, fd, 200, cseq, headers, NULL);") < (
        play_body.rindex("slot->played = true;")
    )


def test_native_agent_home_call_stop_matches_app_cancel_before_answer() -> None:
    media_bridge = _read_media_bridge()
    invite_body = media_bridge[
        media_bridge.index("static bool send_home_call_invite") :
        media_bridge.index("static void drain_home_call_stop_responses")
    ]
    dialog = (ROOT / "native_agent/src/media_sip_dialog.c").read_text()
    cancel_body = dialog[dialog.index("void c300x_media_sip_send_cancel") :]
    home_call_thread = media_bridge[
        media_bridge.index("static void *home_call_thread_func") :
        media_bridge.index("static void *rtp_relay_thread")
    ]
    # A 2xx establishes the dialog even when the audio key is unusable.
    ringing_loop, accepted = home_call_thread[
        home_call_thread.index("while (!answered") :
        home_call_thread.index("if (!answered)")
    ].split("c300x_media_sip_dialog_target(", 1)
    answered_loop = home_call_thread[
        home_call_thread.index("while (true)") :
        home_call_thread.index("cleanup:")
    ]

    assert "branch=%s;rport" in invite_body
    assert "invite_branch" in invite_body
    assert '"CANCEL sip:%s SIP/2.0\\r\\n"' in cancel_body
    assert '"Via: SIP/2.0/%s %s:%u;branch=%s;rport\\r\\n"' in cancel_body
    assert '"To: <sip:%s>\\r\\n"' in cancel_body
    assert '"From: <sip:%s>;tag=%s\\r\\n"' in cancel_body
    assert '"CSeq: 21 CANCEL\\r\\n"' in cancel_body
    assert '"User-Agent: " C300X_MEDIA_SIP_USER_AGENT' not in cancel_body
    assert "drain_home_call_stop_responses(fd, \"CANCEL\", true)" in ringing_loop
    assert "c300x_media_sip_send_cancel(" in ringing_loop
    assert "c300x_media_sip_send_bye(" not in ringing_loop
    assert ringing_loop.index("c300x_scoped_invite_reply(") < ringing_loop.index("home_call_rejected")
    assert (
        accepted.index("c300x_media_sip_send_ack(")
        < accepted.index("home_call_answer_srtp_failed")
        < accepted.index("c300x_media_sip_send_bye(")
        < accepted.index("bridge->home_call_answered = true")
    )
    assert "c300x_media_sip_send_cancel(" not in accepted
    assert "c300x_media_sip_send_bye(" in answered_loop
    assert "drain_home_call_stop_responses(fd, \"BYE\", false)" in answered_loop
    assert "c300x_media_sip_send_cancel(" not in answered_loop


def test_native_agent_home_call_ack_and_bye_match_app_headers() -> None:
    media_bridge = _read_media_bridge()
    dialog = (ROOT / "native_agent/src/media_sip_dialog.c").read_text()
    ack_body = dialog[
        dialog.index("void c300x_media_sip_send_ack") :
        dialog.index("void c300x_media_sip_send_ok")
    ]
    bye_body = dialog[
        dialog.index("void c300x_media_sip_send_bye") :
        dialog.index("void c300x_media_sip_send_cancel")
    ]
    stop_drain_body = media_bridge[
        media_bridge.index("static void drain_home_call_stop_responses") :
        media_bridge.index("static void *home_call_thread_func")
    ]

    assert '"CSeq: %d ACK\\r\\n"' in ack_body
    assert '"User-Agent: " C300X_MEDIA_SIP_USER_AGENT "\\r\\n"' in ack_body
    assert ack_body.index('"CSeq: %d ACK\\r\\n"') < ack_body.index(
        '"User-Agent: " C300X_MEDIA_SIP_USER_AGENT "\\r\\n"'
    )

    assert '"BYE %s SIP/2.0\\r\\n"' in bye_body
    assert '"CSeq: 22 BYE\\r\\n"' in bye_body
    assert '"User-Agent: " C300X_MEDIA_SIP_USER_AGENT "\\r\\n"' in bye_body
    assert bye_body.index('"CSeq: 22 BYE\\r\\n"') < bye_body.index(
        '"User-Agent: " C300X_MEDIA_SIP_USER_AGENT "\\r\\n"'
    )

    assert 'strcmp(cseq_method, stop_method) == 0' in stop_drain_body
    assert 'wait_invite_final && strcmp(cseq_method, "INVITE") == 0' in stop_drain_body
    assert "stop_response_seen && invite_final_seen" in stop_drain_body


def test_native_agent_home_call_emits_authoritative_state_events() -> None:
    media_bridge = _read_media_bridge()
    video = (ROOT / "native_agent" / "src" / "video_rtsp.c").read_text(
        encoding="utf-8"
    )
    video_header = (ROOT / "native_agent" / "src" / "video_rtsp.h").read_text(
        encoding="utf-8"
    )
    http = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    home_call_thread = media_bridge[
        media_bridge.index("static void *home_call_thread_func") :
        media_bridge.index("static void *rtp_relay_thread")
    ]

    assert (
        'dispatch_home_call_state_event(bridge, "home_call.started")'
        in home_call_thread
    )
    assert (
        'dispatch_home_call_state_event(bridge, "home_call.answered")'
        in home_call_thread
    )
    assert "dispatch_home_call_ended_event(bridge)" in home_call_thread
    assert (
        'c300x_video_dispatch_event(video, "home_call.ended", data, 30)'
        in media_bridge
    )
    assert "strncmp(message, \"BYE \", 4) == 0" in home_call_thread
    assert "c300x_media_sip_send_ok(fd, message)" in home_call_thread
    assert "typedef void (*c300x_video_event_callback)" in video_header
    assert "int event_read_fd;" in video
    assert "struct c300x_video_event pending_events" in video
    assert (
        "c300x_video_set_event_callback(video, dispatch_video_event, runtime);"
        in http
    )
    assert (
        "dispatch_event_internal(runtime->config, runtime, event_type, data_json, ttl_seconds, 0, 0);"
        in http
    )


def test_native_agent_ring_lifecycle_status_and_stop_paths_are_explicit() -> None:
    media_bridge = _read_media_bridge()
    guard_source = (ROOT / "native_agent" / "src" / "media_session_guard.c").read_text(
        encoding="utf-8"
    )
    video = (ROOT / "native_agent" / "src" / "video_rtsp.c").read_text(
        encoding="utf-8"
    )
    video_header = (ROOT / "native_agent" / "src" / "video_rtsp.h").read_text(
        encoding="utf-8"
    )
    http = (ROOT / "native_agent/src/http_video_status.c").read_text(encoding="utf-8")

    session_stop_body = media_bridge[
        media_bridge.index("static bool stop_ring_session") :
        media_bridge.index("bool c300x_media_session_keepalive")
    ]
    stop_ring_call_body = media_bridge[
        media_bridge.index("static bool stop_ring_call_if_active") :
        media_bridge.index("static void close_ring_media_fds_locked")
    ]
    stop_media_body = media_bridge[
        media_bridge.index("static void stop_media_session(bool close_client, bool explicit_stop)") :
        media_bridge.index("static bool stop_ring_session")
    ]
    ring_cleanup_body = media_bridge[
        media_bridge.index("static void ring_call_cleanup(") :
        media_bridge.index("static void ring_media_loop(")
    ]
    rtsp_drain_body = media_bridge[
        media_bridge.index("static bool wait_for_rtsp_clients_to_drain") :
        media_bridge.index("static int read_message(")
    ]
    session_start_start = media_bridge.index(
        "static bool start_media_session(media_bridge_t *bridge) {"
    )
    session_start_body = media_bridge[
        session_start_start : media_bridge.index(
            "static void stop_media_session",
            session_start_start,
        )
    ]
    bridge_stop_body = media_bridge[media_bridge.index("void c300x_media_bridge_stop") :]

    create_body = video[
        video.index("struct c300x_video *c300x_video_create") :
        video.index("void c300x_video_destroy")
    ]
    ring_receiver_body = video[
        video.index("void c300x_video_set_ring_receiver_enabled") :
        video.index("int c300x_video_activate")
    ]
    assert "(void)c300x_video_ensure_running(video);" in create_body
    assert "c300x_media_ring_receiver_start" not in create_body
    assert "(void)c300x_media_ring_receiver_start(video->config, video);" in ring_receiver_body
    assert "c300x_media_ring_receiver_stop(video);" in ring_receiver_body
    assert "c300x_media_ring_receiver_stop(video);" in video
    activate_video_body = video[
        video.index("int c300x_video_activate") : video.index("void c300x_video_stop")
    ]
    assert activate_video_body.index("c300x_media_ring_call_active(video)") < (
        activate_video_body.index("refuse_ondemand_start_locked(video, ")
    )
    assert "c300x_media_session_note_explicit_activate(video);" in activate_video_body
    assert activate_video_body.index("c300x_media_session_note_explicit_activate(video);") < (
        activate_video_body.index("c300x_video_ensure_running(video)")
    )
    stop_body = video[
        video.index("void c300x_video_stop") :
        video.index("int c300x_video_home_call_start")
    ]
    assert "c300x_media_session_stop(video);" in stop_body
    assert "c300x_media_bridge_stop(video);" not in stop_body
    assert "video->running = 0;" not in stop_body
    assert session_start_body.index("bridge->stop_in_progress") < (
        session_start_body.index("c300x_media_session_guard_blocks_start")
    )
    assert session_start_body.index("c300x_media_session_guard_blocks_start") < (
        session_start_body.index("if (bridge->media_active || bridge->media_starting)")
    )
    assert "#define RTSP_CLIENT_DRAIN_TIMEOUT_MS 800" in media_bridge
    assert "#define RTSP_CLIENT_DRAIN_POLL_MS 50" in media_bridge
    assert "#define RTSP_TEARDOWN_CLOSE_WAIT_SECONDS 3" in media_bridge
    assert "rtsp_client_count_locked(bridge)" in rtsp_drain_body
    assert "c300x_rtsp_shutdown_except_retiring(bridge);" in rtsp_drain_body
    preview = (ROOT / "native_agent/src/media_ring_preview.h").read_text()
    drain = preview[preview.index("static inline void c300x_rtsp_shutdown_except_retiring") :]
    assert "c300x_rtsp_writer_retired(slot->writer)" in drain
    assert "if (!retiring) shutdown(fd, SHUT_RDWR);" in drain
    assert "shutdown_rtsp_clients_after_drain(&g_bridge);" in stop_ring_call_body
    assert "shutdown_rtsp_clients_after_drain(&g_bridge);" in stop_media_body
    assert "shutdown_all_rtsp_clients_locked(&g_bridge);" not in stop_media_body
    assert "stop_ring_call_if_active(true, true)" in session_stop_body
    assert "ring_dispatch_closed =" in session_stop_body
    assert "dispatch_closed = owned && doorbell_media_session_active_locked(&g_bridge);" in session_stop_body
    assert session_stop_body.index("stop_ring_call_if_active") < session_stop_body.index(
        "stop_media_session(true, true)"
    )
    assert "c300x_media_session_guard_t ondemand_guard;" in (ROOT / "native_agent/src/media_bridge_state.h").read_text()
    assert "c300x_media_session_guard_note_stop(&g_bridge.ondemand_guard, explicit_stop)" in stop_media_body
    assert "guard->explicit_stop = true;" in guard_source
    assert "c300x_media_session_stop_after_rtsp_disconnect(g_bridge.video)" in media_bridge
    assert "stop_media_session(true, false)" in media_bridge
    assert "c300x_media_session_guard_clear(&g_bridge.ondemand_guard)" in media_bridge
    assert "guard->explicit_stop = false;" in guard_source
    assert "c300x_video_consume_media_closed_event(video)" in session_stop_body
    # The ring leg's close and the on-demand view's name their media.
    assert session_stop_body.count(
        'c300x_video_dispatch_event(video, "doorbell.media.closed", C300X_VIDEO_EVENT_RING, 0);'
    ) == 1
    assert session_stop_body.count(
        'c300x_video_dispatch_event(video, "doorbell.media.closed", C300X_VIDEO_EVENT_VIEW, 0);'
    ) == 1
    assert "active = (g_bridge.ring_call_active || g_bridge.ring_media_active) && !g_bridge.ring_call_stop;" in media_bridge
    # An unanswered ring drains (force-closing on overstay) its leftover
    # auto-preview RTSP client BEFORE signalling media closed, so HA's
    # event-triggered status poll sees clients==0 instead of latching a
    # transient RTSP_BUSY (the "card stuck on busy after an unanswered ring").
    assert "was_unanswered = was_active && (!bridge->ring_answered || bridge->view_ended_in_ring);" in ring_cleanup_body
    assert ring_cleanup_body.index("shutdown_rtsp_clients_after_drain(bridge)") < ring_cleanup_body.index(
        'c300x_video_dispatch_event(bridge->video, "doorbell.media.closed", C300X_VIDEO_EVENT_RING, 0)'
    )
    assert "bool c300x_media_session_stop_in_progress" in media_bridge
    assert "ring_sleep_seconds(bridge, RING_RETRY_SECONDS)" in media_bridge
    assert "pthread_join(ring_thread, NULL)" in media_bridge
    assert (
        "if (!g_bridge.ring_started && !g_bridge.home_call_joinable && !g_bridge.home_call_active)"
        in bridge_stop_body
    )
    for field in (
        "ring_receiver_running",
        "ring_registered",
        "ring_call_active",
        "ring_media_active",
        "ring_audio_active",
        "ring_answer_requested",
        "ring_answered",
        "ring_hangup_requested",
        "home_call_running",
        "home_call_active",
        "home_call_answered",
        "home_call_rtp_proxy",
    ):
        assert f"int {field};" in video_header
        assert f'\\"{field}\\":%s' in http
    assert "int max_clients;" in video_header
    assert '\\"max_clients\\":%d' in http
    assert '\\"ring_preview_sharing\\":%s' in http
    assert "status->max_clients = rtsp_client_sharing_allowed_locked(&g_bridge)" in media_bridge
    assert "status->ring_hangup_requested = (" in media_bridge
    assert "g_bridge.ring_call_stop || g_bridge.ring_send_bye" in media_bridge
    for field, marker in (
        ("home_call_target_audio_port", "%d"),
        ("home_call_rtp_packets", "%llu"),
            ("home_call_rtcp_packets", "%llu"),
    ):
        assert f"int {field};" in video_header or f"unsigned long long {field};" in video_header
        assert f'\\"{field}\\":{marker}' in http
    for field in (
        "rtsp_options_requests",
        "rtsp_describe_requests",
        "rtsp_setup_requests",
        "rtsp_play_requests",
        "rtsp_teardown_requests",
        "rtsp_rejected_clients",
        "rtsp_rejected_describes",
        "rtsp_play_failures",
    ):
        assert f"unsigned long long {field};" in video_header
        assert f"status->{field} = g_bridge.{field};" in media_bridge
        assert f'\\"{field}\\":%llu' in http
    for field in ("last_rtsp_method", "last_rtsp_reject_reason"):
        assert f"char {field}" in video_header
        assert f"status->{field}" in media_bridge
        assert f'\\"{field}\\":%s' in http
    assert "static void rtsp_note_request" in media_bridge
    assert 'rtsp_note_describe_reject(&g_bridge, "incompatible_path")' in media_bridge
    assert 'rtsp_note_play_failure(&g_bridge, "ring_session_timeout")' in media_bridge
    assert 'rtsp_note_play_failure(&g_bridge, "media_start_failed")' in media_bridge
    assert "int window_available = 0;" in http
    assert "ring_call_active" in http
    assert "ring_media_active" in http
    assert "!home_call_running" in http
    assert "!home_call_active" in http
    assert "&& (bridge_media_active || call_active)" in http
    assert '"\\"window_available\\":%s,"' in http
    actions = (ROOT / "native_agent" / "src" / "http_media_actions.c").read_text(encoding="utf-8")
    activate_body = actions[
        actions.index("void c300x_http_doorbell_video_activate") :
        actions.index("void c300x_http_doorbell_video_stop")
    ]
    assert activate_body.index("status.ring_call_active || status.ring_media_active") < (
        activate_body.index("C300X_VIDEO_CONTROL_ACTIVATE, audio")
    )
    assert '\\"ring_active\\":true' in activate_body
    assert 'snprintf(status->media_owner, sizeof(status->media_owner), "%s", "ring")' in video
    assert 'snprintf(status->media_owner, sizeof(status->media_owner), "%s", "home_call")' in video


def test_native_agent_explicit_ondemand_stop_parks_persistent_rtsp_source() -> None:
    media_bridge = _read_media_bridge()
    media_header = (ROOT / "native_agent" / "src" / "media_bridge.h").read_text(
        encoding="utf-8"
    )
    rtsp_clients_header = (
        ROOT / "native_agent" / "src" / "media_rtsp_clients.h"
    ).read_text(encoding="utf-8")
    video = (ROOT / "native_agent" / "src" / "video_rtsp.c").read_text(
        encoding="utf-8"
    )
    slot_struct = rtsp_clients_header[
        rtsp_clients_header.index("typedef struct {") :
        rtsp_clients_header.index("} rtsp_client_slot_t;")
    ]
    register_body = media_bridge[
        media_bridge.index("static bool register_rtsp_client_locked") :
        media_bridge.index("static void rtsp_note_request")
    ]
    logical_count_body = media_bridge[
        media_bridge.index("#define rtsp_client_count_locked") :
        media_bridge.index("#define evict_parked_rtsp_client_locked")
    ]
    send_targets_body = rtsp_clients_header[
        rtsp_clients_header.index("static inline size_t c300x_rtsp_client_slots_send_targets") :
        rtsp_clients_header.index("#endif")
    ]
    stop_helper_body = media_bridge[
        media_bridge.index("static void stage_rtsp_clients_for_stop_locked") :
        media_bridge.index("static int read_message(")
    ]
    stop_body = media_bridge[
        media_bridge.index("static void stop_media_session(bool close_client, bool explicit_stop)") :
        media_bridge.index("static bool stop_ring_session")
    ]
    unpark_body = media_bridge[
        media_bridge.index("static bool unpark_played_rtsp_clients_locked") :
        media_bridge.index("static void close_all_rtsp_clients_locked")
    ]
    resume_body = media_bridge[
        media_bridge.index("bool c300x_media_session_resume_parked_rtsp") :
        media_bridge.index("bool c300x_media_ring_call_answer")
    ]
    status_body = media_bridge[
        media_bridge.index("void c300x_media_bridge_status") :
        media_bridge.index("static void mark_rtsp_connection_authenticated")
    ]
    rtsp_body = media_bridge[
        media_bridge.index("static void handle_rtsp_client") :
        media_bridge.index("static int create_rtsp_listener")
    ]
    activate_body = video[
        video.index("int c300x_video_activate") : video.index("void c300x_video_stop")
    ]
    backchannel_body = media_bridge[
        media_bridge.index("static bool handle_rtsp_backchannel_frame") :
        media_bridge.index("static void drain_ondemand_media_socket")
    ]

    assert "bool played;" in slot_struct
    assert "bool parked;" in slot_struct
    assert "active_clients = rtsp_physical_client_count_locked(bridge);" in register_body
    assert "evict_parked_rtsp_client_locked(bridge)" in register_body
    assert "slot->fd = fd;" in register_body
    assert "c300x_rtsp_client_slots_active_count" in logical_count_body
    assert "slot->fd == fd" in rtsp_clients_header
    assert "if (!slot->active || slot->source_bound || slot->fd < 0 || slot->parked || !slot->played || slot->writer == NULL)" in send_targets_body
    assert "(void)park_rtsp_clients_locked(bridge);" in stop_helper_body
    assert "*drain_clients = true;" in stop_helper_body
    assert "int evicted_clients = 0;" in rtsp_body
    assert "stage_rtsp_clients_for_stop_locked(&g_bridge, explicit_stop, &drain_clients)" in stop_body
    assert "slot->played = true;" in rtsp_body
    assert "slot->parked = false;" in rtsp_body
    assert "rtsp_client_slot_for_fd_locked(" in rtsp_body
    assert "unregistered = unregister_rtsp_client_locked(" in rtsp_body
    assert "bool c300x_media_session_resume_parked_rtsp" in media_header
    assert "unparked = unpark_played_rtsp_clients_locked(" in resume_body
    # A resume must not tear down / disconnect other clients: parked preview
    # clients in another browser keep running across an audio-mode resume.
    assert "c300x_video_bridge_client_disconnected" not in resume_body
    assert "slot->parked = false;" in unpark_body
    assert "audio_enabled != audio" not in unpark_body
    assert "c300x_rtsp_client_slot_evict" not in unpark_body
    assert "if (!start_media_session(&g_bridge))" in resume_body
    # Backchannel frames resolve their slot via the fd-validated lookup, so a
    # slot reused by another client cannot receive stale talkback.
    assert "rtsp_client_slot_for_fd_locked(" in backchannel_body
    # Teardown/cleanup only signal a disconnect and stop media when they truly
    # removed this fd's slot -- guards against a double teardown of a reused slot.
    assert "if (unregistered)" in rtsp_body
    assert "if (unregistered && media_started && remaining_clients == 0)" in rtsp_body
    # Register drains exactly one client-disconnected per evicted parked client.
    assert "while (evicted_clients > 0)" in rtsp_body
    assert "c300x_video_bridge_client_disconnected(g_bridge.video);" in rtsp_body
    # Every request handler bails out when its fd's slot was reclaimed mid-request.
    assert rtsp_body.count("if (slot == NULL)") >= 3
    assert "open_fds += rtsp_physical_client_count_locked(&g_bridge);" in status_body
    assert "status->clients = rtsp_client_count_locked(&g_bridge);" in status_body
    assert activate_body.index("c300x_media_session_keepalive") < activate_body.index(
        "c300x_media_session_resume_parked_rtsp"
    )
    assert activate_body.index("c300x_media_session_resume_parked_rtsp") < activate_body.index(
        "video->stream_audio = include_audio != 0;"
    )


def test_native_agent_exposes_explicit_doorbell_call_api_without_new_sip_path() -> None:
    media_bridge = (ROOT / "native_agent" / "src" / "media_bridge.c").read_text(
        encoding="utf-8"
    )
    video = (ROOT / "native_agent" / "src" / "video_rtsp.c").read_text(
        encoding="utf-8"
    )
    video_header = (ROOT / "native_agent" / "src" / "video_rtsp.h").read_text(
        encoding="utf-8"
    )
    media_header = (ROOT / "native_agent" / "src" / "media_bridge.h").read_text(
        encoding="utf-8"
    )
    http = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")

    answer_bridge_body = media_bridge[
        media_bridge.index("bool c300x_media_ring_call_answer") :
        media_bridge.index("void c300x_media_ring_call_hangup")
    ]
    hangup_bridge_body = media_bridge[
        media_bridge.index("void c300x_media_ring_call_hangup") :
        media_bridge.index("bool c300x_media_talkback_running")
    ]
    answer_video_body = video[
        video.index("int c300x_video_doorbell_call_answer") :
        video.index("void c300x_video_doorbell_call_hangup")
    ]
    hangup_video_body = video[
        video.index("void c300x_video_doorbell_call_hangup") :
        video.index("int c300x_video_home_call_start")
    ]
    actions = (ROOT / "native_agent" / "src" / "http_media_actions.c").read_text(encoding="utf-8")
    control = (ROOT / "native_agent" / "src" / "video_control.c").read_text(encoding="utf-8")
    answer_http_body = actions[
        actions.index("int c300x_http_doorbell_call_answer") :
        actions.index("int c300x_http_doorbell_call_hangup")
    ]
    hangup_http_body = actions[
        actions.index("int c300x_http_doorbell_call_hangup") :
        actions.index("void c300x_http_home_call_start")
    ]
    router_body = http[
        http.index('"/api/v1/video/doorbell/actions/stop"') :
        http.index('"/api/v1/calls/home"', http.index('"/api/v1/video/doorbell/actions/stop"'))
    ]

    assert "int ring_answer_requested;" in video_header
    assert "int ring_answered;" in video_header
    assert "int ring_hangup_requested;" in video_header
    assert "bool c300x_media_ring_call_answer(struct c300x_video *video);" in media_header
    assert "void c300x_media_ring_call_hangup(struct c300x_video *video);" in media_header
    assert "int c300x_video_doorbell_call_answer(struct c300x_video *video);" in video_header
    assert "void c300x_video_doorbell_call_hangup(struct c300x_video *video);" in video_header
    assert "request_ring_answer_if_active(&g_bridge)" in answer_bridge_body
    assert "send_ring_response" not in answer_bridge_body
    assert "build_ring_sdp" not in answer_bridge_body
    # A ring call's hang-up ends its ring leg only, never the on-demand view.
    assert "(void)stop_ring_session(video);" in hangup_bridge_body
    assert "c300x_media_session_stop" not in hangup_bridge_body
    assert "stop_media_session" not in hangup_bridge_body
    assert "c300x_media_ring_call_answer(video)" in answer_video_body
    assert "c300x_media_ring_call_hangup(video);" in hangup_video_body
    assert "C300X_VIDEO_CONTROL_ANSWER" in answer_http_body
    assert "c300x_video_doorbell_call_answer(job->video)" in control
    assert '\\"ring_call_not_active\\"' in answer_http_body
    assert "C300X_VIDEO_CONTROL_HANGUP" in hangup_http_body
    assert "c300x_video_doorbell_call_hangup(job->video);" in control
    assert "/api/v1/calls/doorbell/status" in router_body
    # Home Assistant records a ring itself; the agent has no capture route.
    assert "/actions/capture" not in http
    # Answer and hang-up name the call: /api/v1/calls/{call_id}/actions/...
    call_routes = (ROOT / "native_agent" / "src" / "http_calls.c").read_text(encoding="utf-8")
    assert '#define CALLS_PREFIX "/api/v1/calls/"' in call_routes
    assert '"/actions/answer"' in call_routes and '"/actions/hangup"' in call_routes
    assert "/api/v1/calls/doorbell/actions/answer" not in http
    assert "capture_supported" not in http
    capabilities = (ROOT / "native_agent" / "src" / "capabilities.c").read_text(encoding="utf-8")
    assert '\\"doorbell_call\\":{\\"supported\\":%s,\\"answer\\":true,\\"hangup\\":true,\\"status\\":true,\\"capture\\":false}' in capabilities


def test_native_agent_doorbell_events_include_device_media_state() -> None:
    http = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    video = (ROOT / "native_agent" / "src" / "video_rtsp.c").read_text(
        encoding="utf-8"
    )
    event_payload = (ROOT / "native_agent" / "src" / "event_payload.c").read_text(
        encoding="utf-8"
    )
    payload_builder_body = event_payload[
        event_payload.index("void c300x_event_payload_build_data_json") :
        event_payload.index("void c300x_event_payload_build_data_json") + 2000
    ]
    dispatch_body = http[
        http.index("static int dispatch_event_internal") :
        http.index("int dispatch_event(", http.index("static int dispatch_event_internal"))
    ]
    dedupe_body = video[
        video.index("int c300x_video_should_dispatch_event") :
        video.index("void c300x_video_note_event")
    ]

    assert 'strcmp(event_type, "doorbell.pressed") == 0' in event_payload
    assert 'strcmp(event_type, "doorbell.view_requested") == 0' in event_payload
    assert 'strcmp(event_type, "doorbell.media.closed") == 0' in event_payload
    assert "status.ring_call_active" in event_payload
    assert "status.ring_media_active" in event_payload
    assert "status.ring_hangup_requested" in event_payload
    assert "status.ring_receiver_running" in event_payload
    assert "status.ring_registered" in event_payload
    assert 'ring_owner ? "ring" : status.media_owner' in event_payload
    assert "unanswered_ring_call" in event_payload
    assert "status.bridge_media_active" in event_payload
    assert "status.call_active" in event_payload
    assert "external_media_active = status.external_media_active && !available;" in event_payload
    for field in (
        "available",
        "window_available",
        "stream_path",
        "audio_stream_path",
        "recorder_stream_path",
        "media_owner",
        "external_media_active",
        "bridge",
    ):
        assert f'\\"{field}\\":' in event_payload
    assert '\\"doorbell\\":%s' in event_payload
    assert 'doorbell_state_for_event(event_type)' in event_payload
    assert "size_t used = 0;" in payload_builder_body
    assert "c300x_event_payload_build_doorbell_state" in payload_builder_body
    assert "c300x_event_payload_needs_doorbell_state" in payload_builder_body
    assert "c300x_event_payload_build_data_json(" in dispatch_body
    assert "runtime != NULL ? runtime->video : NULL" in dispatch_body
    # 3.0.0's ring filter runs first; the call table sees only the rings it lets through.
    assert "#define C300X_DOORBELL_PRESSED_DEDUPE_MS 1000" in video
    assert "long long last_doorbell_pressed_ms;" in video
    assert 'strcmp(event_type, "doorbell.pressed") != 0' in dedupe_body
    assert "previous = video->last_doorbell_pressed_ms;" in dedupe_body
    assert "now - previous < C300X_DOORBELL_PRESSED_DEDUPE_MS" in dedupe_body
    assert "video->last_doorbell_pressed_ms = now;" in dedupe_body
    assert "c300x_video_should_dispatch_event(runtime->video, event_type)" in dispatch_body
    assert dispatch_body.index("c300x_video_should_dispatch_event") < dispatch_body.index(
        "c300x_call_hub_event(&runtime->calls, event_type, data_json"
    )
    assert dispatch_body.index("c300x_call_hub_event") < dispatch_body.index(
        "c300x_video_note_event(runtime->video, event_type, ttl_seconds)"
    )
    assert dispatch_body.index(
        "c300x_video_note_event(runtime->video, event_type, ttl_seconds)"
    ) < dispatch_body.index("c300x_event_payload_build_data_json(")
    assert "c300x_mqtt_publish_event(&runtime->mqtt, config, event_type, event_json, merged_json)" in dispatch_body


def test_native_agent_rtsp_answer_and_teardown_avoid_eof_prone_closes() -> None:
    media_bridge = (ROOT / "native_agent" / "src" / "media_bridge.c").read_text(
        encoding="utf-8"
    )
    client_body = media_bridge[
        media_bridge.index("static void handle_rtsp_client") :
        media_bridge.index("static void *rtsp_client_thread")
    ]
    teardown_start = client_body.index('} else if (strcmp(method, "TEARDOWN") == 0)')
    teardown_body = client_body[
        teardown_start : client_body.index("} else {", teardown_start)
    ]

    assert "shutdown_ring_preview_clients_except_locked" not in media_bridge
    assert "close_preview_after_play" not in client_body
    assert "unregister_rtsp_client_locked(\n                &g_bridge," in teardown_body
    assert "slot_index = -1;" in teardown_body
    assert "teardown_seen = true;" in teardown_body
    assert "break;" not in teardown_body
    assert "RTSP_TEARDOWN_CLOSE_WAIT_SECONDS" in client_body


def test_native_agent_doorbell_stop_does_not_match_home_call_resources() -> None:
    media_bridge = (ROOT / "native_agent" / "src" / "media_bridge.c").read_text(
        encoding="utf-8"
    )
    stop_body = media_bridge[
        media_bridge.index("static bool stop_ring_session") :
        media_bridge.index("bool c300x_media_session_keepalive")
    ]

    assert "home_call_active_locked(&g_bridge)" in stop_body
    assert "g_bridge.client_fd >= 0" not in stop_body
    assert "g_bridge.home_call_sip_fd" not in stop_body
    assert "g_bridge.home_call_audio_rtp_fd" not in stop_body


def test_native_agent_rtsp_answers_instead_of_closing_on_missing_client_slot() -> None:
    """A rejected pull used to be a bare socket close, which reaches go2rtc as
    "error=EOF" with no reason -- the symptom in issue #44. Every slot-missing
    path has to answer, and record why, so the cause is visible in diagnostics."""

    media_bridge = _read_media_bridge()
    client_body = media_bridge[
        media_bridge.index("static void handle_rtsp_client") :
        media_bridge.index("static void *rtsp_client_thread")
    ]

    slot_missing_blocks = [
        client_body[start : client_body.index("}", start)]
        for start in (
            match.start()
            for match in re.finditer(r"if \(slot == NULL\) \{", client_body)
        )
    ]

    assert len(slot_missing_blocks) == 3
    for block in slot_missing_blocks:
        assert "send_rtsp_response(writer, fd, 503, cseq, NULL, NULL);" in block

    # Each path records its own reason. A rejected registration never reaches
    # this loop (453 + close before the first request), so reaching DESCRIBE
    # without a slot means the slot was lost afterwards and nothing else has
    # recorded a reason for it.
    assert (
        'rtsp_note_describe_reject(&g_bridge, "describe_client_slot_lost");'
        in client_body
    )
    assert 'rtsp_note_reject_reason(&g_bridge, "setup_client_slot_lost");' in client_body
    assert 'rtsp_note_play_failure(&g_bridge, "play_client_slot_lost");' in client_body


def test_native_agent_ring_bye_falls_back_to_the_device_sip_user_of_the_model() -> None:
    media_bridge = _read_media_bridge()
    dialog = (ROOT / "native_agent/src/media_sip_dialog.c").read_text()
    invite = media_bridge[
        media_bridge.index("static void handle_ring_invite") :
    ]
    contact = invite[: invite.index("pthread_mutex_lock(&bridge->mutex);")]

    assert '"sip:%s@127.0.0.1:5060", c300x_device_sip_user()' in contact
    assert "c300x@" not in media_bridge
    assert "c300x@" not in dialog
