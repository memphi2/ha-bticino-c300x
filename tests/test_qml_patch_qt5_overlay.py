"""The Display patch on firmware 3.0.x: from the files inside BtClass to the preloaded resource file."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
import qml_standins as standins
from overlay_lab import overlay_env, snapshot

from tests.test_display_qt5 import (
    FLAGS,
    _program,
    _qt_find,
    overlay_blob,
    sources,
)
from tests.test_qml_patch_qt5 import VENDOR_FILES, _qt5_form
from tests.test_qml_patch_script import (
    RESTORES,
    SCRIPT,
    SOURCE_DIR,
    _write_original_gui,
)

# The start script of this stand-in station, with the lines the patch works at.
WRAPPER, WRAPPER_ROW = standins.marked_row(
    "BtClass_qws",
    "#!/bin/sh\n"
    'trap "killall BtClass; exit 0" SIGTERM\n'
    "export QT_QPA_PLATFORM=eglfs\n"
    "\n"
    "./bin/gui/BtClass &  @start\n"
    "wait  @wait\n",
)
ANOTHER_BUILD = "// another build\n"


def _main_app_row(extra: str) -> str:
    """The main page with `extra` after its import line, as the patch reads it."""
    text, places = standins.PAGES["MainApp.qml"]
    head, rest = text.split("\n", 1)
    moved = {name: [line + (line > 1) * extra.count("\n") for line in lines] for name, lines in places.items()}
    return standins.table_row("MainApp.qml", head + "\n" + extra + rest, moved)


def _vendor_files(tmp_path: Path, *, main_app_extra: str = "") -> dict[str, bytes]:
    plain = tmp_path / "plain-vendor"
    plain.mkdir(parents=True, exist_ok=True)
    _write_original_gui(plain)
    files = {rel: _qt5_form((plain / rel).read_text()).encode() for rel in VENDOR_FILES}
    # After the import line: a stock file still ends with its closing brace.
    head, rest = files["MainApp.qml"].split(b"\n", 1)
    files["MainApp.qml"] = head + b"\n" + main_app_extra.encode() + rest
    return files


def restore_everything(device: Device, **env: str) -> dict[str, object]:
    """Every patch taken off, one restore after the other; the last status."""
    return [device.ok(action, **env) for action in RESTORES][-1]


@pytest.fixture(scope="module")
def programs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Two display programs (two firmware builds) and the agent that reads them."""

    out = tmp_path_factory.mktemp("qt5-programs")
    paths = {}
    for name, extra in (("first", ""), ("second", ANOTHER_BUILD)):
        body, _ = _program(_vendor_files(out / name, main_app_extra=extra))
        paths[name] = out / name / "BtClass"
        paths[name].write_bytes(body)
    cli = out / "display-qt5"
    subprocess.run(
        ["gcc", *FLAGS,
         f'-DC300X_DISPLAY_QT5_TEST_WRAPPER={{"{hashlib.sha256(WRAPPER.encode()).hexdigest()}", {len(WRAPPER.encode())}}}',
         *sources(), str(overlay_blob(out)), "-o", str(cli), "-ldl"],
        check=True, capture_output=True, text=True,
    )
    agent = out / "c300x-agent-native"
    agent.write_text(
        "#!/bin/sh\n"
        # A station of firmware 3.0.x, as the agent reads it.
        '[ "$1" != --device-profile ] || exec echo "C300X ok qt5_rcc"\n'
        f'[ "$1" != --overlay ] || exec "{overlay_env(out)["C300X_QML_AGENT_BIN"]}" "$@"\n'
        '[ "$1" = --display-qt5 ] || exit 2\n'
        "shift\n"
        'if { [ "$1" = pack ] || { [ "$1" = keep ] && [ $# -gt 4 ]; }; } && [ -n "${QT5_TEST_PACK_FAILS:-}" ]; then\n'
        '  echo \'{"ok":false}\'; exit 1\n'
        'fi\n'
        'if [ "$1" = keep ] && [ $# -gt 4 ] && [ -n "${QT5_TEST_KEEP_FAILS_ONCE:-}" ] \\\n'
        '    && mkdir "$QT5_TEST_KEEP_FAILS_ONCE" 2>/dev/null; then\n'
        '  echo \'{"ok":false}\'; exit 1\n'
        'fi\n'
        f'exec "{cli}" "$@"\n'
    )
    agent.chmod(0o755)
    paths["agent"] = agent
    return paths


class Device:
    def __init__(self, tmp_path: Path, programs: dict[str, Path]) -> None:
        self.root = tmp_path
        self.programs = programs
        self.program = programs["first"]
        self.qt5_root = tmp_path / "agent/display-qt5"
        self.gui = self.qt5_root / "skins/default"
        self.overlay = tmp_path / "overlay"
        self.rcc = tmp_path / "agent/display-qt5.rcc"
        self.lib = tmp_path / "agent/c300x-qrc-overlay.so"
        self.wrapper = tmp_path / "bin/BtClass_qws"
        self.wrapper.parent.mkdir(parents=True)
        self.wrapper.write_text(WRAPPER)
        self.wrapper.chmod(0o755)
        self.rcc.parent.mkdir(parents=True)
        self.boot_id = tmp_path / "boot_id"
        self.boot_id.write_text("boot-1\n")
        self.temp = tmp_path / "temp"
        self.temp.mkdir()

    def run(self, action: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(SCRIPT), action], capture_output=True, text=True,
                              env=self.environment(**env), check=False)

    def environment(self, **env: str) -> dict[str, str]:
        return {
            **os.environ,
            "C300X_QML_QT5_ROOT": str(self.qt5_root),
            "C300X_QML_GUI_DIR": str(self.gui),
            **overlay_env(self.overlay),
            "C300X_QML_SOURCE_DIR": str(SOURCE_DIR),
            "C300X_QML_QT5_RCC": str(self.rcc),
            "C300X_QML_QT5_OVERLAY_LIB": str(self.lib),
            "C300X_QML_QT5_LOG": str(self.root / "display-qt5.log"),
            "C300X_QML_GUI_WRAPPER": str(self.wrapper),
            "C300X_QML_GUI_ROOT": str(self.root),
            "C300X_QML_AGENT_BIN": str(self.programs["agent"]),
            "C300X_QT5_GUI_BINARY": str(self.program),
            "C300X_QML_RELOAD_GUI": "0",
            "C300X_QML_BOOT_ID": str(self.boot_id),
            "C300X_QML_PAGE_TABLE": str(standins.write_page_table(self.root, WRAPPER_ROW, _main_app_row(ANOTHER_BUILD))),
            # The restart run directory of this test, never the host's /tmp one.
            "C300X_QML_GUI_RUN_DIR": str(self.root / "gui-restart"),
            # Staged files of a script a test kills stay in the test's folder.
            "TMPDIR": str(self.temp),
            **env,
        }

    def ok(self, action: str, **env: str) -> dict[str, object]:
        result = self.run(action, **env)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout.strip().splitlines()[-1])

    def packed(self, rel: str) -> bytes | None:
        return _qt_find(self.rcc.read_bytes(), f"skins/default/{rel}")

    @property
    def failed(self) -> Path:
        return Path(f"{self.rcc}.failed")

    @property
    def pages(self) -> Path:
        """The pages the agent keeps for the next start."""
        return self.overlay / "store/display-qt5.pages"

    def defaults(self) -> dict[str, str]:
        """The station's own paths: the copies and the resource file in the overlay's RAM folder."""
        env = self.environment(C300X_AGENT_DIR=str(self.root / "agent"))
        for name in ("C300X_QML_QT5_ROOT", "C300X_QML_QT5_RCC", "C300X_QML_GUI_DIR"):
            del env[name]
        return env

    def state(self) -> dict[str, tuple[bytes, int]]:
        """Everything a display start reads, and the copy the next write starts from."""
        files = {f"gui/{name}": value for name, value in snapshot(self.gui).items()} if self.gui.is_dir() else {}
        for path in (self.rcc, self.lib, self.wrapper, self.failed, self.pages):
            if path.exists():
                files[path.name] = (path.read_bytes(), path.stat().st_mode & 0o777)
        return files


@pytest.fixture
def device(tmp_path: Path, programs: dict[str, Path]) -> Device:
    return Device(tmp_path, programs)


def test_qt5_switches_profiles_and_rolls_back_the_previous_resources(device: Device) -> None:
    assert device.ok("apply", C300X_QML_DISPLAY_MODE="renderer")["display_mode"] == "renderer"
    assert device.packed("Alarm.qml") is device.packed("HomeAssistant.qml") is None
    assert b'import QtQuick 2.' in device.packed("C300XRenderer.qml")
    assert b'sourceUrl: "C300XRenderer.qml"' in device.packed("MainApp.qml")
    before = device.state()
    result = device.run("apply", C300X_QML_DISPLAY_MODE="app",
                        QT5_TEST_KEEP_FAILS_ONCE=str(device.root / "once"))
    assert result.returncode != 0 and "Cannot keep the display pages" in result.stderr
    assert device.state() == before
    assert device.ok("apply")["display_mode"] == "renderer"
    assert device.ok("apply", C300X_QML_DISPLAY_MODE="app")["display_mode"] == "app"
    assert device.packed("C300XRenderer.qml") is None
    assert device.packed("C300XAlerts.qml")
    assert device.packed("Alarm.qml") is device.packed("HomeAssistant.qml") is None


def test_apply_packs_the_changed_files_in_qt5_form_and_preloads_them(device: Device) -> None:
    status = device.ok("apply")
    assert (status["state"], status["core_state"], status["qt5_overlay"]) == ("patched", "patched", "active")
    for rel in ("MainApp.qml", "HomePage.qml", "EventManager.qml", "Alarm.qml", "js/c300x_ha.js",
                "Settings.qml", "C300XSettings.qml", "js/c300x_maintenance.js"):
        expected = (device.gui / rel).read_text().replace("import QtQuick 1.1\n", "import QtQuick 2.7\n")
        assert device.packed(rel) == expected.encode(), rel
    assert b"import QtQuick 1.1" not in device.rcc.read_bytes()
    # Not changed by this action: the program's own files stay in use.
    assert device.packed("Components/Settings/CallBlockPopup.qml") is None
    assert device.packed("Components/Settings/GeneralsChoice.qml") is None
    assert device.lib.read_bytes() == (device.programs["agent"].parent / "c300x-qrc-overlay.so").read_bytes()
    wrapper = device.wrapper.read_text()
    assert f"LD_PRELOAD='{device.lib}' C300X_QRC_OVERLAY='{device.rcc}' QML_DISABLE_DISK_CACHE=1" in wrapper
    assert wrapper.endswith("fi\n./bin/gui/BtClass &\nwait\nc300x_again\n")
    assert os.access(device.wrapper, os.X_OK)


def test_both_home_page_layouts_are_packed_and_reported(device: Device) -> None:
    stock_count = b"+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2"
    for request, layout, marker, absent in (
        ("0", "side_by_side", b"id: displayBridgeButtonRow", stock_count),
        ("1", "stock", stock_count, b"id: displayBridgeButtonRow"),
    ):
        status = device.ok("apply", C300X_QML_DYNAMIC_HOME_PAGE=request)
        assert (status["state"], status["home_buttons"], status["qt5_overlay"]) == ("patched", layout, "active")
        assert device.ok("status")["home_buttons"] == layout
        packed = device.packed("HomePage.qml") or b""
        assert marker in packed and absent not in packed
        assert packed.startswith(b"import QtQuick 2.7\n")
    assert restore_everything(device)["home_buttons"] is None


@pytest.mark.parametrize("state", ["failed", "incomplete"])
def test_the_home_page_layout_is_reported_only_while_the_overlay_is_active(device: Device, state: str) -> None:
    """The working copy keeps the page, but the display shows the vendor home page."""

    device.ok("apply", C300X_QML_DYNAMIC_HOME_PAGE="0")
    if state == "failed":
        Path(f"{device.rcc}.failed").write_text("boot-1\n")
    else:
        device.lib.unlink()
    status = device.ok("status")
    assert (status["qt5_overlay"], status["home_buttons"]) == (state, None)
    assert (device.gui / "HomePage.qml").exists()


def test_the_media_user_label_joins_the_packed_files(device: Device) -> None:
    device.ok("apply")
    device.ok("media-user-label-apply")
    assert b"Forward calls to Home Assistant" in (device.packed("Components/Settings/CallBlockPopup.qml") or b"")
    assert device.packed("MainApp.qml") is not None


LABELS = {
    # language: (choice in the forwarding list, message after the choice)
    "de": ("Anrufe an Home Assistant", "Anrufe an Home Assistant weitergeleitet"),
    "en": ("Forward calls to Home Assistant", "Calls forwarded to Home Assistant"),
    "fr": ("Renvoyer les appels vers Home Assistant", "Appels renvoyés vers Home Assistant"),
    "it": ("Inoltra chiamate a Home Assistant", "Chiamate inoltrate a Home Assistant"),
    "es": ("Envía llamadas a Home Assistant", "Llamadas enviadas a Home Assistant"),
}


def forwarding_texts(popup: str) -> dict[str, tuple[str, str]]:
    """The forwarding choice and message the popup shows for each display language.

    Both bindings are taken from the file as written and evaluated, as the
    display does, with trsl.language set to the language.
    """

    import re

    node = shutil.which("node")
    if node is None:
        pytest.skip("node evaluates the label bindings")
    choice = re.search(r"\{text: (\(trsl\.language .*\) \+ trsl\.empty), action: AnsweringMachine\.InHouseOnly\}", popup)
    # The binding runs to the last "+ trsl.empty" on its line, whatever follows it there.
    message = re.search(r"message: (\(trsl\.language .*\) \+ trsl\.empty)", popup)
    assert choice and message, popup
    script = (
        f"const choice = {json.dumps(choice.group(1))}, message = {json.dumps(message.group(1))};\n"
        f"const out = {{}};\n"
        f"for (const language of {json.dumps(sorted(LABELS))}) {{\n"
        "  const trsl = {language, empty: ''};\n"
        "  out[language] = [eval(choice), eval(message)];\n"
        "}\n"
        "console.log(JSON.stringify(out));\n"
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True, timeout=30)
    return {language: tuple(texts) for language, texts in json.loads(result.stdout).items()}


def test_the_packed_media_user_label_speaks_every_display_language(device: Device) -> None:
    device.ok("apply")
    assert device.ok("media-user-label-apply")["media_user_label_state"] == "patched"
    packed = (device.packed("Components/Settings/CallBlockPopup.qml") or b"").decode()
    assert packed.startswith("import QtQuick 2.7\n")
    assert forwarding_texts(packed) == LABELS
    assert forwarding_texts(packed)["es"] == ("Envía llamadas a Home Assistant", "Llamadas enviadas a Home Assistant")


@pytest.mark.parametrize("action", ["core-apply", "apply"])
def test_the_overlay_renews_a_label_of_an_older_release(device: Device, action: str) -> None:
    """A label an older release wrote (no Spanish) is renewed by the core or full apply and packed again."""

    from tests.older_label import without_spanish

    popup = device.gui / "Components/Settings/CallBlockPopup.qml"
    device.ok("apply")
    device.ok("media-user-label-apply")
    current = popup.read_bytes()
    popup.write_bytes(without_spanish(current))
    assert popup.read_bytes() != current
    status = device.ok("status")
    assert (status["media_user_label_state"], status["media_user_label_patched"]) == ("partial", None)
    status = device.ok(action)
    assert (status["media_user_label_state"], status["qt5_overlay"]) == ("patched", "active")
    assert popup.read_bytes() == current
    packed = device.packed("Components/Settings/CallBlockPopup.qml") or b""
    assert packed == current.replace(b"import QtQuick 1.1\n", b"import QtQuick 2.7\n")
    assert forwarding_texts(packed.decode())["es"] == LABELS["es"]


def test_the_three_restores_give_the_display_back_as_shipped(device: Device) -> None:
    device.ok("apply")
    device.ok("media-user-label-apply")
    status = restore_everything(device)
    assert (status["state"], status["core_state"], status["media_user_label_state"]) == ("original",) * 3
    assert status["qt5_overlay"] == "off"
    assert not device.rcc.exists()
    assert not device.lib.exists()
    assert device.wrapper.read_text() == WRAPPER


def test_a_partial_restore_keeps_the_rest_preloaded(device: Device) -> None:
    device.ok("apply")
    status = device.ok("restore")
    assert (status["state"], status["core_state"], status["qt5_overlay"]) == ("original", "patched", "active")
    assert device.packed("EventManager.qml") is not None
    assert device.packed("MainApp.qml") is None
    assert "c300x-qrc-overlay" in device.wrapper.read_text()


def test_a_start_script_without_its_overlay_reads_as_incomplete_and_the_restores_remove_it(device: Device) -> None:
    device.ok("apply")
    device.rcc.unlink()
    device.lib.unlink()
    status = device.ok("status")
    assert status["qt5_overlay"] == "incomplete"
    assert restore_everything(device)["qt5_overlay"] == "off"
    assert device.wrapper.read_text() == WRAPPER


def test_another_firmware_build_starts_from_its_own_files(device: Device) -> None:
    device.ok("apply")
    device.program = device.programs["second"]
    assert device.ok("apply")["state"] == "patched"
    assert "\n// another build\n" in (device.qt5_root / "stock/MainApp.qml").read_text()
    assert "\n// another build\n" in (device.gui / "MainApp.qml").read_text()


@pytest.mark.parametrize("action", ["apply", "core-apply", "media-user-label-apply"])
def test_an_unknown_program_changes_nothing_and_is_reported(device: Device, tmp_path: Path, action: str) -> None:
    """The display pages stay off; the step answers instead of failing the install or update."""

    device.program = tmp_path / "BtClass-unknown"
    device.program.write_bytes(b"\x7fELF other")
    result = device.run(action)
    assert result.returncode == 0, result.stderr
    reply = json.loads(result.stdout)
    assert reply["ok"] is False and reply["error"] == "display_unsupported"
    assert reply["qt5_unsupported"] == "display_program_unknown"
    assert reply["qt5_overlay"] == "off" and reply["core_patched"] is False
    assert not device.rcc.exists()
    assert device.wrapper.read_text() == WRAPPER
    assert not device.gui.exists()
    assert device.ok("status")["qt5_unsupported"] == "display_program_unknown"
    device.program = device.programs["first"]
    assert device.ok(action)["qt5_overlay"] == "active"
    assert "qt5_unsupported" not in device.ok("status")


def test_a_transient_read_error_still_fails_the_step(device: Device, tmp_path: Path) -> None:
    device.program = tmp_path / "missing-BtClass"
    result = device.run("apply")
    assert result.returncode != 0
    assert "display_program_unreadable" in result.stderr
    assert "qt5_unsupported" not in device.ok("status")


def test_a_failed_pack_rolls_the_change_back(device: Device) -> None:
    device.ok("apply")
    device.ok("core-restore")
    before_rcc = device.rcc.read_bytes()
    before_event_manager = (device.gui / "EventManager.qml").read_text()
    result = device.run("core-apply", QT5_TEST_KEEP_FAILS_ONCE=str(device.root / "once"))
    assert result.returncode != 0
    assert "Cannot keep the display pages" in result.stderr
    assert device.rcc.read_bytes() == before_rcc
    assert (device.gui / "EventManager.qml").read_text() == before_event_manager


def test_an_unknown_start_script_is_left_alone(device: Device) -> None:
    other = WRAPPER.replace("./bin/gui/BtClass &", "exec ./bin/gui/BtClass")
    device.wrapper.write_text(other)
    result = device.run("apply")
    assert result.returncode == 0, result.stderr
    assert "Unsupported display start script" in result.stderr
    reply = json.loads(result.stdout)
    assert reply["error"] == "display_unsupported" and reply["qt5_unsupported"] == "display_wrapper_unknown"
    assert device.wrapper.read_text() == other
    assert not device.rcc.exists()
    assert not (device.gui / "Alarm.qml").exists()


def test_the_swipe_threshold_patch_is_not_run_on_qt5(device: Device, tmp_path: Path) -> None:
    calls = tmp_path / "calls"
    agent = tmp_path / "agent-logging"
    agent.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\nexec "{device.programs["agent"]}" "$@"\n')
    agent.chmod(0o755)
    device.ok("apply", C300X_QML_AGENT_BIN=str(agent))
    restore_everything(device, C300X_QML_AGENT_BIN=str(agent))
    assert "--display-touch" not in calls.read_text()


def _start_display(device: Device, tmp_path: Path, exit_code: int, stderr: str = "") -> list[str]:
    """Run the start script with a display program that ends at once with exit_code."""

    log = tmp_path / "starts"
    program = tmp_path / "bin/gui/BtClass"
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(
        f'#!/bin/sh\necho "${{LD_PRELOAD:-plain}}" >> "{log}"\necho shown\n{stderr}\nexit {exit_code}\n'
    )
    program.chmod(0o755)
    result = subprocess.run(["sh", str(device.wrapper)], cwd=tmp_path, check=False, timeout=30,
                            capture_output=True, text=True)
    assert result.stdout.startswith("shown\n")
    return log.read_text().splitlines()


def test_a_display_that_fails_with_the_overlay_starts_as_shipped(device: Device, tmp_path: Path) -> None:
    device.ok("apply")
    assert _start_display(device, tmp_path, 139) == [str(device.lib), "plain"]
    assert device.ok("status")["qt5_overlay"] == "failed"
    assert _start_display(device, tmp_path, 0)[2:] == ["plain"]


def test_a_display_that_ends_normally_is_not_restarted(device: Device, tmp_path: Path) -> None:
    device.ok("apply")
    assert _start_display(device, tmp_path, 143) == [str(device.lib)]
    assert device.ok("status")["qt5_overlay"] == "active"


def test_a_quarantine_holds_for_the_boot_that_wrote_it(device: Device, tmp_path: Path) -> None:
    device.ok("apply")
    assert _start_display(device, tmp_path, 134) == [str(device.lib), "plain"]
    assert Path(f"{device.rcc}.failed").read_text() == "boot-1\n"
    assert device.ok("status")["qt5_overlay"] == "failed"
    assert device.ok("restore")["qt5_overlay"] == "failed"
    assert _start_display(device, tmp_path, 0)[2:] == ["plain"]
    device.boot_id.write_text("boot-2\n")
    assert device.ok("status")["qt5_overlay"] == "active"
    assert _start_display(device, tmp_path, 0)[3:] == [str(device.lib)]


@pytest.mark.parametrize("action", ["apply", "core-apply", "media-user-label-apply"])
def test_an_apply_retries_a_quarantined_overlay_once(device: Device, action: str) -> None:
    device.ok("apply")
    device.ok("media-user-label-apply")
    Path(f"{device.rcc}.failed").write_text("boot-1\n")
    assert device.ok("reload")["qt5_overlay"] == "failed"
    assert device.ok(action)["qt5_overlay"] == "active"
    assert not Path(f"{device.rcc}.failed").exists()


def test_full_removal_also_takes_away_a_mark_of_an_earlier_boot(device: Device) -> None:
    device.ok("apply")
    restore_everything(device)
    Path(f"{device.rcc}.failed").write_text("boot-0\n")
    assert device.ok("status")["qt5_overlay"] == "off"
    restore_everything(device)
    assert not Path(f"{device.rcc}.failed").exists()


def test_the_start_script_tries_the_overlay_once_per_start_without_a_pause(device: Device, tmp_path: Path) -> None:
    """The restart worker retries; the start script never sleeps, so its trap always runs at once."""

    device.ok("apply")
    # Only the wait for the agent's restart sleeps, in the background.
    assert device.wrapper.read_text().count("sleep") == device.wrapper.read_text().count("sleep 1 &\n") == 1
    attempts = tmp_path / "attempts"
    program = tmp_path / "bin/gui/BtClass"
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(f'#!/bin/sh\necho "${{LD_PRELOAD:-plain}}" >> "{attempts}"\n[ -n "${{LD_PRELOAD:-}}" ] && exit 134\nexit 0\n')
    program.chmod(0o755)
    environment = {**os.environ, "C300X_GUI_RELOAD": "1"}
    started = time.monotonic()
    subprocess.run(["sh", str(device.wrapper)], cwd=tmp_path, env=environment, check=False, timeout=30)
    assert time.monotonic() - started < 2
    assert attempts.read_text().splitlines() == [str(device.lib), "plain"]
    assert device.ok("status")["qt5_overlay"] == "failed"


def test_the_display_errors_are_kept_in_a_bounded_log(device: Device, tmp_path: Path) -> None:
    device.ok("apply")
    error = "qrc:/skins/default/MainApp.qml:12: ReferenceError: trsl is not defined"
    _start_display(device, tmp_path, 143, f'echo "{error}" >&2\nhead -c 200000 /dev/zero >&2')
    # The start script keeps the log in the background; it is complete a moment after the display ended.
    deadline = time.monotonic() + 10
    while True:
        log = (tmp_path / "display-qt5.log").read_bytes() if (tmp_path / "display-qt5.log").exists() else b""
        if len(log) >= 65536 or time.monotonic() > deadline:
            break
        time.sleep(0.02)
    assert log.startswith(error.encode() + b"\n")
    assert len(log) == 65536


def test_the_daemons_signals_still_reach_the_display_started_with_the_overlay(device: Device, tmp_path: Path) -> None:
    device.ok("apply")
    starts = tmp_path / "starts"
    pid_file = tmp_path / "display.pid"
    program = tmp_path / "bin/gui/BtClass"
    program.parent.mkdir(parents=True, exist_ok=True)
    # Goes on under a name of its own (same PID): no host killall BtClass reaches it.
    program.write_text(
        '#!/bin/sh\n[ "${0##*/}" = BtClass ] && exec "${0%/*}/c300x-tdisp" "$@"\n'
        f'echo $$ > "{pid_file}"\necho "${{LD_PRELOAD:-plain}}" >> "{starts}"\n'
        f"trap 'echo usr1 >> \"{starts}\"; exit 0' USR1\n"
        "i=0\nwhile [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done\nexit 0\n"
    )
    program.chmod(0o755)
    shutil.copy(program, program.with_name("c300x-tdisp"))
    # The vendor's killall stand-in signals this test's display only.
    tools = tmp_path / "display-tools"
    tools.mkdir()
    (tools / "killall").write_text(
        f'#!/bin/sh\nsig=TERM\ncase "$1" in -*) sig="${{1#-}}" ;; esac\nkill -"$sig" "$(cat "{pid_file}")"\n'
    )
    (tools / "killall").chmod(0o755)
    text = device.wrapper.read_text()
    device.wrapper.write_text(text.replace(
        'trap "killall BtClass; exit 0" SIGTERM\n',
        'trap "killall BtClass; exit 0" SIGTERM\ntrap "killall -USR1 BtClass; wait" USR1\n', 1))
    wrapper = subprocess.Popen(["sh", str(device.wrapper)], cwd=tmp_path,
                               env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"})
    deadline = time.monotonic() + 10
    while not starts.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.3)
    outside = tmp_path / "outside/BtClass"
    outside.parent.mkdir()
    outside.write_text("#!/bin/sh\nwhile :; do sleep 0.2; done\n")
    outside.chmod(0o755)
    other = subprocess.Popen([str(outside)], start_new_session=True)
    try:
        time.sleep(0.3)
        wrapper.send_signal(signal.SIGUSR1)
        assert wrapper.wait(timeout=10) == 0
        # A display program of another test or worktree is left alone.
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()
    assert starts.read_text().splitlines() == [str(device.lib), "usr1"]
    assert device.ok("status")["qt5_overlay"] == "active"


def _rename_resource_file(device: Device, tmp_path: Path) -> Path:
    """The first step of the way out of a restart loop: the next start is the shipped one."""

    device.ok("apply")
    kept = Path(f"{device.rcc}.hang")
    device.rcc.rename(kept)
    assert _start_display(device, tmp_path, 0) == ["plain"]
    status = device.ok("status")
    assert (status["patched"], status["core_patched"], status["qt5_overlay"]) == (True, True, "incomplete")
    return kept


def test_turning_the_pages_off_after_the_rename_writes_the_resource_file_back(device: Device, tmp_path: Path) -> None:
    """Why the way out does not use the Display setting or switch: restore keeps the core hook packed."""

    _rename_resource_file(device, tmp_path)
    status = device.ok("restore")
    assert (status["patched"], status["core_patched"], status["qt5_overlay"]) == (False, True, "active")
    assert device.rcc.exists()
    assert "c300x-qrc-overlay" in device.wrapper.read_text()


def test_the_way_out_of_a_restart_loop_ends_with_the_display_as_shipped(device: Device, tmp_path: Path) -> None:
    """A renamed resource file and the three restores leave the display as shipped."""

    kept = _rename_resource_file(device, tmp_path)
    status = restore_everything(device)
    assert (status["patched"], status["core_patched"], status["qt5_overlay"]) == (False, False, "off")
    assert not device.rcc.exists() and not device.lib.exists()
    assert not Path(f"{device.rcc}.failed").exists()
    assert device.wrapper.read_text() == WRAPPER
    # The renamed file stays for the report; nothing reads it.
    assert kept.exists()
    assert device.ok("status")["qt5_overlay"] == "off"
    assert _start_display(device, tmp_path, 0)[1:] == ["plain"]


def _station(device: Device, *args: str) -> subprocess.CompletedProcess[str]:
    env = device.defaults()
    command = [env["C300X_QML_AGENT_BIN"], *args] if args[0].startswith("--") else [str(SCRIPT), *args]
    return subprocess.run(command, capture_output=True, text=True, env=env, check=False)


def _contents(folder: Path) -> dict[str, bytes]:
    return {name: data for name, (data, _mode) in snapshot(folder).items()}


def _power_off(device: Device) -> None:
    """The bind mounts and the tmpfs are gone."""
    original = Path(_station(device, "--overlay", "stock", str(device.wrapper)).stdout.strip())
    if original != device.wrapper:
        device.wrapper.unlink()
        original.rename(device.wrapper)
    shutil.rmtree(device.overlay / "run")


def test_a_write_while_the_patches_are_held_keeps_the_kept_pages(device: Device) -> None:
    """After three starts without the display the station shows the program's own pages; the start that
    ends the hold builds the kept ones again."""
    assert _station(device, "apply").returncode == 0
    store = device.overlay / "store"
    images = {path.name: path.read_bytes() for path in store.iterdir() if path.is_file()}
    _power_off(device)
    (store / "held").write_text("3\n")
    assert _station(device, "--overlay", "boot").returncode == 1
    assert _station(device, "--display-qt5", "start").returncode == 0
    assert not (device.overlay / "run/display-qt5/pages.rcc").exists()
    # The working copy shows what the display shows: its own pages.
    assert json.loads(_station(device, "status").stdout)["patched"] is not True
    result = _station(device, "apply")
    assert result.returncode == 1
    assert "the display changes wait until it starts with them again" in result.stderr
    assert {path.name: path.read_bytes() for path in store.iterdir() if path.is_file() and path.name != "held"} == images
    assert _station(device, "--overlay", "release").returncode == 0
    _power_off(device)
    assert _station(device, "--overlay", "boot").returncode == 0
    assert _station(device, "--display-qt5", "start").returncode == 0
    assert json.loads(_station(device, "status").stdout)["state"] == "patched"


def test_the_agent_keeps_nothing_of_the_display_programs_files(device: Device) -> None:
    assert _station(device, "apply").returncode == 0
    ram = device.overlay / "run/display-qt5"
    kept = b"".join(path.read_bytes() for path in (device.overlay / "store").iterdir() if path.is_file())
    pages = [path for path in (ram / "skins/default").rglob("*") if path.is_file()]
    originals = [path for path in (ram / "vendor").rglob("*") if path.is_file()]
    assert len(originals) == len(VENDOR_FILES) and len(pages) > len(VENDOR_FILES)
    for path in originals + [page for page in pages if not (ram / "vendor" / page.relative_to(ram / "skins/default")).exists()]:
        data = path.read_bytes()
        assert data[len(data) // 2:len(data) // 2 + 80] not in kept, path
    assert not (device.root / "agent/display-qt5").exists() and not (device.root / "agent/display-qt5.rcc").exists()


def test_a_start_makes_the_same_resource_file_from_the_kept_pages(device: Device) -> None:
    assert _station(device, "apply").returncode == 0
    ram = device.overlay / "run/display-qt5"
    packed, pages = (ram / "pages.rcc").read_bytes(), _contents(ram / "skins/default")
    _power_off(device)
    assert _station(device, "--overlay", "boot").returncode == 0
    assert _station(device, "--display-qt5", "start").returncode == 0
    assert (ram / "pages.rcc").read_bytes() == packed
    assert "c300x-qrc-overlay" in device.wrapper.read_text()
    status = json.loads(_station(device, "status").stdout)
    assert (status["state"], status["qt5_overlay"]) == ("patched", "active")
    assert _contents(ram / "skins/default") == pages


def test_pages_the_agent_has_replaced_since_stay_off_until_written_again(device: Device, tmp_path: Path) -> None:
    assert _station(device, "apply").returncode == 0
    ram = device.overlay / "run/display-qt5"
    _power_off(device)
    shutil.copytree(SOURCE_DIR, tmp_path / "updated")
    (tmp_path / "updated/Alarm.qml").write_text((tmp_path / "updated/Alarm.qml").read_text() + "\n")
    env = {**device.defaults(), "C300X_QML_SOURCE_DIR": str(tmp_path / "updated")}
    assert subprocess.run([env["C300X_QML_AGENT_BIN"], "--overlay", "boot"], env=env).returncode == 0
    start = subprocess.run([env["C300X_QML_AGENT_BIN"], "--display-qt5", "start"], capture_output=True, text=True,
                           env=env)
    assert start.returncode == 1 and "the display pages stay off" in start.stderr
    assert not (ram / "pages.rcc").exists()
    apply = subprocess.run([str(SCRIPT), "apply"], capture_output=True, text=True, env=env)
    assert json.loads(apply.stdout)["qt5_overlay"] == "active", apply.stderr
    assert (ram / "skins/default/Alarm.qml").read_bytes() == (tmp_path / "updated/Alarm.qml").read_bytes()


def test_the_display_files_an_earlier_agent_kept_on_the_data_partition_go(device: Device) -> None:
    agent = device.root / "agent"
    (agent / "display-qt5/stock").mkdir(parents=True)
    (agent / "display-qt5/stock/HomePage.qml").write_text("import QtQuick 2.7\n")
    (agent / "display-qt5.rcc").write_bytes(b"qres")
    (agent / "display-qt5.rcc.failed").write_text("boot-0\n")
    assert _station(device, "apply").returncode == 0
    assert not any(path.name.startswith("display-qt5") for path in agent.iterdir())

