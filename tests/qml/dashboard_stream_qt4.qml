import QtQuick 1.1
import "js/c300x_ha.js" as ProbeApi

Rectangle {
    id: probeRoot
    width: 800; height: 480
    color: "#203070"
    QtObject { id: trsl; property string empty: ""; property string language: "@LANGUAGE@" }
    QtObject { id: homePage }
    QtObject { id: eventManager; function delayedGoToHomePage() {} }
    QtObject {
        id: c300xDisplayPreferences
        property string uiBaseUrl: "@BASE@"; property string bridgeProblem: ""; property bool openIntegration: false
        property bool bridgeShown: true; property bool feedbackEnabled: true; property bool ready: true; property bool busy: false
        property string label: ""
        function load() {} function setFeedbackEnabled(value) { feedbackEnabled = value }
    }
    QtObject {
        id: tabView
        property QtObject current: QtObject { property string _pageName: "HomeAssistant" }
        function activateTab(tab, properties) {
            console.log("C300X_STREAM_QT4_TAB " + (tab === homePage ? "home" : "other"))
            page.visible = false
            page.hidden()
        }
    }
    QtObject {
        id: global
        property bool answeringMachine: true
        property bool beepEnabled: false
        property bool screenshotActive: false
        property QtObject guiSettings: QtObject { property bool answeringMachineVisible: true; property bool professionalStudio: false }
        property bool advancedConfiguration: true
        property string device_id: "probe"
        property QtObject screenState: QtObject {
            property int state: ScreenState.Normal
            property int screensaverInterval: 60000
            function simulateClick() {}
            signal stateChangedInt(int new_state)
            function enableState(s) { console.log("C300X_STREAM_QT4_SCREEN " + JSON.stringify(["enable", s])) }
            function disableState(s) { console.log("C300X_STREAM_QT4_SCREEN " + JSON.stringify(["disable", s])) }
        }
        property QtObject audioState: QtObject { property int state: 0; property bool audioAccess: false; function isStateEnabled(s) { return false } function enableState(s) {} function disableState(s) {} }
        function beep() {}
        function clearScreenForVde(x, y, w, h) {
            console.log("C300X_STREAM_QT4_KEY " + JSON.stringify([x, y, w, h]))
            probeRoot.askAgent("/probe/key/" + [x, y, w, h].join(","))
        }
    }
    HomeAssistant { id: page; _pageName: "HomeAssistant" }
    C300XAlerts { id: c300xAlerts; anchors.fill: parent; z: 1000; blocked: false }
    Component.onCompleted: ProbeApi.useBaseUrl("@BASE@")

    property Item stream: null
    function askAgent(path) {
        var request = new XMLHttpRequest()
        request.open("GET", "@BASE@" + path, true)
        request.send()
    }
    function find(item, test) {
        if (test(item)) return item
        var kids = item.children
        for (var i = 0; kids && i < kids.length; i++) {
            var hit = find(kids[i], test)
            if (hit) return hit
        }
        return null
    }
    function box(item) {
        if (!item) return []
        var at = item.mapToItem(page, 0, 0)
        return [at.x, at.y, item.width, item.height]
    }
    property variant swipe: "@SWIPE_POINTS@".length > 0 ? "@SWIPE_POINTS@".split(",") : []
    function touchAt(x, y, buttons) {
        askAgent("/probe/mouse/" + [Math.round(x), Math.round(y), buttons].join(","))
    }
    function circle() {
        return find(stream, function(item) { return item.radius === 22 })
    }
    function circleAt(buttons) {
        var button = circle()
        if (!button) return
        var at = button.mapToItem(null, button.width / 2, button.height / 2)
        touchAt(at.x, at.y, buttons)
    }
    function report(stage) {
        var pictures = 0
        var picture = null
        for (var i = 0; i < stream.children.length; i++) {
            var kid = stream.children[i]
            if (kid.sourceSize !== undefined && kid.visible) { pictures++; picture = kid }
        }
        var line = find(stream, function(item) { return item.paintedWidth !== undefined && item.text !== undefined })
        console.log("C300X_STREAM_QT4 " + JSON.stringify({stage: stage, shown: stream.shown, visible: stream.visible,
            playing: stream.playing, wanted: stream.wanted, reason: stream.reason, camera: stream.camera, touch: stream.touch,
            area: box(stream), z: stream.z, pictures: pictures, picture: picture ? picture.status : -1,
            pictureSource: picture ? String(picture.source) : "", textShown: line.visible, title: page.headerLabel,
            index: page.currentPageIndex, pages: page.pageCount, active: page.pageActive, online: page.dashboardOnline,
            alert: c300xAlerts.notice ? c300xAlerts.notice.title : "", vendorZ: page.backButton.z, circle: box(circle()),
            backShown: stream.backShown === true, circleVisible: circle() ? circle().visible : false, pageVisible: page.visible}))
    }
    Timer {
        id: finger
        property real y: 300
        interval: 10; repeat: true
        onTriggered: { y = y - 2; stream.drag(100, y) }
    }
    Timer {
        property int step: 0
        interval: 250; repeat: true; running: true
        onTriggered: {
            step++
            if (step === 1) { page.aboutToShow(); c300xAlerts.preempt() }
            if (step === 8) {
                stream = find(page, function(item) { return typeof item.reveal === "function" && item.hold === undefined })
                if (!stream) { console.log("C300X_STREAM_QT4_MISSING"); running = false; return }
                report("page")
                askAgent("/probe/frame/page")
            }
            if (step === @PLAY@) askAgent("/probe/play")
            if (step === @SHOT@) { report("playing"); askAgent("/probe/frame/playing") }
            if (@TOUCH@ > 0 && step === @TOUCH@) { stream.press(100.4, 300.6); finger.start(); report("pressed") }
            if (@TOUCH@ > 0 && step === @TOUCH@ + 4) { finger.stop(); stream.release(100, finger.y) }
            if (@TOUCH@ > 0 && step === @TOUCH@ + 6) { report("touched"); askAgent("/probe/frame/touched") }
            if (step === @END@) askAgent("/probe/end")
            if (@END@ > 0 && step === @END@ + 14) { report("ended"); askAgent("/probe/frame/ended") }
            if (@END@ > 0 && step === @END@ + 16) {
                stream.press(400, 240); stream.drag(300, 200); stream.release(300, 200); report("restarted")
            }
            if (step === @ALERT@) { report("before alert"); askAgent("/probe/alert") }
            if (@ALERT@ > 0 && step === @ALERT@ + 12) { report("alert"); askAgent("/probe/frame/alert") }
            if (step === @OFF@) { report("before off"); page.handleScreenOff(); report("off") }
            if (@OFF@ > 0 && step === @OFF@ + 4) { page.screenStateChanged(ScreenState.Normal); askAgent("/probe/frame/wake"); report("wake") }
            if (@BACK@ > 0 && step === @BACK@) { report("hidden"); askAgent("/probe/frame/hidden"); touchAt(400, 300, 1) }
            if (@BACK@ > 0 && step === @BACK@ + 1) touchAt(400, 300, 0)
            if (@BACK@ > 0 && step === @BACK@ + 3) { report("shown again"); askAgent("/probe/frame/shown") }
            if (@BACK@ > 0 && step === @BACK@ + 4) circleAt(1)
            if (@BACK@ > 0 && step === @BACK@ + 5) circleAt(0)
            if (@BACK@ > 0 && step === @BACK@ + 10) { report("back"); askAgent("/probe/frame/back") }
            if (@LONG@ > 0 && step === @LONG@) touchAt(400, 300, 1)
            if (@LONG@ > 0 && step === @LONG@ + 1) touchAt(400, 300, 0)
            if (@LONG@ > 0 && step === @LONG@ + 3) circleAt(1)
            if (@LONG@ > 0 && step === @LONG@ + 5) { report("pressing"); askAgent("/probe/frame/pressing") }
            if (@LONG@ > 0 && step === @LONG@ + 7) report("pressed long")
            if (@LONG@ > 0 && step === @LONG@ + 8) circleAt(0)
            if (@LONG@ > 0 && step === @LONG@ + 12) report("long")
            if (@HELD@ > 0 && step === @HELD@) touchAt(100, 300, 1)
            if (@HELD@ > 0 && step === @HELD@ + 2) touchAt(100, 250, 1)
            if (@HELD@ > 0 && step === @HELD@ + 4) { report("held"); page.backClicked() }
            if (@HELD@ > 0 && step === @HELD@ + 6) touchAt(100, 200, 0)
            if (@HELD@ > 0 && step === @HELD@ + 10) report("left")
            if (@STATIONARY@ > 0 && step === @STATIONARY@) touchAt(100, 300, 1)
            if (@STATIONARY@ > 0 && step === @STATIONARY@ + 26) touchAt(100, 300, 0)
            if (@SWIPE@ > 0 && step === @SWIPE@) { report("before swipe"); touchAt(swipe[0], swipe[1], 1) }
            if (@SWIPE@ > 0 && step === @SWIPE@ + 1) touchAt(swipe[2], swipe[3], 1)
            if (@SWIPE@ > 0 && step === @SWIPE@ + 2) {
                askAgent("/probe/mouse/" + [swipe[4], swipe[5], 1, swipe[4], swipe[5], 0].join(","))
            }
            if (@SWIPE@ > 0 && step === @SWIPE@ + 8) { report("swiped"); askAgent("/probe/frame/swiped") }
            if (step === @LAST@) { report("last"); askAgent("/probe/frame/last"); console.log("C300X_STREAM_QT4_DONE"); running = false }
        }
    }
}
