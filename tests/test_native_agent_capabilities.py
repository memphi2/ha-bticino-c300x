"""Execute the extracted capability serializer for both running codecs."""

import json
import subprocess
from pathlib import Path

from native_build import agent_archive


def test_native_capabilities_contract(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1] / "native_agent"
    binary = tmp_path / "capabilities-test"
    subprocess.run(
        [
            "gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
            str(root / "test" / "capabilities_test.c"),
            str(agent_archive()), "-pthread", "-ldl", "-Wl,--wrap=c300x_device_model",
            "-Wl,--wrap=c300x_panel_pinned_sha256",
            "-o", str(binary),
        ],
        check=True, capture_output=True, text=True,
    )
    result = subprocess.run([str(binary)], check=True, capture_output=True, text=True)
    documents = [json.loads(line) for line in result.stdout.splitlines()]
    c300 = subprocess.run([str(binary), "C300X"], check=True, capture_output=True, text=True)
    c300_documents = [json.loads(line) for line in c300.stdout.splitlines()]
    for index, document in enumerate(c300_documents[:4]):
        assert set(document["capabilities"]["maintenance"].values()) == {bool(index // 2)}
    assert len(documents) == 8
    # The agent names the one panel program its build allows: the panel lock's digest.
    lock = json.loads((root.parent / "panel" / "build-lock.json").read_text())
    for document in documents + c300_documents:
        assert document["agent"]["panel_sha256"] == lock["binary_sha256"]
    unpinned = subprocess.run([str(binary), "C300X", "no-panel"], check=True, capture_output=True, text=True)
    unpinned_documents = [json.loads(line) for line in unpinned.stdout.splitlines()]
    for document, pinned in zip(unpinned_documents, c300_documents, strict=True):
        assert document["agent"].pop("panel_sha256") is None
        pinned["agent"].pop("panel_sha256")
        assert document == pinned  # Nothing else follows the panel.
    for document in documents + c300_documents:
        caps = document["capabilities"]
        # The resolved stair light address of the context, on the C100X as on the C300X.
        assert caps["stair_light"] == {"supported": True, "default_address": "11"}
        assert caps["unit_stream"] is caps["doorbell_video"]["supported"]
        assert isinstance(caps["unit_stream"], bool)
        # An outdoor unit's view takes the client's voice whenever it runs (C300X and C100X alike).
        assert caps["unit_stream_talk"] is caps["unit_stream"]
        if caps["unit_stream"] and caps["auth"]["api_token_configured"]:
            assert caps["scoped_video_snapshot"] is True
        else:
            assert "scoped_video_snapshot" not in caps
    # Only the C100X activation adds its member; the documents before it are unchanged.
    assert documents[6]["capabilities"].pop("c100x_display") == {"supported": True}
    assert documents[6] == documents[5]
    assert all("c100x_display" not in document["capabilities"] for document in documents[:6] + c300_documents[:6])
    for index, document in enumerate(documents[:4]):
        caps = document["capabilities"]
        pcmu = bool(index % 2)
        maintenance = bool(index // 2)
        assert document["api_version"] == "2"
        assert caps["outdoor_units"] is caps["calls"] is True
        # The station follows its intercom calls, calls an internal or an external unit, every unit (general
        # call, pager) and ends its call on request.
        assert caps["intercom_calls"] == {"supported": True, "call": True, "call_external": True,
                                          "call_peer_kind": True, "call_general": True, "call_pager": True,
                                          "hangup": True, "hangup_instance": True}
        assert document["device"] == {
            # The model is the detected one, not the configured C300X.
            "id": "synthetic-id", "model": "C100X", "display_kind": "qt5_ondisk", "camera": "high_res",
            # The board as the kernel names it; no article number on this station.
            "model_check": "ok", "board": 'BTicino SHARK board (Dig-D/Car-C) "x"', "article": "",
            "firmware": '1.7.19"test',
        }
        assert document["agent"]["self_update_supported"] is maintenance
        assert caps["memo_led"] is (not maintenance)
        assert caps["ipv6_firewall_hook"] is maintenance
        assert document["agent"]["self_update_file_set_version"] == 7
        assert document["agent"]["takeover_pending"] is maintenance
        assert caps["https_callbacks"] is maintenance
        assert caps["maintenance"]["audio_codec_apply"] is False
        assert all(
            value is maintenance
            for key, value in caps["maintenance"].items()
            if key != "audio_codec_apply"
        )
        assert caps["doorbell_video"] == {
            "supported": True, "stream_path": '/doorbell"video',
            "audio_stream_path": "/audio", "recorder_stream_path": "/recorder",
            "audio_codec": "PCMU/8000", "talkback_supported": True,
            "talkback_codec": "PCMU/8000" if pcmu else "speex/8000",
            "talkback_payload_type": 0 if pcmu else 97,
        }
        assert caps["locks"]["locks"] == [{"id": "front", "name": 'Front "door"\\entry'}]
        assert caps["activations"] == {"supported": True, "count": 3}
        assert caps["announcements"] == {"supported": False}
        assert caps["mic_capture"] == {"supported": False, "cue": False}
        assert caps["ringer"] == {
            "supported": True, "mute": False, "volume": False,
            "min_volume": 0, "max_volume": 10, "step": 1,
        }
        assert caps["system_metrics"] == {
            "supported": True, "cpu": True, "load": True, "memory": True,
            "temperature": True, "flash_writes": True, "boot_time": True, "watch": True, "sample_interval_seconds": 30,
            "heartbeat_seconds": 600, "change_percent": 5,
        }
        # A display without patchable files has no key beep, alerts or bridge.
        assert caps["touch_tone"] == {"supported": False, "requires_display_patch": True}
        assert caps["display_alerts"] is False
        assert caps["display_bridge"] == {"supported": False, "configurable": False, "configured": True}
        # The C100X offers no answering machine and no memos.
        assert caps["answering_machine"] == {
            "supported": False, "status": False, "greeting_message": False,
            "messages": {"supported": False, "source": "local_files", "watch": False, "media": False, "delete": False},
        }
        assert caps["memos"] == {
            "supported": False, "text": False, "voice": False, "media": False, "source": "local_files",
            "watch": False, "delete": False, "write_text": False,
        }
    for document in c300_documents[:4]:
        caps = document["capabilities"]
        assert caps["answering_machine"] == {
            "supported": True, "status": True, "greeting_message": True,
            "messages": {"supported": True, "source": "local_files", "watch": True, "media": True, "delete": True},
        }
        assert caps["memos"] == {
            "supported": True, "text": True, "voice": True, "media": True, "source": "local_files",
            "watch": True, "delete": True, "write_text": True,
        }
    for offset in (0, 2):
        speex = documents[offset]
        pcmu = documents[offset + 1]
        speex["capabilities"]["doorbell_video"].update(
            talkback_codec="PCMU/8000", talkback_payload_type=0,
        )
        assert speex == pcmu  # No unrelated capability changes with the codec.
    disabled = documents[4]["capabilities"]
    assert disabled["announcements"] == {"supported": True}
    assert disabled["mic_capture"] == {"supported": True, "cue": False}
    for feature in ("doorbell_video", "doorbell_call", "home_call", "activations", "memos", "system_metrics"):
        assert disabled[feature]["supported"] is False
    assert disabled["memos"]["watch"] is False
    assert disabled["system_metrics"]["watch"] is False
    assert disabled["answering_machine"]["messages"]["supported"] is False
    assert disabled["answering_machine"]["messages"]["watch"] is False
    patchable = documents[5]["capabilities"]
    assert patchable["touch_tone"] == {"supported": True, "requires_display_patch": True}
    assert patchable["display_alerts"] is True
    assert patchable["display_bridge"] == {"supported": True, "configurable": True, "configured": True}
    assert patchable["ringer"]["mute"] is True
    assert disabled["display_navigation"] is False
    assert patchable["display_navigation"] is True
    for feature in ("touch_tone", "display_alerts", "display_bridge", "ringer", "display_navigation"):
        disabled[feature] = patchable[feature]
    assert disabled == patchable  # Nothing else follows the display.


def test_capabilities_reads_running_video_codec_without_firmware_probe() -> None:
    root = Path(__file__).resolve().parents[1] / "native_agent" / "src"
    source = (root / "http.c").read_text()
    handler = source.split("static void api_capabilities(", 1)[1].split("static void api_state(", 1)[0]
    assert "c300x_video_status(runtime->video, &video_status);" in handler
    assert ".device_codec_pcmu = video_status.device_codec_pcmu" in handler
    assert "c300x_audio_codec_read_status" not in handler
    assert "c300x_audio_codec_device_is_pcmu" not in handler
    assert "c300x_capabilities_json(config, &context, body, C300X_LARGE_RESPONSE_SIZE)" in handler
