import QtQuick 1.1
import Components 1.0
import Components.Styles 1.0
import BtObjects 2.0
import "js/c300x_ha.js" as Api
import "js/c300x_i18n.js" as I18n

Page {
    id: page
    showBackButton: true
    onBackClicked: tabView.activateTab(homePage)
    headerLabel: uiText("home_assistant") + trsl.empty
    waitIcon.z: 3
    waitIcon.visible: pageActive && !watchFailed && streamView.reason === "" &&
        (streamView.navigating || (!streamView.playing && (dashboardLoading || streamView.waiting)))

    property bool preventReturnToHomepage: true
    property bool pageActive: false
    property bool launchAlarm: false
    property bool alertShown: typeof c300xAlerts !== "undefined" && !!c300xAlerts.notice && !c300xAlerts.blocked
    property bool watchFailed: false
    property int runtimeGeneration: 0
    property bool dashboardLoading: false
    property bool dashboardRefreshAgain: false
    property string revision: ""
    property variant dashboardPages: []

    function uiText(key) {
        return I18n.text(trsl.language, key)
    }

    function aboutToShow() {
        c300xDisplayPreferences.load()
        if (c300xDisplayPreferences.rendererAlarm === true) {
            c300xDisplayPreferences.rendererAlarm = false
            launchAlarm = true
            streamView.leave()
            dashboardPages = []
        }
        pageActive = true
        startWatch()
    }

    function hidden() {
        aboutToHide()
    }

    function aboutToHide() {
        pageActive = false
        streamView.leave()
        launchAlarm = false
        runtimeGeneration += 1
        dashboardLoading = false
        dashboardRefreshAgain = false
        dashboardPages = []
        Api.stopDashboardRuntime()
    }

    function handleScreenOff() {
        aboutToHide()
        return preventReturnToHomepage
    }

    Connections {
        target: global.screenState
        onStateChangedInt: page.screenStateChanged(new_state)
    }

    function screenStateChanged(state) {
        if (state !== ScreenState.ScreenOff && page.visible && !pageActive) aboutToShow()
    }

    function startWatch() {
        watchFailed = false
        if (Api.eventWatchActive(page)) {
            Api.rendererRefresh(page)
            return
        }
        Api.startEventWatch(function(event) {
            if (event.topic === "connection.error") watchFailed = true
            else Api.rendererRefresh(page)
        }, page, ["alarm", "notifications", "display_bridge.state", "media.closed"])
    }

    Timer {
        interval: 5000
        repeat: false
        running: pageActive && watchFailed
        onTriggered: startWatch()
    }

    UbuntuLightText {
        anchors.centerIn: parent
        visible: pageActive && !streamView.shown && !dashboardLoading
        text: uiText(watchFailed ? "stale_state" : "no_dashboard_pages") + trsl.empty
        color: "#f1c40f"
        font.pixelSize: 22
    }

    function revealRound(item) {
        var keys = Api.dashboardRoundKeys(item.x, item.y, item.width, item.height, width, height)
        for (var i = 0; i < keys.length; i++) global.clearScreenForVde(keys[i][0], keys[i][1], keys[i][2], keys[i][3])
    }

    Item {
        id: streamView
        property string camera: Api.dashboardStream(dashboardPages, 0, "camera")
        property string still: Api.dashboardStream(dashboardPages, 0, "still")
        property string touch: Api.dashboardStream(dashboardPages, 0, "touch")
        property string touchView: ""
        property bool wanted: camera !== "" && pageActive && page.visible && !page.alertShown
        property bool navigating: false
        property string openedCamera: ""
        property bool shown: false
        property bool playing: false
        property bool waiting: false
        property string reason: ""
        property int front: 0
        property bool touching: false
        property real moveX: 0
        property real moveY: 0
        property real sentX: 0
        property real sentY: 0
        property alias tick: streamTick
        property alias backWait: streamBackWait
        property bool backShown: false
        onWantedChanged: wanted ? open() : leave()
        onCameraChanged: if (shown && openedCamera !== camera) { leave(); open() }
        // The relay accepts gestures only on a playing view. Keep the plane
        // covered until the paired renderer confirms the alarm navigation.
        onPlayingChanged: if (playing && navigating) Api.dashboardBack(streamView, touch, true)
        anchors.fill: parent
        z: 2
        visible: camera !== ""

        function open() {
            if (shown || !wanted || camera === "") return
            playing = false
            reason = ""
            shown = true
            openedCamera = camera
            showBack()
            navigating = page.launchAlarm
            page.launchAlarm = false
            if (navigating) {
                stillA.source = ""
                stillB.source = ""
            } else {
                var back = front === 0 ? stillB : stillA
                back.source = ""
                back.source = Api.dashboardStream(dashboardPages, 0, "still")
            }
            Api.liveCameraStart(streamView, camera, true)
        }

        function close() {
            leave()
        }

        function leave() {
            touching = false
            if (!shown) return
            navigating = false
            streamBackWait.stop()
            shown = false
            playing = false
            Api.liveCameraStop(streamView)
        }

        function reveal() {
            if (navigating) return
            if (backShown) page.revealRound(streamBackButton)
            else global.clearScreenForVde(0, 0, page.width, page.height)
        }

        function showBack() {
            if (!backShown) streamRound.restart()
            backShown = true
            streamBack.interval = 3000
            streamBack.restart()
        }

        function backTick() {
            if (backShown) {
                backShown = false
                streamBack.interval = 100
                streamBack.restart()
            } else if (playing) {
                reveal()
            }
        }

        function back() {
            if (navigating) page.backClicked()
            else Api.dashboardBack(streamView, touch)
        }

        function backDone(went) {
            if (navigating) {
                if (!went) {
                    Api.liveCameraStop(streamView)
                    playing = false
                    reason = "action_error"
                }
                navigating = false
                showBack()
                if (went) reveal()
                return
            }
            if (went) showBack()
            else page.backClicked()
        }

        function press(x, y) {
            if (touching) return
            showBack()
            if (!shown) {
                open()
                return
            }
            if (navigating || !playing || touch === "") return
            touching = true
            moveX = x
            moveY = y
            sentX = x
            sentY = y
            Api.dashboardTouch(streamView, touch, "down", x, y)
        }

        function drag(x, y) {
            moveX = x
            moveY = y
        }

        function moveTick() {
            if (!touching) return
            if (moveX === sentX && moveY === sentY) {
                Api.dashboardTouchStationary(streamView)
                return
            }
            sentX = moveX
            sentY = moveY
            Api.dashboardTouch(streamView, touch, "move", moveX, moveY)
        }

        function release(x, y) {
            if (!touching) return
            if (moveX !== sentX || moveY !== sentY) moveTick()
            touching = false
            Api.dashboardTouch(streamView, touch, "up", x, y)
        }

        Rectangle {
            anchors.fill: parent
            color: "black"
        }

        Image {
            id: stillA
            anchors.fill: parent
            cache: false
            fillMode: Image.Stretch
            visible: !streamView.navigating && streamView.front === 0 && stillA.status === Image.Ready && String(stillA.source) === streamView.still
            onStatusChanged: if (stillA.status === Image.Ready) streamView.front = 0
        }

        Image {
            id: stillB
            anchors.fill: parent
            cache: false
            fillMode: Image.Stretch
            visible: !streamView.navigating && streamView.front === 1 && stillB.status === Image.Ready && String(stillB.source) === streamView.still
            onStatusChanged: if (stillB.status === Image.Ready) streamView.front = 1
        }

        Rectangle {
            anchors.fill: parent
            color: "transparent"
            visible: streamView.playing && !streamView.navigating
        }

        UbuntuLightText {
            anchors.centerIn: parent
            width: 640
            visible: !streamView.playing && streamView.reason !== ""
            text: streamView.reason === "" ? "" : uiText(streamView.reason) + trsl.empty
            textFormat: Text.PlainText
            color: "#f1c40f"
            font.pixelSize: 22
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
        }

        MouseArea {
            anchors.fill: parent
            preventStealing: true
            onPressed: streamView.press(mouse.x, mouse.y)
            onPositionChanged: streamView.drag(mouse.x, mouse.y)
            onReleased: streamView.release(mouse.x, mouse.y)
            onCanceled: streamView.release(streamView.moveX, streamView.moveY)
        }

        Rectangle {
            id: streamBackButton
            anchors.left: parent.left
            anchors.leftMargin: 12
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 12
            width: 44
            height: 44
            radius: 22
            smooth: true
            color: "#1e1e1e"
            border.width: 1
            border.color: "#8c8c8c"
            visible: streamView.backShown

            Image {
                anchors.centerIn: parent
                anchors.horizontalCenterOffset: -1
                smooth: true
                source: streamBackMouse.pressed ? "images/arrow-left_icon_p.svg" : "images/arrow-left_icon.svg"
            }

            BeepingMouseArea {
                id: streamBackMouse
                property bool held: false
                anchors.fill: parent
                onPressedChanged: if (pressed) held = false
                onPressAndHold: { held = true; page.backClicked() }
                onClicked: if (!held) streamView.back()
            }
        }

        Timer {
            id: streamBack
            repeat: false
            property bool due: false
            onTriggered: due = true
            onRunningChanged: if (!running && due) { due = false; streamView.backTick() }
        }

        Timer {
            id: streamRound
            interval: 100
            repeat: false
            onTriggered: if (streamView.playing && streamView.backShown) streamView.reveal()
        }

        Timer {
            id: streamBackWait
            repeat: false
            onTriggered: Api.dashboardBackWaited(streamView)
        }

        Timer {
            interval: 40
            repeat: true
            running: streamView.touching
            onTriggered: streamView.moveTick()
        }

        Timer {
            id: streamTick
            repeat: false
            property bool due: false
            onTriggered: due = true
            onRunningChanged: if (!running && due) { due = false; Api.liveCameraTick(streamView) }
        }
    }
}
