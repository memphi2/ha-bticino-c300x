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
    QtObject { id: tabView; property QtObject current: QtObject { property string _pageName: "HomeAssistant" } function activateTab(a, b) {} }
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
            function enableState(s) { console.log("C300X_LIVE_QT4_SCREEN " + JSON.stringify(["enable", s])) }
            function disableState(s) { console.log("C300X_LIVE_QT4_SCREEN " + JSON.stringify(["disable", s])) }
        }
        property QtObject audioState: QtObject { property int state: 0; property bool audioAccess: false; function isStateEnabled(s) { return false } function enableState(s) {} function disableState(s) {} }
        function beep() {}
        function clearScreenForVde(x, y, w, h) {
            console.log("C300X_LIVE_QT4_KEY " + JSON.stringify([x, y, w, h]))
            probeRoot.askAgent("/probe/key/" + [x, y, w, h].join(","))
        }
    }
    HomeAssistant { id: page; _pageName: "HomeAssistant" }
    C300XAlerts { id: c300xAlerts; anchors.fill: parent; z: 1000; blocked: false }
    Component.onCompleted: ProbeApi.useBaseUrl("@BASE@")

    property Item live: null
    property Item tapArea: null
    property int alertStep: 0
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
    function report(stage) {
        var button = page.backButton
        var line = find(live, function(item) { return item.paintedWidth !== undefined && item.text !== undefined })
        var picture = find(page, function(item) { return item.sourceSize !== undefined && String(item.source).indexOf("/tile.png") >= 0 })
        console.log("C300X_LIVE_QT4 " + JSON.stringify({stage: stage, shown: live.shown, visible: live.visible, playing: live.playing,
            reason: live.reason, z: live.z, holding: live.hold ? live.hold.running : false, holdInterval: live.hold ? live.hold.interval : 0, spinner: page.waitIcon.visible, spinnerZ: page.waitIcon.z, buttonZ: button.z,
            button: [button.x, button.y, button.width, button.height], active: page.pageActive, online: page.dashboardOnline,
            tiles: page.items.length, text: line.text, textWidth: line.paintedWidth, textLines: line.lineCount,
            textShown: line.visible && line.parent.visible, alert: c300xAlerts.notice ? c300xAlerts.notice.title : "", picture: picture ? picture.status : -1}))
    }
    Timer {
        property int step: 0
        interval: 250; repeat: true; running: true
        onTriggered: {
            step++
            if (step === 1) { page.aboutToShow(); c300xAlerts.preempt() }
            if (step === 6) {
                live = find(page, function(item) { return typeof item.reveal === "function" && item.hold !== undefined })
                var tap = find(page, function(item) {
                    return typeof item.singleClick === "function" && item.parent && item.parent.pictureHeight !== undefined
                })
                if (!live || !tap) { console.log("C300X_LIVE_QT4_MISSING"); running = false; return }
                tapArea = tap
                report("page")
                console.log("C300X_LIVE_QT4_TAP " + tap.visible)
                if (@TAP@ && tap.visible) tap.clicked(null)
                report("tapped")
                if (@HOLD@ > 0 && live.hold) live.hold.interval = @HOLD@
            }
            if (step === @BACK@) { report("before back"); page.backClicked(); report("back") }
            if (step === @CLOSE@) { report("before touch"); live.close(); report("touch") }
            if (step === @ALERT@) { report("before alert"); askAgent("/probe/alert") }
            if (alertStep > 0 && step === alertStep + @RETAP@) { tapArea.clicked(null); report("tap during alert") }
            if (@ALERT@ > 0 && step > @ALERT@ && alertStep === 0 && c300xAlerts.notice) { alertStep = step; report("alert") }
            if (step === @OFF@) { report("before off"); page.handleScreenOff(); report("off") }
            if (step === @LAST@) { report("last"); console.log("C300X_LIVE_QT4_DONE"); running = false }
        }
    }
}
