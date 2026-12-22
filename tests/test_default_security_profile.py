from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from custom_components.bticino_c300x.device_installer import (  # noqa: E402
    DEFAULT_REMOTE_DIR,
    _device_config_json,
)


def test_sample_config_is_bootstrap_only_and_does_not_enable_heavy_paths() -> None:
    config = json.loads(
        (ROOT / "native_agent" / "config.example.json").read_text(encoding="utf-8")
    )

    assert config["listen"] == {
        "host": "127.0.0.1",
        "apiPort": 8091,
        "uiPort": 8090,
        "allowLan": False,
    }
    assert config["api"] == {"token": "", "noAuth": True}
    assert config["maintenance"]["enabled"] is True
    assert config["maintenance"]["allowNoAuth"] is True
    assert config["maintenance"]["sshStart"]["enabled"] is False
    assert config["maintenance"]["reboot"]["enabled"] is False
    assert config["maintenance"]["agentRemove"]["enabled"] is False
    assert config["maintenance"]["guiReload"]["enabled"] is False
    assert config["maintenance"]["qmlPatch"]["enabled"] is False
    assert config["maintenance"]["firewall"]["enabled"] is False
    assert config["maintenance"]["ipv6Firewall"]["enabled"] is False
    assert config["activations"]["enabled"] is True
    assert config["activations"]["autoDiscover"] is True
    assert "discoveryRoots" not in config["activations"]
    assert config["device"]["stairLightDefaultAddress"] == ""
    assert config["activations"]["items"] == []
    assert config["video"]["enabled"] is False
    assert set(config["video"]["sip"]) == {"domain", "devaddr", "localIp", "localPort", "useTcp"}
    assert config["video"]["sip"]["domain"] == ""
    assert config["displayBridge"]["enabled"] is True
    assert config["displayBridge"]["homeAssistant"] == {"requestTimeoutMs": 3000}


def test_installer_config_closes_noauth_and_enables_runtime_defaults() -> None:
    config = json.loads(
        _device_config_json(
            api_token="api-token",
            maintenance_token="maintenance-token",
            agent_port=8091,
        )
    )

    assert config["listen"] == {
        "host": "0.0.0.0",
        "apiPort": 8091,
        "uiPort": 8090,
        "allowLan": True,
    }
    assert config["api"] == {"token": "api-token", "noAuth": False}
    assert config["maintenance"]["adminToken"] == "maintenance-token"
    assert config["maintenance"]["allowNoAuth"] is False
    assert config["maintenance"]["firewall"]["enabled"] is True
    assert config["maintenance"]["ipv6Firewall"]["enabled"] is False
    assert config["maintenance"]["qmlPatch"] == {
        "enabled": True,
        "script": f"{DEFAULT_REMOTE_DIR}/qml_patch.sh",
    }
    assert config["maintenance"]["agentRemove"] == {
        "enabled": True,
        "script": f"{DEFAULT_REMOTE_DIR}/remove_agent.sh",
    }
    assert config["activations"]["enabled"] is True
    assert config["activations"]["autoDiscover"] is True
    # The agent reads the station's own items from archive.xml; it scans no directories.
    assert "discoveryRoots" not in config["activations"]
    # No stair light address set: the agent uses the station's own.
    assert config["device"]["stairLightDefaultAddress"] == ""
    assert config["activations"]["items"] == []
    assert config["video"]["enabled"] is True
    assert config["displayBridge"]["enabled"] is False


def test_agent_setup_completion_closes_noauth_without_disabling_token_auth() -> None:
    text = (ROOT / "native_agent" / "src" / "http_settings.c").read_text(encoding="utf-8")
    body = text.rsplit("void handle_auth_config_post", maxsplit=1)[1].split(
        "\n}\n",
        maxsplit=1,
    )[0]

    assert 'c300x_json_bool_field(request->body, "setupComplete", &value)' in body
    assert "if (setup_complete && updated->api_token[0] != '\\0')" in body
    assert "updated->api_no_auth = 0" in body
    assert "updated->maintenance_no_auth_allowed = 0" in body
    assert "updated->api_token[0] = '\\0'" not in body
    assert "updated->maintenance_admin_token[0] = '\\0'" not in body


def test_video_default_is_webrtc_on_demand_with_persistent_rtsp_listener() -> None:
    camera_text = (
        ROOT / "custom_components" / "bticino_c300x" / "camera.py"
    ).read_text(encoding="utf-8")
    rtsp_orchestrator_text = (
        ROOT
        / "custom_components"
        / "bticino_c300x"
        / "camera_media"
        / "rtsp_orchestrator.py"
    ).read_text(encoding="utf-8")
    smoke_text = (ROOT / "native_agent" / "test" / "smoke.py").read_text(
        encoding="utf-8"
    )

    assert (
        "Camera that exposes the agent media bridge through native WebRTC"
        in camera_text
    )
    assert "async_handle_async_webrtc_offer" in camera_text
    assert "async_activate_doorbell_video" in rtsp_orchestrator_text
    assert "audio=audio" in rtsp_orchestrator_text
    assert "self._owner._build_stream_url(audio=True)" in rtsp_orchestrator_text
    assert 'rtsp_describe(rtsp_port, "/doorbell-video")' in smoke_text
    assert '"/api/v1/video/doorbell/actions/activate"' in smoke_text
    assert '"/api/v1/video/doorbell/actions/stop"' in smoke_text


def test_gui_and_firewall_writes_are_maintenance_only() -> None:
    firewall_text = (ROOT / "native_agent" / "src" / "firewall_routes.c").read_text(encoding="utf-8")
    setup_body = (ROOT / "native_agent" / "src" / "http_setup_page.c").read_text(encoding="utf-8")
    assert "void c300x_http_setup_page(int client_fd)" in setup_body

    assert "apply_qml_patch" not in setup_body
    assert "apply_firewall" not in setup_body
    assert "apply_ipv6_firewall" not in setup_body
    assert "confirm_matches(request, confirmation)" in firewall_text
    # The Display patch routes and their confirmations live with the maintenance jobs.
    maintenance_text = (ROOT / "native_agent" / "src" / "http_maintenance.c").read_text(encoding="utf-8")
    assert '"apply_qml_patch"' in maintenance_text
    assert "confirm_matches(request, confirmation)" in maintenance_text
    assert '"apply_firewall"' in firewall_text
    assert '"apply_ipv6_firewall"' in firewall_text


def test_config_mutation_writes_are_semantic_and_idempotent() -> None:
    src = ROOT / "native_agent" / "src"
    auth = (src / "http_settings.c").read_text(encoding="utf-8")
    mqtt = (src / "http_mqtt_settings.c").read_text(encoding="utf-8")
    update = (src / "http_update.c").read_text(encoding="utf-8")
    config_text = (ROOT / "native_agent" / "src" / "config.c").read_text(
        encoding="utf-8"
    )
    auth_body = auth.rsplit("void handle_auth_config_post", maxsplit=1)[
        1
    ].split("\n}\n", maxsplit=1)[0]
    mqtt_body = mqtt.rsplit("void handle_mqtt_post", maxsplit=1)[1].split(
        "\n}\n",
        maxsplit=1,
    )[0]
    normalize_body = update.rsplit(
        "void handle_config_normalize",
        maxsplit=1,
    )[1].split("\n}\n", maxsplit=1)[0]

    assert "c300x_config_persisted_equal(baseline, updated)" in auth_body
    assert "c300x_config_persisted_equal(config, updated)" in mqtt_body
    assert "c300x_save_config_if_changed(updated" in auth_body
    assert "c300x_save_mqtt_config(config, updated" in mqtt_body
    assert "c300x_normalize_config(config" in normalize_body
    assert "c300x_save_config_if_changed(desired" in config_text
    assert "if (changed)" in normalize_body
    assert "memcmp(&baseline" not in auth_body
    assert "memcmp(config, updated" not in mqtt_body
    assert "return config->api_token_from_env ? config->api_file_token : config->api_token" in config_text


def test_native_agent_config_save_preserves_existing_owner() -> None:
    config_text = (ROOT / "native_agent" / "src" / "config.c").read_text(
        encoding="utf-8"
    )
    save_body = config_text.rsplit("static int save_config_internal", maxsplit=1)[
        1
    ].split("int c300x_save_config", maxsplit=1)[0]
    writer = (ROOT / "native_agent" / "src" / "file_atomic_private.c").read_text(
        encoding="utf-8"
    )
    open_body = writer.split("FILE *c300x_atomic_open_private", maxsplit=1)[1].split(
        "static int same_content", maxsplit=1
    )[0]
    close_body = writer.split("int c300x_atomic_close_private", maxsplit=1)[1].split(
        "int c300x_write_private", maxsplit=1
    )[0]

    # The config goes through the private writer and keeps the old owner.
    assert "c300x_atomic_open_private(config->config_path" in save_body
    assert "C300X_ATOMIC_KEEP_OWNER" in save_body
    assert save_body.index("c300x_atomic_open_private(") < save_body.index("write_config(file,")
    for call in ("fopen(", "mkstemp(", "chown(", "chmod(", "rename("):
        assert call not in save_body
    # Private from creation, owner and mode set on the descriptor, never
    # through the temporary name, and complete on disk before the rename.
    assert "mkstemp(temp)" in open_body and "fopen(temp" not in open_body
    assert "fchown(fd, old.st_uid, old.st_gid)" in writer
    assert "chown(temp" not in writer and "chmod(temp" not in writer
    assert "errno != EPERM" not in writer
    assert close_body.index("keep_owner(fd, path)") < close_body.index("fchmod(fd,")
    assert close_body.index("fchmod(fd,") < close_body.index("fsync(fd)")
    assert close_body.index("fsync(fd)") < close_body.index("fclose(file) != 0")
    assert close_body.index("fclose(file) != 0") < close_body.index("rename(temp, path)")


def test_installer_config_keeps_the_stair_light_address_the_user_set() -> None:
    config = json.loads(
        _device_config_json(
            api_token="api-token",
            maintenance_token="maintenance-token",
            agent_port=8091,
            device_activation_mode="manual",
            device_activation_stair_light_p="02",
            device_activation_stair_light_n="01",
        )
    )

    assert config["device"]["stairLightDefaultAddress"] == "21"
