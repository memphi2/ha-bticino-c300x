"""A Classe 300X gets from the joint package what release 2.10.0 gave it.

The joint package serves the Classe 300X on firmware 1.7.19, 2.0.2 and 3.0.6
and the Classe 100X. These tests hold the Classe 300X side to release 2.10.0:
the display files the patch writes, the agent's routes and capability answers,
and the Home Assistant entities. The texts are checked in
tests/test_model_texts.py.

Every value below was produced by running the same code on release 2.10.0
(commit 04669bd2). A deliberate change for the Classe 300X is declared in the
list next to the pin it touches, or re-pinned after showing that the
difference is the intended one; it is never a side effect of Classe 100X work.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import test_qml_patch_script as patch
from c300x_display_load_edits import DISPLAY_LOAD_EDITS
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


# --- Display files -----------------------------------------------------------

PATCH_OUTPUT_2_10_0 = {
    "MainApp.qml": "3860c9addd37ba6be61fb6eea7fa1a08d93a782ffc94c1e989341cf8ef4d53ce",
    "Settings.qml": "403b650e32e2353ba542b4960ea7d0d211d62897dbca9e953c7253e491156447",
    "Components/Settings/GeneralsChoice.qml": "fe4241e1c5d99abb9175f36ec6a9e35ef48033af0c07ab0c46b25309f615e240",
    "C300XSettings.qml": "e1bb26e8aea64ba95debd42ff2a5933fef19f09082c6606c8a9e45da997399bb",
    "js/c300x_maintenance.js": "f06a7b3ba394203ae833fadc7b13b660ee652b85b6f3b27fd96d0e353f6dc1d2",
    "HomePage.qml": "998dbd1074ab0689303d213cff46663e8b72403eb944c28a9391e35512333193",
    "MemoPage.qml": "f7fe6279108429389bc607e6c92df065d75dbbce2d9cdfc6ec1280f30f893e0f",
    "EventManager.qml": "cf68c96d9b702ce9501e70f8a511658483e1bcd5f2c9fcdff2ae214af79e3a6a",
    "Alarm.qml": "65977bf521bcdca872d3c107148ddabf7b623c4af7e6707462f62ff565ab53d0",
    "HomeAssistant.qml": "f034c5bafc1d69aa1db71f6f93ce25c2d7c2ef180b3f2cea90dc6c01079e1a3d",
    "C300XEnergy.qml": "abad8ce4ee25c49e000a44758d320afeff62d4b0964e14322a4a0cab7c90fd74",
    "C300XEnergyConsumers.qml": "def84fa2328a4d310efc1173706d513fa51e4423c825242d703a688b4768a918",
    "C300XAgenda.qml": "0853c9658d39414bb539712761052c0a08ec1c5522507ee02e749814e0e9ab3e",
    "C300XAlerts.qml": "c815a8f04aa5cc7ca51297c23477a730bcbf707bdcf6a57de8302c8e46ae0722",
    "C300XDetailControl.qml": "07b3e761c43480d763bf0c943cfe1bb8d19de794fd095bd5478609ca3ec9c42f",
    "C300XEnergyReadout.qml": "03d300c00d5685bb095b0ddf08a8964685d6f7621a2bef0f93c59546e231560e",
    "C300XEnergySums.qml": "d69adc8a62deceaa27b7329b32827b991b1d8152476d4e2298c498558c295585",
    "C300XLeaveHome.qml": "5e345c456aa7ef10f82388d55947b70501b6fe38d43c9a23cb40e14a2240682d",
    "C300XChecks.qml": "04f543caca11a04449b9cedff97e3e3b244e2ec5aec4ed004fd0a2eee2a6d399",
    "C300XSituations.qml": "c6a461eb725c588db864559b31430546387948c3f39e3de502dc23e797c4b48b",
    "C300XOptionalPages.qml": "652645890db10c3797a9f11a165c1ff10faff1bc89164864921b9c3e94444a4d",
    "C300XPageNavigation.qml": "958aee89fe169d819c3abfd94cfecac0a2fb335845303282100f35b9f52ea638",
    "C300XRingerControl.qml": "18fd4869c4041c53078619da1e846aaeb599a59fdae4154499c861da7ff6740b",
    "js/c300x_alerts.js": "a06a136e24ba269ee49110d7586c5fb97deda137371e2f8a52a93696ec3ff3d1",
    "js/c300x_energy.js": "2c870b4e39fb41718421394f4afa35df8116e9ae247031a688f831506a823af2",
    "js/c300x_energy_consumers.js": "f4128432b1990bebb79eae88daafe54481e953ad621fcf758e685ad57f0b4377",
    "js/c300x_ringer.js": "268fed06c44704de8fbf04ec458cac7425b9fbc78f9a68514112ca751603cb71",
    "js/c300x_ha.js": "40c83a7d5baffae75819a134657ca89ffe1e81194f5bb26a7533e13a401df0f5",
    "js/c300x_i18n.js": "2f1149d6ed2917d9819a742294b3e373894b1f7f97181641fbaac31aad685d14",
    "js/c300x_memos.js": "2e922d5617dfafda1c231581ef1eff46f83f4897a11a7350926641135c46040d",
}

SIDE_BY_SIDE_2_10_0 = "5dc87a9ad493adcc11e4515f139a4545f1f103cbdd9f0526ceecb3c3b4a9cdb3"
# Output files whose content was changed on purpose after 2.10.0: the display
# texts in Spanish (3.0.0b2) and the French stair light label (3.1.0).
PATCH_TEXT_CHANGED = frozenset({"Settings.qml", "HomePage.qml", "js/c300x_i18n.js"})
# These files also synchronize the stored OEM ringtone volume in 3.1.
RINGER_CHANGED = frozenset({"C300XRingerControl.qml", "js/c300x_ringer.js"})
# The alarm now refreshes when the native watcher skips or resets its revision.
# Remove exactly these additions to compare the remaining bytes to 2.10.0.
ALARM_REVISION_ADDITIONS = {
    "Alarm.qml": (b"event.missedRevisions === true || ", b'event.topic === "alarm" || '),
    "js/c300x_ha.js": (
        b"                    data.missedRevisions = data.changed === true && Number(data.revision) !== eventRevision + 1\n",
        b"                    eventRevision = Number(data.revision)\n",
    ),
}
# The house symbol of the home page is the talk key of Assist (3.1.0). Each
# pair is the text as it is written now and the text 2.10.0 wrote in its
# place; an addition has nothing in its place. Every one occurs exactly once.
TALK_KEY_EDITS: dict[str, tuple[tuple[str, str], ...]] = {
    "HomePage.qml": (
        ('(event && (event.topic === "notifications" || event.topic === "assist"))',
         '(event && event.topic === "notifications")'),
        ('    property string assistState: ""\n    property bool assistSending: false\n', ""),
        ("function(alarmConfigured, dashboardAvailable, valid, reason, pages, assist) {",
         "function(alarmConfigured, dashboardAvailable, valid, reason, pages) {"),
        ('            page.assistState = valid && assist ? assist : ""\n', ""),
        ("    function assistKey() {\n"
         '        if (page.assistSending || (page.assistState !== "idle" && page.assistState !== "listening")) return\n'
         "        page.assistSending = true\n"
         "        HAConfig.assistKey(function(state) {\n"
         "            page.assistSending = false\n"
         '            if (state !== "") page.assistState = state\n'
         "            else page.refreshDisplayBridgeButtons()\n"
         "        }, page)\n"
         "    }\n"
         "\n", ""),
        ("        Rectangle {\n"
         '            objectName: "assistMark"\n'
         '            visible: c300xDisplayPreferences.bridgeProblem === "" && page.assistState !== "" && page.assistState !== "idle"\n'
         "            anchors.horizontalCenter: parent.right\n"
         "            anchors.verticalCenter: parent.bottom\n"
         "            width: 16\n"
         "            height: 16\n"
         "            radius: 8\n"
         '            color: page.assistState === "listening" ? "#58d68d" : "#c7d0d9"\n'
         "        }\n", ""),
        ("            onPressed: {\n"
         '                if (c300xDisplayPreferences.bridgeProblem === "" && page.assistState !== "") {\n'
         "                    page.assistKey()\n"
         "                } else {\n"
         "                    c300xDisplayPreferences.openIntegration = true\n"
         "                    tabView.activateTab(settingsPage)\n"
         "                }\n"
         "            }\n",
         "            onPressed: {\n"
         "                c300xDisplayPreferences.openIntegration = true\n"
         "                tabView.activateTab(settingsPage)\n"
         "            }\n"),
    ),
    "js/c300x_ha.js": (
        ("                !data || data.device_ui_enabled !== false,\n"
         '                data && typeof data.assist === "string" ? data.assist : ""\n',
         "                !data || data.device_ui_enabled !== false\n"),
        ("function assistKey(callback, owner) {\n"
         "    if (owner) useBaseUrl(owner.uiBaseUrl)\n"
         '    forwardRequest("/homeassistant?domain=c300x&service=toggle&entities=assist_key", function(data) {\n'
         '        callback(data && typeof data.assist === "string" ? data.assist : "")\n'
         "    }, function() { callback(\"\") }, null, null, owner)\n"
         "}\n"
         "\n", ""),
    ),
}
# The live camera view (3.2.0, firmware 1.7.19 and 2.0.2) is added to the Home
# Assistant page without changing a byte that was there: single insertions, the
# view and its helper functions at the end of their files, and two display
# lines per language. They are taken out first; the display load edits below
# then lead to the files 3.1.0 installed.
LIVE_CAMERA_INSERTIONS = {
    "HomeAssistant.qml": (
        b"if (liveView.shown) liveView.close()\n        else ",
        b"        liveView.leave()\n",
        b" && !liveView.shown",
        b"!liveView.shown && ",
        b"                            BeepingMouseArea {\n"
        b"                                anchors.fill: parent\n"
        b"                                visible: imageTile.tileItem.live_camera ? true : false\n"
        b"                                onClicked: liveView.open(imageTile.tileItem.live_camera)\n"
        b"                            }\n",
    ),
    "js/c300x_ha.js": (
        b"        if (source[i].live_camera) images[images.length - 1].live_camera = String(source[i].live_camera)\n",
    ),
}
# Where the added end of a file starts, and what closes the file after it.
LIVE_CAMERA_ENDS = {
    "HomeAssistant.qml": (b"\n    backButton.z: liveView.shown ? 21 : 0\n", b"}\n"),
    "js/c300x_ha.js": (b"\nvar LIVE_CAMERA_QUIET = [", b""),
}
LIVE_CAMERA_TEXT = re.compile(rb'    "live_camera_(?:no_picture|unreachable)": "[^"\n]*",\n')
LIVE_CAMERA_CHANGED = frozenset({"HomeAssistant.qml", "js/c300x_ha.js", "js/c300x_i18n.js"})
PATCH_OUTPUT_CHANGED = (PATCH_TEXT_CHANGED | RINGER_CHANGED | ALARM_REVISION_ADDITIONS.keys() | DISPLAY_LOAD_EDITS.keys()
                        | LIVE_CAMERA_CHANGED)
PATCH_OUTPUT_ADDED: frozenset[str] = frozenset()
SPANISH = (
    (re.compile(r'\(trsl\.language === "es" \? "[^"]*" : ("[^"]*")\)'), r"\1"),
    (re.compile(r"\nvar (?:WEATHER_)?ES = \{\n.*?\n\}\n", re.S), ""),
    (re.compile(r'    if \((?:raw\.indexOf\("es"\) === 0|lang === "es")\) \{\n        return [^\n]+\n    \}\n'), ""),
    (re.compile(r",\n    es: \{.*?\}(?=\n\})", re.S), ""),
)


def without_spanish(data: bytes) -> bytes:
    """The text as 2.10.0 wrote it: every Spanish table and every Spanish choice taken out."""

    text = data.decode("utf-8")
    for pattern, replacement in SPANISH:
        text = pattern.sub(replacement, text)
    return text.encode("utf-8")


def _without_reviewed_french_label(relative: str, data: bytes) -> bytes:
    if relative != "js/c300x_i18n.js":
        return data
    before, start, rest = data.partition(b"\nvar FR = {\n")
    french, end, after = rest.partition(b"\n}\n")
    reviewed = '\n    "stair_light": "Lumière d\'escalier",\n'.encode()
    historical = '\n    "stair_light": "Lumière escalier",\n'.encode()
    assert start and end and french.count(reviewed) == 1
    return before + start + french.replace(reviewed, historical, 1) + end + after


def _without_alarm_revision_addition(relative: str, data: bytes) -> bytes:
    if relative not in ALARM_REVISION_ADDITIONS:
        return data
    addition, following = ALARM_REVISION_ADDITIONS[relative]
    assert data.count(addition + following) == 1, relative
    return data.replace(addition + following, following, 1)


def _without_talk_key(relative: str, data: bytes) -> bytes:
    for current, historical in TALK_KEY_EDITS.get(relative, ()):
        assert data.count(current.encode()) == 1, (relative, current)
        data = data.replace(current.encode(), historical.encode(), 1)
    return data


# 3.2.0 display load. The texts of tests/c300x_display_load_edits.py are put
# back next: they lead to the files 3.1.0 installed, which the older edits
# above then reduce to 2.10.0. One more edit has no text of its own left: the
# vendor TabView sets `visible` right after aboutToShow(), and the visible
# handler starts everything the home page shows; 2.10.0 also read in
# aboutToShow() and dropped those answers.
HOME_SHOW_READS_2_10_0 = "        refreshDisplayBridgeButtons()\n        refreshMessageNotifications()\n"


def _without_display_load(relative: str, data: bytes) -> bytes:
    for current, previous in DISPLAY_LOAD_EDITS.get(relative, ()):
        assert data.count(current.encode()) == 1, (relative, current)
        data = data.replace(current.encode(), previous.encode(), 1)
    if relative != "HomePage.qml":
        return data
    text = data.decode("utf-8")
    assert HOME_SHOW_READS_2_10_0 not in text
    head, start, rest = text.partition("    function aboutToShow() {\n")
    body, end, tail = rest.partition("\n    }\n")
    assert start and end and text.count(start) == 1
    return (head + start + body + "\n" + HOME_SHOW_READS_2_10_0 + "    }\n" + tail).encode("utf-8")


def test_only_the_declared_talk_key_texts_are_taken_out() -> None:
    page = "".join(current for current, _historical in TALK_KEY_EDITS["HomePage.qml"])
    assert _without_talk_key("HomePage.qml", page.encode()).decode() == "".join(
        historical for _current, historical in TALK_KEY_EDITS["HomePage.qml"])
    assert _without_talk_key("Other.qml", page.encode()) == page.encode()
    # A page in which one of the texts is missing, changed or doubled is not reduced.
    for broken in (page.replace("width: 16", "width: 18"), page + page):
        with pytest.raises(AssertionError):
            _without_talk_key("HomePage.qml", broken.encode())


def _without_live_camera(relative: str, data: bytes) -> bytes:
    if relative == "js/c300x_i18n.js":
        # Two lines in each of the five languages; eight once the Spanish table is taken out.
        assert len(LIVE_CAMERA_TEXT.findall(data)) in (8, 10)
        return LIVE_CAMERA_TEXT.sub(b"", data)
    for insertion in LIVE_CAMERA_INSERTIONS.get(relative, ()):
        assert data.count(insertion) == 1, (relative, insertion)
        data = data.replace(insertion, b"", 1)
    if relative in LIVE_CAMERA_ENDS:
        start, close = LIVE_CAMERA_ENDS[relative]
        assert data.count(start) == 1 and data.endswith(close), relative
        data = data[:data.index(start)] + close
    return data


def test_only_the_live_camera_additions_are_taken_out() -> None:
    page = (b"    onBackClicked: {\n        if (liveView.shown) liveView.close()\n        else if (a) b\n    }\n"
            b"    function aboutToHide() {\n        liveView.leave()\n        x = 1\n    }\n"
            b"    function f() {\n        if (p && !liveView.shown) g()\n    }\n"
            b"    Column {\n        visible: !liveView.shown && !detailOpen\n    }\n"
            + LIVE_CAMERA_INSERTIONS["HomeAssistant.qml"][4] +
            b"    Item {\n    }\n\n    backButton.z: liveView.shown ? 21 : 0\n\n    Item {\n        id: liveView\n    }\n}\n")
    assert _without_live_camera("HomeAssistant.qml", page) == (
        b"    onBackClicked: {\n        if (a) b\n    }\n    function aboutToHide() {\n        x = 1\n    }\n"
        b"    function f() {\n        if (p) g()\n    }\n    Column {\n        visible: !detailOpen\n    }\n"
        b"    Item {\n    }\n}\n")
    helper = b"function a() {\n}\n" + LIVE_CAMERA_INSERTIONS["js/c300x_ha.js"][0] + b"\nvar LIVE_CAMERA_QUIET = [1]\nfunction b() {}\n"
    assert _without_live_camera("js/c300x_ha.js", helper) == b"function a() {\n}\n"
    assert _without_live_camera("Alarm.qml", page) == page
    texts = b'var DE = {\n    "live_camera_no_picture": "x",\n    "live_camera_unreachable": "y",\n    "more": "Mehr",\n}\n' * 5
    assert _without_live_camera("js/c300x_i18n.js", texts) == b'var DE = {\n    "more": "Mehr",\n}\n' * 5


def test_only_the_reviewed_french_label_is_normalized() -> None:
    row = '    "stair_light": "Lumière d\'escalier",\n'
    other = '    "other": "Lumière d\'escalier",\n'
    french_other = '    "unrelated": "Autre libellé",\n'
    source = f"\nvar EN = {{\n{other}{row}}}\n\nvar FR = {{\n{other}{row}{french_other}}}\n".encode()
    old_row = row.replace("d'escalier", "escalier")
    expected = f"\nvar EN = {{\n{other}{row}}}\n\nvar FR = {{\n{other}{old_row}{french_other}}}\n".encode()
    assert _without_reviewed_french_label("js/c300x_i18n.js", source) == expected
    assert _without_reviewed_french_label("js/other.js", source) == source


def test_the_patch_writes_the_display_files_of_2_10_0() -> None:
    current = patch.PATCH_OUTPUT_SHA256
    assert set(current) - PATCH_OUTPUT_ADDED == set(PATCH_OUTPUT_2_10_0)
    differing = {name for name, pin in PATCH_OUTPUT_2_10_0.items() if current[name] != pin}
    assert differing == PATCH_OUTPUT_CHANGED
    assert patch.SIDE_BY_SIDE_HOME_PAGE_SHA256 != SIDE_BY_SIDE_2_10_0, "the Alarm button has a Spanish name"


@pytest.mark.parametrize("dynamic", ["1", "0"])
def test_the_changed_display_files_differ_from_2_10_0_only_by_reviewed_edits(tmp_path: Path, dynamic: str) -> None:
    gui = tmp_path / "gui"
    gui.mkdir()
    patch._write_original_gui(gui)
    status = patch._run_qml_patch(tmp_path, gui, tmp_path / "backups", "apply",
                                  env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": dynamic})
    assert status["state"] == "patched"
    for name in sorted(PATCH_TEXT_CHANGED):
        data = (gui / name).read_bytes()
        assert without_spanish(data) != data, name
        expected = SIDE_BY_SIDE_2_10_0 if (name, dynamic) == ("HomePage.qml", "0") else PATCH_OUTPUT_2_10_0[name]
        historical = _without_talk_key(name, _without_reviewed_french_label(
            name, without_spanish(_without_display_load(name, _without_live_camera(name, data)))))
        assert hashlib.sha256(historical).hexdigest() == expected, name
    for name in (ALARM_REVISION_ADDITIONS.keys() | DISPLAY_LOAD_EDITS.keys() | LIVE_CAMERA_CHANGED) - PATCH_TEXT_CHANGED:
        historical = _without_talk_key(name, _without_alarm_revision_addition(
            name, _without_display_load(name, _without_live_camera(name, (gui / name).read_bytes()))))
        assert hashlib.sha256(historical).hexdigest() == PATCH_OUTPUT_2_10_0[name], name


# The forwarding label of the media user (media-user-label-apply), on the
# same original display files.
CALL_BLOCK_POPUP_2_10_0 = "0f18ec26daf96244a4a2cc91f7c10c8d65ba539153d2196bb93f8fb16d4c6711"


def test_the_forwarding_label_differs_from_2_10_0_only_by_spanish(tmp_path: Path) -> None:
    gui = tmp_path / "gui"
    gui.mkdir()
    patch._write_original_gui(gui)
    status = patch._run_qml_patch(tmp_path, gui, tmp_path / "backups", "media-user-label-apply")
    assert status["media_user_label_state"] == "patched"
    data = (gui / "Components/Settings/CallBlockPopup.qml").read_bytes()
    assert without_spanish(data) != data, "the label has a Spanish text"
    # The German, French, Italian and English texts and all the rest: as 2.10.0 wrote them.
    assert hashlib.sha256(without_spanish(data)).hexdigest() == CALL_BLOCK_POPUP_2_10_0


def test_the_shared_display_sources_do_not_name_a_model() -> None:
    """The Classe 100X pages live in their own directory; nothing shared was touched for them."""

    shared = [path for path in (ROOT / "device_qml").rglob("*")
              if path.is_file() and "c100x" not in path.relative_to(ROOT / "device_qml").parts]
    assert shared
    for path in shared:
        if path.suffix in {".qml", ".js"}:
            assert "c100x" not in path.read_text(encoding="utf-8").lower(), path


# The whole display patch on copies of the real skins: every file it leaves
# after apply and after restore, its backups and each answer of the script.
FIRMWARE_PATCH_2_10_0 = {
    "1.7.19": "2c1231858c338b1d4eedeb725355e661035c46d81c2e993e744cfcc15d6ef147",
    "2.0.2": "2c1231858c338b1d4eedeb725355e661035c46d81c2e993e744cfcc15d6ef147",
    "3.0.6": "a94d01782f4bbf75f30331e0dad42f73efb6677e3c9132204cf517af5acc4513",
}
# What the Spanish display texts changed in the applied skin.
FIRMWARE_SPANISH = ["HomePage.qml", "Settings.qml", "js/c300x_i18n.js"]


def _skin(firmware: str) -> Path | None:
    work = os.environ.get("C300X_FIRMWARE_WORK")
    if firmware == "3.0.6":
        skin = os.environ.get("C300X_QT5_SKIN")
        return Path(skin) if skin else None
    return Path(work) / f"rootfs-{firmware}/home/bticino/bin/gui/skins/default" if work else None


def _files(root: Path, read: Callable[[Path], bytes] = Path.read_bytes) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(read(path)).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def _without_spanish(path: Path) -> bytes:
    return without_spanish(path.read_bytes()) if path.suffix in {".qml", ".js"} else path.read_bytes()


def firmware_patch_record(skin: Path, top: Path, *, qt5: bool) -> tuple[dict[str, object], list[str]]:
    gui, backups = top / "gui", top / "backups"
    answers = []
    if qt5:
        gui.mkdir()
        answers.append(patch._run_qml_patch(top, gui, backups, "qt5-import", extra_args=[str(skin)]))
    else:
        shutil.copytree(skin, gui)
    for action in ("core-apply", "apply", "status"):
        answers.append(patch._run_qml_patch(top, gui, backups, action))

    def historical_bytes(path: Path) -> bytes:
        name = path.relative_to(gui).as_posix()
        data = _without_display_load(name, _without_live_camera(name, path.read_bytes()))
        if path.suffix in {".qml", ".js"}:
            data = without_spanish(data)
        data = _without_reviewed_french_label(name, data)
        return _without_talk_key(name, _without_alarm_revision_addition(name, data))

    applied = _files(gui, historical_bytes)
    spanish = sorted(path.relative_to(gui).as_posix() for path in gui.rglob("*")
                     if path.is_file() and _without_spanish(path) != path.read_bytes())
    for action in ("restore", "core-restore", "restore-all", "status"):
        answers.append(patch._run_qml_patch(top, gui, backups, action))
    return {"applied": applied, "restored": _files(gui), "backups": _files(backups),
            "answers": [json.loads(json.dumps(answer).replace(str(top), "<TMP>")) for answer in answers]}, spanish


@pytest.mark.parametrize("firmware", sorted(FIRMWARE_PATCH_2_10_0))
def test_the_patch_on_the_real_skin_matches_2_10_0_except_reviewed_changes(firmware: str, tmp_path: Path) -> None:
    skin = _skin(firmware)
    if skin is None or not skin.is_dir():
        pytest.skip(f"firmware {firmware} skin not available (C300X_FIRMWARE_WORK, C300X_QT5_SKIN)")
    record, spanish = firmware_patch_record(skin, tmp_path, qt5=firmware == "3.0.6")
    assert [answer.get("state") for answer in record["answers"]][-6:-4] == ["patched", "patched"]
    assert spanish == FIRMWARE_SPANISH, "the files that differ from 2.10.0 by their Spanish texts"
    for name in RINGER_CHANGED:
        assert record["applied"][name] == patch.PATCH_OUTPUT_SHA256[name]
        record["applied"][name] = PATCH_OUTPUT_2_10_0[name]
    assert _digest(record) == FIRMWARE_PATCH_2_10_0[firmware]


# --- Agent routes ------------------------------------------------------------

ROUTES_2_10_0 = (
    "/api/v1/activations",
    "/api/v1/activations/",
    "/api/v1/announcements",
    "/api/v1/answering-machine",
    "/api/v1/answering-machine/messages",
    "/api/v1/answering-machine/messages/",
    "/api/v1/answering-machine/messages/actions/delete",
    "/api/v1/calls/doorbell",
    "/api/v1/calls/doorbell/actions/answer",
    "/api/v1/calls/doorbell/actions/capture",
    "/api/v1/calls/doorbell/actions/hangup",
    "/api/v1/calls/doorbell/status",
    "/api/v1/calls/home",
    "/api/v1/calls/home/actions/start",
    "/api/v1/calls/home/actions/stop",
    "/api/v1/calls/home/status",
    "/api/v1/capabilities",
    "/api/v1/device-user",
    "/api/v1/diagnostics",
    "/api/v1/display/alert",
    "/api/v1/display-bridge",
    "/api/v1/display-bridge/events",
    "/api/v1/display/touch-tone",
    "/api/v1/events/recent",
    "/api/v1/events/subscriptions",
    "/api/v1/events/subscriptions/",
    "/api/v1/health",
    "/api/v1/identity/proof",
    "/api/v1/locks/",
    "/api/v1/maintenance/",
    "/api/v1/maintenance/agent/actions/remove",
    "/api/v1/maintenance/agent/actions/restart",
    "/api/v1/maintenance/audio-codec",
    "/api/v1/maintenance/audio-codec/actions/apply",
    "/api/v1/maintenance/audio-codec/actions/restore",
    "/api/v1/maintenance/auth",
    "/api/v1/maintenance/camera-quality",
    "/api/v1/maintenance/camera-resolution",
    "/api/v1/maintenance/config/actions/normalize",
    "/api/v1/maintenance/device-user/actions/ensure-homeassistant",
    "/api/v1/maintenance/device-user/actions/restore-homeassistant-setup",
    "/api/v1/maintenance/firewall",
    "/api/v1/maintenance/firewall/actions/apply",
    "/api/v1/maintenance/firewall/actions/restore",
    "/api/v1/maintenance/gui/actions/reload",
    "/api/v1/maintenance/ipv6-firewall",
    "/api/v1/maintenance/ipv6-firewall/actions/apply",
    "/api/v1/maintenance/ipv6-firewall/actions/restore",
    "/api/v1/maintenance/legacy-mqtt",
    "/api/v1/maintenance/mqtt",
    "/api/v1/maintenance/mqtt/actions/migrate-legacy",
    "/api/v1/maintenance/qml-patch",
    "/api/v1/maintenance/qml-patch/actions/apply",
    "/api/v1/maintenance/qml-patch/actions/apply-core",
    "/api/v1/maintenance/qml-patch/actions/restore",
    "/api/v1/maintenance/qml-patch/actions/restore-core",
    "/api/v1/maintenance/reboot",
    "/api/v1/maintenance/ssh",
    "/api/v1/maintenance/ssh/actions/start",
    "/api/v1/maintenance/ssh/actions/stop",
    "/api/v1/maintenance/update/apply",
    "/api/v1/maintenance/update/file",
    "/api/v1/maintenance/update/prepare",
    "/api/v1/maintenance/update/status",
    "/api/v1/memos",
    "/api/v1/memos/actions/delete",
    "/api/v1/memos/text/actions/create",
    "/api/v1/memos/voice/",
    "/api/v1/ringer",
    "/api/v1/self-test",
    "/api/v1/smartphone-forwarding",
    "/api/v1/stair-light/actions/activate",
    "/api/v1/state",
    "/api/v1/system/metrics",
    "/api/v1/video/doorbell",
    "/api/v1/video/doorbell/actions/activate",
    "/api/v1/video/doorbell/actions/stop",
    "/api/v1/video/doorbell/audio",
    "/api/v1/video/doorbell/snapshot",
    "/api/v1/video/doorbell/status",
    "/api/v1/video/picture",
    "/ui/action",
    "/ui/alarm/command",
    "/ui/alarm/status",
    "/ui/alerts/next",
    "/ui/answering-machine/messages",
    "/ui/events/next",
    "/ui/events/status",
    "/ui/maintenance",
    "/ui/maintenance/reboot",
    "/ui/maintenance/remove",
    "/ui/maintenance/ssh",
    "/ui/media-closed",
    "/ui/memos",
    "/ui/preferences",
    "/ui/ringer/next",
    "/ui/state",
    "/ui/status",
    "/ui/touch-tone/next",
    "/ui/touch-tone/state",
)
# Paths the joint agent knows in addition. On a Classe 300X the first is the
# prefix of answering-machine paths 2.10.0 already served; the c100x paths
# answer only on a Classe 100X.
ROUTES_ADDED = frozenset({
    "/api/v1/answering-machine/",
    "/api/v1/maintenance/c100x-display",
    "/ui/c100x/presence/next",
    "/ui/c100x/presence/probe",
    "/ui/c100x/presence/status",
    # 3.1.0: outdoor units and calls, see docs/dev/multi-outdoor-units.md.
    "/api/v1/calls",
    "/api/v1/calls/",
    "/api/v1/outdoor-units",
    "/api/v1/outdoor-units/",
    # Named video source catalog and the prefix for /{id}/actions/activate.
    "/api/v1/cameras",
    "/api/v1/cameras/",
    # Separate Low settings on dual-stream firmware and read-only equipment inventory.
    "/api/v1/maintenance/camera-quality/low",
    "/api/v1/station/inventory",
    # High or Low for live views and doorbell calls, and passive ring stills.
    "/api/v1/maintenance/video-resolution",
    "/api/v1/video/doorbell/snapshot/high",
    # The station's Wi-Fi link and its power save setting.
    "/api/v1/wifi",
    # The station's microphone as a stream, see "Microphone" in native_agent/API.md.
    "/api/v1/mic",
    # A camera's live video on the station display (1.7.19 and 2.0.2 only)
    # and the prefix of the display page's loopback routes for it.
    "/api/v1/display/live-cameras",
    "/ui/livecam/",
    "/ui/livecam/dashboard-still",
    "/ui/dashboard-touch",
    "/api/v1/display/dashboard-touch/check",
    # 3.3.0: the station calls one of its internal or external intercom units and ends its intercom call.
    "/api/v1/intercom/actions/call",
    "/api/v1/intercom/actions/hangup",
    "/api/v1/intercom/calls/",
})
# 3.1.0: answer and hang-up name the call (/api/v1/calls/{call_id}/actions/...).
ROUTES_REMOVED = frozenset({
    "/api/v1/calls/doorbell/actions/answer",
    "/api/v1/calls/doorbell/actions/hangup",
    # 3.1.0: the camera resolution is the Live view of the video resolution.
    "/api/v1/maintenance/camera-resolution",
})
_ROUTE = re.compile(r'"(/(?:api/v1|ui)/[A-Za-z0-9_/.{}-]*)"')


def test_the_agent_serves_every_route_of_2_10_0() -> None:
    current = set()
    for source in (NATIVE / "src").glob("*.c"):
        current.update(_ROUTE.findall(source.read_text(encoding="utf-8")))
    assert set(ROUTES_2_10_0) - current == ROUTES_REMOVED
    assert current - set(ROUTES_2_10_0) == ROUTES_ADDED


# --- Capability answers ------------------------------------------------------

# Members of "device" the joint agent adds; nothing else may differ.
CAPABILITIES_ADDED_DEVICE = frozenset({"display_kind", "camera", "model_check", "board", "article"})
# The five documents of the 2.10.0 driver, without the update file set version
# (6 there, 7 here: the joint agent carries the Classe 100X adapter).
CAPABILITIES_2_10_0 = "a53a8cf1ff370621b7529c308b6a9cd8e7bf465b766544c0f9f6a5a688038451"


def c300x_capability_documents(folder: Path, display_kind: str) -> list[dict]:
    binary = folder / "capabilities-c300x"
    if not binary.exists():
        subprocess.run(
            ["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
             "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
             str(NATIVE / "test/capabilities_c300x_test.c"),
             str(agent_archive()), "-pthread", "-ldl", "-o", str(binary)],
            check=True, capture_output=True, text=True,
        )
    result = subprocess.run([str(binary), display_kind], check=True, capture_output=True, text=True)
    return [json.loads(line) for line in result.stdout.splitlines()]


@pytest.mark.parametrize("display_kind", ["qt4_ondisk", "qt5_rcc"])
def test_a_c300x_answers_capabilities_as_2_10_0(tmp_path: Path, display_kind: str) -> None:
    documents = c300x_capability_documents(tmp_path, display_kind)
    assert len(documents) == 5
    for document in documents:
        device = document["device"]
        assert set(device) >= CAPABILITIES_ADDED_DEVICE
        assert (device["model"], device["display_kind"]) == ("C300X", display_kind)
        for name in CAPABILITIES_ADDED_DEVICE:
            del device[name]
        assert document["agent"].pop("self_update_file_set_version") == 7
        assert "c100x_display" not in document["capabilities"]
        # 3.1.0: API version 2 with outdoor units and calls; nothing else differs.
        assert document["api_version"] == document["agent"]["api_version"] == "2"
        document["api_version"] = document["agent"]["api_version"] = "1"
        capabilities = document["capabilities"]
        # The fixture has no physical GPIO input. All baseline flags still match exactly.
        assert capabilities.pop("floor_bell") is False
        assert capabilities.pop("unit_stream") is capabilities["doorbell_video"]["supported"]
        assert capabilities.pop("unit_stream_talk") is capabilities["doorbell_video"]["supported"]
        assert capabilities.pop("ring_preview_scoped") is capabilities["doorbell_video"]["supported"]
        assert capabilities.pop("outdoor_units") is True and capabilities.pop("calls") is True
        # 3.3.0: the station's intercom calls as intercom.call, a call to an internal or an external unit,
        # the general call, the pager and its hang-up.
        assert capabilities.pop("intercom_calls") == {"supported": True, "call": True, "call_external": True,
                                                      "call_peer_kind": True, "call_general": True, "call_pager": True,
                                                      "hangup": True, "hangup_instance": True}
        # 3.1.0: the Wi-Fi link and its power save setting, on every station.
        assert capabilities.pop("wifi") == {"supported": True, "power_save": True}
        # 3.1.0: the microphone capture; the fixture has none of its sound tools.
        assert capabilities.pop("mic_capture") == {"supported": False, "cue": False}
        capabilities["call_events"] = False
        # 3.1.0: the camera resolution became Live view under Video resolution,
        # offered exactly where 2.10.0 offered its select; Doorbell calls is new
        # and only offered with Live view.
        maintenance = capabilities["maintenance"]
        live = maintenance["camera_resolution"] = maintenance.pop("video_resolution_live")
        assert live or not maintenance.pop("video_resolution_ring")
        maintenance.pop("video_resolution_ring", None)
    assert hashlib.sha256(
        json.dumps(documents, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest() == CAPABILITIES_2_10_0


# --- Home Assistant entities -------------------------------------------------

PLATFORMS = ("binary_sensor", "button", "camera", "event", "media_player", "number", "select", "sensor", "switch")
# Per capability document: class, unique id, translation key, category,
# enabled by default and device class of every entity of every platform.
ENTITIES_2_10_0 = (
    "7904cb1d87bc83c2c698d68a1b439cfff13a547cb1fdca536c0e01d7017ba1c7",
    "7904cb1d87bc83c2c698d68a1b439cfff13a547cb1fdca536c0e01d7017ba1c7",
    "4750a2ff30f8754c1ea3e1c073b62c93003ff380e81b18133e1ce99d4db54574",
    "4750a2ff30f8754c1ea3e1c073b62c93003ff380e81b18133e1ce99d4db54574",
    "ee84699b53d0d7597a5e7a1858dc07a35d8a04753a0ecabb5cbb75ee35e07ae0",
)
ENTITY_COUNTS_2_10_0 = (37, 37, 40, 40, 28)


def _entry(document: dict) -> MagicMock:
    runtime = MagicMock()
    runtime.capabilities = document["capabilities"]
    runtime.setup_info = {"device_id": "station", **document["device"],
                          "version": document["agent"].get("version", ""), "agent": document["agent"]}
    runtime.api = AsyncMock()
    entry = MagicMock()
    entry.entry_id = "entry"
    entry.unique_id = "station"
    entry.title = "Door"
    # The station id spelled like the entry id, so the unique ids read as in
    # 2.10.0 (the identity migration renames them, not this comparison).
    entry.data = {"host": "station.invalid", "port": 8091, "name": "Door", "video_enabled": True,
                  "model": document["device"]["model"], "station_id": "entry"}
    entry.options = {}
    entry.runtime_data = runtime
    return entry


def _collector(found: list):
    def add(entities, *_args, **_kwargs) -> None:
        found.extend(entities)

    return add


def _attribute(entity: object, name: str) -> str | None:
    try:
        value = getattr(entity, name)
    except Exception:  # noqa: BLE001
        return "?"
    return None if value is None or isinstance(value, MagicMock) else str(value)


async def entity_inventory(document: dict) -> dict[str, list[list[str | None]]]:
    inventory = {}
    for platform in PLATFORMS:
        module = importlib.import_module(f"custom_components.bticino_c300x.{platform}")
        found: list = []
        hass = MagicMock()
        hass.data = {}
        await module.async_setup_entry(hass, _entry(document), _collector(found))
        if platform == "camera":
            for entity in found:
                info = entity.device_info
                identifiers = info["identifiers"] if type(info) is dict else info.identifiers
                assert identifiers == {("bticino_c300x", "entry")}
        inventory[platform] = sorted(
            ([type(entity).__name__, *[_attribute(entity, name) for name in (
                "unique_id", "translation_key", "entity_category",
                "entity_registry_enabled_default", "device_class")]] for entity in found),
            key=json.dumps,
        )
    return inventory


# 3.1.0 (docs/dev/multi-outdoor-units.md): fixed cameras, doorbell events and
# door buttons belong to discovered outdoor units (not in this inventory).
# The call-following camera keeps its legacy station role. The station got
# the ring and the stair light event and its call state sensor, and the
# doorbell state sensor, the agent event entity and the audio codec select are
# gone.
ADDED_IN_3_1_0 = {"event": [
    ["C300XStationRingEventEntity", "entry_ring", "ring", None, "True", "doorbell"],
    ["C300XStairLightEventEntity", "entry_stair_light_event", "stair_light", None, "True", None],
], "sensor": [
    ["C300XStationCallStateSensor", "entry_station_call_state", "station_call_state", None, "True", "enum"],
]}
# 3.3.0: the station's intercom calls as an event entity, its buttons that
# call every indoor unit (general call, pager) and its button that hangs up
# its intercom call.
ADDED_IN_3_3_0 = {"event": [
    ["C300XIntercomCallEventEntity", "entry_intercom_call", "intercom_call", None, "True", None],
], "button": [
    ["C300XIntercomEveryUnitButton", "entry_intercom_general_call", "intercom_general_call", None, "True", None],
    ["C300XIntercomEveryUnitButton", "entry_intercom_pager_call", "intercom_pager_call", None, "True", None],
    ["C300XIntercomHangupButton", "entry_intercom_hangup", "intercom_hangup", None, "True", None],
]}
# 3.1.0: the Wi-Fi power save switch on every station, the Wi-Fi sensors where
# the agent samples system metrics (not the last document).
WIFI_SWITCH = ["C300XWifiPowerSaveSwitch", "entry_wifi_power_save", "wifi_power_save", "config", "True", None]
WIFI_SENSORS = [
    ["C300XWifiLinkRateSensor", "entry_wifi_link_rate", "wifi_link_rate", "diagnostic", "False", "data_rate"],
    ["C300XWifiSignalSensor", "entry_wifi_signal", "wifi_signal", "diagnostic", "True", "signal_strength"],
]
REMOVED_IN_3_1_0 = {
    "button": [["C300XDoorUnlockButton", "entry_door_unlock_front", "door_unlock", None, "True", None]],
    "event": [["C300XDeviceAgentEventEntity", "entry_agent_event", "agent_event", "diagnostic", "True", None],
              ["C300XDoorbellEventEntity", "entry_doorbell_event", "doorbell_event", None, "True", "doorbell"]],
    # Only where the station offers doorbell video (not the last document).
    "sensor": [["C300XDoorbellStateSensor", "entry_doorbell_state", "doorbell_state", None, "True", "enum"]],
    # The station's audio codec and the video resolution are settings under
    # Video and audio; each select was there where the agent offered it.
    "select": [["C300XAudioCodecSelect", "entry_audio_codec", "audio_codec", "config", "True", None],
               ["C300XCameraResolutionSelect", "entry_camera_resolution", "camera_resolution", "config", "True", None]],
}
STATION_CAMERA = ["C300XDoorbellCamera", "entry_doorbell_camera", "doorbell_camera", None, "True", None]
# Save images is a configuration switch of every device with a camera (the
# station's here); only where the station offers doorbell video.
SAVE_IMAGES_3_1_0 = ["C300XSnapshotSwitch", "entry_stream_snapshots", "stream_snapshots", "config", "True", None]
SAVE_IMAGES_2_10_0 = ["C300XSnapshotSwitch", "entry_stream_snapshots", "stream_snapshots", None, "True", None]


# 3.2.0: the agent's maintenance buttons and config switches are described in
# tables (static-config 369f90bd), so several entities share one class. Unique
# id, translation key, category, default and device class stay; only the class
# name in this inventory differs. Unique id: (class now, class of 2.10.0).
CLASSES_RENAMED_IN_3_2_0 = {
    "entry_reboot": ("C300XMaintenanceButton", "C300XRebootButton"),
    "entry_reload_gui": ("C300XMaintenanceButton", "C300XReloadGuiButton"),
    "entry_remove_agent": ("C300XMaintenanceButton", "C300XRemoveAgentButton"),
    "entry_restart_agent": ("C300XMaintenanceButton", "C300XRestartAgentButton"),
    "entry_maintenance_mdns_discovery": ("C300XAuthConfigSwitch", "C300XMdnsDiscoverySwitch"),
    "entry_maintenance_no_auth": ("C300XAuthConfigSwitch", "C300XNoAuthSwitch"),
    "entry_maintenance_no_auth_access": ("C300XAuthConfigSwitch", "C300XMaintenanceNoAuthSwitch"),
    "entry_legacy_mqtt_bridge": ("C300XMqttBridgeSwitch", "C300XNativeMqttBridgeSwitch"),
    "entry_legacy_tcpdump2mqtt_bridge": ("C300XMqttBridgeSwitch", "C300XLegacyMqttBridgeSwitch"),
    "entry_ipv6_firewall_patch": ("C300XFirewallPatchSwitch", "C300XIpv6FirewallPatchSwitch"),
}


def as_in_2_10_0(
    inventory: dict[str, list], had_doorbell_state: bool, had_codec_select: bool, had_resolution: bool,
    metrics: bool,
) -> dict[str, list]:
    """The inventory with the declared 3.1.0, 3.2.0 and 3.3.0 changes taken back."""

    for rows in inventory.values():
        for row in rows:
            if row[1] in CLASSES_RENAMED_IN_3_2_0:
                current, historical = CLASSES_RENAMED_IN_3_2_0[row[1]]
                assert row[0] == current, row
                row[0] = historical
        rows.sort(key=json.dumps)
    for added in (ADDED_IN_3_1_0, ADDED_IN_3_3_0):
        for platform, rows in added.items():
            for row in rows:
                inventory[platform].remove(row)
    inventory["switch"].remove(WIFI_SWITCH)
    for row in WIFI_SENSORS:
        if metrics:
            inventory["sensor"].remove(row)
        assert row not in inventory["sensor"]
    for platform, rows in REMOVED_IN_3_1_0.items():
        for row in rows:
            assert row not in inventory[platform]
            had = {"doorbell_state": had_doorbell_state, "audio_codec": had_codec_select,
                   "camera_resolution": had_resolution}
            if had.get(row[2], True):
                inventory[platform].append(row)
        inventory[platform].sort(key=json.dumps)
    if had_doorbell_state:
        inventory["switch"].remove(SAVE_IMAGES_3_1_0)
        inventory["switch"].append(SAVE_IMAGES_2_10_0)
        inventory["switch"].sort(key=json.dumps)
    assert SAVE_IMAGES_3_1_0 not in inventory["switch"]
    return inventory


@pytest.mark.parametrize("display_kind", ["qt4_ondisk", "qt5_rcc"])
def test_a_c300x_gets_the_entities_of_2_10_0(tmp_path: Path, display_kind: str) -> None:
    documents = c300x_capability_documents(tmp_path, display_kind)
    for document, pin, count in zip(documents, ENTITIES_2_10_0, ENTITY_COUNTS_2_10_0, strict=True):
        had_doorbell_state = count != 28
        actual = asyncio.run(entity_inventory(document))
        assert actual["camera"] == ([STATION_CAMERA] if had_doorbell_state else [])
        had_codec_select = document["capabilities"].get("maintenance", {}).get("audio_codec_apply") is True
        had_resolution = document["capabilities"]["maintenance"]["video_resolution_live"]
        metrics = document["capabilities"]["system_metrics"]["supported"]
        inventory = as_in_2_10_0(actual, had_doorbell_state, had_codec_select, had_resolution, metrics)
        assert sum(len(rows) for rows in inventory.values()) == count
        assert _digest(inventory) == pin
