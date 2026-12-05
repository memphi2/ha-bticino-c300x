from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path
from textwrap import dedent

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "native_agent/scripts/qml_patch.sh"
SOURCE_DIR = ROOT / "device_qml"
# Synthetic reduced fixtures. These are not stock firmware QML files.
ORIGINAL_MAIN_APP = "\n".join(
    [
        "import QtQuick 1.1",
        "Item {",
        "    // original main",
        "    EventManager { id: eventManager }",
        "            homePage,",
        "            memoPage,",
        "            settingsPage,",
        "",
        "    PageLoader {",
        "        id: settingsPage",
        "        sourceUrl: \"Settings.qml\"",
        "    }",
        "}",
        "",
    ]
)
ORIGINAL_HOME_PAGE = "\n".join(
    [
        "import QtQuick 1.1",
        "import Components 1.0",
        "import BtObjects 2.0",
        "import \"js/utils.js\" as Utils",
        "",
        "Page {",
        "    id: page",
        "",
        "    property bool smallDateTimePresent: homeLinksModel.count > 0 || buttonHolder.buttonCount() > 2",
        "    property variant networkManager: global.mNetworkManager",
        "    property string wifiIcon: \"\"",
        "",
        "    function aboutToShow() {",
        "        originalHomeSetup()",
        "    }",
        "",
        "    Connections {",
        "        target: page",
        "        onVisibleChanged: {",
        "            if (visible) {",
        "                var loader = smallDateTimePresent ? topDateTimeLoader : bigDateTimeLoader",
        "                loader.item.setTime()",
        "                loader.item.setDate()",
        "            } else {",
        "                originalHiddenHook()",
        "            }",
        "        }",
        "    }",
        "",
        "    Item {",
        "        id: buttonHolder",
        "",
        "        function buttonCount() {",
        "            return answerButton.isVisible()",
        "                    + cameraButton.isVisible()",
        "                    + intercomButton.isVisible()",
        "                    + activationsButton.isVisible()",
        "                    + 2",
        "        }",
        "",
        "        Flow {",
        "            id: foobar",
        "            height: buttonHolder.buttonCount() > 4 ? (buttonPrototype.height + spacing) * 2 : buttonPrototype.height",
        "            anchors.horizontalCenterOffset: page.smallDateTimePresent ? 0 : (parent.width / 2 - width / 2) - page.width / 100 * 2 // 16",
        "            flow: Flow.TopToBottom",
        "",
        "            BasicButton {",
        "                id: answerButton",
        "                function isVisible() { return true }",
        "                style: HomePageButtonStyle {",
        "                    notificationsCount: answeringModel.obj.unreadMessages",
        "                }",
        "            }",
        "",
        "            BasicButton { id: intercomButton; function isVisible() { return true } }",
        "            BasicButton { id: cameraButton; function isVisible() { return true } }",
        "            BasicButton { id: activationsButton; function isVisible() { return true } }",
        "",
        "            BasicButton {",
                "                objectName: \"memoButton\"",
                "                style: HomePageButtonStyle {",
                "                    notificationsCount: answeringModel.obj.unreadMemos",
                "                }",
        "            }",
        "",
        "            Item {",
        "                id: verticalSpacingForSettingsButton",
        "                visible: buttonHolder.buttonCount() === 5",
        "            }",
        "",
        "            BasicButton {",
        "                objectName: \"settingsButton\"",
        "                onTouched: tabView.activateTab(settingsPage)",
        "            }",
        "        }",
        "    }",
        "",
        "    Loader { id: favoritesLoader }",
        "}",
        "",
    ]
)
ORIGINAL_MEMO_PAGE = "\n".join(
    [
        "import QtQuick 1.1",
        "import BtObjects 2.0",
        "import Components 1.0",
        "import \"js/audiorecord.js\" as Utils",
        "",
        "GridPage {",
        "    id: page",
        "",
        "    headerLabel: qsTr(\"Memo\") + trsl.empty",
        "    onBackClicked: tabView.activateTab(homePage)",
        "    onObjectClicked: {",
        "        originalMemoOpen()",
        "    }",
        "",
        "    topMargin: 86",
        "    model: ObjectModel {",
        "        source: answering.obj.memos",
        "    }",
        "}",
        "",
    ]
)
ORIGINAL_CALL_BLOCK_POPUP = "\n".join(
    [
        "import QtQuick 1.1",
        "import BtObjects 2.0",
        "",
        "Item {",
        "    id: root",
        "    property variant answeringMachine",
        "",
        "    QtObject {",
        "        id: privateProps",
        "        property variant modes: [",
        "            {icon: \"../../images/call/icon_call-ok.svg\", message: qsTr(\"Calls forwarded to all the smartphones\") + trsl.empty},",
        "            {icon: \"../../images/call/icon_call-home.svg\", message: qsTr(\"Calls forwarded to the smartphones in the home\") + trsl.empty},",
        "            {icon: \"../../images/call/icon_call-ko.svg\", message: qsTr(\"Calls blocked to all the smartphones\") + trsl.empty}",
        "        ]",
        "    }",
        "",
        "    Repeater {",
        "        id: buttonsColumn",
        "        function blockCallFunction(action) {",
        "            switch (action) {",
        "            case AnsweringMachine.DisableAll:",
        "            case AnsweringMachine.InHouseOnly:",
        "            case AnsweringMachine.EnableAll:",
        "                answeringMachine.ipcCallMode = action",
        "                privateProps.selectedMode = action",
        "                pageContent.sourceComponent = message",
        "                break;",
        "            default:",
        "                dismissPopup()",
        "            }",
        "        }",
        "        model: [",
        "            {text: qsTr(\"Block calls to all the smartphones\") + trsl.empty, action: AnsweringMachine.DisableAll},",
        "            //{text: qsTr(\"Forward calls to the smartphones in the home\") + trsl.empty, action: AnsweringMachine.InHouseOnly},",
        "            {text: qsTr(\"Forward calls to all the smartphones\") + trsl.empty, action: AnsweringMachine.EnableAll},",
        "            {text: qsTr(\"Cancel\") + trsl.empty, action: -1},",
        "        ]",
        "    }",
        "}",
        "",
    ]
)
ORIGINAL_EVENT_MANAGER = "\n".join(
    [
        "import QtQuick 1.1",
        "",
        "Item {",
        "",
        "    Connections {",
        "        id: vctConnection",
        "        target: vctModel.binder.getObject(0)",
        "        onIncomingCall: {",
        "            beginVideoCall()",
        "        }",
        "        onCallTypeChanged: {",
        "            updateVideoCall()",
        "        }",
        "        onCallAnswered: {",
        "            answerVideoCall()",
        "        }",
        "        onCallEnded: {",
        "            privateProps.switchingState = 0",
        "            global.audioState.disableState(AudioState.ScsVideoCall)",
        "            privateProps.callEnded()",
        "        }",
        "    }",
        "",
        "    Connections {",
        "        id: intercomConnection",
        "        target: intercomModel.binder.getObject(0)",
        "        onIncomingCall: {",
        "            beginIntercom()",
        "        }",
        "        onCallAnswered: {",
        "            answerIntercom()",
        "        }",
        "        onCallStarted: {",
        "            startIntercom()",
        "        }",
        "        onCallEnded: {",
        "            if (intercomModel.isIntercomCall) {",
        "                global.audioState.disableState(AudioState.ScsIntercomCall)",
        "            }",
        "            else if (intercomModel.isSipIntercomCall) {",
        "                global.audioState.disableState(AudioState.SipIntercomCall)",
        "            }",
        "",
        "            privateProps.callEnded()",
        "        }",
        "    }",
        "    Connections {",
        "        onRingtoneStarted: {",
        "            startRinging()",
        "        }",
        "        onRingtoneFinished: {",
        "            finishRinging()",
        "        }",
        "        onScreenTurnedOn: {",
        "            screenOn()",
        "        }",
        "        onPressed: {",
        "            pressKey()",
        "        }",
        "        onReleased: {",
        "            releaseKey()",
        "        }",
        "    }",
        "}",
        "",
    ]
)
SOURCE_INSTALLED_FILES = (
    "Alarm.qml",
    "HomeAssistant.qml",
    "C300XEnergy.qml",
    "C300XEnergyConsumers.qml",
    "js/c300x_energy_consumers.js",
    "C300XPageNavigation.qml",
    "C300XAlerts.qml",
    "js/c300x_alerts.js",
    "C300XAgenda.qml",
    "C300XLeaveHome.qml",
    "C300XChecks.qml",
    "C300XSituations.qml",
    "C300XOptionalPages.qml",
    "C300XDetailControl.qml",
    "C300XEnergyReadout.qml",
    "C300XEnergySums.qml",
    "C300XSettings.qml",
    "js/c300x_energy.js",
    "js/c300x_maintenance.js",
    "C300XRingerControl.qml",
    "js/c300x_ringer.js",
    "js/c300x_ha.js",
    "js/c300x_i18n.js",
    "js/c300x_memos.js",
)
ORIGINAL_GENERAL_SETTINGS = """import QtQuick 1.1
import Components 1.0
import Components.Styles 1.0

Item {
    anchors.top: parent.top
    anchors.topMargin: parent.height / 100 * 4
    Column {
        id: buttonColumn
        spacing: 6
    }
    Row {
        id: beepButton
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: buttonColumn.bottom
        anchors.topMargin: 32
        UbuntuLightText {
            id: textBeep
        }
        Item {
            id: space
            width: 50
        }
        BasicButton {
            id: selectorOnOff
            checkable: true
            checked: global.beepEnabled
            onTouched: global.beepEnabled = checked
        }
    }
}
"""
ORIGINAL_SETTINGS = """import QtQuick 1.1
Page {
    function handleScreenOff() {
    function aboutToShow() {
        spacing: 6
    ExclusiveGroup {
                configurationChoice
            append({label: QT_TR_NOOP("Configuration"), tab: configurationChoice, checked: false})
}
"""
PATCH_OUTPUT_SHA256 = {
    "MainApp.qml": "3860c9addd37ba6be61fb6eea7fa1a08d93a782ffc94c1e989341cf8ef4d53ce",
    "Settings.qml": "e77e9c1bc1c9f06cf3b506ca1cea1e999b7967e927f8740770d1a1640e175687",
    "Components/Settings/GeneralsChoice.qml": "fe4241e1c5d99abb9175f36ec6a9e35ef48033af0c07ab0c46b25309f615e240",
    "C300XSettings.qml": "e1bb26e8aea64ba95debd42ff2a5933fef19f09082c6606c8a9e45da997399bb",
    "js/c300x_maintenance.js": "f06a7b3ba394203ae833fadc7b13b660ee652b85b6f3b27fd96d0e353f6dc1d2",
    "HomePage.qml": "d1410f9cc31ede93183e2dbeacb574dd2de91490f9fdee2ae07d041bd7369d37",
    "MemoPage.qml": "f7fe6279108429389bc607e6c92df065d75dbbce2d9cdfc6ec1280f30f893e0f",
    "EventManager.qml": "cf68c96d9b702ce9501e70f8a511658483e1bcd5f2c9fcdff2ae214af79e3a6a",
    "Alarm.qml": "670c743516377fa0d1c41ca6ee3de8701befcf4da9b25417f2d8788eac704ada",
    "HomeAssistant.qml": "244595e86d959ac6ba6f16ff8ea1eeccf65fbf4720cd5ad2ced7660ec4cce150",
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
    "C300XRingerControl.qml": "9f64476dfc3f6e0b9b2273b129e2cc2b654a2adaf46d9ff950e4d2d693a5668f",
    "js/c300x_alerts.js": "a06a136e24ba269ee49110d7586c5fb97deda137371e2f8a52a93696ec3ff3d1",
    "js/c300x_energy.js": "2c870b4e39fb41718421394f4afa35df8116e9ae247031a688f831506a823af2",
    "js/c300x_energy_consumers.js": "f4128432b1990bebb79eae88daafe54481e953ad621fcf758e685ad57f0b4377",
    "js/c300x_ringer.js": "8fb62cd682e7cf0559f08b365b24ffc8634e60e0c1d70becdddfce14ad5b3136",
    "js/c300x_ha.js": "13e0186d5df90c59a0b232e269ff654a9470a62d26f2f46dbe1cc30d26012be0",
    "js/c300x_i18n.js": "160b646cbf5f612d79b4aaabb0cb406c8ed0b0ba73dc2b84e1cd00073b03e33f",
    "js/c300x_memos.js": "b6dbff893e4632a58b3328141707a82e71332fb91c4e81c869a5deb1ab5d0dde",
}

SIDE_BY_SIDE_HOME_PAGE_SHA256 = "4b30d9e9e0dbda39653e2ba4221539168f3903baec588fa4ef782ed8233fcd03"


def test_qml_patch_keeps_original_backup_across_reapply(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    first_status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")
    assert first_status["state"] == "patched"
    assert first_status["changed_files"] > 0
    _assert_complete_gui_patch(gui_dir)

    second_status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")
    assert second_status["state"] == "patched"
    assert second_status["changed_files"] == 0
    _assert_complete_gui_patch(gui_dir)

    assert (backup_dir / "MainApp.qml").read_text() == ORIGINAL_MAIN_APP
    assert (backup_dir / "HomePage.qml").read_text() == ORIGINAL_HOME_PAGE
    assert (backup_dir / "MemoPage.qml").read_text() == ORIGINAL_MEMO_PAGE
    assert not (backup_dir / "Components/Settings/CallBlockPopup.qml").exists()
    assert (backup_dir / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER
    assert not (backup_dir / "Alarm.qml").exists()
    assert not (backup_dir / "HomeAssistant.qml").exists()
    assert not (backup_dir / "js/c300x_ha.js").exists()
    assert not (backup_dir / "js/c300x_i18n.js").exists()
    assert not (backup_dir / "js/c300x_memos.js").exists()

    restored_status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "restore")
    assert restored_status["state"] == "original"
    assert restored_status["core_state"] == "patched"
    assert restored_status["changed_files"] > 0
    assert (gui_dir / "MainApp.qml").read_text() == ORIGINAL_MAIN_APP
    assert (gui_dir / "HomePage.qml").read_text() == ORIGINAL_HOME_PAGE
    assert (gui_dir / "MemoPage.qml").read_text() == ORIGINAL_MEMO_PAGE
    assert (gui_dir / "Components/Settings/CallBlockPopup.qml").read_text() == ORIGINAL_CALL_BLOCK_POPUP
    assert "c300xNotifyMediaClosed()" in (gui_dir / "EventManager.qml").read_text()
    assert not (gui_dir / "Alarm.qml").exists()
    assert not (gui_dir / "HomeAssistant.qml").exists()
    assert {path.name for path in (gui_dir / "js").iterdir()} == {"c300x_ringer.js"}

    core_restored_status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-restore")
    assert core_restored_status["state"] == "original"
    assert core_restored_status["core_state"] == "original"
    assert core_restored_status["changed_files"] == 3
    assert not (gui_dir / "js").exists()
    assert not (gui_dir / "C300XRingerControl.qml").exists()
    assert (gui_dir / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER


def test_qml_patch_apply_installs_complete_function_patch(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")

    assert status["state"] == "patched"
    assert status["patched"] is True
    assert status["core_state"] == "patched"
    assert status["core_patched"] is True
    assert status["media_user_label_state"] == "original"
    assert status["media_user_label_patched"] is False
    _assert_complete_gui_patch(gui_dir)


def test_qml_patch_apply_places_home_buttons_like_the_stock_buttons(tmp_path: Path) -> None:
    """Flag 1: the stock layout, the same page a fresh device gets without it."""

    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    status = _run_qml_patch(
        tmp_path,
        gui_dir,
        backup_dir,
        "apply",
        env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": "1"},
    )

    assert status["state"] == "patched"
    assert status["patched"] is True
    home_page = (gui_dir / "HomePage.qml").read_text()
    assert _sha256(gui_dir / "HomePage.qml") == PATCH_OUTPUT_SHA256["HomePage.qml"]
    assert 'import "js/c300x_ha.js" as HAConfig' in home_page
    assert 'import "js/c300x_memos.js" as MemoSync' in home_page
    assert "function refreshDisplayBridgeButtons()" in home_page
    assert 'event.changed["display_bridge.state"] === true' in home_page
    assert "HAConfig.homeButtons" in home_page
    assert "id: buttonRetryTimer" in home_page
    assert "id: displayBridgeButtonRow" not in home_page
    assert "id: homeAssistantButtonRow" not in home_page
    assert "opacity: page." not in home_page
    # Separate Flow items after Settings, bound straight to the availability
    # properties so they appear as soon as the read answers, and counted
    # like the stock buttons, so the Flow wraps them into its two rows.
    assert (
        "            BasicButton {\n                id: alarmButton\n"
        "                objectName: \"alarmButton\"\n"
        "                visible: page.alarmButtonVisible\n"
    ) in home_page
    assert (
        "            BasicButton {\n                id: haButton\n"
        "                objectName: \"haButton\"\n"
        "                visible: page.haButtonVisible\n"
    ) in home_page
    assert "isVisible() { return visible }" not in home_page
    assert (
        "                    + (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2\n"
        in home_page
    )
    order = [
        home_page.index('objectName: "memoButton"'),
        home_page.index('objectName: "settingsButton"'),
        home_page.index('objectName: "alarmButton"'),
        home_page.index('objectName: "haButton"'),
    ]
    assert order == sorted(order)


def test_qml_patch_apply_can_keep_home_buttons_side_by_side(tmp_path: Path) -> None:
    """Flag 0: the fixed pair; a hidden button keeps its place empty.

    The pair sits in a plain Item with Home Assistant at a fixed x, not in a
    Row: the device's Qt 4.8 positioners skip children with opacity 0, so in
    a Row Home Assistant moved into the Alarm place while Alarm was hidden.
    """

    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    status = _run_qml_patch(
        tmp_path, gui_dir, backup_dir, "apply",
        env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": "0"},
    )

    assert status["state"] == "patched"
    home_page = (gui_dir / "HomePage.qml").read_text()
    assert _sha256(gui_dir / "HomePage.qml") == SIDE_BY_SIDE_HOME_PAGE_SHA256
    assert 'import "js/c300x_ha.js" as HAConfig' in home_page
    assert "function refreshDisplayBridgeButtons()" in home_page
    assert "id: buttonRetryTimer" in home_page
    assert "id: displayBridgeButtonRow" in home_page
    assert "id: homeAssistantButtonRow" not in home_page
    assert (
        "            Item {\n                id: displayBridgeButtonRow\n"
        "                width: buttonPrototype.width * 2 + foobar.spacing\n"
    ) in home_page
    assert "Row {" not in home_page
    assert (
        "                enabled: page.haButtonVisible\n"
        "                x: buttonPrototype.width + foobar.spacing\n"
    ) in home_page
    assert home_page.count("                x: ") == 1
    assert "opacity: page.alarmButtonVisible ? 1 : 0" in home_page
    assert "opacity: page.haButtonVisible ? 1 : 0" in home_page
    assert "enabled: page.alarmButtonVisible" in home_page
    assert "enabled: page.haButtonVisible" in home_page
    assert "visible: page.alarmButtonVisible" not in home_page
    assert "displayBridgeButtonCount" not in home_page
    assert "visible: buttonHolder.buttonCount() === 5 && homeLinksModel.count === 0\n" in home_page
    assert home_page.index('objectName: "settingsButton"') < home_page.index(
        "id: displayBridgeButtonRow"
    )
    assert home_page.index('objectName: "alarmButton"') < home_page.index(
        'objectName: "haButton"'
    )


@pytest.mark.parametrize("flag", ["0", "1"], ids=["side_by_side", "stock"])
def test_qml_patch_side_by_side_pair_fits_beside_the_quick_actions(tmp_path: Path, flag: str) -> None:
    """With Quick actions the buttons have the 600 px left of that panel.

    The vendor Flow runs top to bottom, so the two-slot pair always adds two
    columns: with the answering machine or more the render put buttons left
    of the screen edge (12 of 16 combinations; issue #119: Answering
    machine, Intercom, Memo and Settings with no bridge button shown lost the
    Answering machine off the left edge on 1.7.19). With Quick actions the pair
    is counted, and the Flow fills four slots per line left to right: the
    pair keeps two neighbouring slots and two lines hold every combination.
    The vertical Settings spacer would break that grid. Without Quick
    actions every binding gives the vendor value, so that layout stays.
    """

    gui_dir = tmp_path / "gui"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    _run_qml_patch(
        tmp_path, gui_dir, tmp_path / "backups", "apply",
        env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": flag},
    )

    home_page = (gui_dir / "HomePage.qml").read_text()
    side_by_side = [
        "                    + (homeLinksModel.count > 0 ? 4 : 2)\n",
        "            flow: homeLinksModel.count > 0 ? Flow.LeftToRight : Flow.TopToBottom\n"
        "            width: homeLinksModel.count > 0 ? buttonPrototype.width * 4 + spacing * 3 : undefined\n",
        "                visible: buttonHolder.buttonCount() === 5 && homeLinksModel.count === 0\n",
    ]
    for line in side_by_side:
        assert (line in home_page) is (flag == "0")
    assert ("            flow: Flow.TopToBottom\n" in home_page) is (flag == "1")
    assert ("                visible: buttonHolder.buttonCount() === 5\n" in home_page) is (flag == "1")


@pytest.mark.parametrize(
    ("flag", "clock_line"),
    [
        ("1", "    property bool smallDateTimePresent: homeLinksModel.count > 0 || buttonHolder.buttonCount() > 2\n"),
        ("0", "    property bool smallDateTimePresent: true\n"),
    ],
    ids=["stock", "side_by_side"],
)
def test_qml_patch_side_by_side_pair_keeps_the_buttons_beside_the_small_clock(
    tmp_path: Path, flag: str, clock_line: str
) -> None:
    """The pair always takes two slots that buttonCount() does not see.

    With only Memo and Settings the count is 2, so the vendor switch picks
    the big clock and squeezes the buttons into the left half; the uncounted
    pair widens the Flow and the render put Memo and Settings off screen
    (x -144 and -9). Side by side therefore always uses the small clock; in
    the stock layout the count includes the visible buttons and the vendor
    switch stays.
    """

    gui_dir = tmp_path / "gui"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    _run_qml_patch(
        tmp_path, gui_dir, tmp_path / "backups", "apply",
        env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": flag},
    )

    home_page = (gui_dir / "HomePage.qml").read_text()
    assert home_page.count("    property bool smallDateTimePresent:") == 1
    assert clock_line in home_page


@pytest.mark.parametrize(
    ("first", "expected"),
    [("0", "side_by_side"), ("1", "stock"), (None, "stock")],
)
def test_qml_patch_without_a_layout_flag_keeps_the_device_layout(
    tmp_path: Path, first: str | None, expected: str
) -> None:
    """Installer and manual re-patches send no flag; they keep what is there."""

    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    first_env = None if first is None else {"C300X_QML_DYNAMIC_HOME_PAGE": first}
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply", env_overrides=first_env)
    before = (gui_dir / "HomePage.qml").read_text()

    unset = {key: value for key, value in os.environ.items() if key != "C300X_QML_DYNAMIC_HOME_PAGE"}
    result = subprocess.run(
        [str(SCRIPT), "apply"], check=True, capture_output=True, text=True,
        env={**unset, "C300X_QML_GUI_DIR": str(gui_dir), "C300X_QML_SOURCE_DIR": str(SOURCE_DIR),
             "C300X_QML_BACKUP_DIR": str(backup_dir), "C300X_QML_NO_REMOUNT": "1",
             "C300X_QML_RELOAD_GUI": "0", "C300X_QML_GUI_ROOT": str(tmp_path),
             "PATH": _without_host_display_tools(tmp_path, os.environ["PATH"])},
    )

    assert json.loads(result.stdout)["changed_files"] == 0
    home_page = (gui_dir / "HomePage.qml").read_text()
    assert home_page == before
    assert ("id: displayBridgeButtonRow" in home_page) is (expected == "side_by_side")
    assert ("+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2" in home_page) is (
        expected == "stock"
    )


def test_qml_patch_without_a_layout_flag_turns_the_retired_pair_side_by_side(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply", env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": "0"})
    home_page = gui_dir / "HomePage.qml"
    home_page.write_text(home_page.read_text().replace("id: displayBridgeButtonRow", "id: homeAssistantButtonRow"))

    _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply", env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": ""})

    assert _sha256(home_page) == SIDE_BY_SIDE_HOME_PAGE_SHA256


@pytest.mark.parametrize("dynamic", ["0", "1"], ids=["side_by_side", "stock"])
def test_qml_patch_status_requires_home_button_recovery_in_both_layouts(
    tmp_path: Path, dynamic: str
) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    env = {"C300X_QML_DYNAMIC_HOME_PAGE": dynamic}
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply", env_overrides=env)["state"] == "patched"
    home_page = (gui_dir / "HomePage.qml").read_text()
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["state"] == "patched"
    for broken in (
        home_page.replace("id: buttonRetryTimer", "id: oldTimer"),
        home_page.replace("if (registrationPossible) page.buttonRetries = 0", ""),
        home_page.replace("id: displayBridgeButtonRow", "id: otherRow").replace(
            "+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2", "+ 2"
        ),
    ):
        (gui_dir / "HomePage.qml").write_text(broken)
        assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["state"] == "partial"
    # The retired always-visible pair is no complete patch any more.
    legacy = home_page.replace("id: displayBridgeButtonRow", "id: homeAssistantButtonRow").replace(
        "id: buttonRetryTimer", "id: oldTimer"
    )
    (gui_dir / "HomePage.qml").write_text(legacy)
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["state"] == "partial"
    # Switching the layout regenerates the page alone from the original.
    (gui_dir / "HomePage.qml").write_text(home_page)
    other = {"C300X_QML_DYNAMIC_HOME_PAGE": "0" if dynamic == "1" else "1"}
    switched = _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply", env_overrides=other)
    assert switched["state"] == "patched"
    assert switched["changed_files"] == 1
    assert (backup_dir / "HomePage.qml").read_text() == ORIGINAL_HOME_PAGE


@pytest.mark.parametrize(("dynamic", "layout"), [("0", "side_by_side"), ("1", "stock")])
def test_qml_patch_status_names_the_installed_home_page_layout(
    tmp_path: Path, dynamic: str, layout: str
) -> None:
    """Both layouts are patched; Home Assistant tells them apart by this field."""

    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    env = {"C300X_QML_DYNAMIC_HOME_PAGE": dynamic}

    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply", env_overrides=env)["home_buttons"] == layout
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["home_buttons"] == layout
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "restore")["home_buttons"] is None


@pytest.mark.parametrize("dynamic", ["0", "1"], ids=["side_by_side", "stock"])
def test_qml_patch_refuses_either_patched_layout_as_the_original(
    tmp_path: Path, dynamic: str
) -> None:
    gui_dir = tmp_path / "gui"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    env = {"C300X_QML_DYNAMIC_HOME_PAGE": dynamic}
    _run_qml_patch(tmp_path, gui_dir, tmp_path / "backups", "apply", env_overrides=env)
    patched = (gui_dir / "HomePage.qml").read_text()
    fresh_gui = tmp_path / "fresh"
    fresh_gui.mkdir()
    _write_original_gui(fresh_gui)
    (fresh_gui / "HomePage.qml").write_text(patched)

    result = _run_qml_patch_raw(tmp_path, fresh_gui, tmp_path / "fresh-backups", "apply")

    assert result.returncode != 0
    assert "already patched" in result.stderr
    assert not (tmp_path / "fresh-backups" / "HomePage.qml").exists()


def test_qml_media_user_label_apply_installs_call_forwarding_label(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "media-user-label-apply")

    assert status["state"] == "original"
    assert status["patched"] is False
    assert status["core_state"] == "original"
    assert status["core_patched"] is False
    assert status["media_user_label_state"] == "patched"
    assert status["media_user_label_patched"] is True
    _assert_media_user_label_gui_patch(gui_dir)


def test_qml_core_apply_installs_media_and_ringer_hooks(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")

    assert status["state"] == "original"
    assert status["patched"] is False
    assert status["core_state"] == "patched"
    assert status["core_patched"] is True
    assert status["changed_files"] == 3
    assert (gui_dir / "C300XRingerControl.qml").read_bytes() == (
        SOURCE_DIR / "C300XRingerControl.qml"
    ).read_bytes()
    assert (gui_dir / "js/c300x_ringer.js").read_bytes() == (SOURCE_DIR / "js/c300x_ringer.js").read_bytes()
    assert (gui_dir / "MainApp.qml").read_text() == ORIGINAL_MAIN_APP
    assert (gui_dir / "HomePage.qml").read_text() == ORIGINAL_HOME_PAGE
    assert (gui_dir / "MemoPage.qml").read_text() == ORIGINAL_MEMO_PAGE
    assert "c300xNotifyMediaClosed()" in (gui_dir / "EventManager.qml").read_text()
    assert not (gui_dir / "Alarm.qml").exists()


@pytest.mark.parametrize(("apply", "restore"), [("core-apply", "core-restore"), ("apply", "restore-all")])
def test_core_port_change_reapply_and_restore(tmp_path: Path, apply: str, restore: str) -> None:
    gui, backup = tmp_path / "gui", tmp_path / "backups"
    gui.mkdir()
    _write_original_gui(gui)
    def run(action: str, port: int):
        return _run_qml_patch(tmp_path, gui, backup, action,
                              env_overrides={"C300X_QML_UI_PORT": str(port)})

    for port in (18090, 18091):
        assert run(apply, port)["core_patched"] is True
        _assert_media_hook_listener((gui / "EventManager.qml").read_text(), port)
        assert run(apply, port)["changed_files"] == 0
        assert run("status", port + 1)["core_state"] == "partial"
        assert (backup / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER
    assert run(restore, 18091)["core_state"] == "original"
    assert (gui / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER
    assert not (gui / "C300XRingerControl.qml").exists()


def test_full_apply_repairs_mixed_feature_and_core_ports(tmp_path: Path) -> None:
    gui, backup = tmp_path / "gui", tmp_path / "backups"
    gui.mkdir()
    _write_original_gui(gui)

    def run(action: str, port: int):
        return _run_qml_patch(tmp_path, gui, backup, action,
                              env_overrides={"C300X_QML_UI_PORT": str(port)})

    assert run("apply", 1809)["patched"] is True
    run("core-apply", 18090)
    mixed = run("status", 18090)
    assert mixed["core_patched"] is True
    assert mixed["state"] == "partial" and mixed["patched"] is None

    repaired = run("apply", 18090)
    assert repaired["changed_files"] == 1
    assert repaired["patched"] is True and repaired["core_patched"] is True
    assert 'property string uiBaseUrl: "http://127.0.0.1:18090"' in (gui / "MainApp.qml").read_text()
    _assert_media_hook_listener((gui / "EventManager.qml").read_text(), 18090)
    assert run("status", 1809)["state"] == "partial"
    assert run("apply", 18090)["changed_files"] == 0


def test_qml_core_status_detects_missing_call_end_hook(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")
    event_manager = (gui_dir / "EventManager.qml").read_text()
    (gui_dir / "EventManager.qml").write_text(
        event_manager.replace("            c300xNotifyMediaClosed()\n", "", 1)
    )

    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")

    assert status["core_state"] == "partial"
    assert status["core_patched"] is None


def test_qml_core_upgrade_corrects_legacy_media_port(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")
    event_manager = gui_dir / "EventManager.qml"
    event_manager.write_text(event_manager.read_text().replace(
        'c300xRinger.uiBaseUrl + "/ui/media-closed"',
        '"http://127.0.0.1:8092/ui/media-closed"',
    ))

    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["core_state"] == "partial"
    upgraded = _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")
    assert upgraded["core_patched"] is True
    assert upgraded["changed_files"] == 1
    _assert_media_hook_listener(event_manager.read_text())
    assert (backup_dir / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")["changed_files"] == 0
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-restore")
    assert event_manager.read_text() == ORIGINAL_EVENT_MANAGER


@pytest.mark.parametrize("filename", ["C300XEnergy.qml", "C300XEnergyConsumers.qml", "C300XChecks.qml", "C300XOptionalPages.qml", "C300XSituations.qml"])
def test_qml_patch_installs_and_removes_the_energy_page_file(tmp_path: Path, filename: str) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")["state"] == "patched"
    assert (gui_dir / filename).read_bytes() == (SOURCE_DIR / filename).read_bytes()

    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "restore-all")["state"] == "original"
    assert not (gui_dir / filename).exists()


@pytest.mark.parametrize("filename", ["C300XEnergy.qml", "C300XEnergyConsumers.qml", "C300XChecks.qml", "C300XOptionalPages.qml", "C300XSituations.qml"])
def test_a_display_without_the_energy_page_file_is_not_fully_patched(tmp_path: Path, filename: str) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")["state"] == "patched"

    (gui_dir / filename).unlink()

    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["state"] != "patched"
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")["state"] == "patched"
    assert (gui_dir / filename).exists()


@pytest.mark.parametrize("filename", ["C300XEnergy.qml", "C300XEnergyConsumers.qml", "C300XChecks.qml", "C300XOptionalPages.qml", "C300XSituations.qml"])
def test_a_leftover_energy_page_file_counts_as_a_partial_patch(tmp_path: Path, filename: str) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    (gui_dir / filename).write_text("import QtQuick 1.1\nItem {}\n")

    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["state"] != "original"


def test_the_energy_page_file_is_loaded_only_for_an_energy_page() -> None:
    page = (SOURCE_DIR / "HomeAssistant.qml").read_text()
    script = (SOURCE_DIR / "js/c300x_ha.js").read_text()
    energy = (SOURCE_DIR / "C300XEnergy.qml").read_text()
    optional = (SOURCE_DIR / "C300XOptionalPages.qml").read_text()

    assert 'source: root.energyVisible ? "C300XEnergy.qml" : ""' in optional
    assert "energyVisible: page.energyVisible" in page
    assert "property bool energyVisible: false" in page
    assert "pageItem.energyVisible = energy !== null" in script
    assert "flowVisible" not in page and "flowVisible" not in script
    assert energy.isascii()
    assert "Canvas" not in energy and "Timer" not in energy


def test_qml_restore_all_removes_feature_core_and_media_user_label_patches(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "media-user-label-apply")
    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "restore-all")

    assert status["state"] == "original"
    assert status["patched"] is False
    assert status["core_state"] == "original"
    assert status["core_patched"] is False
    assert status["media_user_label_state"] == "original"
    assert status["media_user_label_patched"] is False
    assert (gui_dir / "MainApp.qml").read_text() == ORIGINAL_MAIN_APP
    assert (gui_dir / "HomePage.qml").read_text() == ORIGINAL_HOME_PAGE
    assert (gui_dir / "MemoPage.qml").read_text() == ORIGINAL_MEMO_PAGE
    assert (gui_dir / "Components/Settings/CallBlockPopup.qml").read_text() == ORIGINAL_CALL_BLOCK_POPUP
    assert (gui_dir / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER


def test_qml_core_upgrade_adds_ringer_hook_without_replacing_original_backup(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")
    event_manager = gui_dir / "EventManager.qml"
    event_manager.write_text(event_manager.read_text().replace(
        '    C300XRingerControl { id: c300xRinger; uiBaseUrl: "http://127.0.0.1:8090" }\n', "",
    ))
    (gui_dir / "C300XRingerControl.qml").unlink()
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["core_state"] == "partial"
    upgraded = _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")
    assert upgraded["core_patched"] is True
    assert upgraded["changed_files"] == 2
    assert event_manager.read_text().count("C300XRingerControl {") == 1
    _assert_media_hook_listener(event_manager.read_text())
    assert (backup_dir / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")["changed_files"] == 0


def test_qml_restore_all_handles_core_only_patch(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    _run_qml_patch(tmp_path, gui_dir, backup_dir, "core-apply")
    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "restore-all")

    assert status["state"] == "original"
    assert status["core_state"] == "original"
    assert status["changed_files"] == 3
    assert not (gui_dir / "C300XRingerControl.qml").exists()
    assert not (gui_dir / "js").exists()
    assert not (backup_dir / "MainApp.qml").exists()
    assert (gui_dir / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER


def test_missing_ringer_helper_marks_core_partial_and_reapply_repairs_it(tmp_path: Path) -> None:
    gui = tmp_path / "gui"
    gui.mkdir()
    backup = tmp_path / "backups"
    _write_original_gui(gui)
    _run_qml_patch(tmp_path, gui, backup, "core-apply")
    helper = gui / "js/c300x_ringer.js"
    helper.unlink()
    assert _run_qml_patch(tmp_path, gui, backup, "status")["core_state"] == "partial"
    repaired = _run_qml_patch(tmp_path, gui, backup, "core-apply")
    assert repaired["core_state"] == "patched"
    assert repaired["changed_files"] == 1
    assert helper.read_bytes() == (SOURCE_DIR / "js/c300x_ringer.js").read_bytes()
    assert (backup / "EventManager.qml").read_text() == ORIGINAL_EVENT_MANAGER


def test_qml_patch_generated_output_hashes_are_stable(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")

    assert status["state"] == "patched"
    assert set(PATCH_OUTPUT_SHA256) == set(SOURCE_INSTALLED_FILES) | {
        "MainApp.qml", "HomePage.qml", "MemoPage.qml", "EventManager.qml",
        "Components/Settings/GeneralsChoice.qml", "Settings.qml",
    }
    assert {
        relative_path: _sha256(gui_dir / relative_path)
        for relative_path in PATCH_OUTPUT_SHA256
    } == PATCH_OUTPUT_SHA256


@pytest.mark.parametrize("hook", ["onIncomingCall", "onRingtoneStarted", "onPressed"])
def test_unknown_alert_hooks_leave_active_gui_unchanged(tmp_path: Path, hook: str) -> None:
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    events = gui / "EventManager.qml"
    events.write_text(events.read_text().replace(hook + ": {", hook + ":{", 1))
    before = {file.relative_to(gui): file.read_bytes() for file in gui.rglob("*") if file.is_file()}
    result = _run_qml_patch_raw(tmp_path, gui, tmp_path / "backups", "apply")
    assert result.returncode != 0
    assert "Unsupported EventManager alert takeover hooks" in result.stderr
    assert {file.relative_to(gui): file.read_bytes() for file in gui.rglob("*") if file.is_file()} == before


def test_upgrade_removes_retired_distribution_from_active_gui(tmp_path: Path) -> None:
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    retired = gui / "C300XEnergyDistribution.qml"
    retired.write_text("Item {}\n")
    backup = tmp_path / "backups"
    assert _run_qml_patch(tmp_path, gui, backup, "apply")["state"] == "patched"
    assert not retired.exists()
    assert (gui / "C300XEnergyConsumers.qml").is_file()
    assert _run_qml_patch(tmp_path, gui, backup, "apply")["changed_files"] == 0


def test_shared_qml_scripts_do_not_create_qml_objects() -> None:
    # Qt 4 segfaults in createQmlObject from a .pragma library context.
    for script in (ROOT / "device_qml/js").glob("*.js"):
        source = script.read_text(encoding="utf-8")
        if ".pragma library" in source:
            assert "Qt.createQmlObject" not in source, script.name


def test_qml_patch_upgrades_home_page_retry_timer(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")
    home_page = gui_dir / "HomePage.qml"
    home_page.write_text(
        home_page.read_text().replace(
            "    property alias eventRetryTimer: memoRetryTimer\n", ""
        )
    )
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")["state"] == "partial"
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")["state"] == "patched"
    assert home_page.read_text().count("id: memoRetryTimer") == 1
    assert "onTriggered: HAConfig.retryEventWatch()" in home_page.read_text()
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")["changed_files"] == 0


def test_home_assistant_qml_keeps_empty_state_label_blank() -> None:
    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    dashboard_js = (ROOT / "device_qml" / "js/c300x_ha.js").read_text(
        encoding="utf-8"
    )
    item_detail_body = home_assistant_qml[
        home_assistant_qml.index("function itemDetail") :
        home_assistant_qml.index("function itemColor")
    ]
    dashboard_items_body = dashboard_js[
        dashboard_js.index("function dashboardItems") :
        dashboard_js.index("function dashboardSliders")
    ]
    dashboard_choices_body = dashboard_js[
        dashboard_js.index("function dashboardChoices") :
        dashboard_js.index("function dashboardImages")
    ]

    assert 'item.hasOwnProperty("state_label")' in item_detail_body
    assert item_detail_body.index('item.hasOwnProperty("state_label")') < (
        item_detail_body.index('uiText("execute")')
    )
    assert 'source[i].hasOwnProperty("state_label")' in dashboard_items_body
    assert 'source[i].state_label || source[i].label || ""' not in dashboard_items_body
    assert '"options": dashboardChoiceOptions(source[i].options)' in dashboard_choices_body


def test_home_assistant_buttons_keep_static_press_feedback() -> None:
    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    button_component_body = home_assistant_qml[
        home_assistant_qml.index("id: mixedButtonTileComponent") :
        home_assistant_qml.index("id: mixedSliderTileComponent")
    ]

    assert "source: tileMouse.pressed" in button_component_body
    assert "Behavior on" not in button_component_body
    assert "NumberAnimation" not in button_component_body


def test_home_assistant_qml_renders_select_entities_as_choices() -> None:
    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    dashboard_js = (ROOT / "device_qml" / "js/c300x_ha.js").read_text(
        encoding="utf-8"
    )

    assert "id: mixedChoiceTileComponent" in home_assistant_qml
    assert "id: choiceGrid" not in home_assistant_qml
    assert "Api.dashboardChoiceAction" in home_assistant_qml
    assert "Api.dashboardChoiceOptionLabel(modelData)" in home_assistant_qml
    assert "Api.dashboardChoiceOptionValue(modelData)" in home_assistant_qml
    assert 'assignDashboardValue(pageItem, "items", dashboardWeatherPlaced(dashboardMixedItems(pageData.items), pageData.weather))' in dashboard_js
    assert "function dashboardChoiceOptions" in dashboard_js
    assert "+ encodeURIComponent(item.entity_id)" in dashboard_js
    assert 'dashboardControl(item, {command: ""}, option, statusItem, pageItem)' in dashboard_js
    assert '"&option=" + encodeURIComponent(value)' in dashboard_js
    assert 'item.entity_id + ":select:" + option' not in dashboard_js


def test_home_assistant_mixed_dashboard_preserves_image_kind() -> None:
    dashboard_js = (ROOT / "device_qml" / "js/c300x_ha.js").read_text(
        encoding="utf-8"
    )
    dashboard_mixed_body = dashboard_js[
        dashboard_js.index("function dashboardMixedItems") :
        dashboard_js.index("function dashboardSliders")
    ]
    dashboard_images_body = dashboard_js[
        dashboard_js.index("function dashboardImages") :
        dashboard_js.index("function imageSource")
    ]

    assert 'kind === "image"' in dashboard_mixed_body
    assert '"kind": "image"' in dashboard_images_body


def test_home_assistant_mixed_dashboard_uses_two_columns_for_standard_tiles() -> None:
    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    mixed_items_body = home_assistant_qml[
        home_assistant_qml.rindex("Flow {", 0, home_assistant_qml.index("id: itemColumn")) :
        home_assistant_qml.index('text: items.length === 0')
    ]

    assert "Flow {" in mixed_items_body
    assert "property int tileWidth: (width - spacing) / 2" in mixed_items_body
    # An entity can match several keys at once: dashboard.py gives number and
    # select entities controls as well as a slider/choice kind. Width, height and
    # the Loader must therefore agree on which key wins, or a tile gets the size
    # of one component and the content of another.
    delegate = mixed_items_body[mixed_items_body.index("id: mixedTile") :]

    def _expression(prefix: str) -> str:
        return delegate.split(prefix)[1].split("\n")[0]

    def _order(expression: str) -> list[str]:
        keys = ("isSensor", "hasControls", "isImage", "isChoice", "isSlider")
        return sorted((key for key in keys if key in expression), key=expression.index)

    width_expression = _expression("width: ")
    assert "itemColumn.tileWidth" in width_expression
    for expression in (width_expression, _expression("height: "), _expression("sourceComponent: ")):
        assert _order(expression)[:2] == ["isSensor", "hasControls"], expression
    assert "Loader {" in mixed_items_body
    assert "sourceComponent:" in mixed_items_body
    assert "visible: mixedTile.is" not in mixed_items_body
    assert "visible: !mixedTile.is" not in mixed_items_body


def test_home_assistant_control_tiles_open_from_the_tile_with_a_single_switch() -> None:
    """Control tiles must not need a separate arrow button to open their detail.

    The tile background carries the open gesture, exactly like a sensor tile, and
    the only control on the half-height tile is the on/off switch. Tiles that
    carry their own buttons are the separate full-height component, so this
    one stays as small as it is.
    """

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    overview = home_assistant_qml[
        home_assistant_qml.index("id: controlOverview") :
        home_assistant_qml.index("id: sensorOverview")
    ]

    assert "BeepingMouseArea {" in overview
    assert "onClicked: openDetails(tileItem)" in overview
    assert "anchors.fill: parent" in overview
    # The chevron stays as the "has a submenu" marker, like the sensor tile, but
    # it is a plain label now: the tile itself carries the open gesture and there
    # is no separate arrow button and no quick-control repeater.
    assert overview.count("\\u203a") == 1
    assert "BasicButton {" in overview
    assert "Repeater {" not in overview
    assert overview.count("BeepingMouseArea {") == 1
    # Exactly one toggle, drawn as the shared firmware switch widget.
    assert overview.count("onTouched:") == 1
    assert "style: CheckableButtonStyle {" in overview
    assert 'dashboardControlByCommand(tileItem, "toggle")' in overview
    assert "images/onoff_button.svg" not in overview


def test_home_assistant_tile_size_is_configurable_per_entity() -> None:
    """Width and height come from the entity's settings, defaulting to its type.

    Nothing here can execute QtQuick, so the contract is checked on the source:
    an unconfigured tile must keep the exact size it had before the setting
    existed, and each size must load the component that was laid out for it.
    """

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    delegate = home_assistant_qml[home_assistant_qml.index("id: mixedTile") :]

    assert 'property string sizeW: tileItem.tile_width || ""' in delegate
    assert 'property string sizeH: tileItem.tile_height || ""' in delegate
    # Automatic height: sensors stay tall, everything else stays short.
    assert 'property bool tall: sizeH === "full" || (sizeH === "" && isSensor)' in delegate
    width = delegate.split("width: ")[1].split("\n")[0]
    height = delegate.split("height: ")[1].split("\n")[0]
    source = delegate.split("sourceComponent: ")[1].split("\n")[0]
    assert width.startswith(
        'isNavigation ? itemColumn.width : isSensor || hasControls ? (sizeW === "full" ? itemColumn.width : itemColumn.tileWidth)'
    )
    assert 'isNavigation ? Math.ceil(Math.max(0, pageCount - 1) / 2) * 62 - 10' in height
    assert 'isSensor || hasControls ? (tall ? 94 : 64)' in height
    # Plain switch, button and entity tiles keep 58/64 px unless configured.
    assert height.endswith('(tall ? 94 : (sizeH === "half" || isSlider || isButton ? 64 : 58)))))')
    assert "mixedTile.isSensor ? (mixedTile.tall ? sensorOverview : compactSensorOverview)" in source
    assert "mixedTile.hasControls ? (mixedTile.tall ? tallControlOverview : controlOverview)" in source


def test_home_assistant_full_height_control_tile_carries_its_buttons() -> None:
    """The full-height tile adds the entity's buttons without losing the submenu."""

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    tall = home_assistant_qml[
        home_assistant_qml.index("id: tallControlOverview") :
        home_assistant_qml.index("id: notificationDetails")
    ]
    compact = home_assistant_qml[
        home_assistant_qml.index("id: compactSensorOverview") :
        home_assistant_qml.index("id: tallControlOverview")
    ]

    # The background still opens the submenu and is declared before the
    # buttons, so they sit above it and take their own touches.
    assert tall.index("onClicked: openDetails(tallTile.tileItem)") < tall.index("Repeater {")
    assert "property variant quickButtons: Api.dashboardQuickControls(tileItem)" in tall
    assert "model: tallTile.quickButtons.length" in tall
    assert "property variant quick: tallTile.quickButtons[index] || ({})" in tall
    assert "onClicked: if (usable) quickAction(tallTile.tileItem, quick)" in tall
    # Buttons obey the same gate as the switch and are dimmed while it is
    # closed or their step has nothing to start from. Only the latter lets the
    # touch through to the background and its submenu: a quick second press
    # while a command is in flight is taken and ignored, not turned into a
    # submenu. They show a registered touch.
    assert tall.count("enabled: tallTile.controlsEnabled") == 1
    assert "property bool usable: tallTile.controlsEnabled && quickUsable(quick, control)" in tall
    assert "opacity: usable ? 1 : 0.45" in tall
    assert "enabled: quickUsable(quick, control)" in tall
    assert "enabled: usable" not in tall
    assert "quickMouse.pressed ?" in tall
    # The reading stays a reading: feedback reaches it as colour only.
    assert "text: itemDetail(tallTile.tileItem) + trsl.empty" in tall
    assert "color: readingColor(tallTile.tileItem)" in tall
    assert "feedbackText(" not in tall
    assert tall.count("onTouched:") == 1
    assert tall.count("\\u203a") == 1

    assert "onClicked: openDetails(tileItem)" in compact
    assert "text: itemDetail(tileItem)" in compact
    assert "color: detailColor(tileItem)" in compact


def test_home_assistant_weather_card_is_an_ordered_tile() -> None:
    """The weather card sorts with the tiles instead of sitting above them."""

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    flow = home_assistant_qml[home_assistant_qml.index("id: itemColumn") :]
    column_head = home_assistant_qml[
        home_assistant_qml.index("id: contentColumn") : home_assistant_qml.index("id: itemColumn")
    ]
    delegate = flow[flow.index("id: mixedTile") :]

    # Exactly one card, and it lives in the flow as a component.
    assert home_assistant_qml.count("id: weatherCard") == 1
    assert "id: weatherCard" not in column_head
    assert flow.index("id: weatherTileComponent") < flow.index("id: weatherCard")
    assert flow.index("id: weatherCard") < flow.index("id: mixedImageTileComponent")
    assert 'property bool isWeather: tileItem.kind === "weather"' in delegate
    assert "isWeather ? 166" in delegate.split("height: ")[1].split("\n")[0]
    assert "mixedTile.isWeather ? weatherTileComponent" in delegate
    # A read-only card must not dim while a command is pending.
    assert "mixedTile.isSensor || mixedTile.isWeather || (dashboardOnline" in delegate


def test_home_assistant_page_name_is_the_header() -> None:
    """A named page shows its name in the header instead of Home Assistant."""

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    header = next(
        line for line in home_assistant_qml.splitlines() if line.strip().startswith("headerLabel:")
    )
    assert 'pageTitle.length > 0 ? pageTitle : uiText("home_assistant")' in header
    # Notifications and an open entity keep their own header.
    assert header.index("notificationsOpen") < header.index("selectedItem") < header.index("pageTitle")
    # The name is not repeated above the tiles.
    column_head = home_assistant_qml[
        home_assistant_qml.index("id: contentColumn") : home_assistant_qml.index("id: itemColumn")
    ]
    assert "pageTitle" not in column_head


def test_home_assistant_status_sits_in_the_header() -> None:
    """The status text is in the header bar and costs the tiles no height.

    It used to be the last row of the page column: 22 px plus the column
    spacing. Under the pager row of a dashboard with several pages that left
    the tiles 274 px, and four rows of half-height tiles need 286.
    """

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    status = home_assistant_qml[home_assistant_qml.index("id: status\n") :]
    status = status[: status.index("}")]
    assert "anchors.verticalCenter: header.verticalCenter" in status
    assert "anchors.right: parent.right" in status
    assert "elide: Text.ElideRight" in status
    # The detail and notification views show their own status at the bottom.
    assert "visible: !detailOpen && !notificationsOpen" in status

    page_column = home_assistant_qml[
        home_assistant_qml.index("id: notificationBanner") : home_assistant_qml.index("id: status\n")
    ]
    assert "status.height" not in page_column
    scroll_height = next(
        line.strip() for line in page_column.splitlines()
        if line.strip().startswith("height: parent.height - ")
    )
    assert scroll_height == (
        "height: parent.height"
        " - (notificationBanner.height > 0 ? notificationBanner.height + 9 : 0)"
        " - (badgeGrid.height > 0 ? badgeGrid.height + 9 : 0)"
        " - (pagerRow.height > 0 ? pagerRow.height + 9 : 0)"
    )
    # None of this reads a "visible": an item inside a hidden page reads as not
    # visible, so the page area changed its height whenever the notification
    # list or the More list covered it.
    # The firmware page is 480 px high under a 78 px header bar. With the 18 px
    # margins, the 38 px pager row and the 9 px column spacing the tiles keep
    # 319 px; four rows of half-height tiles, 64 px high and 10 px apart, fit.
    # The favourites bar, 56 px high at the bottom edge, takes the place of the
    # pager row and its margin: 56 + 9 is the same 65 px as 18 + 38 + 9.
    assert "anchors.topMargin: 18" in home_assistant_qml
    assert "anchors.bottomMargin: tabNavigation && pageCount > 1 ? 65 : 18" in home_assistant_qml
    assert "height: pageCount > 1 && !tabNavigation ? 38 : 0" in home_assistant_qml
    assert "spacing: 9" in home_assistant_qml
    assert "(tall ? 94 : 64)" in home_assistant_qml
    assert 480 - 78 - 18 - 18 - (38 + 9) >= 4 * 64 + 3 * 10

    # A long page name stays clear of the status and of the back button.
    assert "headerLabel: headerTitle(" in home_assistant_qml
    assert 'return text.length > 28 ? text.substring(0, 25) + "..." : text' in home_assistant_qml


def test_home_assistant_toggles_use_the_firmware_switch_widget() -> None:
    """Every on/off toggle must look like the firmware switch.

    The tile overview and the detail summary show the same entity, so they must
    not disagree on what a toggle looks like. The old icon-on-a-list-button
    artwork is retired everywhere.
    """

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    summary_toggle = home_assistant_qml[
        home_assistant_qml.index("id: summaryToggle") :
        home_assistant_qml.index("id: summaryToggle") + 1600
    ]

    assert "images/onoff_button.svg" not in home_assistant_qml
    assert "style: CheckableButtonStyle {" in summary_toggle
    assert 'dashboardControlByCommand(selectedItem, "toggle")' in summary_toggle
    # The switch renders its own state, so the green state bar is redundant.
    assert 'color: "#58d68d"' not in summary_toggle

    # Every switch declares the style inline, because the firmware never assigns
    # a named Component to a style property and CheckableButtonStyle resolves
    # `control` through the Loader inside BasicButton - untestable off-device.
    # The four blocks (switch tile, half- and full-height control tile, detail
    # summary) must stay byte-identical so they cannot drift apart.
    blocks = []
    for match in re.finditer(
        r"( *)style: CheckableButtonStyle \{\n(.*?)\n\1\}", home_assistant_qml, re.DOTALL
    ):
        blocks.append(dedent(match.group(2)))
    assert len(blocks) == 4, len(blocks)
    assert len(set(blocks)) == 1, blocks
    assert "images/ringtones/switch-bg_btn.svg" in blocks[0]


def test_home_assistant_buttons_show_that_a_touch_registered() -> None:
    """Every real button must swap artwork while pressed.

    The device has no haptic feedback, so a button whose image stays put during
    a touch reads as "not registered" and invites double taps. Sites where the
    same artwork means "selected" keep their selected/unselected pair instead.
    """

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    home_assistant_qml += (ROOT / "device_qml" / "C300XDetailControl.qml").read_text(
        encoding="utf-8"
    )

    assert home_assistant_qml.count('source: "images/settings/list_btn.svg"') == 0
    assert home_assistant_qml.count("images/settings/list_btn_p.svg") >= 6
    assert (
        home_assistant_qml.count(
            '? "images/settings/list_btn.svg" : "images/settings/act_btn.svg"'
        )
        >= 3
    )
    for mouse_id in (
        "notificationActionMouse",
        "coverControlMouse",
        "actionMouse",
        "controlButtonMouse",
        "adjustMouse",
        "notificationBannerMouse",
        "optionMouse",
        "presetMouse",
    ):
        assert f"id: {mouse_id}" in home_assistant_qml
        assert f"{mouse_id}.pressed ?" in home_assistant_qml


def test_the_media_player_page_has_one_row_of_action_buttons() -> None:
    """Previous, play/pause and next sit side by side, centred, above the rest.

    They used to be three full-width bars with a small glyph at the top left.
    """

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )

    assert "Api.dashboardActionControls(selectedItem)" in home_assistant_qml
    assert (
        "property variant detailControls: Api.dashboardListControls("
        in home_assistant_qml
    )
    # A button or switch row centres its label on the row.
    detail_control = (ROOT / "device_qml" / "C300XDetailControl.qml").read_text(encoding="utf-8")
    assert 'verticalAlignment: control.kind === "button" || control.kind === "boolean"' in detail_control
    assert home_assistant_qml.isascii()


def test_home_assistant_reads_each_piece_of_state_once() -> None:
    """Hot paths must not re-read variant properties or recompute feedback.

    Reading a QML variant property converts the stored value back into
    JavaScript, so indexing one inside a loop converts it once per iteration.
    feedbackText() walks the feedback list, so a tile that asks for it twice -
    once for its text, once for its colour - walks it twice per refresh.
    """

    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )
    feedback_key = home_assistant_qml[
        home_assistant_qml.index("function feedbackKey") :
        home_assistant_qml.index("function feedbackText")
    ]
    refresh_selected = home_assistant_qml[
        home_assistant_qml.index("function refreshSelectedItem") :
        home_assistant_qml.index("function startWatch")
    ]

    assert "controlFeedback[i]" not in feedback_key
    assert "controlFeedback.length" not in feedback_key
    assert "items[i]" not in refresh_selected
    assert "items.length" not in refresh_selected

    button_tile = home_assistant_qml[
        home_assistant_qml.index("id: mixedButtonTileComponent") :
        home_assistant_qml.index("id: mixedSliderTileComponent")
    ]
    assert button_tile.count("feedbackText(tileItem)") == 1
    assert "property string feedback: feedbackText(tileItem)" in button_tile
    assert "text: (feedback || itemDetail(tileItem))" in button_tile
    assert "color: feedback ?" in button_tile

    # A control tile shows the entity reading, which command feedback must never
    # replace: controlFeedback entries are never cleared, so a single toggle
    # would pin the tile to "state confirmed", and going offline would hide the
    # retained last-known value. Transient feedback reaches it as colour only.
    control_tile = home_assistant_qml[
        home_assistant_qml.index("id: controlOverview") :
        home_assistant_qml.index("id: sensorOverview")
    ]
    assert "text: itemDetail(tileItem) + trsl.empty" in control_tile
    assert "color: readingColor(tileItem)" in control_tile
    assert "feedbackText(" not in control_tile
    reading_color = home_assistant_qml[
        home_assistant_qml.index("function readingColor") :
        home_assistant_qml.index("function feedbackColor")
    ]
    assert '=== "state_confirmed"' not in reading_color
    assert '=== "sending"' in reading_color
    assert '=== "action_error"' in reading_color


def test_display_bridge_js_connection_cleanup_does_not_keep_stale_longpolls() -> None:
    script = (ROOT / "device_qml" / "js/c300x_ha.js").read_text(encoding="utf-8")
    cleanup_body = script[script.index("function cleanupConnections") :]
    assert "longPoll === true && " in cleanup_body
    assert "connections" in cleanup_body
    assert "eventRequest" in cleanup_body
    assert "eventWatching === true" in cleanup_body
    # The request a watch starts with is an ordinary short read, not a long poll.
    assert "xhr.longPoll = !sync" in script
    # The memo library has only short reads: every one of them is cleaned up.
    memos = (ROOT / "device_qml" / "js/c300x_memos.js").read_text(encoding="utf-8")
    assert "longPoll" not in memos and "eventRequest" not in memos
    assert "removeConnection(xhr)" in memos[memos.index("function getJson") :]


def test_home_page_message_watch_stops_on_hide(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)

    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply")
    assert status["state"] == "patched"

    home_page = (gui_dir / "HomePage.qml").read_text(encoding="utf-8")
    start_body = home_page[
        home_page.index("function startMessageNotificationWatch") :
        home_page.index("function stopMessageNotificationWatch")
    ]

    # Shown and the screen on: the vendor's screen-state signal ends the watch too.
    assert "    property bool watching: visible && !screenOff\n    onWatchingChanged: {" in home_page
    assert (
        "    Connections {\n        target: global.screenState\n"
        "        onStateChangedInt: page.screenOff = new_state === ScreenState.ScreenOff\n    }"
    ) in home_page
    assert (
        "if (watching) {\n            page.startMessageNotificationWatch()\n"
        "            page.refreshDisplayBridgeButtons()\n        } else {"
    ) in home_page
    assert "stopMessageNotificationWatch()" in home_page
    # Starting twice keeps the running watch: no stop before the start.
    assert start_body.count("HAConfig.startEventWatch(handleMessageNotificationEvent, page,") == 1
    assert "stopMessageNotificationWatch()" not in start_body


def test_alarm_quick_action_keeps_label_and_confirmed_state_separate() -> None:
    alarm_qml = (ROOT / "device_qml" / "Alarm.qml").read_text(encoding="utf-8")
    detail_body = alarm_qml[
        alarm_qml.index("function alarmPageItemDetail") :
        alarm_qml.index("function alarmPageItemColor")
    ]
    quick_tile_body = alarm_qml[
        alarm_qml.index("id: stairMouse") - 1400 :
        alarm_qml.index("id: stairMouse")
    ]

    assert 'alarmPageItem.state_label || ""' in detail_body
    assert "font.pixelSize: alarmPageItemName().length > 18 ? 17 : 20" in quick_tile_body
    assert "anchors.topMargin: alarmPageItemDetail().length > 0 ? 5 : 13" in quick_tile_body
    assert "textFormat: Text.PlainText" in quick_tile_body
    # QtQuick 1.1 cannot store JS null in a variant property, so this gate
    # must stay on truthiness. See tests/test_qml_variant_null_contract.py.
    assert "visible: alarmPageItem ? true : false" in alarm_qml


def test_alarm_quick_action_does_not_refresh_home_assistant_dashboard() -> None:
    alarm_qml = (ROOT / "device_qml" / "Alarm.qml").read_text(encoding="utf-8")
    dashboard_js = (ROOT / "device_qml" / "js/c300x_ha.js").read_text(
        encoding="utf-8"
    )

    assert "Api.dashboardAction(alarmPageItem, status, page, false)" in alarm_qml
    assert "function dashboardAction(item, statusItem, pageItem, refreshDashboard)" in dashboard_js
    assert "if (refreshDashboard !== false)" in dashboard_js


def test_qml_i18n_catalogs_have_identical_key_sets() -> None:
    i18n_source = (SOURCE_DIR / "js/c300x_i18n.js").read_text(encoding="utf-8")

    text_keys = _js_object_keys(i18n_source, "EN")
    assert _js_object_keys(i18n_source, "DE") == text_keys
    assert _js_object_keys(i18n_source, "IT") == text_keys
    assert _js_object_keys(i18n_source, "FR") == text_keys

    weather_keys = _js_object_keys(i18n_source, "WEATHER_EN")
    assert _js_object_keys(i18n_source, "WEATHER_DE") == weather_keys
    assert _js_object_keys(i18n_source, "WEATHER_IT") == weather_keys
    assert _js_object_keys(i18n_source, "WEATHER_FR") == weather_keys


def test_qml_patch_apply_reports_reload_failure_without_patched_state(
    tmp_path: Path,
) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    before = {p.relative_to(gui_dir): p.read_bytes() for p in gui_dir.rglob("*") if p.is_file()}

    result = _run_qml_patch_raw(
        tmp_path,
        gui_dir,
        backup_dir,
        "apply",
        env_overrides={
            "C300X_QML_RELOAD_GUI": "1",
            "C300X_QML_GUI_RELOAD_DELAY_SECONDS": "0",
            "C300X_QML_GUI_WRAPPER": str(tmp_path / "missing-gui-wrapper"),
        },
    )

    result.check_returncode()
    status = json.loads(result.stdout)
    assert status["state"] == "reload_failed"
    assert status["patched"] is None
    assert {p.relative_to(gui_dir): p.read_bytes() for p in gui_dir.rglob("*") if p.is_file()} == before
    assert not list(gui_dir.glob(".c300x-qml-transaction.*"))


def test_qml_patch_starts_the_gui_outside_its_own_process_group(tmp_path: Path) -> None:
    """The restarted GUI must outlive a patch job that is killed for its time limit.

    The agent runs the script in a process group of its own and kills that
    group when the limit passes. A GUI started inside the group would be
    killed with it, right after it was restarted.
    """

    gui_dir = tmp_path / "gui"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    seen = tmp_path / "wrapper-session"
    wrapper = tmp_path / "gui-wrapper"
    wrapper.write_text(f'echo "$$ $(ps -o sid= -p $$)" > "{seen}"\n')

    result = _run_qml_patch_raw(
        tmp_path, gui_dir, tmp_path / "backups", "apply",
        env_overrides={
            "C300X_QML_RELOAD_GUI": "1",
            "C300X_QML_GUI_RELOAD_DELAY_SECONDS": "1",
            "C300X_QML_GUI_WRAPPER": str(wrapper),
        },
    )

    result.check_returncode()
    pid, session = seen.read_text().split()
    assert session == pid


@pytest.mark.parametrize("filename", ["C300XEnergy.qml", "C300XEnergyConsumers.qml"])
def test_qml_patch_names_a_missing_display_file_and_leaves_no_staging(tmp_path: Path, filename: str) -> None:
    gui_dir = tmp_path / "gui"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    source_dir = tmp_path / "source"
    _copy_source_tree(source_dir)
    (source_dir / filename).unlink()
    staging = tmp_path / "staging"

    result = _run_qml_patch_raw(
        tmp_path, gui_dir, tmp_path / "backups", "apply", source_dir=source_dir,
        env_overrides={"C300X_QML_STAGING_DIR": str(staging)},
    )

    assert result.returncode != 0
    assert filename in result.stderr
    assert not staging.exists()
    assert not (gui_dir / "HomeAssistant.qml").exists()


def test_qml_patch_remounts_ro_after_write_action(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    mount_log = tmp_path / "mount.log"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    env = _fake_mount_env(tmp_path, mount_log)

    result = _run_qml_patch_raw(
        tmp_path,
        gui_dir,
        backup_dir,
        "apply",
        no_remount=False,
        env_overrides=env,
    )

    assert result.returncode == 0
    assert mount_log.read_text().splitlines() == [
        "-o remount,rw /",
        "-o remount,ro /",
    ]


def test_qml_patch_does_not_remount_when_reapply_is_identical(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    mount_log = tmp_path / "mount.log"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    env = _fake_mount_env(tmp_path, mount_log)

    first_result = _run_qml_patch_raw(
        tmp_path,
        gui_dir,
        backup_dir,
        "apply",
        no_remount=False,
        env_overrides=env,
    )
    first_result.check_returncode()
    mount_log.write_text("")

    second_status = _run_qml_patch(
        tmp_path,
        gui_dir,
        backup_dir,
        "apply",
        no_remount=False,
        env_overrides=env,
    )

    assert second_status["changed_files"] == 0
    assert mount_log.read_text() == ""


def test_qml_patch_remounts_ro_after_failed_write_action(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    mount_log = tmp_path / "mount.log"
    source_dir = tmp_path / "missing-source"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    env = _fake_mount_env(tmp_path, mount_log)

    result = _run_qml_patch_raw(
        tmp_path,
        gui_dir,
        backup_dir,
        "apply",
        no_remount=False,
        source_dir=source_dir,
        env_overrides=env,
    )

    assert result.returncode != 0
    assert not mount_log.exists()


def test_qml_patch_status_detects_partial_function_patch(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    (gui_dir / "Alarm.qml").write_text("headerLabel: \"Alarmanlage\"\n")

    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "status")

    assert status["state"] == "partial"
    assert status["patched"] is None


def test_qml_patch_refuses_patched_home_page_without_original_backup(
    tmp_path: Path,
) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    (gui_dir / "HomePage.qml").write_text(
        ORIGINAL_HOME_PAGE + "\n            Row { id: homeAssistantButtonRow }\n"
    )

    result = _run_qml_patch_raw(tmp_path, gui_dir, backup_dir, "apply")

    assert result.returncode != 0
    assert "already patched" in result.stderr
    assert not (backup_dir / "HomePage.qml").exists()


def test_qml_patch_preserves_source_files_at_runtime(tmp_path: Path) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    source_dir = tmp_path / "source"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    _copy_source_tree(source_dir)
    (source_dir / "HomePage.qml").write_text("old generated stock copy\n")
    (source_dir / "MemoPage.qml").write_text("old generated stock copy\n")

    status = _run_qml_patch(
        tmp_path,
        gui_dir,
        backup_dir,
        "apply",
        source_dir=source_dir,
    )

    assert status["state"] == "patched"
    assert (source_dir / "HomePage.qml").exists()
    assert (source_dir / "MemoPage.qml").exists()
    _assert_complete_gui_patch(gui_dir, source_dir=source_dir)


def test_qml_patch_restore_refuses_to_delete_stock_files_without_backups(
    tmp_path: Path,
) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    (gui_dir / "Alarm.qml").write_text("generated page\n")

    result = _run_qml_patch_raw(tmp_path, gui_dir, backup_dir, "restore")

    assert result.returncode != 0
    assert "No original backup available for MainApp.qml" in result.stderr
    assert (gui_dir / "MainApp.qml").read_text() == ORIGINAL_MAIN_APP
    assert (gui_dir / "HomePage.qml").read_text() == ORIGINAL_HOME_PAGE
    assert (gui_dir / "MemoPage.qml").read_text() == ORIGINAL_MEMO_PAGE



def test_a_station_whose_model_sources_disagree_gets_no_new_display_patch(tmp_path: Path) -> None:
    """A contradictory declaration leaves the display and backups untouched."""

    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    named = tmp_path / "dbfiles_ws.xml"
    named.write_text("<webserver_type>C300X</webserver_type>\n")
    env = {"C300X_QML_DEVICE_INFO_XML": str(named)}
    # Both sources agree: the patch is written as always.
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "apply", env_overrides=env)["state"] == "patched"
    patched = {path: path.read_bytes() for path in gui_dir.rglob("*") if path.is_file()}
    named.write_text("<webserver_type>C100X</webserver_type>\n")
    for action in ("apply", "core-apply", "media-user-label-apply", "restore-all"):
        result = _run_qml_patch_raw(tmp_path, gui_dir, backup_dir, action, env_overrides=env)
        assert result.returncode == 3, (action, result.stdout, result.stderr)
        assert json.loads(result.stdout) == {"ok": False, "available": False, "state": "unsupported_display"}
        assert {path: path.read_bytes() for path in gui_dir.rglob("*") if path.is_file()} == patched
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "status", env_overrides=env)["state"] == "patched"
    named.write_text("<webserver_type>C300X</webserver_type>\n")
    assert _run_qml_patch(tmp_path, gui_dir, backup_dir, "restore-all", env_overrides=env)["state"] == "original"


def _c100x_profile_env(tmp_path: Path) -> dict[str, str]:
    marker = tmp_path / "BtClass100"
    marker.touch()
    identity = tmp_path / "dbfiles_ws.xml"
    identity.write_text(
        "<root>\n<webserver_type>C100X</webserver_type>\n"
        "<ver_webserver>1.5.8</ver_webserver>\n</root>\n",
        encoding="utf-8",
    )
    return {"C300X_QML_C100X_MARKER": str(marker), "C300X_QML_DEVICE_INFO_XML": str(identity)}


@pytest.mark.parametrize("action", [
    "apply", "core-apply", "media-user-label-apply", "restore", "core-restore",
    "media-user-label-restore", "restore-all", "reload",
])
def test_qml_patch_leaves_a_c100x_display_alone(
    tmp_path: Path, action: str
) -> None:
    gui_dir = tmp_path / "gui"
    backup_dir = tmp_path / "backups"
    gui_dir.mkdir()
    _write_original_gui(gui_dir)
    before = {path: path.read_bytes() for path in gui_dir.rglob("*") if path.is_file()}
    started = tmp_path / "started"
    wrapper = tmp_path / "BtClass_qws"
    wrapper.write_text(f"touch {started}\n")
    env = {**_c100x_profile_env(tmp_path), "C300X_QML_RELOAD_GUI": "1",
           "C300X_QML_GUI_WRAPPER": str(wrapper), "C300X_QML_GUI_RELOAD_DELAY_SECONDS": "0"}

    result = _run_qml_patch_raw(tmp_path, gui_dir, backup_dir, action, env_overrides=env)

    assert result.returncode == 3
    assert json.loads(result.stdout) == {
        "ok": False, "available": False, "state": "unsupported_display",
    }
    assert {path: path.read_bytes() for path in gui_dir.rglob("*") if path.is_file()} == before
    assert not backup_dir.exists()
    assert not started.exists()
    status = _run_qml_patch(tmp_path, gui_dir, backup_dir, "status", env_overrides=env)
    assert status["state"] == "original"


def _run_qml_patch(
    tmp_path: Path,
    gui_dir: Path,
    backup_dir: Path,
    action: str,
    *,
    no_remount: bool = True,
    source_dir: Path = SOURCE_DIR,
    env_overrides: dict[str, str] | None = None,
    extra_args: list[str] | None = None,
) -> dict[str, object]:
    result = _run_qml_patch_raw(
        tmp_path,
        gui_dir,
        backup_dir,
        action,
        no_remount=no_remount,
        source_dir=source_dir,
        env_overrides=env_overrides,
        extra_args=extra_args,
    )
    result.check_returncode()
    return json.loads(result.stdout)


def _run_qml_patch_raw(
    tmp_path: Path,
    gui_dir: Path,
    backup_dir: Path,
    action: str,
    *,
    no_remount: bool = True,
    source_dir: Path = SOURCE_DIR,
    env_overrides: dict[str, str] | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "C300X_QML_GUI_DIR": str(gui_dir),
        "C300X_QML_SOURCE_DIR": str(source_dir),
        "C300X_QML_BACKUP_DIR": str(backup_dir),
        "C300X_QML_NO_REMOUNT": "1" if no_remount else "0",
        "C300X_QML_RELOAD_GUI": "0",
        "C300X_QML_GUI_ROOT": str(tmp_path),
        "C300X_QML_QT5_MARKER": str(tmp_path / "no-qt5-display"),
    }
    if env_overrides:
        env.update(env_overrides)
    env["PATH"] = _without_host_display_tools(tmp_path, env.get("PATH", os.environ["PATH"]))
    return subprocess.run(
        [str(SCRIPT), action, *(extra_args or [])],
        check=False,
        capture_output=True,
        env=env,
        text=True,
    )


def _without_host_display_tools(tmp_path: Path, path: str) -> str:
    """Never let a restart reach host processes named BtClass (other tests, worktrees).

    Stand-ins find no display program and stop nothing; a test's own tools
    placed ahead of the host PATH still come first.
    """

    tools = tmp_path / "no-host-display-tools"
    if not tools.is_dir():
        tools.mkdir()
        for name in ("pidof", "killall"):
            (tools / name).write_text("#!/bin/sh\nexit 1\n")
            (tools / name).chmod(0o755)
    host = os.environ["PATH"]
    own = path[: -len(host)] if path.endswith(host) else path + os.pathsep
    return own + str(tools) + os.pathsep + host


def _write_original_gui(gui_dir: Path) -> None:
    (gui_dir / "Settings.qml").write_text(ORIGINAL_SETTINGS)
    (gui_dir / "MainApp.qml").write_text(ORIGINAL_MAIN_APP)
    (gui_dir / "HomePage.qml").write_text(ORIGINAL_HOME_PAGE)
    (gui_dir / "MemoPage.qml").write_text(ORIGINAL_MEMO_PAGE)
    (gui_dir / "Components/Settings").mkdir(parents=True, exist_ok=True)
    (gui_dir / "Components/Settings/CallBlockPopup.qml").write_text(ORIGINAL_CALL_BLOCK_POPUP)
    (gui_dir / "Components/Settings/GeneralsChoice.qml").write_text(ORIGINAL_GENERAL_SETTINGS)
    (gui_dir / "EventManager.qml").write_text(ORIGINAL_EVENT_MANAGER)


def _copy_source_tree(source_dir: Path) -> None:
    for relative_path in SOURCE_INSTALLED_FILES:
        source_file = SOURCE_DIR / relative_path
        target_file = source_dir / relative_path
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_file, target_file)


def _assert_complete_gui_patch(
    gui_dir: Path,
    *,
    source_dir: Path = SOURCE_DIR,
) -> None:
    for relative_path in SOURCE_INSTALLED_FILES:
        assert (gui_dir / relative_path).read_bytes() == (
            source_dir / relative_path
        ).read_bytes()

    home_page = (gui_dir / "HomePage.qml").read_text()
    assert "originalHomeSetup()" in home_page
    assert 'import "js/c300x_ha.js" as HAConfig' in home_page
    assert 'import "js/c300x_memos.js" as MemoSync' in home_page
    assert "function refreshDisplayBridgeButtons()" in home_page
    assert "function startMessageNotificationWatch()" in home_page
    assert "function stopMessageNotificationWatch()" in home_page
    assert "MemoSync.syncHomeNotifications(page, function(ok) {" in home_page
    assert (
        "HAConfig.startEventWatch(handleMessageNotificationEvent, page,\n"
        '            ["notifications", "assist", "display_bridge.state", "memos", "answering_machine.messages"])'
    ) in home_page
    # The .pragma libraries cannot see MainApp ids; the pages hand them the port.
    assert "    property string uiBaseUrl: c300xDisplayPreferences.uiBaseUrl\n" in home_page
    assert 'event.changed["memos"]' in home_page
    assert 'event.changed["answering_machine.messages"]' in home_page
    # A fresh device without a layout setting gets the stock layout.
    assert "id: homeAssistantButtonRow" not in home_page
    assert "id: displayBridgeButtonRow" not in home_page
    assert "visible: page.alarmButtonVisible" in home_page
    assert "visible: page.haButtonVisible" in home_page
    assert "+ (page.alarmButtonVisible ? 1 : 0) + (page.haButtonVisible ? 1 : 0) + 2" in home_page
    assert "anchors.left: foobar.right" not in home_page
    assert "notificationsCount: page.unreadMessagesCount()" in home_page
    assert "notificationsCount: page.unreadMemosCount()" in home_page
    assert home_page.index('objectName: "settingsButton"') < home_page.index(
        'objectName: "alarmButton"'
    )
    assert home_page.index('objectName: "alarmButton"') < home_page.index(
        'objectName: "haButton"'
    )
    # The skin has these two motifs only as small pictures (28 and 33 px wide;
    # the station's own button icons are 41 to 49 px). They are drawn at button
    # icon size, and the label gets the gap to the next button as well, so
    # "Home Assistant" (125 px in the station font, button 123 px) is not cut.
    for icon, size in (("keylock_icon-small", "sourceSize.width: 46"), ("call/icon_call-home", "sourceSize.height: 41")):
        assert (
            f'                        source: control.pressed ? "images/{icon}_p.svg" : "images/{icon}.svg"\n'
            f"                        {size}\n"
        ) in home_page
    assert home_page.count("                        width: bg.width + foobar.spacing\n") == 2
    assert home_page.count('source: control.pressed ? "images/function_btn_p.svg" : "images/function_btn.svg"') == 2
    assert '                        text: "Home Assistant"\n' in home_page
    assert "defaultIcon: \"images/keylock" not in home_page and "defaultIcon: \"images/call" not in home_page
    assert 'trsl.language === "de" ? "Alarmanlage"' in home_page
    assert 'trsl.language === "it" ? "Allarme"' in home_page
    assert 'trsl.language === "fr" ? "Alarme"' in home_page
    assert 'trsl.language === "es" ? "Alarma"' in home_page
    assert "buttonHolder.buttonCount() === 5" in home_page
    assert "console.log(" not in home_page

    memo_page = (gui_dir / "MemoPage.qml").read_text()
    assert "originalMemoOpen()" in memo_page
    assert 'import "js/c300x_memos.js" as MemoSync' in memo_page
    assert "function aboutToShow()" in memo_page
    assert "MemoSync.syncMemoModel(page, AnsweringMessage.TextMemo)" in memo_page
    assert "    property string uiBaseUrl: c300xDisplayPreferences.uiBaseUrl\n" in memo_page

    event_manager = (gui_dir / "EventManager.qml").read_text()
    assert "function c300xNotifyMediaClosed()" in event_manager
    assert event_manager.count("C300XRingerControl {") == 1
    _assert_media_hook_listener(event_manager)
    assert event_manager.count("c300xNotifyMediaClosed()") == 3
    assert event_manager.index("c300xNotifyMediaClosed()") < event_manager.index(
        "privateProps.switchingState = 0"
    )
    assert event_manager.rindex("c300xNotifyMediaClosed()") < event_manager.index(
        "global.audioState.disableState(AudioState.ScsIntercomCall)"
    )

    main_app = (gui_dir / "MainApp.qml").read_text()
    assert (
        "            memoPage,\n"
        "            alarmPage,\n"
        "            haPage,\n"
        "            settingsPage,"
    ) in main_app
    assert (
        '    PageLoader {\n'
        '        id: alarmPage\n'
        '        sourceUrl: "Alarm.qml"\n'
        '    }\n\n'
        '    PageLoader {\n'
        '        id: haPage\n'
        '        sourceUrl: "HomeAssistant.qml"\n'
        '    }\n\n'
        '    PageLoader {\n'
        '        id: settingsPage'
    ) in main_app
    assert main_app.count("            alarmPage,") == 1
    assert main_app.count("            haPage,") == 1
    assert main_app.count('id: alarmPage') == 1
    assert main_app.count('id: haPage') == 1
    assert main_app.count('sourceUrl: "Alarm.qml"') == 1
    assert main_app.count('sourceUrl: "HomeAssistant.qml"') == 1


def _assert_media_user_label_gui_patch(gui_dir: Path) -> None:
    call_block_popup = (gui_dir / "Components/Settings/CallBlockPopup.qml").read_text()
    assert "original" not in call_block_popup
    assert "Anrufe an Home Assistant weitergeleitet" in call_block_popup
    assert "Chiamate inoltrate a Home Assistant" in call_block_popup
    assert "Appels renvoyés vers Home Assistant" in call_block_popup
    assert "Llamadas enviadas a Home Assistant" in call_block_popup
    assert "Calls forwarded to Home Assistant" in call_block_popup
    assert "Anrufe an Home Assistant" in call_block_popup
    assert "Inoltra chiamate a Home Assistant" in call_block_popup
    assert "Renvoyer les appels vers Home Assistant" in call_block_popup
    assert "Envía llamadas a Home Assistant" in call_block_popup
    assert "Forward calls to Home Assistant" in call_block_popup
    assert "action: AnsweringMachine.InHouseOnly" in call_block_popup
    assert 'qsTr("Forward calls to the smartphones in the home")' not in call_block_popup
    assert "answeringMachine.ipcCallMode = action" in call_block_popup


def _fake_mount_env(tmp_path: Path, mount_log: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_mount = bin_dir / "mount"
    fake_mount.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {mount_log}\n"
        "exit 0\n"
    )
    fake_mount.chmod(0o700)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


def _assert_media_hook_listener(event_manager: str, ui_port: int = 8090) -> None:
    assert f'C300XRingerControl {{ id: c300xRinger; uiBaseUrl: "http://127.0.0.1:{ui_port}" }}' in event_manager
    assert 'request.open("GET", c300xRinger.uiBaseUrl + "/ui/media-closed", true)' in event_manager


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _js_object_keys(source: str, object_name: str) -> set[str]:
    match = re.search(
        rf"^var {re.escape(object_name)} = \{{\n(?P<body>.*?)^\}}$",
        source,
        re.MULTILINE | re.DOTALL,
    )
    assert match is not None, object_name
    return set(re.findall(r'^\s+"([^"]+)":', match.group("body"), re.MULTILINE))


def test_home_assistant_ages_command_feedback_out() -> None:
    """Command feedback must not outlive what it says.

    Nothing removes a controlFeedback entry: setDashboardFeedback replaces only
    the entry for the same entity, and aboutToHide keeps the list so an
    unconfirmed command is still reported when the page is reopened. A command
    that Home Assistant accepts but never reflects would therefore keep its
    tile on "action sent" for the rest of the session. The shipped page has to
    age the entries where it reads them, because the dashboard deliberately
    runs no periodic timer.
    """

    dashboard_js = (ROOT / "device_qml" / "js" / "c300x_ha.js").read_text(
        encoding="utf-8"
    )
    home_assistant_qml = (ROOT / "device_qml" / "HomeAssistant.qml").read_text(
        encoding="utf-8"
    )

    assert '"expected": expected' not in dashboard_js
    assert "expected: expected || null, at: Date.now()" in dashboard_js
    assert "function feedbackState(entry)" in dashboard_js
    assert "Api.feedbackState(feedback[i])" in home_assistant_qml

    feedback_state = dashboard_js[
        dashboard_js.index("function feedbackState") :
        dashboard_js.index("function dashboardExpectation")
    ]
    assert "FEEDBACK_DISCARD_MS) return \"\"" in feedback_state
    assert 'FEEDBACK_UNCONFIRMED_MS) return "state_unconfirmed"' in feedback_state

    # A confirmation has to be stamped afresh, or it would be discarded on the
    # command's stamp instead of its own.
    confirm = dashboard_js[
        dashboard_js.index("function confirmDashboardFeedback") :
        dashboard_js.index("function dashboardControl")
    ]
    assert 'state: "state_confirmed", expected: null, at: Date.now()' in confirm
    # An entry that has already aged out must not come back as a confirmation.
    assert 'feedbackState(feedback[i]) === ""' in confirm


def test_display_requests_cannot_collide_in_the_agent() -> None:
    """Only one display request may be in flight towards Home Assistant.

    The agent forwards /ui/state, /homeassistant, /ui/action and
    /ui/alarm/command to Home Assistant and keeps exactly one of them in
    flight: forward_to_homeassistant stores the client socket in
    display_client_fd and answers a second request with 503
    display_command_pending. All four routes are loopback only and every one of
    them is reached from this library, which QML shares as a single .pragma
    library instance across the home, alarm and dashboard pages, so the
    collision is removed by serialising there. The event long poll must stay
    outside that queue: it blocks for seconds by design and has its own waiter
    slots in the agent.
    """

    dashboard_js = (ROOT / "device_qml" / "js" / "c300x_ha.js").read_text(
        encoding="utf-8"
    )

    assert "var forwardActive = null" in dashboard_js
    assert "function finishForward(xhr)" in dashboard_js

    get_json = dashboard_js[
        dashboard_js.index("function getJson(") :
        dashboard_js.index("function sendForward(")
    ]
    assert "forwardQueue.push(" in get_json
    assert "new XMLHttpRequest()" not in get_json, "a busy slot must not be bypassed"

    send_forward = dashboard_js[
        dashboard_js.index("function sendForward(") :
        dashboard_js.index("function finishForward(")
    ]
    # Without the finally, a page callback that throws would keep the slot and
    # the display would stop talking to the agent for good.
    assert "} finally {" in send_forward
    assert "finishForward(xhr)" in send_forward

    # The long poll builds its own request and is never queued behind the rest.
    next_event = dashboard_js[
        dashboard_js.index("function requestNextEvent(") :
        dashboard_js.index("function removeConnection(")
    ]
    assert "/ui/events/next" in next_event
    assert "forwardQueue" not in next_event
    assert "getJson(" not in next_event

    # The teardown has to drop queued work before the aborts, because an abort
    # completes its request and a completed request starts the next one.
    teardown = dashboard_js[
        dashboard_js.index("function stopDashboardRuntime(") :
        dashboard_js.index("function requestNextEvent(")
    ]
    assert teardown.index("forwardQueue = []") < teardown.index("connections.pop()")


def test_only_idempotent_reads_share_a_display_round_trip() -> None:
    """Two pages asking the same thing must not take the slot twice.

    Waking from standby asks /ui/state twice: the home page refreshes its
    dynamic buttons when it becomes visible, and the page being opened reads
    the same state. A read answers every caller the same way, so both are
    served from one round trip. A command must never be folded that way: it
    would be executed once and the other caller would be told it succeeded.
    """

    dashboard_js = (ROOT / "device_qml" / "js" / "c300x_ha.js").read_text(
        encoding="utf-8"
    )

    shared = dashboard_js[
        dashboard_js.index("function getJsonShared(") :
        dashboard_js.index("function forwardRequest(")
    ]
    assert "forwardActive.waiters.push(" in shared
    assert "forwardQueue[i].waiters.push(" in shared
    assert "sharedPath === path" in shared

    # getJson stays the unfolded entry point, so every command keeps its own
    # round trip.
    plain = dashboard_js[
        dashboard_js.index("function getJson(") :
        dashboard_js.index("function getJsonShared(")
    ]
    assert 'forwardRequest(path, callback, errorCallback, "", scope)' in plain

    # Exactly the /ui/state producers opt in: Api.status for the alarm and
    # dashboard pages, homeButtons for the patched home page and bridgeDetails
    # for the Integration tab, which also reads the agent's own /ui/status.
    assert dashboard_js.count("getJsonShared(") == 5
    assert dashboard_js.count('getJsonShared("/ui/state"') == 3
    assert dashboard_js.count('getJsonShared("/ui/status"') == 1
    # Changing a display setting is a command and keeps its own round trip.
    setting = dashboard_js[dashboard_js.index("function displaySetting("):dashboard_js.index("function dashboardNextPage(")]
    assert "forwardRequest(" in setting and "getJsonShared(" not in setting
    for command in ("/ui/alarm/command", "/ui/action"):
        assert f'getJsonShared("{command}' not in dashboard_js

    # An answered read must not keep collecting waiters, and one page's broken
    # handler must not silence the pages sharing the same answer.
    deliver = dashboard_js[
        dashboard_js.index("function deliverForward(") :
        dashboard_js.index("function finishForward(")
    ]
    assert deliver.index("xhr.waiters = []") < deliver.index("waiters[i].callback(")
    assert 'xhr.sharedPath = ""' in deliver
    assert deliver.count("try {") == 3


def _gui_files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _blocking_commands(tmp_path: Path, name: str, failing_mv: bool = False) -> dict[str, str]:
    """``name`` holds its first call until the test signals the script."""

    commands = tmp_path / "blocking-commands"
    commands.mkdir()
    (commands / name).write_text(
        '#!/bin/sh\n'
        f'if [ ! -e "{tmp_path}/held" ]; then\n'
        f'  : > "{tmp_path}/held"\n'
        '  while :; do sleep 0.02; done\n'
        'fi\n'
        # Never the host's killall or pidof: they would reach display programs
        # of other tests and worktrees.
        f'exec "{"/bin/false" if name in ("killall", "pidof") else shutil.which(name) or "/bin/true"}" "$@"\n'
    )
    (commands / name).chmod(0o700)
    if failing_mv:
        (commands / "mv").write_text(
            '#!/bin/sh\ncase "$2" in\n  */.c300x-qml-transaction.*/MainApp.qml) exit 1;;\nesac\n'
            f'exec "{shutil.which("mv")}" "$@"\n'
        )
        (commands / "mv").chmod(0o700)
    (tmp_path / "temp").mkdir(exist_ok=True)
    return {
        "PATH": _without_host_display_tools(tmp_path, str(commands) + os.pathsep + os.environ["PATH"]),
        # A script killed here cannot remove its staged files: they stay in the test's folder.
        "TMPDIR": str(tmp_path / "temp"),
        "C300X_QML_RELOAD_GUI": "1",
        "C300X_QML_GUI_RELOAD_DELAY_SECONDS": "0",
        "C300X_QML_GUI_WRAPPER": str(tmp_path / "missing-wrapper"),
    }


def _terminate_when_held(tmp_path: Path, gui: Path, backup: Path, action: str,
                         env_overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "C300X_QML_GUI_DIR": str(gui),
        "C300X_QML_SOURCE_DIR": str(SOURCE_DIR),
        "C300X_QML_BACKUP_DIR": str(backup),
        "C300X_QML_NO_REMOUNT": "1",
        "C300X_QML_GUI_ROOT": str(tmp_path),
        **env_overrides,
    }
    process = subprocess.Popen([str(SCRIPT), action], env=env, text=True, start_new_session=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 20
    while not (tmp_path / "held").exists():
        assert process.poll() is None and time.monotonic() < deadline, process.communicate()
        time.sleep(0.01)
    # The agent signals the job's whole process group at its deadline.
    os.killpg(process.pid, signal.SIGTERM)
    stdout, stderr = process.communicate(timeout=20)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


@pytest.mark.parametrize("held", ["killall", "mktemp"])
def test_a_terminated_write_rolls_back_and_exits_130(tmp_path: Path, held: str) -> None:
    """SIGTERM inside the transaction (the GUI restart) or before it (the
    original backup during staging): the GUI files are as before and exit
    status 130 tells the agent that the rollback is complete."""

    gui, backup = tmp_path / "gui", tmp_path / "backup"
    gui.mkdir()
    _write_original_gui(gui)
    before = _gui_files(gui)
    result = _terminate_when_held(tmp_path, gui, backup, "apply", _blocking_commands(tmp_path, held))
    assert result.returncode == 130, result.stderr
    assert result.stdout == ""
    assert _gui_files(gui) == before
    assert not list(gui.glob(".c300x-qml-transaction.*"))


def test_a_terminated_write_whose_rollback_fails_does_not_exit_130(tmp_path: Path) -> None:
    gui, backup = tmp_path / "gui", tmp_path / "backup"
    gui.mkdir()
    _write_original_gui(gui)
    result = _terminate_when_held(tmp_path, gui, backup, "apply",
                                  _blocking_commands(tmp_path, "killall", failing_mv=True))
    assert result.returncode == 131, result.stderr
    assert "recovery files retained" in result.stderr


def _dead_pid() -> int:
    process = subprocess.Popen(["true"])
    process.wait()
    return process.pid


def _killed_apply(tmp_path: Path) -> tuple[Path, Path, dict[str, bytes]]:
    """A write cut off for good (power loss, SIGKILL) in the middle of it."""

    gui, backup = tmp_path / "gui", tmp_path / "backup"
    gui.mkdir()
    _write_original_gui(gui)
    before = _gui_files(gui)
    env = {
        **os.environ,
        "C300X_QML_GUI_DIR": str(gui),
        "C300X_QML_SOURCE_DIR": str(SOURCE_DIR),
        "C300X_QML_BACKUP_DIR": str(backup),
        "C300X_QML_NO_REMOUNT": "1",
        "C300X_QML_GUI_ROOT": str(tmp_path),
        **_blocking_commands(tmp_path, "killall"),
    }
    process = subprocess.Popen([str(SCRIPT), "apply"], env=env, start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 20
    while not (tmp_path / "held").exists():
        assert process.poll() is None and time.monotonic() < deadline
        time.sleep(0.01)
    os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=10)
    assert _gui_files(gui) != before
    assert len(list(gui.glob(".c300x-qml-transaction.*"))) == 1
    return gui, backup, before


@pytest.mark.parametrize("cut_rollback", [False, True])
def test_status_reports_a_leftover_and_recover_rolls_it_back(
    tmp_path: Path, cut_rollback: bool,
) -> None:
    gui, backup, before = _killed_apply(tmp_path)
    if cut_rollback:
        # A rollback cut off after it had moved one file back already.
        leftover = next(gui.glob(".c300x-qml-transaction.*"))
        (leftover / "MainApp.qml").replace(gui / "MainApp.qml")
    during = _gui_files(gui)
    status = _run_qml_patch_raw(tmp_path, gui, backup, "status")
    assert status.returncode == 0, status.stderr
    assert json.loads(status.stdout)["transaction"] == "pending"
    assert _gui_files(gui) == during
    recovered = _run_qml_patch_raw(tmp_path, gui, backup, "recover")
    assert recovered.returncode == 0, recovered.stderr
    result = json.loads(recovered.stdout)
    # On Qt 4 a recover answers with its outcome only; the state is a status read.
    assert result == {"ok": True, "available": True, "transaction": "recovered"}
    assert _gui_files(gui) == before
    assert not list(gui.glob(".c300x-qml-transaction.*"))
    again = json.loads(_run_qml_patch_raw(tmp_path, gui, backup, "status").stdout)
    assert "transaction" not in again
    assert again["state"] == "original" and again["core_state"] == "original"


def test_a_write_rolls_a_leftover_transaction_back_before_it_writes(tmp_path: Path) -> None:
    gui, backup, _before = _killed_apply(tmp_path)
    result = _run_qml_patch_raw(tmp_path, gui, backup, "apply")
    assert result.returncode == 0, result.stderr
    applied = json.loads(result.stdout)
    assert applied["transaction"] == "recovered" and applied["patched"] is True
    assert not list(gui.glob(".c300x-qml-transaction.*"))
    restored = _run_qml_patch_raw(tmp_path, gui, backup, "restore-all")
    assert restored.returncode == 0, restored.stderr
    assert _gui_files(gui) == _before


def test_a_write_removes_the_staged_files_a_killed_write_left(tmp_path: Path) -> None:
    """A killed script cannot remove its staged copy; /tmp is in RAM on the station."""

    gui, backup, _before = _killed_apply(tmp_path)
    temp = tmp_path / "temp"
    assert list(temp.glob("c300x-qml-patch.*"))
    # A PID another program got since the killed write ended: its files go.
    (temp / f"c300x-qml-patch.{os.getpid()}").mkdir()
    owner = subprocess.Popen(["sh", "-c", "sleep 30; :", "qml_patch.sh"])
    try:
        # The staged files of a script that still runs are its own.
        running = temp / f"c300x-qml-patch.{owner.pid}"
        running.mkdir()
        result = _run_qml_patch_raw(tmp_path, gui, backup, "apply", env_overrides={"TMPDIR": str(temp)})
        assert result.returncode == 0, result.stderr
        assert [path.name for path in temp.glob("c300x-qml-patch.*")] == [running.name]
    finally:
        owner.kill()
        owner.wait()


def test_a_leftover_cut_off_before_its_file_list_leaves_the_gui_alone(tmp_path: Path) -> None:
    """Cut off while it copied the files aside: the format marker is there,
    the file list is not, so no GUI file was changed yet. The PID of a running
    process that is not this script counts as gone."""

    gui, backup = tmp_path / "gui", tmp_path / "backup"
    gui.mkdir()
    _write_original_gui(gui)
    before = _gui_files(gui)
    for pid in (_dead_pid(), os.getpid()):
        leftover = gui / f".c300x-qml-transaction.{pid}"
        leftover.mkdir()
        (leftover / ".c300x-v2").write_text("")
        (leftover / "MainApp.qml").write_text("partial")
    result = json.loads(_run_qml_patch_raw(tmp_path, gui, backup, "recover").stdout)
    assert result["transaction"] == "recovered"
    assert _gui_files(gui) == before
    assert not list(gui.glob(".c300x-qml-transaction.*"))


def test_a_transaction_of_a_running_write_is_never_touched(tmp_path: Path) -> None:
    gui, backup, _before = _killed_apply(tmp_path)
    leftover = next(gui.glob(".c300x-qml-transaction.*"))
    owner = subprocess.Popen(["sh", "-c", "sleep 30; :", "qml_patch.sh"])
    try:
        running = leftover.rename(gui / f".c300x-qml-transaction.{owner.pid}")
        during = _gui_files(gui)
        status = json.loads(_run_qml_patch_raw(tmp_path, gui, backup, "status").stdout)
        assert "transaction" not in status
        recovered = json.loads(_run_qml_patch_raw(tmp_path, gui, backup, "recover").stdout)
        assert "transaction" not in recovered
        write = _run_qml_patch_raw(tmp_path, gui, backup, "apply")
        assert write.returncode != 0 and write.stdout == ""
        assert "An unfinished GUI write is still in place" in write.stderr
        assert _gui_files(gui) == during and running.is_dir()
    finally:
        owner.kill()
        owner.wait()


def test_a_leftover_that_cannot_be_rolled_back_is_reported_and_blocks_writes(
    tmp_path: Path,
) -> None:
    gui, backup, _before = _killed_apply(tmp_path)
    during = _gui_files(gui)
    commands = tmp_path / "failing-mv"
    commands.mkdir()
    (commands / "mv").write_text(
        '#!/bin/sh\ncase "$2" in\n  */.c300x-qml-transaction.*/MainApp.qml) exit 1;;\nesac\n'
        f'exec "{shutil.which("mv")}" "$@"\n'
    )
    (commands / "mv").chmod(0o700)
    env = {"PATH": str(commands) + os.pathsep + os.environ["PATH"]}
    recovered = _run_qml_patch_raw(tmp_path, gui, backup, "recover", env_overrides=env)
    assert recovered.returncode == 0, recovered.stderr
    assert json.loads(recovered.stdout)["transaction"] == "stuck"
    status = json.loads(_run_qml_patch_raw(tmp_path, gui, backup, "status").stdout)
    assert status["transaction"] == "stuck"
    leftover = next(gui.glob(".c300x-qml-transaction.*"))
    assert (leftover / "MainApp.qml").read_bytes() == _before["MainApp.qml"]
    write = _run_qml_patch_raw(tmp_path, gui, backup, "apply", env_overrides=env)
    assert write.returncode != 0 and write.stdout == ""
    assert "An unfinished GUI write is still in place" in write.stderr
    assert (leftover / "MainApp.qml").read_bytes() == _before["MainApp.qml"]
    assert _gui_files(gui)["MainApp.qml"] == during["MainApp.qml"]


def test_a_reload_in_these_tests_leaves_host_display_programs_alone(tmp_path: Path) -> None:
    """A process named BtClass outside the test (another test, another worktree) survives."""

    program = tmp_path / "BtClass"
    program.write_text("#!/bin/sh\nwhile :; do sleep 0.2; done\n")
    program.chmod(0o755)
    other = subprocess.Popen([str(program)], start_new_session=True)
    try:
        gui_dir = tmp_path / "gui"
        gui_dir.mkdir()
        _write_original_gui(gui_dir)
        _run_qml_patch_raw(tmp_path, gui_dir, tmp_path / "backups", "reload", env_overrides={
            "C300X_QML_RELOAD_GUI": "1", "C300X_QML_GUI_RELOAD_DELAY_SECONDS": "0",
            "C300X_QML_GUI_WRAPPER": str(tmp_path / "missing-wrapper"),
        })
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_a_terminated_write_leaves_host_display_programs_alone(tmp_path: Path) -> None:
    """The held killall and the abort's restart never reach a BtClass outside the test."""

    program = tmp_path / "BtClass"
    program.write_text("#!/bin/sh\nwhile :; do sleep 0.2; done\n")
    program.chmod(0o755)
    other = subprocess.Popen([str(program)], start_new_session=True)
    try:
        gui, backup = tmp_path / "gui", tmp_path / "backup"
        gui.mkdir()
        _write_original_gui(gui)
        result = _terminate_when_held(tmp_path, gui, backup, "apply", _blocking_commands(tmp_path, "killall"))
        assert result.returncode == 130, result.stderr
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()
