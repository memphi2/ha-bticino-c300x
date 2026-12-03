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
    function tabBar() {
        return find(page, function(item) { return item.bar === true && item.links !== undefined })
    }
    function pager() {
        var next = find(page, function(item) { return item.text === ">" && item.paintedWidth !== undefined })
        return next ? next.parent.parent : null
    }
    function clickable(item) {
        return find(item, function(kid) { return typeof kid.singleClick === "function" })
    }
    function go(index) {
        var bar = tabBar()
        if (bar && bar.visible) {
            clickable(find(bar, function(item) { return item.link !== undefined && item.link.index === index })).clicked(null)
        } else {
            clickable(pager().children[index > page.currentPageIndex ? 2 : 0]).clicked(null)
        }
    }
    function report(stage) {
        var bar = tabBar()
        var row = pager()
        var picture = find(stream, function(item) { return item.sourceSize !== undefined })
        var line = find(stream, function(item) { return item.paintedWidth !== undefined && item.text !== undefined })
        console.log("C300X_STREAM_QT4 " + JSON.stringify({stage: stage, shown: stream.shown, visible: stream.visible,
            playing: stream.playing, wanted: stream.wanted, reason: stream.reason, camera: stream.camera,
            area: box(stream), picture: picture.status, pictureShown: picture.visible, pictureSource: String(picture.source),
            textShown: line.visible, button: box(page.backButton), title: page.headerLabel, index: page.currentPageIndex,
            pages: page.pageCount, tabs: bar && bar.visible ? box(bar) : [], pager: row && row.visible ? box(row) : [],
            active: page.pageActive, online: page.dashboardOnline, alert: c300xAlerts.notice ? c300xAlerts.notice.title : ""}))
    }
    Timer {
        property int step: 0
        interval: 250; repeat: true; running: true
        onTriggered: {
            step++
            if (step === 1) { page.aboutToShow(); c300xAlerts.preempt() }
            if (step === 8) {
                stream = find(page, function(item) { return typeof item.rekey === "function" })
                if (!stream) { console.log("C300X_STREAM_QT4_MISSING"); running = false; return }
                report("page")
                askAgent("/probe/frame/page")
            }
            if (step === @PLAY@) askAgent("/probe/play")
            if (step === @SHOT@) { report("playing"); askAgent("/probe/frame/playing") }
            if (step === @TAP@) { report("before tap"); find(stream, function(item) { return item.hoverEnabled !== undefined }).clicked(null); report("tap") }
            if (step === @NEXT@) { report("before next"); go(1); report("next") }
            if (@NEXT@ > 0 && step === @NEXT@ + 4) { askAgent("/probe/frame/next"); go(0); report("back") }
            if (@NEXT@ > 0 && step === @NEXT@ + 6) { report("back again"); askAgent("/probe/frame/back") }
            if (step === @ALERT@) { report("before alert"); askAgent("/probe/alert") }
            if (@ALERT@ > 0 && step === @ALERT@ + 12) { report("alert"); askAgent("/probe/frame/alert") }
            if (step === @OFF@) { report("before off"); page.handleScreenOff(); report("off") }
            if (step === @LAST@) { report("last"); askAgent("/probe/frame/last"); console.log("C300X_STREAM_QT4_DONE"); running = false }
        }
    }
}
