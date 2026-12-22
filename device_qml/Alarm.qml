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
    headerLabel: uiText("alarm") + trsl.empty
    onVisibleChanged: {
        if (visible) {
            startStatusWatch()
        } else {
            pausePage()
        }
    }

    property string uiLanguage: trsl.language
    property string pinCode: ""
    property string alarmRawState: "unknown"
    property bool alarmConfigured: false
    property string selectedCommand: "arm_home"
    property variant alarmCommands: ["arm_home", "arm_away", "arm_night"]
    property variant alarmCommandDetails: []
    property variant alarmOpenSensors: []
    property int alarmOpenSensorCount: 0
    property bool selectedCommandReady: true
    property bool selectedCommandBlockedBySensors: false
    property string selectedCommandStatus: ""
    property int alarmDelayRemaining: 0
    property bool bypassOffered: false
    property bool bypassUnlisted: false
    property string commandFeedback: ""
    property string commandFeedbackColor: "#c7d0d9"
    property bool feedbackColorsEnabled: c300xDisplayPreferences.feedbackEnabled
    property string activeFeedbackCommand: ""
    property variant alarmPageItem: null
    property bool preventReturnToHomepage: true
    property real lastStatusRefreshMs: 0
    property bool alarmOnline: false
    property bool commandPending: false
    property string commandAwaitedState: ""
    property bool commandInFlight: false
    property bool quickActionPending: false
    property int quickActionGeneration: 0
    property bool pinRequested: false
    property bool pageActive: false
    property bool watchFailed: false
    property int runtimeGeneration: 0
    property int statusGeneration: 0

    Connections {
        target: global.screenState
        onStateChangedInt: page.screenStateChanged(new_state)
    }

    Timer {
        id: modeFeedbackTimer
        interval: 1000
        repeat: false
        onTriggered: activeFeedbackCommand = ""
    }

    function aboutToShow() {
        c300xDisplayPreferences.load()
        pageActive = true
        status.held = false
        activeFeedbackCommand = ""
        clearCommandFeedback()
        startStatusWatch()
    }

    function handleScreenOff() {
        pausePage()
        lastStatusRefreshMs = 0
        return preventReturnToHomepage
    }

    function screenStateChanged(state) {
        if (state !== ScreenState.ScreenOff && page.visible && !pageActive) aboutToShow()
    }

    function aboutToHide() {
        pausePage()
    }

    function pausePage() {
        pageActive = false
        runtimeGeneration += 1
        Api.cancelPageCommands(page)
        clearPin()
        pinRequested = false
        commandPending = false
        commandAwaitedState = ""
        commandInFlight = false
        quickActionPending = false
        alarmOnline = false
        delayedStatusRefresh.stop()
        stopStatusWatch()
        lastStatusRefreshMs = 0
    }

    function startStatusWatch() {
        pageActive = true
        watchFailed = false
        Api.startEventWatch(handleStatusEvent, page, ["alarm", "notifications", "display_bridge.state"])
    }

    function stopStatusWatch() {
        Api.stopEventWatch(page)
    }

    function refreshAlarmStatus(force) {
        var now = Date.now()
        if (!force && now - lastStatusRefreshMs < 500) {
            return
        }
        lastStatusRefreshMs = now
        if (force) Api.invalidateSharedRead("/ui/state")
        Api.status(status, page, alarmState, activeSince)
    }

    function handleStatusEvent(event) {
        if (event && event.topic === "connection.error") {
            watchFailed = true
            alarmOnline = false
            alarmState.text = uiText("offline")
            activeSince.text = ""
            clearPin()
            return
        }
        if (event && event.topic === "watch.sync") {
            refreshAlarmStatus(false)
            return
        }
        if (event && event.topic === "watch.change") {
            activeFeedbackCommand = ""
            clearCommandFeedback()
            refreshAlarmStatus(true)
        }
    }

    function appendDigit(digit) {
        if (keypadVisible() && !commandPending && pinCode.length < 10) {
            pinCode = pinCode + digit
        }
    }

    function clearPin() {
        pinCode = ""
    }

    function setCommandFeedback(key, command, color) {
        commandFeedback = uiText(key)
        if (command && command.length > 0) {
            commandFeedback = commandFeedback + ": " + commandLabel(command)
        }
        commandFeedbackColor = color
        flashCommandButton(command, color)
        Api.setStatus(status, commandFeedback, color, key === "checking" || key === "sending" || key === "ready_to_arm")
    }

    function flashCommandButton(command, color) {
        if (!command || command.length === 0) {
            return
        }
        activeFeedbackCommand = command
        commandFeedbackColor = color
        modeFeedbackTimer.restart()
    }

    function clearCommandFeedback() {
        commandFeedback = ""
    }

    function refreshSoon() {
        delayedStatusRefresh.restart()
    }

    function setAlarmDelayRemaining(seconds) {
        var value = parseInt(seconds || 0, 10)
        if (isNaN(value)) {
            value = 0
        }
        alarmDelayRemaining = Math.max(0, value)
    }

    function pinMask() {
        return Array(pinCode.length + 1).join("*")
    }

    function commandLabel(command) {
        if (command === "arm_home") return uiText("armed_home")
        if (command === "arm_away") return uiText("armed_away")
        if (command === "arm_night") return uiText("armed_night")
        if (command === "arm_custom_bypass") return uiText("armed_custom_bypass")
        if (command === "arm_vacation") return uiText("armed_vacation")
        if (command === "disarm") return uiText("disarmed")
        return command
    }

    function commandTargetState(command) {
        if (command === "arm_home") return "armed_home"
        if (command === "arm_away") return "armed_away"
        if (command === "arm_night") return "armed_night"
        if (command === "arm_custom_bypass") return "armed_custom_bypass"
        if (command === "arm_vacation") return "armed_vacation"
        if (command === "disarm") return "disarmed"
        return ""
    }

    function isArmCommand(command) {
        return command.indexOf("arm_") === 0
    }

    function stateLabel() {
        if (alarmRawState === "disarmed") return uiText("disarmed")
        if (alarmRawState === "armed_home") return uiText("armed_home")
        if (alarmRawState === "armed_away") return uiText("armed_away")
        if (alarmRawState === "armed_night") return uiText("armed_night")
        if (alarmRawState === "armed_custom_bypass") return uiText("armed_custom_bypass")
        if (alarmRawState === "armed_vacation") return uiText("armed_vacation")
        if (alarmRawState === "arming") return uiText("arming")
        if (alarmRawState === "pending") return uiText("pending")
        if (alarmRawState === "triggered") return uiText("triggered")
        if (alarmRawState === "unavailable") return uiText("offline")
        return uiText("unknown")
    }

    function isArmedState() {
        return alarmRawState === "armed_home"
            || alarmRawState === "armed_away"
            || alarmRawState === "armed_night"
            || alarmRawState === "armed_custom_bypass"
            || alarmRawState === "armed_vacation"
    }

    function selectCommand(command) {
        if (!alarmOnline || commandPending || !Api.contains(alarmCommands, command)) return
        if (selectedCommand !== command) {
            bypassOffered = false
            clearPin()
        }
        selectedCommand = command
        pinRequested = commandRequiresPin(command)
        flashCommandButton(command, "#f1c40f")
        refreshCommandReadiness()
        if (!selectedCommandReady) {
            if (command.indexOf("arm_") === 0) {
                setCommandFeedback("checking", command, "#f1c40f")
                Api.alarmCheck(command, status, page)
            } else {
                setCommandFeedback("not_ready_to_arm", command, "#ff6b6b")
            }
            return
        }
        if (!commandRequiresPin(command)) {
            executeCommand(command, false)
        } else {
            setCommandFeedback("pin_required", command, "#f1c40f")
        }
    }

    function commandRequiresPin(command) {
        return Api.alarmCommandRequiresCode(alarmCommandDetails, command)
    }

    function submitPin() {
        executeCommand(selectedCommand, false)
    }

    function keypadVisible() {
        return alarmOnline && commandRequiresPin(selectedCommand)
            && (pinRequested || alarmRawState === "pending" || alarmRawState === "triggered")
    }

    function statusApplied(previousState, previousCommand) {
        var continuingDisarm = previousState === "pending" && alarmRawState === "triggered"
            && previousCommand === "disarm" && selectedCommand === "disarm" && commandRequiresPin("disarm")
        if (!continuingDisarm && (previousState !== alarmRawState || previousCommand !== selectedCommand)) {
            clearPin()
            pinRequested = false
        }
        if ((alarmRawState === "pending" || alarmRawState === "triggered")
                && Api.contains(alarmCommands, "disarm")) {
            // Digits typed for arming are no disarm code.
            if (selectedCommand !== "disarm") clearPin()
            selectedCommand = "disarm"
        }
    }

    function executeCommand(command, force) {
        if (!alarmOnline || commandPending || !Api.contains(alarmCommands, command)) return
        if (!alarmConfigured) {
            Api.setStatus(status, uiText("alarm_not_configured"), "#ff6b6b")
            return
        }
        if (alarmCommands.length === 0) {
            Api.setStatus(status, uiText("no_mode_available"), "#f1c40f")
            return
        }
        refreshCommandReadiness()
        if (!force && !selectedCommandReady) {
            setCommandFeedback("not_ready_to_arm", command, "#ff6b6b")
            return
        }
        var needsPin = commandRequiresPin(command)
        if (needsPin && pinCode.length === 0) {
            setCommandFeedback("pin_required", command, "#f1c40f")
            return
        }
        var code = needsPin ? pinCode : ""
        pinCode = ""
        selectedCommand = command
        flashCommandButton(command, "#f1c40f")
        if (force) {
            bypassOffered = false
        }
        setCommandFeedback(force ? "bypass_open_sensors" : "sending", command, "#f1c40f")
        Api.alarmCommand(command, code, status, page, alarmState, activeSince, force)
    }

    function modeBackground(command) {
        return selectedCommand === command ? "images/settings/list_btn.svg" : "images/settings/act_btn.svg"
    }

    function modeReadyColor(command) {
        return Api.alarmCommandReady(alarmCommandDetails, command) ? "#58d68d" : "#ff6b6b"
    }

    function modeReadyIndicatorVisible(command) {
        return alarmOnline && isArmCommand(command) && commandTargetState(command) !== alarmRawState
    }

    function statusText() {
        return feedbackColorsEnabled || !status.optionalFeedback ? status.text : ""
    }

    function modeFeedbackVisible(command) {
        return feedbackColorsEnabled && activeFeedbackCommand === command
    }

    function modeFeedbackColor(command) {
        if (!modeFeedbackVisible(command)) {
            return "transparent"
        }
        if (commandFeedbackColor === "#f1c40f") {
            return "#f1c40f"
        }
        if (commandFeedbackColor === "#58d68d") {
            return "#58d68d"
        }
        if (commandFeedbackColor === "#ff6b6b" || !Api.alarmCommandReady(alarmCommandDetails, command)) {
            return "#ff6b6b"
        }
        return "#58d68d"
    }

    function refreshCommandReadiness() {
        selectedCommandReady = Api.alarmCommandReady(alarmCommandDetails, selectedCommand)
        selectedCommandBlockedBySensors = Api.alarmCommandHasBlockers(alarmCommandDetails, selectedCommand)
        selectedCommandStatus = selectedCommandReady ? "" : Api.alarmBlockingText(alarmCommandDetails, selectedCommand, page)
    }

    function feedbackTitle() {
        if (!alarmOnline) return uiText("offline")
        if (commandPending) return uiText("sending")
        if (!alarmConfigured) return uiText("alarm_not_configured")
        if (alarmCommands.length === 0) return uiText("no_mode_available")
        if (bypassVisible()) return uiText("not_ready_to_arm")
        if (isArmedState()) return commandLabel(Api.commandForState(alarmRawState))
        return stateLabel()
    }

    function feedbackDetail() {
        if (!alarmOnline) return ""
        if (!alarmConfigured || alarmCommands.length === 0) return ""
        if (alarmRawState === "triggered") {
            if (pinCode.length > 0) return commandLabel(selectedCommand) + "  " + uiText("pin_label") + ": " + pinMask()
            var sensors = Api.alarmOpenSensorsText(page)
            if (sensors.length > 0) return sensors
            return commandLabel(selectedCommand)
        }
        if (bypassVisible()) return selectedCommandStatus
        var timer = alarmDelayRemaining > 0 ? alarmDelayRemaining + " " + uiText("seconds_short") : ""
        var pin = pinCode.length > 0 ? uiText("pin_label") + ": " + pinMask() : ""
        if (timer.length > 0 && pin.length > 0) {
            return timer + "  " + commandLabel(selectedCommand) + "  " + pin
        }
        if (pinCode.length > 0) {
            return commandLabel(selectedCommand) + "  " + pin
        }
        if (alarmRawState === "disarmed") {
            var sensors = Api.alarmOpenSensorsText(page)
            if (sensors.length > 0) return sensors
            if (!selectedCommandReady && selectedCommandStatus.length > 0) return selectedCommandStatus
            return uiText("sensor_ok")
        }
        if (commandRequiresPin(selectedCommand)) {
            if (timer.length > 0) return timer + "  " + commandLabel(selectedCommand)
            return uiText("pin_label") + ":"
        }
        if (timer.length > 0) return timer + "  " + commandLabel(selectedCommand)
        if (!selectedCommandReady) return commandLabel(selectedCommand)
        if (isArmedState()) return ""
        return uiText("ready_to_arm") + ": " + commandLabel(selectedCommand)
    }

    function feedbackColor() {
        if (!alarmOnline) return "#f1c40f"
        if (commandPending) return "#f1c40f"
        if (alarmRawState === "triggered") return "#ff6b6b"
        if (!alarmConfigured || bypassVisible()) return "#ff6b6b"
        if (alarmRawState === "arming" || alarmRawState === "pending") return "#f1c40f"
        if (alarmRawState === "unavailable" || alarmRawState === "unknown") return "#f1c40f"
        return "#58d68d"
    }

    function bypassVisible() {
        return bypassOffered && selectedCommandBlockedBySensors && selectedCommand.indexOf("arm_") === 0
    }

    function keyBackground(pressed) {
        return pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
    }

    function alarmPageItemName() {
        if (!alarmPageItem) return ""
        if (alarmPageItem.name_key === "stair_light" || alarmPageItem.entity_id === "stair_light") return uiText("stair_light")
        return alarmPageItem.name || alarmPageItem.entity_id || uiText("action")
    }

    function alarmPageItemDetail() {
        return alarmPageItem ? (alarmPageItem.state_label || "") : ""
    }

    function alarmPageItemColor() {
        if (alarmPageItem && alarmPageItem.color && alarmPageItem.color.length > 0) return alarmPageItem.color
        if (alarmPageItem && alarmPageItem.kind === "switch" && alarmPageItem.state) return "#58d68d"
        if (alarmPageItem && alarmPageItem.kind === "entity" && alarmPageItem.state) return "#58d68d"
        return "white"
    }

    function executeAlarmPageItem() {
        if (!alarmOnline || !alarmPageItem || commandPending || quickActionPending) return
        if (alarmPageItem.kind === "button" || alarmPageItem.kind === "switch") {
            Api.dashboardAction(alarmPageItem, status, page, false)
            return
        }
        Api.setStatus(status, alarmPageItemDetail(), alarmPageItemColor())
    }

    function stateColor() {
        if (!alarmOnline) return "#f1c40f"
        if (alarmRawState === "triggered") return "#ff6b6b"
        if (alarmRawState === "arming" || alarmRawState === "pending") return "#f1c40f"
        if (alarmRawState === "unavailable" || alarmRawState === "unknown") return "#f1c40f"
        return "white"
    }

    function modeColumnCount() {
        if (alarmCommands.length <= 0) return 1
        if (alarmCommands.length <= 4) return alarmCommands.length
        return 4
    }

    function modeRowCount() {
        return alarmCommands.length <= modeColumnCount() ? 1 : 2
    }

    function uiText(key) {
        return I18n.text(uiLanguage, key)
    }

    Timer {
        interval: 10000
        repeat: false
        running: pageActive && quickActionPending
        onTriggered: {
            quickActionGeneration += 1
            Api.cancelPageCommands(page, "quickActionGeneration")
            quickActionPending = false
            Api.setStatus(status, uiText("action_error"), "#ff6b6b")
            refreshAlarmStatus(true)
        }
    }

    Timer {
        interval: 10000
        repeat: false
        running: pageActive && commandPending
        onTriggered: {
            runtimeGeneration += 1
            Api.cancelPageCommands(page)
            commandPending = false
            commandAwaitedState = ""
            commandInFlight = false
            setCommandFeedback("alarm_command_error", selectedCommand, "#ff6b6b")
            refreshAlarmStatus(true)
        }
    }

    Timer {
        interval: 5000
        repeat: false
        running: pageActive && watchFailed
        onTriggered: {
            if (Api.eventWatchActive(page)) {
                watchFailed = false
                refreshAlarmStatus(true)
            } else {
                startStatusWatch()
            }
        }
    }

    Timer {
        interval: 1000
        repeat: true
        running: pageActive && alarmOnline && alarmDelayRemaining > 0
        onTriggered: setAlarmDelayRemaining(alarmDelayRemaining - 1)
    }

    Timer {
        id: delayedStatusRefresh
        interval: 700
        repeat: false
        // Forced: this fires after a command, so the new state must be
        // fetched even if an event refresh just ran. Going through
        // refreshAlarmStatus is what keeps lastStatusRefreshMs updated, so
        // guarded callers dedupe against this fetch instead of ignoring it.
        onTriggered: refreshAlarmStatus(true)
    }

    Column {
        anchors.top: header.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.topMargin: 16
        anchors.leftMargin: 40
        anchors.rightMargin: 40
        spacing: 6

        Item {
            width: parent.width
            height: 50

            Image {
                anchors.fill: parent
                source: "images/settings/medium_list_btn.svg"
                fillMode: Image.Stretch
            }

            UbuntuLightText {
                id: alarmState
                textFormat: Text.PlainText
                text: "..."
                color: stateColor()
                font.pixelSize: 30
                anchors.left: parent.left
                anchors.leftMargin: 76
                anchors.right: activeSince.left
                anchors.rightMargin: 12
                elide: Text.ElideRight
                anchors.verticalCenter: parent.verticalCenter
            }

            Image {
                source: "images/keylock_icon-small.svg"
                width: 40
                height: 40
                fillMode: Image.PreserveAspectFit
                anchors.left: parent.left
                anchors.leftMargin: 22
                anchors.verticalCenter: parent.verticalCenter
            }

            UbuntuLightText {
                id: activeSince
                textFormat: Text.PlainText
                text: ""
                color: "#c7d0d9"
                font.pixelSize: 17
                anchors.right: parent.right
                anchors.rightMargin: 22
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        Grid {
            id: modeGrid
            width: parent.width
            height: visible ? (modeRowCount() * 38) + ((modeRowCount() - 1) * spacing) : 0
            visible: alarmCommands.length > 0
            spacing: 8
            columns: modeColumnCount()
            property int columnCount: modeColumnCount()
            property int cellWidth: (width - (spacing * (columnCount - 1))) / columnCount

            Repeater {
                model: alarmCommands

                Item {
                    width: modeGrid.cellWidth
                    height: 38

                    Image {
                        anchors.fill: parent
                        source: modeBackground(modelData)
                        fillMode: Image.Stretch
                    }

                    Rectangle {
                        anchors.fill: parent
                        anchors.margins: 3
                        radius: 4
                        visible: modeFeedbackVisible(modelData)
                        color: modeFeedbackColor(modelData)
                        opacity: 0.55
                    }

                    UbuntuLightText {
                        text: commandLabel(modelData) + trsl.empty
                        color: "white"
                        font.pixelSize: 16
                        anchors.centerIn: parent
                    }

                    Rectangle {
                        width: 10
                        height: 10
                        radius: 5
                        visible: modeReadyIndicatorVisible(modelData)
                        color: modeReadyColor(modelData)
                        anchors.left: parent.left
                        anchors.leftMargin: 12
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    BeepingMouseArea {
                        anchors.fill: parent
                        enabled: alarmOnline && !commandPending
                        onClicked: selectCommand(modelData)
                    }
                }
            }
        }

        Item {
            width: parent.width
            height: 204

            Grid {
                id: keypad
                visible: keypadVisible()
                columns: 3
                spacing: 6
                property int keyWidth: 132
                property int keyHeight: 38
                width: (columns * keyWidth) + ((columns - 1) * spacing)
                height: (4 * keyHeight) + (3 * spacing)

                Repeater {
                    model: ["1", "2", "3", "4", "5", "6", "7", "8", "9", "C", "0", "OK"]

                    Item {
                        width: keypad.keyWidth
                        height: keypad.keyHeight

                        Image {
                            anchors.fill: parent
                            source: keyBackground(keyMouse.pressed)
                            fillMode: Image.Stretch
                        }

                        UbuntuLightText {
                            text: modelData + trsl.empty
                            color: "white"
                            font.pixelSize: modelData === "OK" ? 17 : 22
                            anchors.centerIn: parent
                        }

                        BeepingMouseArea {
                            id: keyMouse
                            anchors.fill: parent
                            enabled: !commandPending && alarmOnline
                            onClicked: {
                                if (modelData === "C") {
                                    clearPin()
                                } else if (modelData === "OK") {
                                    submitPin()
                                } else {
                                    appendDigit(modelData)
                                }
                            }
                        }
                    }
                }
            }

            Column {
                anchors.right: parent.right
                width: keypad.visible ? parent.width - keypad.width - 20 : parent.width
                height: parent.height
                spacing: 8

                Item {
                    width: parent.width
                    height: visible ? 50 : 0
                    visible: alarmPageItem ? true : false

                    Image {
                        anchors.fill: parent
                        source: keyBackground(stairMouse.pressed)
                        fillMode: Image.Stretch
                    }

                    UbuntuLightText {
                        text: alarmPageItemName() + trsl.empty
                        textFormat: Text.PlainText
                        color: "white"
                        font.pixelSize: alarmPageItemName().length > 18 ? 17 : 20
                        elide: Text.ElideRight
                        anchors.left: parent.left
                        anchors.leftMargin: 14
                        anchors.right: parent.right
                        anchors.rightMargin: 14
                        anchors.top: parent.top
                        anchors.topMargin: alarmPageItemDetail().length > 0 ? 5 : 13
                    }

                    UbuntuLightText {
                        text: alarmPageItemDetail() + trsl.empty
                        textFormat: Text.PlainText
                        color: alarmPageItemColor()
                        font.pixelSize: 13
                        visible: alarmPageItemDetail().length > 0
                        elide: Text.ElideRight
                        anchors.left: parent.left
                        anchors.leftMargin: 14
                        anchors.right: parent.right
                        anchors.rightMargin: 14
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 4
                    }

                    BeepingMouseArea {
                        id: stairMouse
                        anchors.fill: parent
                        enabled: alarmOnline && !commandPending && !quickActionPending
                        onClicked: executeAlarmPageItem()
                    }
                }

                Item {
                    width: parent.width
                    height: parent.height - (alarmPageItem ? 58 : 0) - (bypassVisible() ? 44 : 0) - 46

                    Image {
                        anchors.fill: parent
                        source: "images/settings/act_btn.svg"
                        fillMode: Image.Stretch
                    }

                    UbuntuLightText {
                        text: feedbackTitle() + trsl.empty
                        textFormat: Text.PlainText
                        color: feedbackColor()
                        font.pixelSize: 15
                        anchors.left: parent.left
                        anchors.leftMargin: 18
                        anchors.right: parent.right
                        anchors.rightMargin: 14
                        elide: Text.ElideRight
                        anchors.top: parent.top
                        anchors.topMargin: 10
                    }

                    Flickable {
                        anchors.left: parent.left
                        anchors.leftMargin: 18
                        anchors.right: parent.right
                        anchors.rightMargin: 14
                        anchors.top: parent.top
                        anchors.topMargin: 36
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 8
                        clip: true
                        contentWidth: width
                        contentHeight: detailText.height
                        flickableDirection: Flickable.VerticalFlick

                        UbuntuLightText {
                            id: detailText
                            textFormat: Text.PlainText
                            width: parent.width
                            text: feedbackDetail() + trsl.empty
                            color: "white"
                            font.pixelSize: 16
                            wrapMode: Text.Wrap
                        }
                    }
                }

                Item {
                    width: parent.width
                    height: bypassVisible() ? 36 : 0
                    visible: bypassVisible()

                    Image {
                        anchors.fill: parent
                        source: keyBackground(bypassMouse.pressed)
                        fillMode: Image.Stretch
                    }

                    UbuntuLightText {
                        text: uiText("bypass_open_sensors") + trsl.empty
                        color: "white"
                        font.pixelSize: 16
                        anchors.centerIn: parent
                    }

                    BeepingMouseArea {
                        id: bypassMouse
                        anchors.fill: parent
                        enabled: alarmOnline && !commandPending
                        onClicked: executeCommand(selectedCommand, true)
                    }
                }

                Item {
                    id: status
                    property string text: ""
                    property color color: "#c7d0d9"
                    property bool optionalFeedback: false
                    property bool held: false
                    Timer { interval: 30000; running: status.held; onTriggered: status.held = false }
                    width: parent.width
                    height: 38
                    clip: true
                    Image {
                        anchors.fill: parent
                        visible: statusLine.text !== ""
                        source: "images/settings/act_btn.svg"
                        fillMode: Image.Stretch
                    }
                    Rectangle {
                        x: 8; y: 8; width: 4; height: 22
                        visible: statusLine.text !== ""
                        color: feedbackColorsEnabled || !alarmOnline ? status.color : "#c7d0d9"
                    }
                    UbuntuLightText {
                        id: statusLine
                        anchors.fill: parent
                        anchors.leftMargin: 20
                        anchors.rightMargin: 8
                        text: statusText()
                        textFormat: Text.PlainText
                        color: "white"
                        font.pixelSize: 16
                        verticalAlignment: Text.AlignVCenter
                        wrapMode: Text.Wrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                    }
                }
            }
        }
    }
}
