"""Device detection: model and display kind, and the Qt 5 firmwares that follow from them."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from custom_components.bticino_c300x import device_installer as installer

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"


@pytest.fixture(scope="module")
def config_probe(tmp_path_factory):
    folder = tmp_path_factory.mktemp("qt5")
    marker = folder / "libQt5Core.so.5"
    c100x = folder / "BtClass100"
    named = folder / "dbfiles_ws.xml"
    binary = folder / "probe"
    curl = os.environ.get("CURL_INCLUDE_DIR", "")
    sources = [str(path) for path in sorted((NATIVE / "src").glob("*.c")) if path.name != "main.c"]
    subprocess.run(
        [
            "gcc", "-std=c11", "-O1", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
            "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
            *([f"-idirafter{curl}"] if curl else []),
            f"-DC300X_QT5_DISPLAY_MARKER={json.dumps(str(marker))}",
            f"-DC300X_C100X_DISPLAY_MARKER={json.dumps(str(c100x))}",
            f"-DC300X_DEVICE_INFO_XML={json.dumps(str(named))}",
            str(NATIVE / "test/qt5_display_test.c"), *sources,
            "-o", str(binary), "-pthread", "-ldl",
        ],
        check=True, capture_output=True, text=True,
    )

    def run(
        *, qt5: bool, high_resolution: bool | None = None, display_patch: bool = False,
        save: bool | None = None, c100x_display: bool = False, names_itself: str | None = None,
        video: bool = False, firmware: str | None = None, ring: bool | None = None,
        extra_av: dict | None = None,
    ) -> dict:
        marker.unlink(missing_ok=True)
        c100x.unlink(missing_ok=True)
        named.unlink(missing_ok=True)
        model = names_itself or ("C100X" if c100x_display else "C300X")
        version = firmware or ("1.5.8" if c100x_display else "3.0.6" if qt5 else "1.7.19")
        named.write_text(
            f"<root><webserver_type>{model}</webserver_type><ver_webserver>{version}</ver_webserver></root>\n",
            encoding="utf-8",
        )
        if qt5:
            marker.write_bytes(b"")
        if c100x_display:
            c100x.write_bytes(b"")
        config = json.loads((NATIVE / "config.example.json").read_text(encoding="utf-8"))
        config["video"]["av"].pop("highResolution", None)
        if high_resolution is not None:
            config["video"]["av"]["highResolution"] = high_resolution
        config["video"]["av"].update(extra_av or {})
        config["video"]["enabled"] = video
        if display_patch:
            config["maintenance"]["adminToken"] = "admin"
            config["maintenance"]["qmlPatch"] = {"enabled": True, "script": "/data/qml_patch.sh"}
            config["maintenance"]["guiReload"] = {"enabled": True, "script": "/data/qml_patch.sh"}
        path = folder / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        command = [str(binary), str(path)] + ([] if save is None else [str(int(save))])
        command += [] if ring is None else [str(int(ring))]
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        answer = json.loads(result.stdout)
        stored = json.loads(path.read_text(encoding="utf-8"))["video"]["av"]
        answer["stored"] = stored.get("highResolution")
        answer["stored_ring"] = stored.get("ringHighResolution")
        answer["stored_av"] = stored
        return answer

    return run


def test_the_agent_fixes_the_low_resolution_stream_on_a_qt5_display(config_probe):
    assert config_probe(qt5=False, high_resolution=None)["high_resolution"] == 1
    assert config_probe(qt5=False, high_resolution=False)["high_resolution"] == 0
    # 3.0.x sends only the low-resolution stream on to other receivers,
    # so the agent uses it whatever the config says.
    assert config_probe(qt5=True, high_resolution=None)["high_resolution"] == 0
    assert config_probe(qt5=True, high_resolution=True)["high_resolution"] == 0


def test_the_camera_resolution_is_saved_and_refused_high_on_a_qt5_display(config_probe):
    low = config_probe(qt5=False, high_resolution=True, save=False)
    assert (low["saved"], low["changed"], low["high_resolution"], low["stored"]) == (1, 1, 0, False)
    high = config_probe(qt5=False, high_resolution=False, save=True)
    assert (high["saved"], high["changed"], high["high_resolution"], high["stored"]) == (1, 1, 1, True)
    same = config_probe(qt5=False, high_resolution=True, save=True)
    assert (same["saved"], same["changed"]) == (1, 0)
    refused = config_probe(qt5=True, high_resolution=None, save=True)
    assert (refused["saved"], refused["high_resolution"], refused["stored"]) == (0, 0, None)
    assert config_probe(qt5=True, high_resolution=None, save=False)["saved"] == 1


@pytest.mark.parametrize(("qt5", "c100x_display", "model", "kind"), [
    (False, False, "C300X", "qt4_ondisk"),
    (True, False, "C300X", "qt5_rcc"),
    (True, True, "C100X", "qt5_ondisk"),
    (False, True, "C100X", "qt5_ondisk"),
], ids=["c300x-1.7-2.0", "c300x-3.0", "c100x-1.5", "c100x-no-library-marker"])
def test_the_agent_names_the_model_and_display_of_each_firmware(config_probe, qt5, c100x_display, model, kind):
    answer = config_probe(qt5=qt5, c100x_display=c100x_display, display_patch=True)
    assert (answer["model"], answer["display_kind"]) == (model, kind)
    # Every C300X gets the Display patch, the C100X its own activation; the
    # Qt 5 firmwares send only the low stream.
    qt4 = kind == "qt4_ondisk"
    assert answer["files_patchable"] == answer["display_patch"] == int(model == "C300X")
    # The display program is restarted on every C300X, never on the C100X.
    assert answer["restartable"] == answer["gui_reload"] == int(model == "C300X")
    assert answer["resolution_fixed"] == int(not qt4)
    assert answer["high_resolution"] == int(qt4)
    # The profile holds the same three facts; every helper above asks it.
    assert answer["profile"] == [
        int(model == "C100X"), ["qt4_ondisk", "qt5_rcc", "qt5_ondisk"].index(kind), int(not qt4)]


def test_only_the_profile_reads_the_markers_of_the_station():
    sources = {path.name: path.read_text(encoding="utf-8") for path in (NATIVE / "src").glob("*.[ch]")}
    readers = sorted(name for name, text in sources.items() if "libQt5Core" in text or "BtClass100\"" in text)
    assert readers == ["device_detect.c"]
    detect = sources["device_detect.c"]
    profile = detect[detect.index("struct c300x_device_profile c300x_device_profile(void)"):]
    profile = profile[:profile.index("\n}\n")]
    assert detect.count("access(") == profile.count("access(") == 2


def test_a_c100x_keeps_the_low_stream_whatever_its_libraries(config_probe):
    # Its bt_av_media builds no high-resolution branch on the C100X board.
    answer = config_probe(qt5=False, c100x_display=True, high_resolution=True)
    assert (answer["model"], answer["resolution_fixed"], answer["high_resolution"]) == ("C100X", 1, 0)


def _script_profile_block(name: str = "qml_patch.sh") -> tuple[str, str]:
    text = (NATIVE / "scripts" / name).read_text(encoding="utf-8")
    head, rest = text.split("# device-profile-begin\n")
    block, tail = rest.split("# device-profile-end\n")
    return block, head + tail


def test_the_scripts_ask_one_profile_block_for_the_station():
    block, patch_rest = _script_profile_block()
    remove_block, remove_rest = _script_profile_block("remove_agent.sh")
    assert block == remove_block
    # The same files as device_detect.c.
    detect = (NATIVE / "src/device_detect.c").read_text(encoding="utf-8")
    for path in ("/usr/lib/libQt5Core.so.5", "/home/bticino/bin/gui/BtClass100",
                 "/home/bticino/sp/dbfiles_ws.xml"):
        assert path in block and path in detect
    for rest in (patch_rest, remove_rest):
        assert "QT5_MARKER" not in rest and "libQt5Core" not in rest
        assert '-e "$C100X_MARKER"' not in rest and "DEVICE_INFO_XML" not in rest
        # A station that anything names a C100X is decided by its display kind.
        assert '"$DEVICE_MODEL" =' not in rest
    for script in (NATIVE / "scripts").glob("*.sh"):
        if script.name not in ("qml_patch.sh", "remove_agent.sh") and not script.name.startswith("c100x_"):
            assert "libQt5Core" not in script.read_text(encoding="utf-8"), script.name


@pytest.mark.parametrize(("named", "qt5", "c100x", "expected"), [
    ("C300X", False, False, "C300X ok qt4_ondisk"),
    ("C300X", True, False, "C300X ok qt5_rcc"),
    ("C100X", True, True, "C100X ok qt5_ondisk"),
    (None, False, False, "C300X unread qt4_ondisk"),
    (None, True, False, "C300X mismatch qt4_ondisk"),
    (None, True, True, "C300X mismatch qt4_ondisk"),
    ("C500X", True, False, "C300X mismatch qt4_ondisk"),
    ("C300X", True, True, "C300X mismatch qt5_rcc"),
    ("C100X", True, False, "C100X mismatch qt5_ondisk"),
    ("C100X", False, False, "C100X mismatch qt5_ondisk"),
])
def test_the_script_profile_block_reads_the_station_like_the_agent(tmp_path, named, qt5, c100x, expected):
    """The same table as tests/test_native_device_identity.py for the agent."""

    if named is not None:
        firmware = "3.0.6" if qt5 else "1.7.19"
        (tmp_path / "dbfiles_ws.xml").write_text(
            f"<Root_Element>\n      <webserver_type>{named}</webserver_type>\n"
            f"      <ver_webserver>{firmware}</ver_webserver>\n</Root_Element>\n", encoding="utf-8")
    if qt5:
        (tmp_path / "qt5").write_bytes(b"")
    if c100x:
        (tmp_path / "c100x").write_bytes(b"")
    script = "set -eu\n" + _script_profile_block()[0] + 'echo "$DEVICE_MODEL $DEVICE_MODEL_CHECK $DEVICE_DISPLAY"\n'
    for shell in (["sh"], ["busybox", "sh"]):
        if shutil.which(shell[0]) is None:
            continue
        result = subprocess.run(
            [*shell, "-c", script], capture_output=True, text=True, check=True,
            env={"PATH": os.environ["PATH"], "C300X_QML_DEVICE_INFO_XML": str(tmp_path / "dbfiles_ws.xml"),
                 "C300X_QML_QT5_MARKER": str(tmp_path / "qt5"), "C300X_QML_C100X_MARKER": str(tmp_path / "c100x")},
        )
        assert result.stdout.strip() == expected, shell


def test_the_agent_offers_each_video_resolution_field_where_it_applies():
    # Runtime behaviour per firmware: tests/test_native_http_video_resolution.py.
    http = (NATIVE / "src/http.c").read_text(encoding="utf-8")
    capabilities = (NATIVE / "src/capabilities.c").read_text(encoding="utf-8")
    assert ".camera_resolution_fixed = c300x_device_camera_resolution_fixed()," in http
    assert ".video_resolution_ring = c300x_local_high_supported(config)," in http
    assert ".display_kind = c300x_display_kind_name(profile.display)," in http
    assert '\\"video_resolution_live\\":%s,\\"video_resolution_ring\\":%s,\\"camera_quality\\":%s' in capabilities
    assert "config->video_enabled && !context->camera_resolution_fixed" in capabilities
    assert "config->video_enabled && context->video_resolution_ring" in capabilities
    assert "camera_resolution\\\"" not in capabilities and "sip_video_high" not in capabilities
    assert "/api/v1/maintenance/video-resolution" in http
    assert "/api/v1/maintenance/camera-resolution" not in http and "sip-video-high" not in http


# Live view: every Qt 4 C300X, as the former Camera resolution select.
# Doorbell calls: only on 1.7.19 and 2.0.2, by firmware version.
@pytest.mark.parametrize(("firmware", "qt5", "c100x_display", "live", "ring"), [
    ("1.7.19", False, False, True, True),
    ("2.0.2", False, False, True, True),
    ("1.7.17", False, False, True, False),
    ("3.0.6", True, False, False, False),
    ("1.5.8", False, True, False, False),
], ids=["1.7.19", "2.0.2", "1.7.17", "3.0.6", "c100x-1.5.8"])
def test_live_views_and_doorbell_calls_default_to_high_where_offered(
    config_probe, firmware, qt5, c100x_display, live, ring,
):
    answer = config_probe(qt5=qt5, c100x_display=c100x_display, firmware=firmware, video=True)
    # Nothing saved: the defaults decide (camera_quality 0 is the High branch).
    assert answer["ring_high_resolution"] == 1
    assert (answer["camera_quality"], answer["ring_local_high"]) == (int(not live), int(ring))
    assert answer["high_resolution"] == int(live) == int(not answer["resolution_fixed"])
    # An outdoor unit's view reads the local High stream with Live view where
    # doorbell calls can: on 1.7.19 and 2.0.2 only.
    assert answer["unit_local_high"] == int(ring)
    # Without video no doorbell call or unit view reads the local High stream either.
    off = config_probe(qt5=qt5, c100x_display=c100x_display, firmware=firmware, video=False)
    assert off["ring_local_high"] == off["unit_local_high"] == 0
    # Live view is writable wherever it is offered; High is refused elsewhere.
    low = config_probe(qt5=qt5, c100x_display=c100x_display, firmware=firmware, video=True, save=False, ring=True)
    assert (low["saved"], low["camera_quality"], low["unit_local_high"]) == (1, 1, 0)
    high = config_probe(qt5=qt5, c100x_display=c100x_display, firmware=firmware, video=True, save=True, ring=True)
    assert (high["saved"], high["camera_quality"]) == ((1, 0) if live else (0, 1))


def test_live_view_sets_the_live_views_and_doorbell_calls_their_own_picture(config_probe):
    low = config_probe(qt5=False, video=True, high_resolution=True, save=False, ring=True)
    assert (low["saved"], low["changed"], low["high_resolution"], low["camera_quality"]) == (1, 1, 0, 1)
    assert (low["ring_high_resolution"], low["ring_local_high"], low["unit_local_high"]) == (1, 1, 0)
    assert (low["stored"], low["stored_ring"]) == (False, None)
    ring_low = config_probe(qt5=False, video=True, save=True, ring=False)
    assert (ring_low["saved"], ring_low["changed"], ring_low["camera_quality"], ring_low["ring_local_high"]) == (1, 1, 0, 0)
    # Doorbell calls on Low leave an outdoor unit's view on Live view's High.
    assert ring_low["unit_local_high"] == 1
    assert (ring_low["stored"], ring_low["stored_ring"]) == (True, False)
    back = config_probe(qt5=False, video=True, extra_av={"ringHighResolution": False}, save=True, ring=True)
    assert (back["saved"], back["changed"], back["ring_local_high"], back["stored_ring"]) == (1, 1, 1, None)
    same = config_probe(qt5=False, video=True, save=True, ring=True)
    assert (same["saved"], same["changed"]) == (1, 0)


def test_the_removed_sip_high_modes_are_not_carried_over(config_probe):
    # The former per-view switches (off by default) are not migrated: the
    # station's views follow the two settings, High unless chosen otherwise.
    answer = config_probe(qt5=False, video=True, extra_av={"sipHighModes": 0})
    assert (answer["camera_quality"], answer["ring_local_high"]) == (0, 1)
    saved = config_probe(qt5=False, video=True, extra_av={"sipHighModes": 3}, save=False, ring=True)
    assert saved["changed"] == 1 and "sipHighModes" not in saved["stored_av"]


def test_the_agent_offers_the_display_patch_on_both_displays(config_probe):
    # On a Qt 5 display the patch script works through the preloaded resource file.
    assert config_probe(qt5=False, high_resolution=None, display_patch=True)["display_patch"] == 1
    assert config_probe(qt5=True, high_resolution=None, display_patch=True)["display_patch"] == 1


@pytest.mark.parametrize("qt5", [False, True], ids=["qt4", "qt5"])
def test_a_station_whose_name_contradicts_its_display_is_offered_no_display_patch(config_probe, qt5):
    """The patch script refuses to write there: an offered patch or a label write could only fail."""

    for names_itself in (None, "C300X"):
        agreed = config_probe(qt5=qt5, display_patch=True, names_itself=names_itself)
        assert agreed["files_patchable"] == agreed["display_patch"] == 1
    mismatch = config_probe(qt5=qt5, display_patch=True, names_itself="C100X")
    assert (mismatch["model"], mismatch["display_kind"]) == ("C100X", "qt5_ondisk")
    assert mismatch["files_patchable"] == mismatch["display_patch"] == 0
    assert mismatch["restartable"] == mismatch["gui_reload"] == 0


def test_the_agent_asks_the_patch_script_for_the_label_on_both_displays():
    routes = (NATIVE / "src/http_device_user.c").read_text(encoding="utf-8")
    assert "c300x_device_display_is_qt5()" not in routes
    # Creation, deletion and routing restoration skip the label on a C100X only.
    assert routes.count("c300x_device_display_files_patchable()") == 1
    assert routes.count("c300x_label_script_usable(") == 2
    label = (NATIVE / "src/device_user_label.c").read_text(encoding="utf-8")
    assert "return c300x_device_display_files_patchable() && access(script, X_OK) == 0;" in label


class _Device:
    def __init__(self, *, qt5: bool, c100x: bool = False) -> None:
        self.qt5 = qt5
        self.c100x = c100x
        self.commands: list[str] = []

    def run(self, command: str) -> str:
        self.commands.append(command)
        if "libQt5Core" in command:
            marker = "qt5" if self.qt5 else "qt4"
            model = "c100x\nnamed-C100X" if self.c100x else "c300x\nnamed-C300X"
            return f"{marker}\n{model}\n" + ("firmware-3.0.6\n" if self.qt5 else "")
        return json.dumps({"ok": True, "core_patched": True, "gui_running": True, "patched": True})


def test_the_installer_names_the_display_like_the_agent():
    device = _Device(qt5=True)
    assert installer._device_profile(device).display == "qt5_rcc"
    assert device.commands == [
        "test -e /usr/lib/libQt5Core.so.5 && echo qt5 || echo qt4; "
        "test -e /home/bticino/bin/gui/BtClass100 && echo c100x || echo c300x; "
        "sed -n -e 's:.*<webserver_type>[[:space:]]*\\(C[13]00X\\)[[:space:]]*</webserver_type>.*:named-\\1:p' "
        "-e 's:.*<webserver_type>[[:space:]]*\\(C3X2\\)[[:space:]]*</webserver_type>.*:named-\\1:p' "
        "/home/bticino/sp/dbfiles_ws.xml 2>/dev/null; "
        "sed -n 's:.*<ver_webserver>[[:space:]]*\\(3\\.0\\.[0-9][0-9]*\\)[[:space:]]*</ver_webserver>.*:firmware-\\1:p' "
        "/home/bticino/sp/dbfiles_ws.xml 2>/dev/null | sed -n 1p; "
        "echo machine-$(uname -m 2>/dev/null)"
    ]
    assert installer._device_profile(_Device(qt5=False)).display == "qt4_ondisk"
    assert installer._device_profile(_Device(qt5=True, c100x=True)).display == "qt5_ondisk"


class _Mute(_Device):
    def run(self, command: str) -> str:
        self.commands.append(command)
        return ""


def test_an_unreadable_display_answer_counts_as_the_qt4_display():
    assert installer._device_profile(_Mute(qt5=True)).display == "qt4_ondisk"


@pytest.mark.parametrize("qt5", [False, True])
def test_a_c100x_gets_no_display_patch_and_the_low_stream_for_now(qt5):
    c100x = _Device(qt5=qt5, c100x=True)
    kind = installer._device_profile(c100x).display
    assert installer._display_actions(kind, True) == installer._display_actions(kind, False) == ()
    # Every C300X keeps the steps of 2.10.0.
    for c300x in ("qt4_ondisk", "qt5_rcc"):
        assert installer._display_actions(c300x, False) == ("core-apply",)
        assert installer._display_actions(c300x, True) == ("core-apply", "apply")
    source = Path(installer.__file__).read_text(encoding="utf-8")
    assert "for action in _display_actions(kind, request.apply_gui_patch):" in source
    unset = json.dumps({"video": {"av": {}}}).encode()
    low = json.loads(installer._apply_qt5_low_res_video_default(installer._device_profile(c100x).display, unset))
    assert low["video"]["av"]["highResolution"] is False


def test_the_display_patch_runs_on_both_displays():
    for qt5 in (True, False):
        device = _Device(qt5=qt5)
        installer._apply_qml_patch_sync(device, "/data/agent", "apply")
        assert any("qml_patch.sh" in command for command in device.commands)


def test_the_installer_fixes_the_low_resolution_only_on_a_qt5_display():
    unset = json.dumps({"video": {"av": {}}}).encode()
    low = json.loads(installer._apply_qt5_low_res_video_default("qt5_rcc", unset))
    assert low["video"]["av"]["highResolution"] is False
    assert installer._apply_qt5_low_res_video_default("qt4_ondisk", unset) == unset
    pinned = json.dumps({"video": {"av": {"highResolution": True}}}).encode()
    fixed = json.loads(installer._apply_qt5_low_res_video_default("qt5_rcc", pinned))
    assert fixed["video"]["av"]["highResolution"] is False
    assert installer._apply_qt5_low_res_video_default("qt4_ondisk", pinned) == pinned
