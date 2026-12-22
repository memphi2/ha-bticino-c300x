import QtQuick 1.1
import Components 1.0
import Components.Styles 1.0
import BtObjects 2.0
import "js/c300x_ha.js" as Api
import "js/c300x_i18n.js" as I18n

Page {
    id: page
    showBackButton: true
    onBackClicked: {
        if (liveView.shown) liveView.close()
        else if (notificationsOpen) notificationsOpen = false
        else if (selectedItem) selectedItem = null
        else if (morePagesOpen) morePagesOpen = false
        else tabView.activateTab(homePage)
    }
    headerLabel: headerTitle(notificationsOpen ? uiText("notifications") : selectedItem ? itemName(selectedItem) : morePagesOpen ? uiText("more") : pageTitle.length > 0 ? pageTitle : uiText("home_assistant")) + trsl.empty

    property string uiLanguage: trsl.language
    property bool feedbackColorsEnabled: c300xDisplayPreferences.feedbackEnabled
    property variant dashboardPages: []
    property variant pageTitles: []
    property variant badges: []
    property variant items: []
    property variant energy: ({})
    property variant agenda: ({})
    property variant visits: []
    property variant leaveHome: ({})
    property variant situations: ({})
    property bool agendaVisible: false
    property bool leaveHomeVisible: false
    property bool situationsVisible: false
    property int currentPageIndex: 0
    onCurrentPageIndexChanged: scroll.contentY = 0
    property int pageCount: 0
    property bool energyVisible: false
    property bool preventReturnToHomepage: true
    property bool decimalComma: false
    property string pageTitle: ""
    property string pageLabel: ""
    property bool tabNavigation: false
    property bool morePagesOpen: false
    property bool weatherVisible: false
    property string weatherCondition: ""
    property string weatherConditionKey: ""
    property string weatherTemperature: ""
    property string weatherHumidity: ""
    property string weatherWind: ""
    property variant weatherForecast1: ({})
    property variant weatherForecast2: ({})
    property string weatherSunrise: ""
    property string weatherSunset: ""
    property string weatherUpdated: ""
    property string weatherColor: "#58d68d"
    property variant selectedItem: null
    property bool detailOpen: selectedItem ? true : false
    property bool selectedUsable: selectedItem ? selectedItem.available !== false : false
    property string detailSection: ""
    property string armedCommand: ""
    property variant detailSections: Api.dashboardDetailSections(selectedItem)
    property variant detailControls: Api.dashboardListControls(selectedItem, detailSection)
    property bool dashboardOnline: false
    property bool dashboardLoading: false
    property bool dashboardRefreshAgain: false
    property bool pageActive: false
    onPageActiveChanged: refreshFeedbackExpiry()
    property bool watchFailed: false
    property int runtimeGeneration: 0
    property string pendingEntity: ""
    property bool controlInFlight: false
    property int commandGeneration: 0
    property variant controlFeedback: []
    onControlFeedbackChanged: scheduleFeedbackExpiry()
    onPendingEntityChanged: if (pageActive && pendingEntity.length > 0) pendingExpiry.restart()
    property bool interactionActive: false
    property variant pendingSettling: []
    property bool feedbackDue: false
    function controlFree(item) {
        if (pendingEntity.length === 0) return true
        if (controlInFlight) return false
        return !item || (pendingEntity !== item.entity_id && pendingSettling.indexOf(item.entity_id) < 0)
    }
    // A refresh reassigns the whole item list, so every visible tile re-evaluates
    // its bindings. Doing that inside a flick drops frames on the device, and the
    // existing interactionActive gate only covers a dragged slider. This gate
    // holds back the request only. A response already in flight is applied, so a
    // command confirmation can never be stranded behind a long gesture.
    property bool listScrolling: scroll.moving || details.moving || notificationDetails.moving
    onListScrollingChanged: replayDeferredRefresh()
    property variant notifications: []
    property bool notificationsOpen: false

    Connections {
        target: global.screenState
        onStateChangedInt: page.screenStateChanged(new_state)
    }

    function notificationAction(item, actionId) {
        var command = {revision: item.revision, action_id: actionId === undefined ? null : actionId}
        Api.dashboardControl({entity_id: "notification." + item.id}, {command: ""}, JSON.stringify(command), status, page)
    }

    function notificationSymbol(item) {
        return item.icon === "warning" ? "!" : item.icon === "calendar" ? "\u25a6" : "i"
    }

    function notificationColor(item) {
        return item.priority === "urgent" ? "#ff6b6b" : item.priority === "important" ? "#f1c40f" : "white"
    }

    function aboutToShow() {
        c300xDisplayPreferences.load()
        pageActive = true
        status.held = false
        startWatch()
    }

    function hidden() {
        aboutToHide()
    }

    function aboutToHide() {
        optionalPages.visitExpanded = false
        liveView.leave()
        if (pendingEntity) Api.setDashboardFeedback(page, pendingEntity, "state_unconfirmed")
        pageActive = false
        morePagesOpen = false
        armedCommand = ""
        runtimeGeneration += 1
        dashboardLoading = false
        dashboardRefreshAgain = false
        dashboardOnline = false
        pendingEntity = ""
        pendingSettling = []
        controlInFlight = false
        interactionActive = false
        Api.stopDashboardRuntime()
    }

    function handleScreenOff() {
        aboutToHide()
        return preventReturnToHomepage
    }

    function screenStateChanged(state) {
        if (state !== ScreenState.ScreenOff && page.visible && !pageActive && !liveView.shown) aboutToShow()
    }

    function startWatch() {
        watchFailed = false
        Api.startEventWatch(function(event) {
            if (event.topic === "connection.error") {
                watchFailed = true
                dashboardOnline = false
                Api.setStatus(status, uiText("stale_state"), "#f1c40f", false, true)
            } else {
                Api.dashboard(status, page)
            }
        }, page, ["alarm", "notifications", "display_bridge.state", "media.closed"])
    }

    function refreshSelectedItem() {
        if (!selectedItem) return
        var current = items
        for (var i = 0; i < current.length; i++) {
            if (current[i].entity_id === selectedItem.entity_id) {
                selectedItem = current[i]
                if (armedCommand !== "" && Api.dashboardControlByCommand(selectedItem, armedCommand) === null) armedCommand = ""
                return
            }
        }
        selectedItem = null
    }

    function controlLabel(control) {
        if (control.command === "open_cover") return "\u2191"
        if (control.command === "stop_cover") return "\u25a0"
        if (control.command === "close_cover") return "\u2193"
        if (control.command === "media_previous_track") return "\u25c0\u25c0"
        if (control.command === "media_next_track") return "\u25b6\u25b6"
        if (control.command === "media_play_pause") return control.playing === true ? "\u25ae\u25ae" : "\u25b6"
        return uiText(control.command)
    }

    function controlValueUnset(control) {
        // A JSON null stored in a variant property reads back as undefined in
        // QtQuick 1.1, so both spellings mean "no value".
        return control.value === null || control.value === undefined
    }

    function controlValue(control) {
        return controlValueUnset(control) ? "?" : numberText(control, control.value)
    }

    function localNumber(value) {
        var text = String(value)
        return decimalComma ? text.replace(".", ",") : text
    }

    function numberText(control, value) {
        var shown = control.command === "percentage" ? Math.floor(Number(value) + 0.0001) : value
        return localNumber(shown) + (control.unit ? " " + control.unit : "")
    }

    function optionLabel(control, option, position) {
        if (control.labels && position < control.labels.length) return String(control.labels[position])
        if (control.command === "option" || control.command === "preset_mode" || control.command === "source" || control.command === "sound_mode" || control.command === "effect" || control.command === "fan_speed") return String(option)
        var key = (control.command === "color" ? "color_" : "mode_") + String(option)
        var label = uiText(key)
        return label === key ? String(option) : label
    }

    function detailState(item) {
        if (!item) return ""
        if (!dashboardOnline) return uiText("stale_state")
        if (item.available === false) return uiText("offline")
        var detail = item.details || {}
        if (detail.type === "lock" || detail.type === "vacuum") return ""
        if (detail.activity) return uiText("activity_" + detail.activity)
        return detail.type === "sensor" || detail.type === "binary_sensor" ? "" : detail.state_label || ""
    }

    function detailColor(item) {
        if (!dashboardOnline || !item || item.available === false) return "#f1c40f"
        var activity = item.details ? item.details.activity : ""
        if (activity === "heating" || activity === "preheating") return "#f1c40f"
        if (activity === "cooling") return "#65d7e5"
        return itemColor(item)
    }

    function detailValue(item) {
        if (!item || !item.details) return ""
        if (item.available === false) return "?"
        return item.details.value + (item.details.unit ? " " + item.details.unit : "")
    }

    function feedbackKey(item) {
        if (!item) return ""
        if (pendingEntity === item.entity_id && controlInFlight) return "sending"
        var feedback = controlFeedback
        for (var i = feedback.length - 1; i >= 0; i--) {
            if (feedback[i].entity_id === item.entity_id) return Api.feedbackState(feedback[i])
        }
        return ""
    }

    function feedbackText(item) {
        if (!dashboardOnline) return uiText("stale_state")
        var key = feedbackKey(item)
        return key ? uiText(key) : ""
    }

    function readingColor(item) {
        // A tile line carries the entity reading, so a state_confirmed must not
        // tint it for as long as the entry lives. Only transient states colour
        // the reading.
        if (!dashboardOnline || item.available === false) return "#f1c40f"
        if (!feedbackColorsEnabled) return "#c7d0d9"
        var key = feedbackKey(item)
        if (key === "action_error") return "#ff6b6b"
        if (key === "sending" || key === "state_unconfirmed") return "#f1c40f"
        return "#c7d0d9"
    }

    function feedbackColor(item) {
        var key = feedbackKey(item)
        if (dashboardOnline && !feedbackColorsEnabled) return "#c7d0d9"
        if (!dashboardOnline || key === "state_unconfirmed" || key === "sending") return "#f1c40f"
        if (key === "action_error") return "#ff6b6b"
        return key === "state_confirmed" ? "#58d68d" : "#c7d0d9"
    }

    function statusColor() {
        return feedbackColorsEnabled || !dashboardOnline ? status.color : "#c7d0d9"
    }

    function statusText() {
        return feedbackColorsEnabled || !status.optionalFeedback ? status.text : ""
    }

    function scheduleFeedbackExpiry() {
        if (!feedbackExpiry) return
        feedbackExpiry.stop()
        if (!pageActive) return
        var delay = Api.nextFeedbackDelay(controlFeedback)
        if (delay > 0) {
            feedbackExpiry.interval = delay
            feedbackExpiry.restart()
        }
    }

    function refreshFeedbackExpiry() {
        if (pageActive) Api.expireDashboardFeedback(page)
        scheduleFeedbackExpiry()
    }

    Timer {
        id: feedbackExpiry
        repeat: false
        onTriggered: feedbackDue = true
        onRunningChanged: if (!running && feedbackDue) { feedbackDue = false; refreshFeedbackExpiry() }
    }

    function replayDeferredRefresh() {
        if (listScrolling || dashboardLoading || !dashboardRefreshAgain) return
        dashboardRefreshAgain = false
        Api.dashboard(status, page)
    }

    function expirePendingControl() {
        if (!pendingEntity) return
        commandGeneration += 1
        var more = morePagesOpen
        aboutToHide()
        aboutToShow()
        morePagesOpen = more
    }

    function pressAction(item, control) {
        var guarded = item && item.details && item.details.type === "lock" && (control.command === "unlock" || control.command === "open")
        if (guarded && armedCommand !== control.command) {
            armedCommand = control.command
            return
        }
        armedCommand = ""
        Api.dashboardControl(item, control, null, status, page)
    }

    function openDetails(item) {
        armedCommand = ""
        selectedItem = item
        var white = Api.dashboardControlByCommand(item, "color_temp_kelvin")
        detailSection = white && white.active === false ? "color_mode" : ""
        details.contentY = 0
    }

    function controlLastStep(control) {
        return Math.floor((control.max - control.min) / control.step + 0.000000001)
    }

    function adjustControl(item, control, direction) {
        if (controlValueUnset(control)) return
        var steps = Math.round((Number(control.value) - control.min) / control.step) + direction
        steps = Math.max(0, Math.min(controlLastStep(control), steps))
        var value = control.min + steps * control.step
        Api.dashboardControl(item, control, String(Number(value.toFixed(6))), status, page)
    }

    function quickLabel(quick, control) {
        if (quick.steps < 0) return quick.kind === "choice" ? "\u2039" : "-"
        if (quick.steps > 0) return quick.kind === "choice" ? "\u203a" : "+"
        return control ? controlLabel(control) : ""
    }

    function quickUsable(quick, control) {
        return control ? quick.kind !== "number" || !controlValueUnset(control) : false
    }

    function quickAction(item, quick) {
        var control = Api.dashboardControlByCommand(item, quick.command)
        if (!control) return
        if (quick.kind === "number") {
            adjustControl(item, control, quick.steps)
        } else if (quick.kind === "choice") {
            var option = Api.dashboardCycleOption(control, quick.steps)
            if (option !== null) Api.dashboardControl(item, control, option, status, page)
        } else {
            Api.dashboardControl(item, control, null, status, page)
        }
    }

    Timer {
        interval: 5000
        repeat: false
        running: pageActive && watchFailed
        onTriggered: {
            if (Api.eventWatchActive(page)) {
                watchFailed = false
                Api.dashboard(status, page)
            } else {
                startWatch()
            }
        }
    }

    Timer {
        id: pendingExpiry
        interval: 10000
        repeat: false
        running: pageActive && pendingEntity.length > 0
        onTriggered: expirePendingControl()
    }

    function itemName(item) {
        return (item.glyph ? item.glyph + " " : "") + (item.name || item.entity_id || uiText("action"))
    }

    function itemDetail(item) {
        if (item.available === false) return uiText("offline")
        var values = []
        if (item.kind === "switch") values.push(item.state ? uiText("on") : uiText("off"))
        if (item.current_temperature !== undefined && item.current_temperature !== null) {
            values.push(localNumber(item.current_temperature) + " " + (item.temperature_unit || ""))
        }
        var controls = item.controls || []
        for (var i = 0; i < controls.length; i++) {
            if (controls[i].command === "temperature" || controls[i].command === "brightness" || controls[i].command === "position" || controls[i].command === "percentage") {
                values.push(controlLabel(controls[i]) + ": " + controlValue(controls[i]))
            }
        }
        if (values.length > 0) return values.join("   ")
        if (item.kind === "switch") {
            return item.state ? uiText("on") : uiText("off")
        }
        if (item.hasOwnProperty && item.hasOwnProperty("state_label")) {
            return item.state_label
        }
        return item.state_label || uiText("execute")
    }

    function itemColor(item) {
        if (item.color && item.color.length > 0) {
            return item.color
        }
        if (item.kind === "switch" && item.state) {
            return "#58d68d"
        }
        if (item.kind === "entity" && item.state) {
            return "#58d68d"
        }
        return "#c7d0d9"
    }

    function sliderValueText(item) {
        if (item.state_label && item.state_label.length > 0) {
            return item.state_label
        }
        return String(item.value || "")
    }

    function safeNumber(value, fallbackValue) {
        if (value === undefined || value === null || value === "") {
            return fallbackValue
        }
        var numberValue = Number(value)
        if (isNaN(numberValue)) {
            return fallbackValue
        }
        return numberValue
    }

    function badgeColumnCount() {
        if (badges.length <= 0) {
            return 1
        }
        return badges.length < 4 ? badges.length : 4
    }

    function badgeGridHeight() {
        if (badges.length <= 0) {
            return 0
        }
        return Math.ceil(badges.length / badgeColumnCount()) * 54
    }

    function uiText(key) {
        return I18n.text(uiLanguage, key)
    }

    function headerTitle(text) {
        text = String(text || "")
        return text.length > 28 ? text.substring(0, 25) + "..." : text
    }

    function uiWeather(key, fallback) {
        return I18n.weather(uiLanguage, key, fallback)
    }

    function weatherDetailsText() {
        var details = []
        if (weatherHumidity.length > 0) {
            details.push(uiText("humidity") + ": " + weatherHumidity)
        }
        if (weatherWind.length > 0) {
            details.push(uiText("wind") + ": " + weatherWind)
        }
        return details.join("   ")
    }

    function weatherUpdatedText() {
        return weatherUpdated.length > 0 ? uiText("updated") + " " + weatherUpdated : ""
    }

    function weatherConditionText() {
        return weatherCondition
    }

    function weatherSunText() {
        var parts = []
        if (weatherSunrise.length > 0) {
            parts.push(uiText("rise") + ": " + weatherSunrise)
        }
        if (weatherSunset.length > 0) {
            parts.push(uiText("set") + ": " + weatherSunset)
        }
        if (parts.length > 0) {
            return parts.join("   ")
        }
        return weatherUpdatedText()
    }

    function weatherForecastText(item) {
        if (!item || !item.condition_key) {
            return ""
        }
        return uiWeather(item.condition_key, item.condition || "")
    }

    function weatherForecastTemperature(item) {
        return item && item.temperature ? item.temperature : ""
    }

    function weatherForecastTime(item) {
        return item && item.time ? item.time : ""
    }

    Component {
        id: controlOverview
        Item {
            property variant tileItem: parent ? parent.tileItem : ({})
            property bool hasToggle: Api.dashboardControlByCommand(tileItem, "toggle") ? true : false
            property bool controlsEnabled: dashboardOnline && tileItem.available !== false && controlFree(tileItem)
            anchors.fill: parent
            Image {
                anchors.fill: parent
                source: tileTap.pressed ? "images/settings/act_btn_p.svg" : "images/settings/act_btn.svg"
                fillMode: Image.Stretch
            }
            BeepingMouseArea {
                id: tileTap
                anchors.fill: parent
                onClicked: openDetails(tileItem)
            }
            UbuntuLightText {
                anchors.left: parent.left
                anchors.leftMargin: 14
                anchors.right: overviewToggle.left
                anchors.rightMargin: 8
                anchors.top: parent.top
                anchors.topMargin: 9
                text: itemName(tileItem) + trsl.empty
                textFormat: Text.PlainText
                font.pixelSize: 17
                color: "white"
                elide: Text.ElideRight
            }
            UbuntuLightText {
                anchors.left: parent.left
                anchors.leftMargin: 14
                anchors.right: overviewToggle.left
                anchors.rightMargin: 8
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 8
                text: itemDetail(tileItem) + trsl.empty
                textFormat: Text.PlainText
                font.pixelSize: 15
                color: readingColor(tileItem)
                elide: Text.ElideRight
            }
            UbuntuLightText {
                id: overviewChevron
                anchors.right: parent.right; anchors.rightMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                text: "\u203a"; font.pixelSize: 28; color: "white"
            }
            BasicButton {
                id: overviewToggle
                visible: hasToggle
                width: hasToggle ? 86 : 0
                height: 36
                anchors.right: overviewChevron.left
                anchors.rightMargin: 10
                anchors.verticalCenter: parent.verticalCenter
                enabled: controlsEnabled
                opacity: controlsEnabled ? 1 : 0.45
                checkable: false
                checked: tileItem.state ? true : false
                style: CheckableButtonStyle {
                    defaultImage: "images/ringtones/switch-bg_btn.svg"
                    checkedImage: "images/ringtones/switch-bg_btn_p.svg"
                    defaultIconLeft: "images/ringtones/switch_btn.svg"
                    defaultIconRight: "images/ringtones/disable_icon.svg"
                    checkedIconLeft: "images/ringtones/enable_icon.svg"
                    checkedIconRight: "images/ringtones/switch_btn_p.svg"
                }
                onTouched: Api.dashboardControl(tileItem, Api.dashboardControlByCommand(tileItem, "toggle"), null, status, page)
            }
        }
    }

    Component {
        id: sensorOverview
        Item {
            property variant tileItem: parent ? parent.tileItem : ({})
            anchors.fill: parent
            Image { anchors.fill: parent; source: tileTap.pressed ? "images/settings/act_btn_p.svg" : "images/settings/act_btn.svg"; fillMode: Image.Stretch }
            UbuntuLightText {
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 12; height: 24
                text: itemName(tileItem); textFormat: Text.PlainText
                font.pixelSize: 18; color: "white"; elide: Text.ElideRight
            }
            UbuntuLightText {
                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                anchors.leftMargin: 12; anchors.rightMargin: 32; anchors.bottomMargin: 10
                height: 42; text: itemDetail(tileItem); textFormat: Text.PlainText
                font.pixelSize: text.length > 20 ? 18 : text.length > 12 ? 24 : 30
                color: detailColor(tileItem); elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
            UbuntuLightText { anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter; text: "\u203a"; font.pixelSize: 28; color: "white" }
            BeepingMouseArea { id: tileTap; anchors.fill: parent; onClicked: openDetails(tileItem) }
        }
    }

    Component {
        id: compactSensorOverview
        Item {
            property variant tileItem: parent ? parent.tileItem : ({})
            anchors.fill: parent
            Image { anchors.fill: parent; source: tileTap.pressed ? "images/settings/act_btn_p.svg" : "images/settings/act_btn.svg"; fillMode: Image.Stretch }
            UbuntuLightText {
                anchors.left: parent.left; anchors.leftMargin: 14
                anchors.right: parent.right; anchors.rightMargin: 32
                anchors.top: parent.top; anchors.topMargin: 9
                text: itemName(tileItem); textFormat: Text.PlainText
                font.pixelSize: 17; color: "white"; elide: Text.ElideRight
            }
            UbuntuLightText {
                anchors.left: parent.left; anchors.leftMargin: 14
                anchors.right: parent.right; anchors.rightMargin: 32
                anchors.bottom: parent.bottom; anchors.bottomMargin: 7
                text: itemDetail(tileItem); textFormat: Text.PlainText
                font.pixelSize: text.length > 20 ? 15 : 19
                color: detailColor(tileItem); elide: Text.ElideRight
            }
            UbuntuLightText { anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter; text: "\u203a"; font.pixelSize: 28; color: "white" }
            BeepingMouseArea { id: tileTap; anchors.fill: parent; onClicked: openDetails(tileItem) }
        }
    }

    Component {
        id: tallControlOverview
        Item {
            id: tallTile
            property variant tileItem: parent ? parent.tileItem : ({})
            property bool hasToggle: Api.dashboardControlByCommand(tileItem, "toggle") ? true : false
            property bool controlsEnabled: dashboardOnline && tileItem.available !== false && controlFree(tileItem)
            property variant quickButtons: Api.dashboardQuickControls(tileItem)
            anchors.fill: parent
            Image {
                anchors.fill: parent
                source: tallTap.pressed ? "images/settings/act_btn_p.svg" : "images/settings/act_btn.svg"
                fillMode: Image.Stretch
            }
            BeepingMouseArea {
                id: tallTap
                anchors.fill: parent
                onClicked: openDetails(tallTile.tileItem)
            }
            UbuntuLightText {
                anchors.left: parent.left
                anchors.leftMargin: 14
                anchors.right: tallToggle.left
                anchors.rightMargin: 8
                anchors.top: parent.top
                anchors.topMargin: 11
                text: itemName(tallTile.tileItem) + trsl.empty
                textFormat: Text.PlainText
                font.pixelSize: 17
                color: "white"
                elide: Text.ElideRight
            }
            UbuntuLightText {
                id: tallChevron
                anchors.right: parent.right; anchors.rightMargin: 12
                anchors.top: parent.top; anchors.topMargin: 5
                text: "\u203a"; font.pixelSize: 28; color: "white"
            }
            BasicButton {
                id: tallToggle
                visible: tallTile.hasToggle
                width: tallTile.hasToggle ? 86 : 0
                height: 36
                anchors.right: tallChevron.left
                anchors.rightMargin: 10
                anchors.top: parent.top
                anchors.topMargin: 6
                enabled: tallTile.controlsEnabled
                opacity: tallTile.controlsEnabled ? 1 : 0.45
                checkable: false
                checked: tallTile.tileItem.state ? true : false
                style: CheckableButtonStyle {
                    defaultImage: "images/ringtones/switch-bg_btn.svg"
                    checkedImage: "images/ringtones/switch-bg_btn_p.svg"
                    defaultIconLeft: "images/ringtones/switch_btn.svg"
                    defaultIconRight: "images/ringtones/disable_icon.svg"
                    checkedIconLeft: "images/ringtones/enable_icon.svg"
                    checkedIconRight: "images/ringtones/switch_btn_p.svg"
                }
                onTouched: Api.dashboardControl(tallTile.tileItem, Api.dashboardControlByCommand(tallTile.tileItem, "toggle"), null, status, page)
            }
            Row {
                id: tallQuickRow
                anchors.left: parent.left
                anchors.leftMargin: 10
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 7
                height: 40
                spacing: 6
                Repeater {
                    model: tallTile.quickButtons.length
                    Item {
                        property variant quick: tallTile.quickButtons[index] || ({})
                        property variant control: Api.dashboardControlByCommand(tallTile.tileItem, quick.command)
                        property bool usable: tallTile.controlsEnabled && quickUsable(quick, control)
                        width: 48
                        height: 40
                        opacity: usable ? 1 : 0.45
                        Image {
                            anchors.fill: parent
                            source: quickMouse.pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
                            fillMode: Image.Stretch
                        }
                        UbuntuLightText {
                            anchors.centerIn: parent
                            text: quickLabel(quick, control)
                            textFormat: Text.PlainText
                            font.pixelSize: 22
                            color: "white"
                        }
                        BeepingMouseArea {
                            id: quickMouse
                            anchors.fill: parent
                            enabled: quickUsable(quick, control)
                            onClicked: if (usable) quickAction(tallTile.tileItem, quick)
                        }
                    }
                }
            }
            UbuntuLightText {
                anchors.left: tallQuickRow.right
                anchors.leftMargin: tallTile.quickButtons.length > 0 ? 10 : 4
                anchors.right: parent.right
                anchors.rightMargin: 12
                anchors.verticalCenter: tallQuickRow.verticalCenter
                text: itemDetail(tallTile.tileItem) + trsl.empty
                textFormat: Text.PlainText
                font.pixelSize: 15
                color: readingColor(tallTile.tileItem)
                elide: Text.ElideRight
            }
        }
    }

    Flickable {
        id: notificationDetails
        visible: notificationsOpen
        anchors.top: header.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: detailStatus.top
        anchors.margins: 24
        clip: true
        contentWidth: width
        contentHeight: notificationColumn.height
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        Column {
            id: notificationColumn
            width: notificationDetails.width
            spacing: 20
            Repeater {
                model: notifications
                Column {
                    property variant notification: modelData
                    width: notificationColumn.width
                    spacing: 10
                    UbuntuLightText {
                        width: parent.width
                        text: notificationSymbol(notification) + "  " + notification.title
                        textFormat: Text.PlainText
                        font.pixelSize: 22
                        color: notificationColor(notification)
                        wrapMode: Text.Wrap
                    }
                    UbuntuLightText {
                        width: parent.width
                        text: notification.message
                        textFormat: Text.PlainText
                        font.pixelSize: 18
                        color: "white"
                        wrapMode: Text.Wrap
                    }
                    Flow {
                        width: parent.width
                        spacing: 8
                        enabled: dashboardOnline && controlFree(null)
                        Repeater {
                            model: notification.actions.concat([{action_id: null, label: uiText("dismiss_notification")}])
                            Item {
                                width: (notificationColumn.width - 8) / 2
                                height: 48
                                Image { anchors.fill: parent; source: notificationActionMouse.pressed ? "images/settings/list_btn_p.svg" : "images/settings/list_btn.svg"; fillMode: Image.Stretch }
                                UbuntuLightText {
                                    anchors.fill: parent; anchors.margins: 8
                                    text: modelData.label; textFormat: Text.PlainText
                                    font.pixelSize: 17; color: "white"
                                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                    elide: Text.ElideRight
                                }
                                BeepingMouseArea { id: notificationActionMouse; anchors.fill: parent; onClicked: notificationAction(notification, modelData.action_id) }
                            }
                        }
                    }
                    Rectangle { width: parent.width; height: 1; color: "#c7d0d9"; opacity: 0.4 }
                }
            }
        }
    }

    Item {
        id: entitySummary
        property variant summary: selectedItem && selectedItem.details ? selectedItem.details : ({})
        property bool isCover: summary.type === "cover"
        visible: detailOpen && selectedItem.details !== undefined && !notificationsOpen
        anchors.top: header.bottom
        anchors.left: parent.left; anchors.right: parent.right
        anchors.leftMargin: 24; anchors.rightMargin: 24
        height: visible ? 88 : 0
        Item {
            id: coverPreview
            visible: entitySummary.isCover
            width: visible ? 60 : 0; height: 72
            anchors.left: parent.left; anchors.top: parent.top; anchors.topMargin: 8
            Rectangle { anchors.fill: parent; color: "transparent"; border.color: "#c7d0d9"; border.width: 3 }
            Item {
                anchors.fill: parent; anchors.margins: 5; clip: true
                visible: selectedUsable && entitySummary.summary.position !== null && entitySummary.summary.position !== undefined
                opacity: dashboardOnline ? 1 : 0.45
                Item {
                    width: parent.width
                    height: parent.height * (100 - safeNumber(entitySummary.summary.position, 100)) / 100
                    clip: true
                    Column {
                        width: parent.width; spacing: 2
                        Repeater { model: 10; Rectangle { width: coverPreview.width - 10; height: 7; color: "#c7d0d9" } }
                    }
                }
            }
            UbuntuLightText {
                anchors.centerIn: parent; text: "?"; font.pixelSize: 30; color: "#f1c40f"
                visible: !selectedItem || selectedItem.available === false || entitySummary.summary.position === null || entitySummary.summary.position === undefined
            }
        }
        Column {
            anchors.left: parent.left; anchors.leftMargin: entitySummary.isCover ? 80 : 0
            anchors.right: summaryActions.left; anchors.rightMargin: 12
            anchors.top: parent.top; anchors.topMargin: 8
            spacing: 3
            UbuntuLightText {
                width: parent.width; height: 22
                text: entitySummary.summary.label ? uiText(entitySummary.summary.label) : uiText("current_state")
                textFormat: Text.PlainText; font.pixelSize: 16; color: "#c7d0d9"; elide: Text.ElideRight
            }
            UbuntuLightText {
                width: parent.width; height: 48
                text: detailValue(selectedItem); textFormat: Text.PlainText
                font.pixelSize: text.length > 24 ? 18 : text.length > 12 ? 24 : 38
                color: detailColor(selectedItem); wrapMode: Text.Wrap; elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
        }
        Item {
            id: summaryActions
            anchors.right: parent.right; anchors.top: parent.top
            width: entitySummary.isCover ? 240 : (entitySummary.summary.type === "sensor" || entitySummary.summary.type === "binary_sensor" ? 0 : entitySummary.summary.type === "media_player" ? 150 : parent.width * 0.4)
            height: parent.height
            UbuntuLightText {
                anchors.top: parent.top; anchors.topMargin: entitySummary.isCover || entitySummary.summary.type === "media_player" ? 0 : 8
                width: summaryToggle.visible && entitySummary.summary.type !== "media_player" ? parent.width - 116 : parent.width
                height: entitySummary.isCover || entitySummary.summary.type === "media_player" ? 22 : 64
                text: detailState(selectedItem); textFormat: Text.PlainText
                font.pixelSize: 18; color: detailColor(selectedItem); wrapMode: Text.Wrap; elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
            BasicButton {
                id: summaryToggle
                property bool hasToggle: Api.dashboardControlByCommand(selectedItem, "toggle") ? true : false
                visible: hasToggle && (entitySummary.summary.type === "light" || entitySummary.summary.type === "fan" || entitySummary.summary.type === "media_player" || entitySummary.summary.type === "humidifier")
                anchors.right: parent.right; anchors.top: parent.top; anchors.topMargin: 24
                width: 104; height: 56
                enabled: dashboardOnline && selectedUsable && controlFree(selectedItem)
                opacity: enabled ? 1 : 0.45
                checkable: false
                checked: selectedItem && selectedItem.state === true ? true : false
                style: CheckableButtonStyle {
                    defaultImage: "images/ringtones/switch-bg_btn.svg"
                    checkedImage: "images/ringtones/switch-bg_btn_p.svg"
                    defaultIconLeft: "images/ringtones/switch_btn.svg"
                    defaultIconRight: "images/ringtones/disable_icon.svg"
                    checkedIconLeft: "images/ringtones/enable_icon.svg"
                    checkedIconRight: "images/ringtones/switch_btn_p.svg"
                }
                onTouched: Api.dashboardControl(selectedItem, Api.dashboardControlByCommand(selectedItem, "toggle"), null, status, page)
            }
            Row {
                anchors.top: parent.top; anchors.topMargin: 24; width: parent.width; spacing: 8
                visible: entitySummary.isCover
                Repeater {
                    model: entitySummary.isCover ? Api.dashboardCoverControls(selectedItem) : []
                    Item {
                        property variant control: modelData
                        width: (summaryActions.width - 16) / 3; height: 56
                        opacity: dashboardOnline && selectedUsable && controlFree(selectedItem) ? 1 : 0.45
                        Image { anchors.fill: parent; source: coverControlMouse.pressed ? "images/settings/list_btn_p.svg" : "images/settings/list_btn.svg"; fillMode: Image.Stretch }
                        UbuntuLightText { anchors.centerIn: parent; text: controlLabel(control); font.pixelSize: 26; color: "white" }
                        BeepingMouseArea {
                            id: coverControlMouse
                            anchors.fill: parent
                            enabled: dashboardOnline && selectedUsable && controlFree(selectedItem)
                            onClicked: Api.dashboardControl(selectedItem, control, null, status, page)
                        }
                    }
                }
            }
        }
        Rectangle { anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom; height: 1; color: "#c7d0d9"; opacity: 0.4 }
    }

    Row {
        id: detailTabs
        anchors.top: entitySummary.bottom
        anchors.left: parent.left; anchors.right: parent.right
        anchors.leftMargin: 24; anchors.rightMargin: 24; anchors.topMargin: visible ? 8 : 0
        visible: detailOpen && !notificationsOpen && detailSections.length > 0
        height: visible ? 48 : 0
        spacing: 8
        Repeater {
            model: detailSections
            Item {
                width: (detailTabs.width - 8) / 2; height: 48
                Image { anchors.fill: parent; source: sectionMouse.pressed ? "images/settings/list_btn_p.svg" : modelData === (detailSection || detailSections[0]) ? "images/settings/list_btn.svg" : "images/settings/act_btn.svg"; fillMode: Image.Stretch }
                UbuntuLightText { anchors.fill: parent; anchors.margins: 6; text: uiText(modelData); font.pixelSize: 18; color: "white"; elide: Text.ElideRight; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                BeepingMouseArea {
                    id: sectionMouse
                    anchors.fill: parent
                    enabled: !interactionActive
                    onClicked: { detailSection = modelData; details.contentY = 0 }
                }
            }
        }
    }

    Flickable {
        id: details
        visible: detailOpen && !notificationsOpen
        anchors.top: detailTabs.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: detailStatus.top
        anchors.margins: 24
        anchors.topMargin: 12
        anchors.bottomMargin: 8
        clip: true
        contentWidth: width
        contentHeight: controlColumn.height
        flickableDirection: Flickable.VerticalFlick
        interactive: !interactionActive && contentHeight > height
        Column {
            id: controlColumn
            width: details.width
            spacing: 8
            UbuntuLightText {
                width: parent.width
                height: visible ? implicitHeight : 0
                visible: detailOpen && selectedItem.details === undefined
                text: selectedItem ? itemDetail(selectedItem) : ""
                textFormat: Text.PlainText
                font.pixelSize: 18
                color: dashboardOnline ? "white" : "#f1c40f"
                wrapMode: Text.Wrap
            }
            Repeater {
                model: selectedUsable && selectedItem.details ? (selectedItem.details.fields || []) : []
                Row {
                    width: controlColumn.width; height: 44; spacing: 12
                    UbuntuLightText { width: (parent.width - 12) / 2; height: 44; text: uiText(modelData.label); textFormat: Text.PlainText; font.pixelSize: 18; color: "#c7d0d9"; elide: Text.ElideRight }
                    UbuntuLightText { width: (parent.width - 12) / 2; height: 44; text: modelData.value + " " + modelData.unit; textFormat: Text.PlainText; font.pixelSize: 24; color: "white"; elide: Text.ElideRight }
                }
            }
            Row {
                id: actionRow
                property variant actions: Api.dashboardActionControls(selectedItem)
                visible: actions.length > 0
                width: parent.width
                height: visible ? 56 : 0
                spacing: 8
                Repeater {
                    model: actionRow.actions.length
                    Item {
                        property variant control: actionRow.actions[index]
                        width: (actionRow.width - (actionRow.actions.length - 1) * 8) / actionRow.actions.length
                        height: 56
                        opacity: dashboardOnline && selectedUsable && controlFree(selectedItem) ? 1 : 0.45
                        Image { anchors.fill: parent; source: actionMouse.pressed ? "images/settings/list_btn_p.svg" : "images/settings/list_btn.svg"; fillMode: Image.Stretch }
                        UbuntuLightText {
                            anchors.fill: parent; anchors.margins: 6
                            text: armedCommand === control.command ? uiText("confirm") : controlLabel(control)
                            textFormat: Text.PlainText; font.pixelSize: text.length <= 3 ? 28 : 18
                            color: armedCommand === control.command ? "#f1c40f" : "white"
                            wrapMode: Text.Wrap; elide: Text.ElideRight
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                        }
                        BeepingMouseArea {
                            id: actionMouse
                            anchors.fill: parent
                            enabled: dashboardOnline && selectedUsable && controlFree(selectedItem)
                            onClicked: pressAction(selectedItem, control)
                        }
                    }
                }
            }
            Repeater {
                model: detailControls.length
                C300XDetailControl {
                    control: detailControls[index]
                    hostPage: page
                    paletteTab: control.command === "color" && detailSections.length > 0
                    width: controlColumn.width
                    enabled: dashboardOnline && selectedUsable && controlFree(selectedItem)
                    onSubmitted: Api.dashboardControl(selectedItem, control, value, status, page)
                    onAdjusted: adjustControl(selectedItem, control, direction)
                    onRefreshRequested: Api.dashboard(status, page)
                }
            }
        }
    }

    Item {
        anchors.top: details.top; anchors.bottom: details.bottom
        anchors.right: parent.right; anchors.rightMargin: 10
        width: 4
        visible: details.visible && details.contentHeight > details.height
        Rectangle {
            width: parent.width
            height: Math.max(18, parent.height * details.height / Math.max(1, details.contentHeight))
            y: Math.max(0, Math.min(parent.height - height, details.contentY / Math.max(1, details.contentHeight - details.height) * (parent.height - height)))
            color: "#c7d0d9"; opacity: 0.7
        }
    }

    UbuntuLightText {
        id: detailStatus
        visible: detailOpen || notificationsOpen
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 24
        anchors.bottomMargin: 12
        height: 36
        text: selectedItem ? feedbackText(selectedItem) : statusText()
        textFormat: Text.PlainText
        color: selectedItem ? feedbackColor(selectedItem) : statusColor()
        font.pixelSize: 16
        elide: Text.ElideRight
        wrapMode: Text.Wrap
    }

    Column {
        visible: !liveView.shown && !detailOpen && !notificationsOpen && !morePagesOpen
        anchors.top: header.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.topMargin: 18
        anchors.leftMargin: 36
        anchors.rightMargin: 36
        anchors.bottomMargin: tabNavigation && pageCount > 1 ? 65 : 18
        spacing: 9

        Item {
            id: notificationBanner
            width: parent.width
            height: notifications.length > 0 ? 44 : 0
            visible: notifications.length > 0
            Image { anchors.fill: parent; source: notificationBannerMouse.pressed ? "images/settings/list_btn_p.svg" : "images/settings/list_btn.svg"; fillMode: Image.Stretch }
            UbuntuLightText {
                anchors.fill: parent; anchors.margins: 9
                text: notifications.length > 0 ? notificationSymbol(notifications[0]) + "  " + notifications[0].title + " (" + notifications.length + ")" : ""
                textFormat: Text.PlainText; font.pixelSize: 18
                color: notifications.length > 0 ? notificationColor(notifications[0]) : "white"
                elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
            }
            BeepingMouseArea { id: notificationBannerMouse; anchors.fill: parent; onClicked: notificationsOpen = true }
        }

        Grid {
            id: badgeGrid
            width: parent.width
            columns: badgeColumnCount()
            spacing: 8
            height: badgeGridHeight()
            visible: badges.length > 0
            property int tileWidth: (width - (spacing * (columns - 1))) / columns

            Repeater {
                model: badges

                Item {
                    width: badgeGrid.tileWidth
                    height: 46

                    Image {
                        anchors.fill: parent
                        source: "images/settings/medium_list_btn.svg"
                        fillMode: Image.Stretch
                    }

                    UbuntuLightText {
                        text: (!dashboardOnline && modelData.state === "HA\nonline" ? "HA\n" + uiText("offline") : (modelData.state || modelData.name || "")) + trsl.empty
                        color: !dashboardOnline ? "#f1c40f" : modelData.color || "white"
                        font.pixelSize: 17
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }

        Flickable {
            id: scroll
            width: parent.width
            height: parent.height - (notificationBanner.height > 0 ? notificationBanner.height + 9 : 0) - (badgeGrid.height > 0 ? badgeGrid.height + 9 : 0) - (pagerRow.height > 0 ? pagerRow.height + 9 : 0)
            contentWidth: width
            contentHeight: contentColumn.height
            interactive: contentHeight > height
            clip: true

            Column {
                id: contentColumn
                width: scroll.width
                spacing: 10

                C300XOptionalPages {
                    id: optionalPages
                    visitLayer: page
                    width: parent.width
                    property bool hasContent: energyVisible || agendaVisible || leaveHomeVisible || situationsVisible || visits.length > 0
                    height: hasContent ? Math.max(0, scroll.height - 20) : 0
                    visible: hasContent
                    visits: page.visits
                    energyVisible: page.energyVisible
                    agendaVisible: page.agendaVisible
                    leaveHomeVisible: page.leaveHomeVisible
                    situationsVisible: page.situationsVisible
                    energy: page.energy
                    agenda: page.agenda
                    leaveHome: page.leaveHome
                    situations: page.situations
                    busy: !page.dashboardOnline || !page.controlFree(null)
                    online: page.dashboardOnline
                    onActionRequested: Api.dashboardAction(item, status, page)
                    onAlarmRequested: tabView.activateTab(alarmPage)
                }

                Flow {
                    id: itemColumn
                    width: parent.width
                    spacing: 10
                    visible: items.length > 0
                    height: visible ? implicitHeight : 0
                    property int tileWidth: (width - spacing) / 2

                    Component {
                        id: pageNavigationComponent
                        C300XPageNavigation {
                            links: Api.dashboardPageLinks(page)
                            onSelected: Api.dashboardSelectPage(pageIndex, status, page)
                        }
                    }

                    Component {
                        id: weatherTileComponent

                Item {
                    id: weatherCard
                    anchors.fill: parent
                    property int tileSpacing: 10
                    property int tileLeft: 18
                    property int tileWidth: (width - (tileLeft * 2) - (tileSpacing * 2)) / 3

                    Image {
                        anchors.fill: parent
                        source: "images/settings/act_btn.svg"
                        fillMode: Image.Stretch
                    }

                    Rectangle {
                        id: weatherNowTile
                        width: weatherCard.tileWidth
                        height: 92
                        radius: 8
                        color: weatherColor
                        border.color: "#ffffff"
                        border.width: 1
                        opacity: 0.94
                        anchors.left: parent.left
                        anchors.leftMargin: weatherCard.tileLeft
                        anchors.top: parent.top
                        anchors.topMargin: 14

                        UbuntuLightText {
                            text: weatherTemperature.length > 0 ? weatherTemperature : uiText("weather")
                            color: "white"
                            font.pixelSize: weatherTemperature.length > 7 ? 20 : 24
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.topMargin: 8
                            height: 42
                            anchors.leftMargin: 5
                            anchors.rightMargin: 5
                            wrapMode: Text.WordWrap
                        }

                        UbuntuLightText {
                            text: weatherConditionText() + trsl.empty
                            color: "white"
                            font.pixelSize: 18
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            anchors.bottomMargin: 9
                            height: 34
                            anchors.leftMargin: 5
                            anchors.rightMargin: 5
                            elide: Text.ElideRight
                        }
                    }

                    Rectangle {
                        id: weatherForecastTile1
                        width: weatherCard.tileWidth
                        height: 92
                        radius: 8
                        color: "#1f2c36"
                        border.color: weatherColor
                        border.width: 2
                        opacity: 0.94
                        anchors.left: weatherNowTile.right
                        anchors.leftMargin: weatherCard.tileSpacing
                        anchors.top: weatherNowTile.top

                        UbuntuLightText {
                            text: weatherForecastTime(weatherForecast1) + trsl.empty
                            color: "#c7d0d9"
                            font.pixelSize: 14
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.topMargin: 7
                            height: 20
                            elide: Text.ElideRight
                        }

                        UbuntuLightText {
                            text: weatherForecastTemperature(weatherForecast1) + trsl.empty
                            color: "white"
                            font.pixelSize: 20
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.topMargin: 30
                            height: 28
                            elide: Text.ElideRight
                        }

                        UbuntuLightText {
                            text: weatherForecastText(weatherForecast1) + trsl.empty
                            color: "#e6edf3"
                            font.pixelSize: 16
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            anchors.bottomMargin: 7
                            height: 25
                            anchors.leftMargin: 5
                            anchors.rightMargin: 5
                            elide: Text.ElideRight
                        }
                    }

                    Rectangle {
                        width: weatherCard.tileWidth
                        height: 92
                        radius: 8
                        color: "#1f2c36"
                        border.color: weatherColor
                        border.width: 2
                        opacity: 0.94
                        anchors.left: weatherForecastTile1.right
                        anchors.leftMargin: weatherCard.tileSpacing
                        anchors.top: weatherNowTile.top

                        UbuntuLightText {
                            text: weatherForecastTime(weatherForecast2) + trsl.empty
                            color: "#c7d0d9"
                            font.pixelSize: 14
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.topMargin: 7
                            height: 20
                            elide: Text.ElideRight
                        }

                        UbuntuLightText {
                            text: weatherForecastTemperature(weatherForecast2) + trsl.empty
                            color: "white"
                            font.pixelSize: 20
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.topMargin: 30
                            height: 28
                            elide: Text.ElideRight
                        }

                        UbuntuLightText {
                            text: weatherForecastText(weatherForecast2) + trsl.empty
                            color: "#e6edf3"
                            font.pixelSize: 16
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            anchors.bottomMargin: 7
                            height: 25
                            anchors.leftMargin: 5
                            anchors.rightMargin: 5
                            elide: Text.ElideRight
                        }
                    }

                    UbuntuLightText {
                        text: weatherDetailsText() + trsl.empty
                        color: "#e6edf3"
                        font.pixelSize: 16
                        anchors.left: parent.left
                        anchors.leftMargin: 24
                        anchors.right: parent.right
                        anchors.rightMargin: 24
                        anchors.top: weatherNowTile.bottom
                        anchors.topMargin: 8
                        height: 22
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                    }

                    UbuntuLightText {
                        text: weatherSunText() + trsl.empty
                        color: "#c7d0d9"
                        font.pixelSize: 15
                        anchors.left: parent.left
                        anchors.leftMargin: 24
                        anchors.right: parent.right
                        anchors.rightMargin: 24
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 10
                        height: 22
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                    }
                }
                    }

                    Component {
                        id: mixedImageTileComponent

                        Item {
                            id: imageTile
                            property variant tileItem: parent ? parent.tileItem : ({})
                            property int pictureHeight: 0
                            anchors.fill: parent
                            Image {
                                id: imagePicture
                                cache: false
                                anchors.fill: parent
                                source: imageTile.tileItem.source || ""
                                fillMode: Image.PreserveAspectFit
                                onStatusChanged: if (status === Image.Ready) imageTile.pictureHeight = sourceSize.height
                            }
                            BeepingMouseArea {
                                anchors.fill: parent
                                visible: imageTile.tileItem.live_camera ? true : false
                                onClicked: liveView.open(imageTile.tileItem.live_camera)
                            }
                            Item {
                                id: imageFrame
                                anchors.centerIn: parent
                                width: imagePicture.status === Image.Ready ? imagePicture.paintedWidth : parent.width
                                height: imagePicture.status === Image.Ready ? imagePicture.paintedHeight : parent.height
                            }
                            UbuntuLightText {
                                id: imageCaptionSize
                                visible: false
                                text: imageCaption.text
                                textFormat: Text.PlainText
                                font.pixelSize: 15
                            }
                            Rectangle {
                                id: imageCaptionBack
                                visible: imageCaption.text !== ""
                                anchors.left: imageFrame.left
                                anchors.bottom: imageFrame.bottom
                                anchors.leftMargin: 6
                                anchors.bottomMargin: 6
                                width: Math.min(imageCaptionSize.paintedWidth + 12, imageFrame.width - 12)
                                height: 22
                                radius: 4
                                color: "#000000"
                                opacity: 0.5
                            }
                            UbuntuLightText {
                                id: imageCaption
                                anchors.fill: imageCaptionBack
                                anchors.leftMargin: 6
                                anchors.rightMargin: 6
                                text: imageTile.tileItem.caption || ""
                                textFormat: Text.PlainText
                                color: "#ffffff"
                                font.pixelSize: 15
                                verticalAlignment: Text.AlignVCenter
                                elide: Text.ElideRight
                            }
                        }
                    }

                    Component {
                        id: mixedEntityTileComponent

                        Item {
                            property variant tileItem: parent ? parent.tileItem : ({})
                            anchors.fill: parent

                            Image {
                                anchors.fill: parent
                                source: "images/settings/act_btn.svg"
                                fillMode: Image.Stretch
                            }

                            UbuntuLightText {
                                text: itemName(tileItem) + trsl.empty
                                color: "white"
                                font.pixelSize: 17
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.top: parent.top
                                anchors.topMargin: 9
                            }

                            UbuntuLightText {
                                text: itemDetail(tileItem) + trsl.empty
                                color: itemColor(tileItem)
                                font.pixelSize: 15
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: 8
                            }
                        }
                    }

                    Component {
                        id: mixedSwitchTileComponent

                        Item {
                            property variant tileItem: parent ? parent.tileItem : ({})
                            anchors.fill: parent

                            Image {
                                anchors.fill: parent
                                source: "images/settings/act_btn.svg"
                                fillMode: Image.Stretch
                            }

                            UbuntuLightText {
                                text: itemName(tileItem) + trsl.empty
                                color: "white"
                                font.pixelSize: 17
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: switchButton.left
                                anchors.rightMargin: 8
                                anchors.top: parent.top; anchors.topMargin: 8
                            }
                            UbuntuLightText {
                                anchors.left: parent.left; anchors.leftMargin: 14
                                anchors.right: switchButton.left; anchors.rightMargin: 8
                                anchors.bottom: parent.bottom; anchors.bottomMargin: 6
                                height: 18; font.pixelSize: 13; elide: Text.ElideRight
                                text: feedbackText(tileItem); color: feedbackColor(tileItem)
                                textFormat: Text.PlainText
                            }

                            BasicButton {
                                id: switchButton
                                width: 86
                                height: 36
                                anchors.right: parent.right
                                anchors.rightMargin: 10
                                anchors.verticalCenter: parent.verticalCenter
                                checkable: false
                                checked: tileItem.state
                                style: CheckableButtonStyle {
                                    defaultImage: "images/ringtones/switch-bg_btn.svg"
                                    checkedImage: "images/ringtones/switch-bg_btn_p.svg"
                                    defaultIconLeft: "images/ringtones/switch_btn.svg"
                                    defaultIconRight: "images/ringtones/disable_icon.svg"
                                    checkedIconLeft: "images/ringtones/enable_icon.svg"
                                    checkedIconRight: "images/ringtones/switch_btn_p.svg"
                                }
                                onTouched: Api.dashboardAction(tileItem, status, page)
                            }
                        }
                    }

                    Component {
                        id: mixedButtonTileComponent

                        Item {
                            property variant tileItem: parent ? parent.tileItem : ({})
                            property string feedback: feedbackText(tileItem)
                            anchors.fill: parent

                            Image {
                                anchors.fill: parent
                                source: tileMouse.pressed ? "images/first_configuration/list_btn_p.svg" : "images/settings/act_btn.svg"
                                fillMode: Image.Stretch
                            }

                            UbuntuLightText {
                                text: itemName(tileItem) + trsl.empty
                                color: "white"
                                font.pixelSize: 18
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 18
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.top: parent.top
                                anchors.topMargin: 10
                            }

                            UbuntuLightText {
                                text: (feedback || itemDetail(tileItem)) + trsl.empty
                                color: feedback ? feedbackColor(tileItem) : itemColor(tileItem)
                                font.pixelSize: 15
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 18
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: 8
                            }

                            BeepingMouseArea {
                                id: tileMouse
                                anchors.fill: parent
                                onClicked: Api.dashboardAction(tileItem, status, page)
                            }
                        }
                    }

                    Component {
                        id: mixedSliderTileComponent

                        Item {
                            property variant tileItem: parent ? parent.tileItem : ({})
                            anchors.fill: parent

                            Image {
                                anchors.fill: parent
                                source: "images/settings/act_btn.svg"
                                fillMode: Image.Stretch
                            }

                            UbuntuLightText {
                                text: itemName(tileItem) + trsl.empty
                                color: "white"
                                font.pixelSize: 17
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: minusButton.left
                                anchors.rightMargin: 8
                                anchors.top: parent.top
                                anchors.topMargin: 9
                            }

                            UbuntuLightText {
                                text: sliderValueText(tileItem) + trsl.empty
                                color: itemColor(tileItem)
                                font.pixelSize: 15
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: minusButton.left
                                anchors.rightMargin: 8
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: 8
                            }

                            Item {
                                id: minusButton
                                width: 48
                                height: 42
                                anchors.right: plusButton.left
                                anchors.rightMargin: 8
                                anchors.verticalCenter: parent.verticalCenter

                                Image {
                                    anchors.fill: parent
                                    source: minusMouse.pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
                                    fillMode: Image.Stretch
                                }

                                UbuntuLightText {
                                    text: "-" + trsl.empty
                                    color: "white"
                                    font.pixelSize: 26
                                    anchors.centerIn: parent
                                }

                                BeepingMouseArea {
                                    id: minusMouse
                                    anchors.fill: parent
                                    onClicked: Api.dashboardSliderAction(tileItem, "decrement", status, page)
                                }
                            }

                            Item {
                                id: plusButton
                                width: 48
                                height: 42
                                anchors.right: parent.right
                                anchors.rightMargin: 10
                                anchors.verticalCenter: parent.verticalCenter

                                Image {
                                    anchors.fill: parent
                                    source: plusMouse.pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
                                    fillMode: Image.Stretch
                                }

                                UbuntuLightText {
                                    text: "+" + trsl.empty
                                    color: "white"
                                    font.pixelSize: 26
                                    anchors.centerIn: parent
                                }

                                BeepingMouseArea {
                                    id: plusMouse
                                    anchors.fill: parent
                                    onClicked: Api.dashboardSliderAction(tileItem, "increment", status, page)
                                }
                            }
                        }
                    }

                    Component {
                        id: mixedChoiceTileComponent

                        Item {
                            property variant tileItem: parent ? parent.tileItem : ({})
                            anchors.fill: parent

                            Image {
                                anchors.fill: parent
                                source: "images/settings/act_btn.svg"
                                fillMode: Image.Stretch
                            }

                            UbuntuLightText {
                                text: itemName(tileItem) + trsl.empty
                                color: "white"
                                font.pixelSize: 17
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.top: parent.top
                                anchors.topMargin: 9
                            }

                            UbuntuLightText {
                                text: itemDetail(tileItem) + trsl.empty
                                color: itemColor(tileItem)
                                font.pixelSize: 15
                                elide: Text.ElideRight
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.top: parent.top
                                anchors.topMargin: 34
                            }

                            Grid {
                                id: mixedOptionGrid
                                columns: 3
                                spacing: 6
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.top: parent.top
                                anchors.topMargin: 60
                                visible: tileItem.options && tileItem.options.length > 0
                                property int optionWidth: (width - (spacing * 2)) / 3

                                Repeater {
                                    model: tileItem.options || []

                                    Item {
                                        width: mixedOptionGrid.optionWidth
                                        height: 36

                                        Image {
                                            anchors.fill: parent
                                            source: Api.dashboardChoiceOptionValue(modelData) === String(tileItem.value) || optionMouse.pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
                                            fillMode: Image.Stretch
                                        }

                                        UbuntuLightText {
                                            text: Api.dashboardChoiceOptionLabel(modelData) + trsl.empty
                                            color: "white"
                                            font.pixelSize: Api.dashboardChoiceOptionLabel(modelData).length > 12 ? 13 : 15
                                            elide: Text.ElideRight
                                            horizontalAlignment: Text.AlignHCenter
                                            verticalAlignment: Text.AlignVCenter
                                            anchors.fill: parent
                                            anchors.leftMargin: 6
                                            anchors.rightMargin: 6
                                        }

                                        BeepingMouseArea {
                                            id: optionMouse
                                            anchors.fill: parent
                                            onClicked: Api.dashboardChoiceAction(tileItem, Api.dashboardChoiceOptionValue(modelData), status, page)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Repeater {
                        model: items.length

                        Item {
                            id: mixedTile
                            property variant tileItem: page.items[index]
                            property bool isSwitch: tileItem.kind === "switch"
                            property bool isButton: tileItem.kind === "button"
                            property bool isSlider: tileItem.kind === "slider"
                            property bool isChoice: tileItem.kind === "choice"
                            property bool isImage: tileItem.kind === "image"
                            property bool isWeather: tileItem.kind === "weather"
                            property bool isNavigation: tileItem.kind === "navigation"
                            property bool hasControls: tileItem.controls !== undefined
                            property bool isSensor: tileItem.details !== undefined && (tileItem.details.type === "sensor" || tileItem.details.type === "binary_sensor")
                            // Geometry must test the same keys in the same order as the
                            // Loader below, because an entity can carry several: dashboard.py
                            // gives number/select entities controls as well as a slider/choice
                            // kind, and hasControls decides which component renders.
                            property string sizeW: tileItem.tile_width || ""
                            property string sizeH: tileItem.tile_height || ""
                            property bool tall: sizeH === "full" || (sizeH === "" && isSensor)
                            width: isNavigation ? itemColumn.width : isSensor || hasControls ? (sizeW === "full" ? itemColumn.width : itemColumn.tileWidth) : (isWeather || (isImage && sizeW !== "half") || isChoice || isSlider ? itemColumn.width : (sizeW === "full" ? itemColumn.width : itemColumn.tileWidth))
                            height: isNavigation ? Math.ceil(Math.max(0, pageCount - 1) / 2) * 62 - 10 : isSensor || hasControls ? (tall ? 94 : 64) : (isWeather ? 166 : (isImage ? (mixedTileLoader.item && mixedTileLoader.item.pictureHeight > 0 ? mixedTileLoader.item.pictureHeight : safeNumber(tileItem.height, 120)) : (isChoice ? 64 + Math.ceil((tileItem.options ? tileItem.options.length : 0) / 3) * 42 : (tall ? 94 : (sizeH === "half" || isSlider || isButton ? 64 : 58)))))

                            Loader {
                                id: mixedTileLoader
                                anchors.fill: parent
                                enabled: mixedTile.isNavigation || mixedTile.hasControls || mixedTile.isSensor || mixedTile.isWeather || (dashboardOnline && mixedTile.tileItem.available !== false && controlFree(tileItem))
                                opacity: enabled ? 1 : 0.45
                                property variant tileItem: mixedTile.tileItem
                                sourceComponent: mixedTile.isNavigation ? pageNavigationComponent : mixedTile.isSensor ? (mixedTile.tall ? sensorOverview : compactSensorOverview) : mixedTile.hasControls ? (mixedTile.tall ? tallControlOverview : controlOverview) : (mixedTile.isWeather ? weatherTileComponent : mixedTile.isImage ? mixedImageTileComponent : (mixedTile.isChoice ? mixedChoiceTileComponent : (mixedTile.isSlider ? mixedSliderTileComponent : (mixedTile.isSwitch ? mixedSwitchTileComponent : (mixedTile.isButton ? mixedButtonTileComponent : mixedEntityTileComponent)))))
                            }
                        }
                    }
                }

                UbuntuLightText {
                    text: items.length === 0 && !energyVisible && !agendaVisible && visits.length === 0 && !leaveHomeVisible && !situationsVisible && !weatherVisible ? uiText("dashboard_empty") + trsl.empty : ""
                    color: "#f1c40f"
                    font.pixelSize: 18
                    width: parent.width
                    height: text.length > 0 ? 32 : 0
                    horizontalAlignment: Text.AlignHCenter
                }
            }
        }

        Row {
            id: pagerRow
            width: parent.width
            height: pageCount > 1 && !tabNavigation ? 38 : 0
            visible: pageCount > 1 && !tabNavigation
            spacing: 10

            Item {
                width: 90
                height: parent.height

                Image {
                    anchors.fill: parent
                    source: previousMouse.pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
                    fillMode: Image.Stretch
                }

                UbuntuLightText {
                    text: "<" + trsl.empty
                    color: "white"
                    font.pixelSize: 22
                    anchors.centerIn: parent
                }

                BeepingMouseArea {
                    id: previousMouse
                    anchors.fill: parent
                    onClicked: Api.dashboardPreviousPage(status, page)
                }
            }

            UbuntuLightText {
                text: pageLabel + trsl.empty
                color: "#c7d0d9"
                font.pixelSize: 17
                width: parent.width - 200
                height: parent.height
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }

            Item {
                width: 90
                height: parent.height

                Image {
                    anchors.fill: parent
                    source: nextMouse.pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
                    fillMode: Image.Stretch
                }

                UbuntuLightText {
                    text: ">" + trsl.empty
                    color: "white"
                    font.pixelSize: 22
                    anchors.centerIn: parent
                }

                BeepingMouseArea {
                    id: nextMouse
                    anchors.fill: parent
                    onClicked: Api.dashboardNextPage(status, page)
                }
            }
        }
    }

    C300XPageNavigation {
        id: tabBar
        visible: tabNavigation && pageCount > 1 && !detailOpen && !notificationsOpen
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        bar: true
        links: visible ? Api.dashboardPageTabs(pageTitles, uiText("start_page"), uiText("more")) : []
        extra: visible && !morePagesOpen ? Api.dashboardMoreLinks(pageTitles, uiText("start_page")) : []
        selectedPage: currentPageIndex
        columns: Math.max(1, links.length)
        current: Api.dashboardTabCurrent(pageCount, currentPageIndex, morePagesOpen)
        onSelected: Api.dashboardSelectTab(pageIndex, status, page)
    }

    C300XPageNavigation {
        visible: morePagesOpen && tabBar.visible
        anchors.top: header.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.topMargin: 18
        anchors.leftMargin: 36
        anchors.rightMargin: 36
        columns: 3
        links: visible ? Api.dashboardMoreLinks(pageTitles, uiText("start_page")) : []
        current: currentPageIndex
        onSelected: Api.dashboardSelectTab(pageIndex, status, page)
    }

    Item {
        id: status
        visible: !detailOpen && !notificationsOpen
        anchors.right: parent.right
        anchors.rightMargin: 40
        anchors.verticalCenter: header.verticalCenter
        width: 190
        height: 22
        property string text: ""
        property color color: "#c7d0d9"
        property bool optionalFeedback: false
        property bool held: false
        UbuntuLightText {
            anchors.fill: parent
            text: statusText()
            textFormat: Text.PlainText
            color: statusColor()
            font.pixelSize: 16
            horizontalAlignment: Text.AlignRight
            elide: Text.ElideRight
        }
        Timer { interval: 30000; running: status.held; onTriggered: status.held = false }
    }

    backButton.z: liveView.shown ? 21 : 0
    waitIcon.z: 21
    waitIcon.visible: liveView.shown && !liveView.playing && liveView.reason === ""

    function revealAround(item) {
        var left = Math.max(0, Math.floor(item.x) - 3)
        var top = Math.max(0, Math.floor(item.y) - 3)
        var right = Math.min(width, Math.ceil(item.x + item.width) + 3)
        var bottom = Math.min(height, Math.ceil(item.y + item.height) + 3)
        global.clearScreenForVde(0, 0, width, top)
        global.clearScreenForVde(0, top, left, bottom - top)
        global.clearScreenForVde(right, top, width - right, bottom - top)
        global.clearScreenForVde(0, bottom, width, height - bottom)
    }

    function revealRound(item) {
        var keys = Api.dashboardRoundKeys(item.x, item.y, item.width, item.height, width, height)
        for (var i = 0; i < keys.length; i++) global.clearScreenForVde(keys[i][0], keys[i][1], keys[i][2], keys[i][3])
    }

    Item {
        id: streamView
        property string camera: Api.dashboardStream(dashboardPages, currentPageIndex, "camera")
        property string still: Api.dashboardStream(dashboardPages, currentPageIndex, "still")
        property string touch: Api.dashboardStream(dashboardPages, currentPageIndex, "touch")
        property string touchView: ""
        property bool wanted: camera !== "" && pageActive && page.visible && scroll.parent.visible && !liveView.alertShown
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
        onCameraChanged: if (shown) { leave(); open() }
        anchors.fill: parent
        z: 2
        visible: camera !== "" && scroll.parent.visible

        function open() {
            if (shown || !wanted || camera === "") return
            playing = false
            reason = ""
            var back = front === 0 ? stillB : stillA
            back.source = ""
            back.source = Api.dashboardStream(dashboardPages, currentPageIndex, "still")
            shown = true
            showBack()
            Api.liveCameraStart(streamView, camera, true)
        }

        function close() {
            leave()
        }

        function leave() {
            touching = false
            if (!shown) return
            shown = false
            playing = false
            Api.liveCameraStop(streamView)
        }

        function reveal() {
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
            Api.dashboardBack(streamView, touch)
        }

        function backDone(went) {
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
            if (!playing || touch === "") return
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
            visible: streamView.front === 0 && stillA.status === Image.Ready && String(stillA.source) === streamView.still
            onStatusChanged: if (stillA.status === Image.Ready) streamView.front = 0
        }

        Image {
            id: stillB
            anchors.fill: parent
            cache: false
            fillMode: Image.Stretch
            visible: streamView.front === 1 && stillB.status === Image.Ready && String(stillB.source) === streamView.still
            onStatusChanged: if (stillB.status === Image.Ready) streamView.front = 1
        }

        Rectangle {
            anchors.fill: parent
            color: "transparent"
            visible: streamView.playing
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

    Item {
        id: liveView
        property bool shown: false
        property bool playing: false
        property bool waiting: false
        property string reason: ""
        property alias tick: liveTick
        property alias hold: liveHold
        property bool alertShown: typeof c300xAlerts !== "undefined" && !!c300xAlerts.notice && !c300xAlerts.blocked
        onAlertShownChanged: if (alertShown) close()
        anchors.fill: parent
        z: 20
        visible: shown

        function open(camera) {
            if (shown || !camera || alertShown) return
            page.aboutToHide()
            playing = false
            reason = ""
            shown = true
            Api.liveCameraStart(liveView, camera)
        }

        function close() {
            if (!shown) return
            leave()
            if (page.visible) page.aboutToShow()
        }

        function leave() {
            if (!shown) return
            shown = false
            Api.liveCameraStop(liveView)
        }

        function reveal() {
            page.revealAround(page.backButton)
        }

        Rectangle {
            anchors.fill: parent
            color: "black"
        }

        MouseArea {
            anchors.fill: parent
            onClicked: liveView.close()
        }

        Rectangle {
            anchors.fill: parent
            color: "black"
            visible: !liveView.playing
            UbuntuLightText {
                anchors.centerIn: parent
                width: 640
                text: liveView.reason === "" ? "" : uiText(liveView.reason) + trsl.empty
                textFormat: Text.PlainText
                color: "#f1c40f"
                font.pixelSize: 22
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
            }
        }

        Timer {
            id: liveTick
            repeat: false
            property bool due: false
            onTriggered: due = true
            onRunningChanged: if (!running && due) { due = false; Api.liveCameraTick(liveView) }
        }

        Timer {
            id: liveHold
            repeat: false
            onRunningChanged: {
                if (running) global.screenState.enableState(ScreenState.ForcedNormal)
                else global.screenState.disableState(ScreenState.ForcedNormal)
            }
        }
    }
}
