.pragma library

function setStatus(statusItem, text, color, optionalFeedback, fromRead) {
    var routine = optionalFeedback === true
    if (fromRead === true && routine && statusItem.held === true) return
    if (statusItem.held !== undefined) {
        statusItem.held = false
        if (!routine && fromRead !== true && text) statusItem.held = true
    }
    statusItem.optionalFeedback = routine
    statusItem.text = text
    statusItem.color = color
}

// Qt 4 property variants discard XHR methods and identity. Keep it in JS.
var displayPreferenceRequest = null

function loadDisplayPreferences(owner) {
    useBaseUrl(owner.uiBaseUrl)
    if (!owner.ready) requestDisplayPreferences(owner, null)
}

function saveDisplayPreferences(owner, enabled) {
    if (!owner.ready || typeof enabled !== "boolean" || enabled === owner.feedbackEnabled) return
    requestDisplayPreferences(owner, enabled)
}

function cancelDisplayPreferences(owner) {
    var pending = displayPreferenceRequest
    if (pending && pending.owner !== owner) return
    displayPreferenceRequest = null
    owner.deadline.stop()
    owner.busy = false
    if (pending) {
        owner.ready = false
        owner.errorKey = "display_settings_error"
        pending.request.onreadystatechange = function() {}
        pending.request.abort()
    }
}

function requestDisplayPreferences(owner, enabled) {
    if (owner.stopped || owner.busy || displayPreferenceRequest) return
    var request = new XMLHttpRequest()
    var pending = {owner: owner, request: request}
    displayPreferenceRequest = pending
    owner.busy = true
    owner.errorKey = ""
    request.onreadystatechange = function() {
        if (request.readyState !== 4 || owner.stopped || displayPreferenceRequest !== pending) return
        displayPreferenceRequest = null
        owner.deadline.stop()
        owner.busy = false
        var data = null
        try { data = JSON.parse(request.responseText) } catch (error) {}
        if (request.status === 200 && data && data.ok === true && typeof data.feedback_enabled === "boolean" && (enabled === null || data.feedback_enabled === enabled)) {
            owner.feedbackEnabled = data.feedback_enabled
            owner.ready = true
        } else {
            owner.ready = false
            owner.errorKey = "display_settings_error"
        }
    }
    try {
        request.open(enabled === null ? "GET" : "POST", owner.uiBaseUrl + "/ui/preferences", true)
        if (enabled !== null) {
            request.setRequestHeader("X-C300X-UI", "1")
            request.setRequestHeader("Content-Type", "application/json")
        }
        owner.deadline.restart()
        request.send(enabled === null ? null : JSON.stringify({feedback_enabled: enabled}))
    } catch (error) {
        cancelDisplayPreferences(owner)
    }
}

var touchToneRequest = null
var touchToneReport = null
var touchToneSession = ""
var touchToneRevision = 0

function nextTouchToneRevision() {
    // Ordering identifier, not an authentication secret; remains local to Qt.
    if (!touchToneSession || touchToneRevision >= 2147483646) {
        touchToneSession = ""
        for (var i = 0; i < 8; i++)
            touchToneSession += ("0000" + Math.floor(Math.random() * 65536).toString(16)).slice(-4)
        touchToneRevision = 0
    }
    return ++touchToneRevision
}

function stopTouchTone(owner) {
    owner.touchToneRetry.stop()
    owner.touchToneReportDeadline.stop()
    var requests = [touchToneRequest, touchToneReport]
    touchToneRequest = null
    touchToneReport = null
    for (var i = 0; i < requests.length; i++) {
        if (requests[i]) {
            requests[i].onreadystatechange = function() {}
            requests[i].abort()
        }
    }
}

function retryTouchTone(owner) {
    stopTouchTone(owner)
    if (!owner.stopped) owner.touchToneRetry.restart()
}

function watchTouchTone(owner, completed) {
    if (owner.stopped || touchToneRequest) return
    var request = new XMLHttpRequest()
    touchToneRequest = request
    request.onreadystatechange = function() {
        if (request.readyState !== 4 || owner.stopped || touchToneRequest !== request) return
        touchToneRequest = null
        var data = null
        try { data = JSON.parse(request.responseText) } catch (error) {}
        if (request.status === 200 && data && data.ok === true && typeof data.id === "string"
            && /^[0-9a-f]{32}$/.test(data.id) && typeof data.enabled === "boolean"
            && typeof data.expires === "number" && Date.now() < data.expires) {
            owner.applyingTouchTone = true
            try {
                if (owner.touchToneEnabled !== data.enabled) owner.setTouchTone(data.enabled)
            } catch (error) {} finally { owner.applyingTouchTone = false }
            watchTouchTone(owner, data.id)
        } else retryTouchTone(owner)
    }
    try {
        var revision = nextTouchToneRevision()
        request.open("GET", owner.uiBaseUrl + "/ui/touch-tone/next?enabled="
            + (owner.touchToneEnabled ? "1" : "0") + "&session=" + touchToneSession
            + "&revision=" + revision + (completed ? "&completed=" + completed : ""), true)
        request.setRequestHeader("X-C300X-UI", "1")
        request.send()
    } catch (error) { retryTouchTone(owner) }
}

function reportTouchTone(owner) {
    if (owner.stopped || owner.applyingTouchTone || !touchToneRequest) return
    if (touchToneReport) {
        owner.touchToneReportAgain = true
        return
    }
    owner.touchToneReportAgain = false
    var request = new XMLHttpRequest()
    touchToneReport = request
    request.onreadystatechange = function() {
        if (request.readyState !== 4 || owner.stopped || touchToneReport !== request) return
        touchToneReport = null
        owner.touchToneReportDeadline.stop()
        if (request.status !== 200) retryTouchTone(owner)
        else if (owner.touchToneReportAgain) reportTouchTone(owner)
    }
    try {
        request.open("POST", owner.uiBaseUrl + "/ui/touch-tone/state", true)
        request.setRequestHeader("X-C300X-UI", "1")
        request.setRequestHeader("Content-Type", "application/json")
        owner.touchToneReportDeadline.restart()
        var revision = nextTouchToneRevision()
        request.send(JSON.stringify({enabled: owner.touchToneEnabled, session: touchToneSession, revision: revision}))
    } catch (error) { retryTouchTone(owner) }
}

var BASE_URL = "http://127.0.0.1:8090"
var connections = []
var dashboardRevision = ""

function useBaseUrl(url) {
    if (typeof url === "string" && /^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/.test(url)) BASE_URL = url
}

function baseUrl() {
    return BASE_URL
}

function freshSmartHome(command, now) {
    return !!command && command.action === "smart_home" && command.remaining_ms === 2000 &&
        typeof command.expires === "number" && command.expires === command.message_expires &&
        command.expires > now && command.expires <= now + 2000
}

function reportDisplayWake() {
    var request = new XMLHttpRequest()
    try {
        request.open("POST", baseUrl() + "/ui/display/wake", true)
        request.setRequestHeader("X-C300X-GUI", "alerts-v1")
        request.send()
    } catch (error) { request.abort() }
}

// The smart home panel of the agent, started from the Home Assistant button
// and by "Open Smart Home on display". The owner is an Item with the
// properties opening, held, shown, fromAlert, stopped and failures, its one-shot
// timers pollDelay (2 s) and answerDeadline (5 s) and the functions hold(),
// release() and unavailable(). One request at a time; Qt 4 property
// variants discard XHR methods and identity, so it is kept here.
var panelRequest = null
// A press while the panel is held: 1, or 2 from the alert channel. Asked
// again if the panel ends on its idle limit within PANEL_AGAIN_MS of the
// press, so a press as it closes opens the next one instead of the screen
// going to sleep. A press long before that end opens nothing then.
var panelAgain = 0
var panelAgainUntil = 0
var PANEL_AGAIN_MS = 6000
// Whether the panel holds the screen (ForcedNormal): the alert channel
// still takes "Open Smart Home on display" then.
var panelHeld = false

function panelHolding() {
    return panelHeld
}

function cancelPanelRequest() {
    var request = panelRequest
    panelRequest = null
    if (request) { request.onreadystatechange = function() {}; request.abort() }
}

// done(status, state): status 0 when the request could not be sent; state is
// the answer's "state" or "".
function panelCall(method, path, done, wallpaper) {
    cancelPanelRequest()
    var request = new XMLHttpRequest()
    panelRequest = request
    request.onreadystatechange = function() {
        if (panelRequest !== request || request.readyState !== 4) return
        panelRequest = null
        var state = ""
        try {
            var data = request.responseText.length <= 1024 ? JSON.parse(request.responseText) : null
            if (data && typeof data.state === "string") state = data.state
        } catch (error) { state = "" }
        done(request.status, state)
    }
    try {
        request.open(method, baseUrl() + path, true)
        request.setRequestHeader("X-C300X-GUI", "alerts-v1")
        var image = /(?:^|\/)([a-z]+)\.(?:png|jpg)$/i.exec(wallpaper || "")
        if (image) request.setRequestHeader("X-C300X-Theme", image[1].toLowerCase())
        request.send()
    } catch (error) {
        cancelPanelRequest()
        done(0, "")
    }
}

// 202: the agent starts the panel; the screen stays on until it is idle.
// Any other answer, none within 5 s or a network error: the page as before;
// so too when the state goes back to idle without the panel ever shown
// (Home Assistant did not connect within the agent's 10 s).
// A press while a request runs or the panel is shown opens nothing.
function openPanel(owner, fromAlert, alarm) {
    if (owner.held && !owner.stopped) {
        panelAgain = fromAlert === true ? 2 : 1
        panelAgainUntil = new Date().getTime() + PANEL_AGAIN_MS
    }
    if (owner.stopped || owner.opening || owner.held) return
    owner.opening = true
    owner.fromAlert = fromAlert === true
    owner.answerDeadline.restart()
    panelCall("POST", alarm === true ? "/ui/panel/alarm" : "/ui/panel/open",
              function(status, state) { panelOpened(owner, status) }, owner.wallpaper)
}

function panelOpened(owner, status) {
    if (!owner.opening) return
    owner.opening = false
    owner.answerDeadline.stop()
    if (owner.stopped) return
    if (status === 202) {
        owner.held = true
        panelHeld = true
        owner.shown = false
        owner.failures = 0
        owner.hold()
        owner.pollDelay.restart()
    } else owner.unavailable()
}

function pollPanel(owner) {
    if (owner.stopped || !owner.held) return
    owner.answerDeadline.restart()
    panelCall("GET", "/ui/panel/state", function(status, state) { panelPolled(owner, status, state) })
}

function panelPolled(owner, status, state) {
    if (!owner.held) return
    owner.answerDeadline.stop()
    if (status === 200 && state === "sleep") {
        var again = new Date().getTime() <= panelAgainUntil ? panelAgain : 0
        releasePanel(owner)
        if (again) openPanel(owner, again === 2)
        else if (!owner.stopped) owner.sleepScreen()
        return
    }
    if (status === 200 && state === "idle") {
        var shown = owner.shown
        releasePanel(owner)
        if (!shown && !owner.stopped) owner.unavailable()
        return
    }
    if (status === 200 && state === "active") owner.shown = true
    if (status === 200 && (state === "requested" || state === "active")) owner.failures = 0
    else owner.failures += 1
    // An agent that stops answering must not keep the screen on.
    if (owner.failures >= 3) releasePanel(owner)
    else owner.pollDelay.restart()
}

function panelTimedOut(owner) {
    cancelPanelRequest()
    if (owner.opening) panelOpened(owner, 0)
    else if (owner.held) panelPolled(owner, 0, "")
}

function releasePanel(owner) {
    owner.pollDelay.stop()
    owner.answerDeadline.stop()
    cancelPanelRequest()
    owner.opening = false
    panelAgain = 0
    if (!owner.held) return
    owner.held = false
    panelHeld = false
    owner.release()
}

var eventRevision = 0
var eventRequest = null
var eventWatching = false
var eventCallback = null
var eventOwner = null
var eventRetryDelay = 1000
var eventFailed = false
var eventTopics = []

function status(statusItem, pageItem, alarmStateItem, activeSinceItem) {
    var generation = pageItem.runtimeGeneration
    var request = (pageItem.statusGeneration || 0) + 1
    pageItem.statusGeneration = request
    getJsonShared("/ui/state", function(data) {
        if (generation !== pageItem.runtimeGeneration || request !== pageItem.statusGeneration) return
        var awaitedState = pageItem.commandAwaitedState
        if (awaitedState && !(data.alarm && data.alarm.state === awaitedState)) {
            awaitedState = ""
            pageItem.commandAwaitedState = ""
        }
        if (!pageItem.commandInFlight && !awaitedState) pageItem.commandPending = false
        pageItem.alarmOnline = !!(data.alarm && data.alarm.state
            && data.alarm.state !== "unavailable" && data.alarm.state !== "unknown")
        if (pageItem.clearCommandFeedback) {
            pageItem.clearCommandFeedback()
        }
        if (pageItem.preventReturnToHomepage !== undefined) {
            pageItem.preventReturnToHomepage = data.preventReturnToHomepage === true
        }
        setStatus(statusItem, uiText(pageItem, pageItem.commandPending ? "sending" : "ha_connected"),
            pageItem.commandPending ? "#f1c40f" : "#58d68d", true, true)
        if (data.alarm && data.alarm.state) {
            var previousState = pageItem.alarmRawState
            var previousCommand = pageItem.selectedCommand
            pageItem.alarmConfigured = true
            pageItem.alarmRawState = data.alarm.state
            if (previousState !== data.alarm.state) {
                pageItem.bypassOffered = false
            }
            // The status leaves out sensors only the command itself checks, such as motion.
            var offeredDetail = pageItem.bypassOffered && pageItem.bypassUnlisted
                ? alarmCommandDetail(pageItem.alarmCommandDetails, pageItem.selectedCommand) : null
            pageItem.alarmCommandDetails = alarmCommandDetails(data.alarm)
            if (offeredDetail && alarmCommandReady(pageItem.alarmCommandDetails, pageItem.selectedCommand)) {
                mergeAlarmCommandDetail(pageItem, pageItem.selectedCommand, offeredDetail)
            }
            pageItem.alarmCommands = alarmCommands(data.alarm)
            pageItem.alarmOpenSensors = listOrEmpty(data.alarm.open_sensors)
            pageItem.alarmOpenSensorCount = positiveNumber(data.alarm.open_sensor_count, pageItem.alarmOpenSensors.length)
            if (pageItem.setAlarmDelayRemaining) {
                pageItem.setAlarmDelayRemaining(positiveNumber(data.alarm.delay_remaining, 0))
            }
            if (pageItem.alarmCommands.length > 0 && !contains(pageItem.alarmCommands, pageItem.selectedCommand)) {
                pageItem.selectedCommand = pageItem.alarmCommands[0]
            }
            var currentCommand = commandForState(data.alarm.state)
            if (previousState !== data.alarm.state && currentCommand && contains(pageItem.alarmCommands, currentCommand)) {
                pageItem.selectedCommand = currentCommand
            }
            if (pageItem.statusApplied) pageItem.statusApplied(previousState, previousCommand)
            alarmStateItem.text = alarmLabel(data.alarm.state, pageItem)
            if (activeSinceItem) {
                activeSinceItem.text = formatActiveSince(data.alarm.active_since, pageItem) || data.alarm.active_since_label || ""
            }
            if (pageItem.refreshCommandReadiness) {
                pageItem.refreshCommandReadiness()
            }
        } else {
            pageItem.alarmConfigured = false
            pageItem.alarmRawState = "unknown"
            pageItem.alarmCommandDetails = []
            pageItem.alarmCommands = []
            pageItem.alarmOpenSensors = []
            pageItem.alarmOpenSensorCount = 0
            pageItem.bypassOffered = false
            if (pageItem.setAlarmDelayRemaining) {
                pageItem.setAlarmDelayRemaining(0)
            }
            alarmStateItem.text = uiText(pageItem, "not_configured")
            if (activeSinceItem) {
                activeSinceItem.text = ""
            }
        }
        pageItem.alarmPageItem = alarmPageItem(data.alarm_page_entity)
    }, function(error) {
        if (generation !== pageItem.runtimeGeneration || request !== pageItem.statusGeneration) return
        pageItem.commandAwaitedState = ""
        if (!pageItem.commandInFlight) pageItem.commandPending = false
        pageItem.alarmOnline = false
        pageItem.watchFailed = true
        pageItem.pinCode = ""
        alarmStateItem.text = uiText(pageItem, "offline")
        if (activeSinceItem) activeSinceItem.text = ""
        // Every other status goes through uiText. This one used to print the
        // raw transport string, so the device showed English technical text
        // such as "API error: 503" in a translated interface. The code stays
        // visible because it names the cause exactly, but the sentence around
        // it is the user's language.
        setStatus(statusItem, statusErrorText(pageItem, error), "#ff6b6b", false, true)
        if (pageItem.setAlarmDelayRemaining) {
            pageItem.setAlarmDelayRemaining(0)
        }
    })
}

function statusErrorText(pageItem, error) {
    var text = uiText(pageItem, "status_error")
    var code = String(error).replace(/[^0-9]/g, "")
    return code.length > 0 ? text + " (" + code + ")" : text
}

function dashboard(statusItem, pageItem) {
    var generation = pageItem.runtimeGeneration
    if (pageItem.dashboardLoading || pageItem.interactionActive || pageItem.listScrolling) {
        pageItem.dashboardRefreshAgain = true
        return
    }
    pageItem.dashboardLoading = true
    var path = "/homeassistant"
    if (dashboardRevision.length > 0 && pageItem.dashboardPages && pageItem.dashboardPages.length > 0) {
        path += "?revision=" + encodeURIComponent(dashboardRevision)
    }
    getJson(path, function(data) {
        if (generation !== pageItem.runtimeGeneration) return
        pageItem.dashboardLoading = false
        if (pageItem.interactionActive) {
            pageItem.dashboardRefreshAgain = true
            return
        }
        pageItem.dashboardOnline = true
        if (data && data.not_modified === true) {
            setStatus(statusItem, uiText(pageItem, "board_loaded"), "#58d68d", true, true)
            finishDashboardRefresh(statusItem, pageItem)
            return
        }
        if (data && data.revision !== undefined) {
            dashboardRevision = String(data.revision)
        }
        var pages = dashboardPages(data)
        assignDashboardValue(pageItem, "notifications", listOrEmpty(data.notifications))
        if (pageItem.notifications.length === 0) pageItem.notificationsOpen = false
        pageItem.preventReturnToHomepage = data.preventReturnToHomepage === true
        pageItem.decimalComma = data.decimalComma === true
        pageItem.currentPageIndex = shownPageIndex(listOrEmpty(pageItem.dashboardPages), pages, pageItem.currentPageIndex)
        assignDashboardValue(pageItem, "dashboardPages", pages)
        var titles = []
        for (var t = 0; t < pages.length; t++) titles.push({title: pages[t] ? pages[t].title || pages[t].name || "" : ""})
        assignDashboardValue(pageItem, "pageTitles", titles)
        pageItem.pageCount = pages.length
        pageItem.tabNavigation = data.navigation === "tabs"
        if (!pageItem.tabNavigation || pages.length <= TAB_SLOTS) pageItem.morePagesOpen = false
        if (pageItem.currentPageIndex >= pages.length) {
            pageItem.currentPageIndex = 0
        }
        loadDashboardPage(statusItem, pageItem, true)
        setStatus(statusItem, uiText(pageItem, pages.length > 0 ? "board_loaded" : "no_dashboard_pages"),
            pages.length > 0 ? "#58d68d" : "#f1c40f", pages.length > 0, true)
        if (pageItem.refreshSelectedItem) pageItem.refreshSelectedItem()
        finishDashboardRefresh(statusItem, pageItem)
    }, function(error) {
        if (generation !== pageItem.runtimeGeneration) return
        pageItem.dashboardLoading = false
        pageItem.dashboardRefreshAgain = false
        pageItem.dashboardOnline = false
        pageItem.watchFailed = true
        dashboardRevision = ""
        if (!pageItem.controlInFlight) clearPendingControl(pageItem)
        setStatus(statusItem, uiText(pageItem, "stale_state"), "#f1c40f", false, true)
    })
}

function finishDashboardRefresh(statusItem, pageItem) {
    if (pageItem.dashboardRefreshAgain) {
        pageItem.dashboardRefreshAgain = false
        dashboard(statusItem, pageItem)
    } else if (!pageItem.controlInFlight) {
        clearPendingControl(pageItem)
        confirmDashboardFeedback(pageItem)
    }
}

// The page schedules only the next boundary. Date.now() alone cannot invalidate
// a QML binding, so expiry also replaces the feedback property at that boundary.
var FEEDBACK_UNCONFIRMED_MS = 15000
var FEEDBACK_DISCARD_MS = 60000

function setDashboardFeedback(pageItem, entityId, state, expected) {
    var feedback = listOrEmpty(pageItem.controlFeedback).slice(0)
    for (var i = feedback.length - 1; i >= 0; i--) {
        if (feedback[i].entity_id === entityId) feedback.splice(i, 1)
    }
    feedback.push({entity_id: entityId, state: state, expected: expected || null, at: Date.now()})
    pageItem.controlFeedback = feedback.slice(-32)
}

function feedbackState(entry) {
    if (!entry) return ""
    var age = Date.now() - (entry.at || 0)
    if (age >= FEEDBACK_DISCARD_MS) return ""
    if (entry.expected && entry.expected.stateless) return entry.state
    if (entry.state === "action_sent" && entry.expected && age >= FEEDBACK_UNCONFIRMED_MS) return "state_unconfirmed"
    return entry.state
}

function nextFeedbackDelay(feedback) {
    var delay = 0
    var now = Date.now()
    for (var i = 0; i < feedback.length; i++) {
        var lifetime = feedback[i].state === "action_sent" && feedback[i].expected && !feedback[i].expected.stateless ? FEEDBACK_UNCONFIRMED_MS : FEEDBACK_DISCARD_MS
        var remaining = Math.max(1, (feedback[i].at || 0) + lifetime - now)
        if (delay === 0 || remaining < delay) delay = remaining
    }
    return delay
}

function expireDashboardFeedback(pageItem) {
    var feedback = listOrEmpty(pageItem.controlFeedback)
    var updated = []
    var changed = false
    for (var i = 0; i < feedback.length; i++) {
        var state = feedbackState(feedback[i])
        if (state === "") {
            changed = true
            continue
        }
        var entry = feedback[i]
        if (state !== entry.state) {
            entry = copyObject(entry)
            entry.state = state
            changed = true
        }
        updated.push(entry)
    }
    if (changed) pageItem.controlFeedback = updated
}

function dashboardExpectation(item, control, value) {
    if (control.command === "toggle" || (!control.command && item.kind === "switch")) {
        return {command: "toggle", value: !item.state}
    }
    if (control.kind === "number" || control.kind === "choice" || control.kind === "boolean") {
        var expected = {command: control.command, value: value, kind: control.kind}
        if (item.entity_id.indexOf("light.") === 0 || (item.entity_id.indexOf("fan.") === 0 && control.command === "percentage")) {
            expected.power = (control.command !== "brightness" && control.command !== "percentage") || Number(value) !== 0
        }
        return expected
    }
    if (control.command === "open_cover" || control.command === "close_cover" || control.command === "stop_cover") {
        return {command: control.command}
    }
    if (control.command === "media_play_pause") {
        return {command: control.command, playing: control.playing !== true}
    }
    if (item.details && item.details.type === "valve") {
        if (control.command === "open_valve") return {command: control.command, activities: ["opening", "open"]}
        if (control.command === "close_valve") return {command: control.command, activities: ["closing", "closed"]}
        if (control.command === "stop_valve") return {command: control.command, activities: ["open", "closed"]}
    }
    if (item.details && item.details.type === "vacuum") {
        if (control.command === "start") return {command: control.command, activities: ["cleaning"]}
        if (control.command === "pause") return {command: control.command, activities: ["paused"]}
        if (control.command === "stop") return {command: control.command, activities: ["idle", "docked", "paused"]}
        if (control.command === "return_to_base") return {command: control.command, activities: ["returning", "docked"]}
        return {command: control.command, stateless: true}
    }
    if (item.details && item.details.type === "lock") {
        if (control.command === "lock") return {command: control.command, activity: "locked"}
        if (control.command === "unlock") return {command: control.command, activity: "unlocked"}
        return {command: control.command, stateless: true}
    }
    if (control.command === "media_previous_track" || control.command === "media_next_track") {
        return {command: control.command, stateless: true}
    }
    return null
}

var EXPECTATION_TOLERANCE = {color_temp_kelvin: 30, hue: 3, saturation: 3}

function dashboardExpectationMatches(item, expected) {
    if (!item || item.available === false || !expected || expected.stateless) return false
    if (expected.command === "toggle") return item.state === expected.value
    if (expected.power !== undefined && item.state !== expected.power) return false
    if (expected.power === false) return true
    var activity = item.details ? item.details.activity : ""
    if (expected.command === "open_cover") return activity === "opening" || (item.details && item.details.position === 100)
    if (expected.command === "close_cover") return activity === "closing" || activity === "closed"
    if (expected.command === "stop_cover") return activity === "open" || activity === "closed"
    var controls = listOrEmpty(item.controls)
    if (expected.activity !== undefined) return Boolean(item.details) && item.details.activity === expected.activity
    if (expected.activities !== undefined) {
        var seen = item.details ? item.details.activity : ""
        for (var a = 0; a < expected.activities.length; a++) {
            if (expected.activities[a] === seen) return true
        }
        return false
    }
    if (expected.playing !== undefined) return Boolean(item.details) && item.details.playing === expected.playing
    for (var i = 0; i < controls.length; i++) {
        var control = controls[i]
        if (control.command !== expected.command || control.value === null || control.value === undefined) continue
        if (control.active === false) return false
        if (expected.kind === "number") {
            var tolerance = EXPECTATION_TOLERANCE.hasOwnProperty(expected.command) ? EXPECTATION_TOLERANCE[expected.command] : 0.000001
            return Math.abs(Number(control.value) - Number(expected.value)) <= tolerance
        }
        return String(control.value) === String(expected.value)
    }
    return false
}

function confirmDashboardFeedback(pageItem) {
    var feedback = listOrEmpty(pageItem.controlFeedback)
    var updated = feedback.slice(0)
    var changed = false
    var pages = listOrEmpty(pageItem.dashboardPages)
    for (var i = 0; i < feedback.length; i++) {
        if (!feedback[i].expected || feedbackState(feedback[i]) === "") continue
        for (var p = 0; p < pages.length; p++) {
            var items = listOrEmpty(pages[p].items)
            for (var j = 0; j < items.length; j++) {
                if (items[j].entity_id === feedback[i].entity_id && dashboardExpectationMatches(items[j], feedback[i].expected)) {
                    updated[i] = {entity_id: feedback[i].entity_id, state: "state_confirmed", expected: null, at: Date.now()}
                    changed = true
                }
            }
        }
    }
    if (changed) pageItem.controlFeedback = updated
}

function clearPendingControl(pageItem) {
    pageItem.pendingEntity = ""
    pageItem.pendingSettling = []
}

function dashboardControl(item, control, value, statusItem, pageItem) {
    if (!item || !control || item.available === false || !pageItem.dashboardOnline) return
    var settling = pageItem.pendingSettling || []
    if (pageItem.pendingEntity && (pageItem.controlInFlight || pageItem.pendingEntity === item.entity_id
            || settling.indexOf(item.entity_id) >= 0)) return
    var generation = pageItem.runtimeGeneration
    var commandGeneration = ++pageItem.commandGeneration
    var expected = dashboardExpectation(item, control, value)
    // An answered command stays locked until the refresh confirms its state.
    if (pageItem.pendingEntity) pageItem.pendingSettling = settling.concat([pageItem.pendingEntity])
    pageItem.pendingEntity = item.entity_id
    pageItem.controlInFlight = true
    setDashboardFeedback(pageItem, item.entity_id, "sending", expected)
    var path = "/homeassistant?domain=" + encodeURIComponent(item.domain || "c300x") + "&service=toggle&entities="
        + encodeURIComponent(item.entity_id + (control.command ? ":" + control.command : ""))
    if (value !== null && value !== undefined) path += "&option=" + encodeURIComponent(value)
    getJson(path, function(data) {
        if (generation !== pageItem.runtimeGeneration || commandGeneration !== pageItem.commandGeneration) return
        pageItem.controlInFlight = false
        if (!data || data.ok !== true) {
            clearPendingControl(pageItem)
            setDashboardFeedback(pageItem, item.entity_id, "action_error")
            setStatus(statusItem, uiText(pageItem, "action_error"), "#ff6b6b")
            return
        }
        setDashboardFeedback(pageItem, item.entity_id, "action_sent", expected)
        dashboard(statusItem, pageItem)
    }, function() {
        if (generation !== pageItem.runtimeGeneration || commandGeneration !== pageItem.commandGeneration) return
        pageItem.controlInFlight = false
        clearPendingControl(pageItem)
        setDashboardFeedback(pageItem, item.entity_id, "state_unconfirmed")
        setStatus(statusItem, uiText(pageItem, "state_unconfirmed"), "#f1c40f")
    }, commandScope(pageItem, "commandGeneration"))
}

function homeButtons(callback, owner, wanted) {
    if (owner) useBaseUrl(owner.uiBaseUrl)
    getJsonShared("/ui/state", function(data) {
        if (callback) {
            callback(
                data && data.alarm_configured === true,
                data && data.dashboard_available === true,
                true,
                "",
                !data || data.device_ui_enabled !== false,
                data && typeof data.assist === "string" ? data.assist : ""
            )
        }
    }, function(error) {
        if (!callback) return
        if (error !== "API error: 404") {
            callback(false, false, false, "bridge_unreachable", true)
            return
        }
        if (wanted && !wanted()) return
        stationStatus(function(status) {
            if (status && status.disabled === true) callback(false, false, true, "", false)
            else callback(false, false, false, "bridge_not_registered", true)
        }, owner)
    }, owner)
}

function stationStatus(callback, owner) {
    if (owner) useBaseUrl(owner.uiBaseUrl)
    getJsonShared("/ui/status", callback, function() { callback(null) }, owner)
}

function bridgeDetails(callback, owner) {
    if (owner) useBaseUrl(owner.uiBaseUrl)
    getJsonShared("/ui/state", function(data) {
        callback(data || {}, "")
    }, function(error) {
        callback(null, error === "API error: 404" ? "bridge_not_registered" : "bridge_unreachable")
    }, owner)
}

function assistKey(callback, owner) {
    if (owner) useBaseUrl(owner.uiBaseUrl)
    forwardRequest("/homeassistant?domain=c300x&service=toggle&entities=assist_key", function(data) {
        callback(data && typeof data.assist === "string" ? data.assist : "")
    }, function() { callback("") }, null, null, owner)
}

function displaySetting(key, value, callback, owner) {
    if (owner) useBaseUrl(owner.uiBaseUrl)
    forwardRequest("/homeassistant?domain=c300x&service=setting&entities=" + key + "&option=" + value, function(data) {
        callback(data && data.ok === true ? data : null)
    }, function() { callback(null) }, null, null, owner)
}

function dashboardNextPage(statusItem, pageItem) {
    if (pageItem.pageCount <= 1) {
        return
    }
    pageItem.currentPageIndex = pageItem.currentPageIndex + 1
    if (pageItem.currentPageIndex >= pageItem.pageCount) {
        pageItem.currentPageIndex = 0
    }
    loadDashboardPage(statusItem, pageItem)
}

function dashboardSelectPage(index, statusItem, pageItem) {
    if (typeof index !== "number" || index !== Math.floor(index)
            || index < 0 || index >= pageItem.pageCount) return
    pageItem.currentPageIndex = index
    loadDashboardPage(statusItem, pageItem)
}

function dashboardPageLinks(pageItem) {
    var pages = listOrEmpty(pageItem.dashboardPages)
    var links = []
    for (var i = 0; i < pages.length; i++) {
        if (i !== pageItem.currentPageIndex) {
            links.push({index: i, title: pages[i].title || pages[i].name || String(i + 1)})
        }
    }
    return links
}

var TAB_SLOTS = 4

function dashboardTabTitle(pageData, index, startTitle) {
    if (!pageData || !(pageData.title || pageData.name)) return String(index + 1)
    return dashboardPageTitle(pageData) || startTitle
}

function dashboardPageTabs(pages, startTitle, moreTitle) {
    pages = listOrEmpty(pages)
    var direct = pages.length > TAB_SLOTS ? TAB_SLOTS - 1 : pages.length
    var tabs = []
    for (var i = 0; i < direct; i++) {
        tabs.push({index: i, title: dashboardTabTitle(pages[i], i, startTitle)})
    }
    if (direct < pages.length) tabs.push({index: -1, title: moreTitle})
    return tabs
}

function dashboardMoreLinks(pages, startTitle) {
    pages = listOrEmpty(pages)
    var links = []
    if (pages.length <= TAB_SLOTS) return links
    for (var i = TAB_SLOTS - 1; i < pages.length; i++) {
        links.push({index: i, title: dashboardTabTitle(pages[i], i, startTitle)})
    }
    return links
}

function dashboardTabCurrent(pageCount, index, moreOpen) {
    return pageCount > TAB_SLOTS && (moreOpen || index >= TAB_SLOTS - 1) ? -1 : index
}

function dashboardSelectTab(index, statusItem, pageItem) {
    if (index === -1) {
        pageItem.morePagesOpen = !pageItem.morePagesOpen
        return
    }
    pageItem.morePagesOpen = false
    dashboardSelectPage(index, statusItem, pageItem)
}

function dashboardPreviousPage(statusItem, pageItem) {
    if (pageItem.pageCount <= 1) {
        return
    }
    pageItem.currentPageIndex = pageItem.currentPageIndex - 1
    if (pageItem.currentPageIndex < 0) {
        pageItem.currentPageIndex = pageItem.pageCount - 1
    }
    loadDashboardPage(statusItem, pageItem)
}

function dashboardAction(item, statusItem, pageItem, refreshDashboard) {
    if (!item || !item.entity_id || !item.domain) {
        setStatus(statusItem, uiText(pageItem, "invalid_action"), "#ff6b6b")
        return
    }
    if (refreshDashboard !== false) {
        dashboardControl(item, {command: ""}, null, statusItem, pageItem)
        return
    }
    var generation = pageItem.runtimeGeneration
    if (pageItem.quickActionPending) return
    pageItem.quickActionPending = true
    var quickGeneration = pageItem.quickActionGeneration
    var path = "/homeassistant?domain=" + encodeURIComponent(item.domain)
        + "&service=toggle&entities=" + encodeURIComponent(item.entity_id)
    getJson(path, function(data) {
        if (generation !== pageItem.runtimeGeneration) return
        if (quickGeneration !== pageItem.quickActionGeneration) return
        pageItem.quickActionPending = false
        setStatus(statusItem, uiText(pageItem, data.ok ? "action_sent" : "action_error"),
            data.ok ? "#58d68d" : "#ff6b6b", data.ok === true)
        if (data.ok && pageItem.refreshAlarmStatus) {
            pageItem.refreshAlarmStatus(true)
        }
    }, function(error) {
        if (generation !== pageItem.runtimeGeneration) return
        if (quickGeneration !== pageItem.quickActionGeneration) return
        pageItem.quickActionPending = false
        setStatus(statusItem, statusErrorText(pageItem, error), "#ff6b6b")
    }, commandScope(pageItem, "quickActionGeneration"))
}

function dashboardSliderAction(item, direction, statusItem, pageItem) {
    if (!item || !item.entity_id || !direction) {
        setStatus(statusItem, uiText(pageItem, "invalid_action"), "#ff6b6b")
        return
    }
    dashboardControl(item, {command: direction}, null, statusItem, pageItem)
}

function dashboardChoiceAction(item, option, statusItem, pageItem) {
    if (!item || !item.entity_id || option === undefined || option === null) {
        setStatus(statusItem, uiText(pageItem, "invalid_action"), "#ff6b6b")
        return
    }
    dashboardControl(item, {command: ""}, option, statusItem, pageItem)
}

function dashboardChoiceOptionLabel(option) {
    if (option && option.label !== undefined && option.label !== null) {
        return String(option.label)
    }
    return String(option || "")
}

function dashboardChoiceOptionValue(option) {
    if (option && option.value !== undefined && option.value !== null) {
        return String(option.value)
    }
    return String(option || "")
}


function alarmPageItem(source) {
    if (!source || !source.entity_id || !source.domain) {
        return null
    }
    var item = {
        "kind": source.kind || "entity",
        "domain": source.domain,
        "entity_id": source.entity_id,
        "name": source.name || source.entity_id,
        "state": source.state === true,
        "state_label": ""
    }
    if (source.name_key) {
        item.name_key = source.name_key
    }
    if (source.hasOwnProperty && source.hasOwnProperty("state_label")) {
        item.state_label = source.state_label
    } else if (source.label) {
        item.state_label = source.label
    }
    if (source.color) {
        item.color = source.color
    }
    return item
}


function alarmCommand(command, code, statusItem, pageItem, alarmStateItem, activeSinceItem, force) {
    if (pageItem.commandPending || pageItem.alarmOnline === false) return
    if (!force && !alarmCommandReady(pageItem.alarmCommandDetails, command)) {
        pageItem.setCommandFeedback("not_ready_to_arm", command, "#ff6b6b")
        return
    }
    var generation = pageItem.runtimeGeneration
    var sentState = pageItem.alarmRawState
    pageItem.commandPending = true
    pageItem.commandInFlight = true
    var path = "/ui/alarm/command?command=" + encodeURIComponent(command)
    if (code && code.length > 0) {
        path += "&code=" + encodeURIComponent(code)
    }
    if (force) {
        path += "&force=true"
    }
    getJson(path, function(data) {
        if (generation !== pageItem.runtimeGeneration) return
        pageItem.commandInFlight = false
        pageItem.commandPending = false
        pageItem.commandAwaitedState = ""
        if (applyAlarmCommandResult(data, command, statusItem, pageItem)) {
            return
        }
        if (data.ok) {
            pageItem.commandPending = true
            var targetState = pageItem.commandTargetState ? pageItem.commandTargetState(command) : ""
            var alreadySatisfied = targetState && sentState === targetState && data.state === targetState
            // During a delay an arm command may leave the state as it is: nothing to wait for.
            var armsDuringDelay = command.indexOf("arm_") === 0 && (sentState === "arming" || sentState === "pending")
            if (pageItem.alarmRawState === sentState && !alreadySatisfied && !armsDuringDelay) {
                pageItem.commandAwaitedState = sentState
            }
            pageItem.setCommandFeedback("sending", command, "#f1c40f")
            pageItem.bypassOffered = false
            if (command === "disarm" && pageItem.setAlarmDelayRemaining) {
                pageItem.setAlarmDelayRemaining(0)
            }
            if (pageItem.refreshSoon) {
                pageItem.refreshSoon()
            } else {
                status(statusItem, pageItem, alarmStateItem, activeSinceItem)
            }
            return
        }
        setErrorFeedback(command, statusItem, pageItem)
    }, function() {
        if (generation !== pageItem.runtimeGeneration) return
        pageItem.commandInFlight = false
        pageItem.commandPending = false
        pageItem.commandAwaitedState = ""
        setErrorFeedback(command, statusItem, pageItem)
    }, commandScope(pageItem, ""))
}

function alarmCheck(command, statusItem, pageItem) {
    if (pageItem.commandPending || pageItem.alarmOnline === false) return
    var generation = pageItem.runtimeGeneration
    pageItem.commandPending = true
    pageItem.commandInFlight = true
    var path = "/ui/alarm/command?command=" + encodeURIComponent(command) + "&check=true"
    getJson(path, function(data) {
        if (generation !== pageItem.runtimeGeneration) return
        pageItem.commandInFlight = false
        pageItem.commandPending = false
        if (applyAlarmCommandResult(data, command, statusItem, pageItem)) {
            return
        }
        if (data && data.ok === true) {
            mergeAlarmCommandDetail(pageItem, command, {
                "ready": data.ready !== false,
                "blocking_sensors": listOrEmpty(data.blocking_sensors),
                "blocking_sensor_count": positiveNumber(data.blocking_sensor_count, 0)
            })
            if (pageItem.refreshCommandReadiness) {
                pageItem.refreshCommandReadiness()
            }
            pageItem.setCommandFeedback(data.ready === false ? "not_ready_to_arm" : "ready_to_arm", command,
                data.ready === false ? "#ff6b6b" : "#58d68d")
            return
        }
        setErrorFeedback(command, statusItem, pageItem)
    }, function() {
        if (generation !== pageItem.runtimeGeneration) return
        pageItem.commandInFlight = false
        pageItem.commandPending = false
        setErrorFeedback(command, statusItem, pageItem)
    }, commandScope(pageItem, ""))
}

function applyAlarmCommandResult(data, command, statusItem, pageItem) {
    if (!data || data.ok !== false) {
        return false
    }
    if (data.error === "not_ready_to_arm") {
        pageItem.bypassUnlisted = alarmCommandReady(pageItem.alarmCommandDetails, command)
        mergeAlarmCommandDetail(pageItem, command, data)
        pageItem.bypassOffered = true
        if (pageItem.refreshCommandReadiness) {
            pageItem.refreshCommandReadiness()
        }
        if (pageItem.clearCommandFeedback) {
            pageItem.clearCommandFeedback()
        }
        if (pageItem.flashCommandButton) {
            pageItem.flashCommandButton(command, "#ff6b6b")
        }
        setStatus(statusItem, "", "#ff6b6b")
        if (pageItem.setCommandFeedback && !pageItem.bypassVisible()) {
            pageItem.setCommandFeedback("not_ready_to_arm", command, "#ff6b6b")
        }
        return true
    }
    if (data.error === "invalid_code") {
        pageItem.setCommandFeedback("invalid_code", command, "#ff6b6b")
        return true
    }
    if (data.error === "alarm_state_unchanged" || data.error === "alarm_command_rejected") {
        setErrorFeedback(command, statusItem, pageItem)
        return true
    }
    return false
}

function setErrorFeedback(command, statusItem, pageItem) {
    pageItem.setCommandFeedback("alarm_command_error", command, "#ff6b6b")
}

function mergeAlarmCommandDetail(pageItem, command, update) {
    var current = listOrEmpty(pageItem.alarmCommandDetails)
    var merged = []
    var found = false
    for (var i = 0; i < current.length; i++) {
        var item = copyObject(current[i])
        if (item.command === command) {
            item.ready = update.ready === true
            item.blocking_sensors = listOrEmpty(update.blocking_sensors)
            item.blocking_sensor_count = positiveNumber(update.blocking_sensor_count, item.blocking_sensors.length)
            found = true
        }
        merged.push(item)
    }
    if (!found) {
        merged.push({
            "command": command,
            "ready": update.ready === true,
            "blocking_sensors": listOrEmpty(update.blocking_sensors),
            "blocking_sensor_count": positiveNumber(update.blocking_sensor_count, listOrEmpty(update.blocking_sensors).length)
        })
    }
    pageItem.alarmCommandDetails = merged
}

function copyObject(source) {
    var result = {}
    if (!source) {
        return result
    }
    for (var key in source) {
        result[key] = source[key]
    }
    return result
}

function alarmLabel(raw, pageItem) {
    if (raw === "disarmed") return uiText(pageItem, "disarmed")
    if (raw === "armed_home") return uiText(pageItem, "armed_home") + " " + uiText(pageItem, "active")
    if (raw === "armed_away") return uiText(pageItem, "armed_away") + " " + uiText(pageItem, "active")
    if (raw === "armed_night") return uiText(pageItem, "armed_night") + " " + uiText(pageItem, "active")
    if (raw === "armed_custom_bypass") return uiText(pageItem, "armed_custom_bypass") + " " + uiText(pageItem, "active")
    if (raw === "armed_vacation") return uiText(pageItem, "armed_vacation") + " " + uiText(pageItem, "active")
    if (raw === "arming") return uiText(pageItem, "arming")
    if (raw === "pending") return uiText(pageItem, "pending")
    if (raw === "triggered") return uiText(pageItem, "triggered")
    if (raw === "unavailable") return uiText(pageItem, "offline")
    return uiText(pageItem, "unknown")
}

function alarmCommands(alarm) {
    if (alarm.commands && alarm.commands.length !== undefined) {
        var commands = []
        for (var i = 0; i < alarm.commands.length; i++) {
            if (alarm.commands[i].command) {
                commands.push(alarm.commands[i].command)
            }
        }
        return commands
    }
    return ["arm_home", "arm_away", "arm_night", "arm_vacation"]
}

function alarmCommandDetails(alarm) {
    var details = []
    if (alarm.commands && alarm.commands.length !== undefined) {
        for (var i = 0; i < alarm.commands.length; i++) {
            if (alarm.commands[i].command) {
                details.push(alarm.commands[i])
            }
        }
    }
    return details
}

function alarmCommandRequiresCode(details, command) {
    if (!details || details.length === undefined) {
        return false
    }
    for (var i = 0; i < details.length; i++) {
        if (details[i].command === command) {
            return details[i].code_required === true
        }
    }
    return false
}

function alarmCommandReady(details, command) {
    var detail = alarmCommandDetail(details, command)
    if (!detail) {
        return true
    }
    if (positiveNumber(detail.blocking_sensor_count, 0) > 0) {
        return false
    }
    if (listOrEmpty(detail.blocking_sensors).length > 0) {
        return false
    }
    return detail.ready !== false
}

function alarmCommandHasBlockers(details, command) {
    var detail = alarmCommandDetail(details, command)
    if (!detail) {
        return false
    }
    return positiveNumber(detail.blocking_sensor_count, 0) > 0
        || listOrEmpty(detail.blocking_sensors).length > 0
}

function alarmBlockingText(details, command, pageItem) {
    var detail = alarmCommandDetail(details, command)
    if (!detail || alarmCommandReady(details, command)) {
        return uiText(pageItem, "ready_to_arm")
    }
    var sensors = listOrEmpty(detail.blocking_sensors)
    if (sensors.length === 0) {
        return uiText(pageItem, "not_ready_to_arm")
    }
    var names = []
    var maxNames = sensors.length
    for (var i = 0; i < maxNames; i++) {
        names.push(sensors[i].name || sensors[i].entity_id || uiText(pageItem, "unknown"))
    }
    var count = positiveNumber(detail.blocking_sensor_count, sensors.length)
    var suffix = count > names.length ? " +" + (count - names.length) : ""
    return uiText(pageItem, "sensor_open") + ": " + names.join(", ") + suffix
}

function alarmOpenSensorsText(pageItem) {
    var sensors = listOrEmpty(pageItem.alarmOpenSensors)
    if (sensors.length === 0) {
        return ""
    }
    var names = []
    var maxNames = sensors.length
    for (var i = 0; i < maxNames; i++) {
        names.push(sensors[i].name || sensors[i].entity_id || uiText(pageItem, "unknown"))
    }
    var count = positiveNumber(pageItem.alarmOpenSensorCount, sensors.length)
    var suffix = count > names.length ? " +" + (count - names.length) : ""
    return uiText(pageItem, "sensor_open") + ": " + names.join(", ") + suffix
}

function alarmCommandDetail(details, command) {
    if (!details || details.length === undefined) {
        return null
    }
    for (var i = 0; i < details.length; i++) {
        if (details[i].command === command) {
            return details[i]
        }
    }
    return null
}

function commandForState(raw) {
    if (raw === "arming") return "disarm"
    if (raw === "pending") return "disarm"
    if (raw === "triggered") return "disarm"
    if (raw === "armed_home") return "arm_home"
    if (raw === "armed_away") return "arm_away"
    if (raw === "armed_night") return "arm_night"
    if (raw === "armed_custom_bypass") return "arm_custom_bypass"
    if (raw === "armed_vacation") return "arm_vacation"
    return ""
}

function contains(values, wanted) {
    for (var i = 0; i < values.length; i++) {
        if (values[i] === wanted) return true
    }
    return false
}

// The shown page stays when another one appears or drops out: by its title, the
// nearest one of several with the same title. A page that is gone keeps the place.
function shownPageIndex(previous, pages, index) {
    if (!previous[index]) return index
    var title = previous[index].title || previous[index].name || ""
    for (var distance = 0; distance < Math.max(previous.length, pages.length); distance++) {
        var places = [index - distance, index + distance]
        for (var i = 0; i < places.length; i++) {
            var page = pages[places[i]]
            if (page && (page.title || page.name || "") === title) return places[i]
        }
    }
    return index
}

function dashboardPages(data) {
    if (!isList(data && data.data && data.data.pages)) {
        return []
    }
    return data.data.pages
}

function sameDashboardValue(previous, value) {
    if (previous === value) return true
    if (previous === null || value === null) return false
    var kind = typeof previous
    if (kind !== typeof value) return false
    // Strings carry a length too, so primitives must be settled before isList.
    if (kind !== "object") return false
    var previousIsList = isList(previous)
    if (previousIsList !== isList(value)) return false
    if (previousIsList) {
        if (previous.length !== value.length) return false
        for (var i = 0; i < previous.length; i++) {
            if (!sameDashboardValue(previous[i], value[i])) return false
        }
        return true
    }
    var surplus = 0
    for (var previousKey in previous) {
        if (!sameDashboardValue(previous[previousKey], value[previousKey])) return false
        surplus++
    }
    for (var valueKey in value) {
        surplus--
    }
    return surplus === 0
}

function assignDashboardValue(target, key, value) {
    // target[key] is a QML variant: reading it converts the stored value back
    // into JavaScript, so read it once. Comparing structurally stops at the
    // first difference, where JSON.stringify had to build two complete strings
    // of the whole dashboard on every event-driven refresh.
    //
    // Reusing unchanged elements of a changed list used to happen here. It
    // cannot work: assigning to a variant property copies the whole structure
    // into a QVariant, so element identity is lost anyway. Skipping an
    // unchanged value entirely, below, is what actually preserves identity.
    if (sameDashboardValue(target[key], value)) return
    target[key] = value
}

function loadDashboardPage(statusItem, pageItem, fromRead) {
    var pageData = currentDashboardPage(pageItem)
    var energy = pageData.energy && isList(pageData.energy.views) ? pageData.energy : null
    assignDashboardValue(pageItem, "badges", listOrEmpty(pageData.badges))
    assignDashboardValue(pageItem, "items", dashboardWeatherPlaced(dashboardMixedItems(pageData.items), pageData.weather))
    applyWeather(pageItem, pageData.weather)
    assignDashboardValue(pageItem, "energy", energy || {})
    pageItem.energyVisible = energy !== null
    assignDashboardValue(pageItem, "agenda", pageData.agenda || {})
    pageItem.agendaVisible = !!pageData.agenda
    assignDashboardValue(pageItem, "visits", listOrEmpty((pageData.visitors || {}).rows))
    assignDashboardValue(pageItem, "leaveHome", pageData.leave_home || {})
    pageItem.leaveHomeVisible = !!pageData.leave_home
    assignDashboardValue(pageItem, "situations", pageData.situations || {})
    pageItem.situationsVisible = !!pageData.situations
    pageItem.pageTitle = dashboardPageTitle(pageData)
    pageItem.pageLabel = pageItem.pageCount > 1 ? uiText(pageItem, "page") + " " + (pageItem.currentPageIndex + 1) + "/" + pageItem.pageCount : ""
    if (pageItem.pageCount > 0) {
        setStatus(statusItem, uiText(pageItem, "page") + " " + (pageItem.currentPageIndex + 1)
            + " " + uiText(pageItem, "status_loaded"), "#58d68d", true, fromRead === true)
    }
}

function dashboardWeatherPlaced(items, weather) {
    var present = weather && weather.available !== undefined
    var result = []
    var placed = false
    for (var i = 0; i < items.length; i++) {
        if (items[i].kind !== "weather") {
            result.push(items[i])
        } else if (present && !placed) {
            result.push(items[i])
            placed = true
        }
    }
    if (present && !placed) result.unshift({kind: "weather"})
    return result
}

function currentDashboardPage(pageItem) {
    if (!pageItem.dashboardPages || pageItem.dashboardPages.length === 0) {
        return {}
    }
    if (pageItem.currentPageIndex < 0 || pageItem.currentPageIndex >= pageItem.dashboardPages.length) {
        pageItem.currentPageIndex = 0
    }
    return pageItem.dashboardPages[pageItem.currentPageIndex] || {}
}

function dashboardPageTitle(pageData) {
    if (!pageData) {
        return ""
    }
    var title = pageData.title || pageData.name || ""
    return title === "C300X" || title === "Home Assistant" ? "" : title
}

function applyWeather(pageItem, source) {
    if (!source || source.available === undefined) {
        pageItem.weatherVisible = false
        pageItem.weatherCondition = ""
        pageItem.weatherConditionKey = ""
        pageItem.weatherTemperature = ""
        pageItem.weatherHumidity = ""
        pageItem.weatherWind = ""
        assignDashboardValue(pageItem, "weatherForecast1", {})
        assignDashboardValue(pageItem, "weatherForecast2", {})
        pageItem.weatherSunrise = ""
        pageItem.weatherSunset = ""
        pageItem.weatherUpdated = ""
        pageItem.weatherColor = "#58d68d"
        return
    }
    pageItem.weatherVisible = true
    pageItem.weatherConditionKey = source.condition_key || source.condition || "unknown"
    pageItem.weatherCondition = pageItem.uiWeather ? pageItem.uiWeather(pageItem.weatherConditionKey, source.condition || "") : (source.condition || uiText(pageItem, "unknown"))
    pageItem.weatherTemperature = source.temperature || ""
    pageItem.weatherHumidity = source.humidity || ""
    pageItem.weatherWind = source.wind || ""
    assignDashboardValue(pageItem, "weatherForecast1", source.forecast_1 || {})
    assignDashboardValue(pageItem, "weatherForecast2", source.forecast_2 || {})
    pageItem.weatherSunrise = source.sunrise || ""
    pageItem.weatherSunset = source.sunset || ""
    pageItem.weatherUpdated = source.updated || ""
    pageItem.weatherColor = source.color || "#58d68d"
}

function dashboardItems(source, kind) {
    source = listOrEmpty(source)
    var target = []
    for (var i = 0; i < source.length; i++) {
        if (!source[i].entity_id || !source[i].domain) {
            continue
        }
        var item = {
            "kind": kind,
            "domain": source[i].domain,
            "entity_id": source[i].entity_id,
            "name": source[i].name || source[i].entity_id,
            "state": source[i].state === true
        }
        if (source[i].hasOwnProperty && source[i].hasOwnProperty("state_label")) {
            item.state_label = source[i].state_label
        } else if (source[i].label) {
            item.state_label = source[i].label
        }
        if (source[i].color) {
            item.color = source[i].color
        }
        target.push(item)
    }
    return target
}

function dashboardMixedItems(source) {
    source = listOrEmpty(source)
    var target = []
    for (var i = 0; i < source.length; i++) {
        var kind = source[i].kind || ""
        var normalized = []
        if (kind === "slider") {
            normalized = dashboardSliders([source[i]])
        } else if (kind === "choice") {
            normalized = dashboardChoices([source[i]])
        } else if (kind === "image") {
            normalized = dashboardImages([source[i]])
        } else if (kind === "weather" || kind === "navigation") {
            normalized = [{kind: kind}]
        } else {
            normalized = dashboardItems([source[i]], kind || "entity")
        }
        if (normalized.length > 0) {
            normalized[0].available = source[i].available !== false
            if (source[i].glyph) normalized[0].glyph = source[i].glyph
            if (source[i].tile_width) normalized[0].tile_width = source[i].tile_width
            if (source[i].tile_height) normalized[0].tile_height = source[i].tile_height
            if (source[i].details) normalized[0].details = source[i].details
            if (source[i].controls !== undefined) {
                normalized[0].controls = listOrEmpty(source[i].controls)
                normalized[0].available = source[i].available !== false
                normalized[0].current_temperature = source[i].current_temperature
                normalized[0].temperature_unit = source[i].temperature_unit || ""
            }
            target.push(normalized[0])
        }
    }
    return target
}

function dashboardDetailControls(item) {
    var controls = item ? listOrEmpty(item.controls) : []
    var result = []
    var hasPalette = false
    var cover = item && item.details && item.details.type === "cover"
    for (var i = 0; i < controls.length; i++) {
        if (controls[i].command === "color") hasPalette = true
    }
    for (var j = 0; j < controls.length; j++) {
        var control = controls[j]
        if (cover && (control.command === "open_cover" || control.command === "stop_cover" || control.command === "close_cover")) continue
        if (hasPalette && (control.command === "hue" || control.command === "saturation")) continue
        result.push(control)
    }
    return result
}

function dashboardControlByCommand(item, command) {
    var controls = item ? listOrEmpty(item.controls) : []
    for (var i = 0; i < controls.length; i++) {
        if (controls[i].command === command) return controls[i]
    }
    return null
}

function dashboardDetailSections(item) {
    if (!item || !item.details) return []
    if (item.details.type === "light" && dashboardControlByCommand(item, "color_temp_kelvin") && dashboardControlByCommand(item, "color")) {
        return ["white_mode", "color_mode"]
    }
    if (item.details.type === "climate") {
        var controls = listOrEmpty(item.controls)
        for (var i = 0; i < controls.length; i++) {
            if (!isMainClimateControl(controls[i])) return ["main_controls", "more_controls"]
        }
    }
    return []
}

function isMainClimateControl(control) {
    return control.command === "temperature" || control.command === "target_temp_low" || control.command === "target_temp_high" || control.command === "hvac_mode"
}

function dashboardVisibleControls(item, section) {
    var controls = dashboardDetailControls(item)
    var sections = dashboardDetailSections(item)
    var result = []
    for (var i = 0; i < controls.length; i++) {
        var control = controls[i]
        if (item && item.details && (item.details.type === "light" || item.details.type === "fan" || item.details.type === "media_player" || item.details.type === "humidifier") && control.command === "toggle") continue
        if (sections.length > 0 && item.details.type === "light") {
            if (section === "color_mode" && control.command === "color_temp_kelvin") continue
            if (section !== "color_mode" && control.command === "color") continue
        }
        if (sections.length > 0 && item.details.type === "climate") {
            if (isMainClimateControl(control) === (section === "more_controls")) continue
        }
        result.push(control)
    }
    return result
}

var ACTION_ROWS = {
    "media_player": ["media_previous_track", "media_play_pause", "media_next_track"],
    "lock": ["lock", "unlock", "open"],
    "vacuum": ["start", "pause", "stop", "return_to_base", "locate"],
    "valve": ["open_valve", "stop_valve", "close_valve"]
}

function dashboardActionCommands(item) {
    var type = item && item.details ? item.details.type : ""
    return ACTION_ROWS.hasOwnProperty(type) ? ACTION_ROWS[type] : []
}

function dashboardActionControls(item) {
    var commands = dashboardActionCommands(item)
    var controls = commands.length > 0 ? listOrEmpty(item.controls) : []
    var result = []
    for (var i = 0; i < commands.length; i++) {
        for (var j = 0; j < controls.length; j++) {
            if (controls[j].command === commands[i]) result.push(controls[j])
        }
    }
    return result
}

function dashboardListControls(item, section) {
    var visible = dashboardVisibleControls(item, section)
    var commands = dashboardActionCommands(item)
    if (commands.length === 0 || dashboardActionControls(item).length === 0) return visible
    var result = []
    for (var i = 0; i < visible.length; i++) {
        var inRow = false
        for (var j = 0; j < commands.length; j++) {
            if (visible[i].command === commands[j]) inRow = true
        }
        if (!inRow) result.push(visible[i])
    }
    return result
}

function dashboardCoverControls(item) {
    var controls = item ? listOrEmpty(item.controls) : []
    var result = []
    var commands = ["open_cover", "stop_cover", "close_cover"]
    for (var i = 0; i < commands.length; i++) {
        for (var j = 0; j < controls.length; j++) {
            if (controls[j].command === commands[i]) result.push(controls[j])
        }
    }
    return result
}

var QUICK_PAIR_COMMANDS = ["temperature", "brightness", "percentage", "value", "option"]
var QUICK_MEDIA_COMMANDS = ["media_previous_track", "media_play_pause", "media_next_track"]

function dashboardQuickControls(item) {
    var result = []
    var covers = dashboardCoverControls(item)
    for (var c = 0; c < covers.length; c++) {
        result.push({command: covers[c].command, kind: "button", steps: 0})
    }
    for (var m = 0; m < QUICK_MEDIA_COMMANDS.length; m++) {
        if (dashboardControlByCommand(item, QUICK_MEDIA_COMMANDS[m])) {
            result.push({command: QUICK_MEDIA_COMMANDS[m], kind: "button", steps: 0})
        }
    }
    if (result.length > 0) return result
    for (var i = 0; i < QUICK_PAIR_COMMANDS.length; i++) {
        var control = dashboardControlByCommand(item, QUICK_PAIR_COMMANDS[i])
        if (!control) continue
        var steps = 1
        if (control.command === "brightness" || control.command === "percentage") {
            steps = Math.max(1, Math.round(10 / positiveNumber(control.step, 1)))
        }
        result.push({command: control.command, kind: control.kind, steps: -steps})
        result.push({command: control.command, kind: control.kind, steps: steps})
        return result
    }
    return result
}

function dashboardCycleOption(control, direction) {
    var options = control ? listOrEmpty(control.options) : []
    if (options.length === 0) return null
    var current = -1
    for (var i = 0; i < options.length; i++) {
        if (String(options[i]) === String(control.value)) current = i
    }
    var next = current < 0 ? (direction > 0 ? 0 : options.length - 1) : (current + direction + options.length) % options.length
    return String(options[next])
}

function dashboardSliders(source) {
    source = listOrEmpty(source)
    var target = []
    for (var i = 0; i < source.length; i++) {
        if (!source[i].entity_id) {
            continue
        }
        target.push({
            "kind": "slider",
            "domain": source[i].domain || "c300x",
            "entity_id": source[i].entity_id,
            "name": source[i].name || source[i].entity_id,
            "state": false,
            "state_label": source[i].state_label || source[i].label || "",
            "value": Number(source[i].value || 0),
            "min": Number(source[i].min || 0),
            "max": Number(source[i].max || 100),
            "step": Number(source[i].step || 1)
        })
    }
    return target
}

function dashboardChoices(source) {
    source = listOrEmpty(source)
    var target = []
    for (var i = 0; i < source.length; i++) {
        if (!source[i].entity_id) {
            continue
        }
        target.push({
            "kind": "choice",
            "domain": source[i].domain || "c300x",
            "entity_id": source[i].entity_id,
            "name": source[i].name || source[i].entity_id,
            "state": false,
            "state_label": source[i].state_label || source[i].value || "",
            "value": source[i].value || "",
            "options": dashboardChoiceOptions(source[i].options)
        })
    }
    return target
}

function dashboardChoiceOptions(source) {
    source = listOrEmpty(source)
    var target = []
    for (var i = 0; i < source.length; i++) {
        if (source[i] && source[i].value !== undefined) {
            target.push({
                "label": source[i].label !== undefined ? String(source[i].label) : String(source[i].value),
                "value": String(source[i].value)
            })
        } else if (source[i] !== undefined && source[i] !== null) {
            target.push({
                "label": String(source[i]),
                "value": String(source[i])
            })
        }
    }
    return target
}

function dashboardImages(source) {
    source = listOrEmpty(source)
    var images = []
    for (var i = 0; i < source.length; i++) {
        if (!source[i].source) {
            continue
        }
        images.push({
            "kind": "image",
            "source": imageSource(source[i].source),
            "caption": String(source[i].caption || ""),
            "width": positiveNumber(source[i].width, 220),
            "height": positiveNumber(source[i].height, 120)
        })
        if (source[i].live_camera) images[images.length - 1].live_camera = String(source[i].live_camera)
    }
    return images
}

function imageSource(source) {
    source = String(source || "")
    return source
}

function positiveNumber(value, fallbackValue) {
    var numberValue = Number(value)
    if (isNaN(numberValue) || numberValue <= 0) {
        return fallbackValue
    }
    return numberValue
}

function isList(value) {
    return value && value.length !== undefined
}

function listOrEmpty(value) {
    return isList(value) ? value : []
}

function formatActiveSince(value, pageItem) {
    if (!value || value.length < 16) {
        return ""
    }
    return uiText(pageItem, "since") + " " + value.substring(8, 10) + "." + value.substring(5, 7) + ". " + value.substring(11, 16)
}

function uiText(pageItem, key) {
    if (pageItem && pageItem.uiText) {
        return pageItem.uiText(key)
    }
    return key
}

function startEventWatch(callback, owner, topics) {
    if (owner && owner.uiBaseUrl) useBaseUrl(owner.uiBaseUrl)
    if (eventWatching === true && eventOwner === (owner || null)) {
        eventCallback = callback
        return
    }
    stopEventWatch()
    eventCallback = callback
    eventTopics = topics
    eventOwner = owner || null
    eventRetryDelay = 1000
    eventFailed = false
    eventWatching = true
    requestNextEvent(true)
}

function eventWatchActive(owner) {
    return eventWatching === true && eventOwner === (owner || null)
}

function stopEventWatch(owner) {
    if (owner && eventOwner !== owner) return
    eventWatching = false
    eventCallback = null
    if (eventOwner && eventOwner.eventRetryTimer) eventOwner.eventRetryTimer.stop()
    eventOwner = null
    dropEventRequest()
}

function dropEventRequest() {
    var request = eventRequest
    eventRequest = null
    if (request) {
        request.onreadystatechange = function() {}
        removeConnection(request)
        if (request.readyState < 4) request.abort()
    }
}

function eventWatchFailed() {
    dropEventRequest()
    eventFailed = true
    var timer = eventOwner ? eventOwner.eventRetryTimer : null
    if (!timer) {
        eventWatching = false
    } else if (!timer.running) {
        timer.interval = eventRetryDelay
        eventRetryDelay = Math.min(eventRetryDelay * 2, 30000)
        timer.restart()
    }
    if (eventCallback) eventCallback({topic: "connection.error", changed: {}})
}

function failEventWatch(owner) {
    if (eventWatchActive(owner)) eventWatchFailed()
}

function retryEventWatch() {
    if (eventWatching === true && eventRequest === null) requestNextEvent(true)
}

function stopDashboardRuntime() {
    stopEventWatch()
    // Before the aborts: an abort completes its request, and a completed
    // request would otherwise start the next queued one that is being torn
    // down here.
    forwardQueue = []
    forwardActive = null
    while (connections.length > 0) {
        var request = connections.pop()
        request.onreadystatechange = function() {}
        if (request.readyState < 4) request.abort()
    }
}

function requestNextEvent(sync) {
    cleanupConnections()
    if (eventWatching !== true || eventRequest !== null) {
        return
    }

    var xhr = new XMLHttpRequest()
    eventRequest = xhr
    xhr.startTime = Date.now()
    xhr.longPoll = !sync
    connections.push(xhr)
    xhr.onreadystatechange = function() {
        if (xhr.readyState !== 4) {
            return
        }
        removeConnection(xhr)
        if (eventRequest !== xhr || eventWatching !== true) return
        eventRequest = null
        var data = null
        if (xhr.status === 200) {
            try { data = JSON.parse(xhr.responseText) } catch (error) {}
        }
        if (!data || typeof data.revision !== "number") {
            eventWatchFailed()
            return
        }
        var event = null
        if (sync) {
            event = {topic: "watch.sync", recovered: eventFailed, changed: {}}
            eventFailed = false
        } else {
            eventRetryDelay = 1000
            if (data.changed === true) {
                var named = data.reset === true || !data.topics ? eventTopics : data.topics
                event = {topic: "watch.change", changed: {}}
                for (var index = 0; index < named.length; index++) event.changed[named[index]] = true
            }
        }
        eventRevision = data.revision
        try {
            if (event && eventCallback) eventCallback(event)
        } catch (error) {
            eventWatchFailed()
            return
        }
        requestNextEvent(false)
    }
    xhr.open("GET", BASE_URL + (sync ? "/ui/events/status"
        : "/ui/events/next?since=" + eventRevision + "&topics=" + eventTopics.join(",")))
    xhr.send()
}

function removeConnection(xhr) {
    var index = connections.length
    while (index--) {
        if (connections[index] === xhr) {
            connections.splice(index, 1)
            return
        }
    }
}

// Every request this function sends is forwarded to Home Assistant by the
// agent, which keeps exactly one of them in flight: forward_to_homeassistant
// stores the client socket in display_client_fd and answers a second request
// with 503 display_command_pending until the first one is done or the Home
// Assistant timeout expires.
//
// That collision is avoidable rather than worth reporting, because this
// library is its only producer. The four forwarding routes are loopback only,
// so nothing off the device can take the slot, all of them are reached from
// here, and QML shares one instance of a .pragma library across the home,
// alarm and dashboard pages. Waking from standby used to collide reliably: the
// home page refreshes its dynamic buttons when it becomes visible, and opening
// the alarm or dashboard page in that window hit the busy slot.
//
// The event long poll deliberately does not go through here. It has its own
// request and its own waiter slots in the agent, and it blocks for seconds by
// design, so serialising it would stall every other request behind it.
var FORWARD_QUEUE_LIMIT = 8
var forwardActive = null
var forwardQueue = []

function commandScope(owner, counter) {
    return {owner: owner, generation: owner.runtimeGeneration, counter: counter,
        counterValue: counter ? owner[counter] : 0, expires: Date.now() + 10000}
}

function commandScopeCurrent(scope) {
    return !scope || (scope.owner && scope.owner.runtimeGeneration === scope.generation
        && (!scope.counter || scope.owner[scope.counter] === scope.counterValue))
}

function cancelPageCommands(owner, counter) {
    for (var i = forwardQueue.length - 1; i >= 0; i--) {
        var entry = forwardQueue[i]
        if (entry.scope && entry.scope.owner === owner && (counter === undefined || entry.scope.counter === counter)) {
            forwardQueue.splice(i, 1)
            entry.path = ""
            entry.waiters = []
        }
    }
    // A sent action cannot be recalled. Keep its slot until completion, but
    // detach its callbacks so cancellation cannot report a late success.
    if (forwardActive && forwardActive.scope && forwardActive.scope.owner === owner
            && (counter === undefined || forwardActive.scope.counter === counter)) {
        forwardActive.waiters = []
    }
}

function getJson(path, callback, errorCallback, scope) {
    forwardRequest(path, callback, errorCallback, "", scope)
}

function invalidateSharedRead(path) {
    // A queued read is still fresh; an already dispatched read may predate the
    // event. Keep its existing callers, but never attach the invalidation to it.
    if (forwardActive && forwardActive.sharedPath === path) forwardActive.sharedPath = ""
}

function getJsonShared(path, callback, errorCallback, owner) {
    // For an idempotent read only. Such a request answers every caller the
    // same way, so two pages asking for the same path at the same time share
    // one round trip instead of taking the slot twice - waking from standby
    // asks /ui/state from the home page and from the page being opened.
    // Commands never come through here: folding two of them would execute one
    // and silently drop the other.
    if (forwardActive !== null && forwardActive.sharedPath === path) {
        forwardActive.waiters.push({callback: callback, errorCallback: errorCallback, owner: owner})
        return
    }
    for (var i = 0; i < forwardQueue.length; i++) {
        if (forwardQueue[i].sharedPath === path) {
            forwardQueue[i].waiters.push({callback: callback, errorCallback: errorCallback, owner: owner})
            return
        }
    }
    forwardRequest(path, callback, errorCallback, path, null, owner)
}

function forwardRequest(path, callback, errorCallback, sharedPath, scope, owner) {
    cleanupConnections()
    var entry = {
        path: path,
        scope: scope,
        sharedPath: sharedPath,
        waiters: [{callback: callback, errorCallback: errorCallback, owner: owner}]
    }
    if (forwardActive !== null) {
        if (forwardQueue.length >= FORWARD_QUEUE_LIMIT) {
            // Unreachable while each page keeps one request in flight. Report
            // it rather than drop it, so a pressed button never goes silent.
            if (errorCallback) errorCallback("queue full")
            return
        }
        forwardQueue.push(entry)
        return
    }
    sendForward(entry)
}

function sendForward(entry) {
    if (!commandScopeCurrent(entry.scope)) return
    if (entry.sharedPath) {
        for (var w = entry.waiters.length - 1; w >= 0; w--) {
            if (entry.waiters[w].owner && !entry.waiters[w].owner.visible) entry.waiters.splice(w, 1)
        }
        if (!entry.waiters.length) return
    }
    if (entry.scope && Date.now() >= entry.scope.expires) {
        for (var i = 0; i < entry.waiters.length; i++) {
            try {
                if (entry.waiters[i].errorCallback) entry.waiters[i].errorCallback("command expired")
            } catch (error) {}
        }
        entry.path = ""
        return
    }
    var xhr = new XMLHttpRequest()
    xhr.scope = entry.scope
    xhr.sharedPath = entry.sharedPath
    xhr.waiters = entry.waiters
    forwardActive = xhr
    connections.push(xhr)
    xhr.startTime = Date.now()
    xhr.onreadystatechange = function() {
        if (xhr.readyState !== 4) {
            return
        }
        removeConnection(xhr)
        try {
            deliverForward(xhr)
        } finally {
            // Even a callback that throws has to hand the slot on, or the
            // whole display would stop talking to the agent.
            finishForward(xhr)
        }
    }
    try {
        xhr.open("GET", BASE_URL + entry.path)
        xhr.send()
    } catch (error) {
        xhr.onreadystatechange = function() {}
        try { xhr.abort() } catch (abortError) {}
        removeConnection(xhr)
        try { deliverForward(xhr, "transport error") } finally { finishForward(xhr) }
    }
}

function deliverForward(xhr, transportError) {
    var waiters = xhr.waiters
    // Taken before the first callback runs: a callback can start the next
    // request, and an answered read must not still collect waiters.
    xhr.waiters = []
    xhr.sharedPath = ""
    if (!commandScopeCurrent(xhr.scope)) return
    var data = null
    var failure = transportError || ""
    if (xhr.scope && Date.now() >= xhr.scope.expires) {
        failure = "command expired"
    } else if (!failure && xhr.status === 200) {
        try {
            data = JSON.parse(xhr.responseText)
        } catch (error) {
            failure = "Invalid JSON"
        }
    } else if (!failure) {
        failure = "API error: " + xhr.status
    }
    for (var i = 0; i < waiters.length; i++) {
        try {
            if (failure.length === 0) {
                try {
                    waiters[i].callback(data)
                } catch (error) {
                    if (waiters[i].errorCallback) waiters[i].errorCallback("Invalid JSON")
                }
            } else if (waiters[i].errorCallback) {
                waiters[i].errorCallback(failure)
            }
        } catch (error) {
            // One page's broken handler must not keep the pages sharing this
            // answer from being told.
        }
    }
}

function finishForward(xhr) {
    if (forwardActive !== xhr) {
        return
    }
    forwardActive = null
    while (forwardActive === null && forwardQueue.length > 0) {
        sendForward(forwardQueue.shift())
    }
}

function cleanupConnections() {
    var pending = connections.slice(0)
    var i = pending.length
    while (i--) {
        var request = pending[i]
        if (request.longPoll === true && request === eventRequest && eventWatching === true) {
            continue
        }
        if (Date.now() - request.startTime > 10000) {
            if (request.readyState < 4) request.abort()
            removeConnection(request)
        }
    }
}

var LIVE_CAMERA_QUIET = ["", "stopped", "replaced", "preempted", "abandoned", "device_busy"]
var LIVE_CAMERA_SCREEN_HOLD = 180000
var LIVE_CAMERA_UNREACHABLE = ["unreachable", "unknown_camera", "timeout", "refused", "closed", "stalled", "auth_failed", "not_found", "send_failed", "invalid_response"]
var liveCameraRequest = null
var liveCameraStopRequest = null
var liveCameraViewing = false

function liveCameraReason(result) {
    result = String(result || "").replace(/^livecam_/, "")
    if (contains(LIVE_CAMERA_QUIET, result)) return ""
    return contains(LIVE_CAMERA_UNREACHABLE, result) ? "live_camera_unreachable" : "live_camera_no_picture"
}

function liveCameraPost(action, body, callback, touchView) {
    var request = new XMLHttpRequest()
    request.onreadystatechange = function() {
        if (request.readyState !== 4) return
        var data = null
        try { data = JSON.parse(request.responseText) } catch (error) {}
        callback(request, request.status, data)
    }
    try {
        request.open("POST", BASE_URL + "/ui/livecam/" + action, true)
        if (touchView) request.setRequestHeader("X-C300X-Touch-View", touchView)
        request.setRequestHeader("X-C300X-UI", "1")
        request.setRequestHeader("Content-Type", "application/json")
        request.send(body)
    } catch (error) {
        request.onreadystatechange = function() {}
        return null
    }
    return request
}

function liveCameraDrop() {
    var request = liveCameraRequest
    liveCameraRequest = null
    if (request) {
        request.onreadystatechange = function() {}
        if (request.readyState < 4) request.abort()
    }
}

function liveCameraAsk(owner, action, body) {
    liveCameraDrop()
    owner.waiting = true
    owner.tick.interval = 5000
    owner.tick.restart()
    liveCameraRequest = liveCameraPost(action, body, function(request, status, data) {
        if (liveCameraRequest !== request) return
        liveCameraRequest = null
        liveCameraAnswer(owner, status, data)
    }, dashboardTouchView)
    if (!liveCameraRequest) liveCameraAnswer(owner, 0, null)
}

function liveCameraStart(owner, camera, touchPage) {
    dashboardTouchReset()
    if (touchPage) {
        dashboardTouchView = newDashboardTouchView()
        owner.touchView = dashboardTouchView
    }
    liveCameraViewing = true
    if (owner.hold) {
        owner.hold.interval = LIVE_CAMERA_SCREEN_HOLD
        owner.hold.start()
    }
    liveCameraAsk(owner, "start", JSON.stringify({id: String(camera), plane: "page"}))
}

function liveCameraAnswer(owner, status, data) {
    if (!owner.shown) return
    owner.waiting = false
    if (status !== 200 || !data || data.ok !== true) {
        if (data && data.error) liveCameraViewing = false
        liveCameraEnd(owner, data && data.error ? data.error : "no_picture")
    } else if (data.state !== "starting" && data.state !== "playing") {
        liveCameraViewing = false
        liveCameraEnd(owner, data.result)
    } else {
        owner.tick.interval = data.state !== "playing" ? 500 : owner.playing ? 3000 : 100
        if (data.state === "playing") owner.playing = true
        owner.tick.restart()
    }
}

function liveCameraTick(owner) {
    if (!owner.shown) return
    if (owner.reason !== "") {
        owner.close()
    } else if ((owner.touchView || "") !== dashboardTouchView) {
        return
    } else if (owner.waiting) {
        liveCameraEnd(owner, "no_picture")
    } else {
        if (owner.playing) owner.reveal()
        liveCameraAsk(owner, "keepalive", "{}")
    }
}

function liveCameraEnd(owner, result) {
    var reason = liveCameraReason(result)
    liveCameraStop(owner)
    if (reason === "") {
        owner.close()
        return
    }
    owner.reason = reason
    owner.playing = false
    owner.tick.interval = 5000
    owner.tick.restart()
}

function liveCameraStop(owner) {
    owner.waiting = false
    owner.tick.stop()
    if (owner.hold) owner.hold.stop()
    if ((owner.touchView || "") !== dashboardTouchView) return
    var view = dashboardTouchView
    dashboardTouchReset()
    liveCameraDrop()
    if (!liveCameraViewing) return
    liveCameraViewing = false
    liveCameraStopRequest = liveCameraPost("stop", "{}", function() { liveCameraStopRequest = null }, view)
}

function dashboardStream(pages, index, key) {
    pages = listOrEmpty(pages)
    var stream = index >= 0 && index < pages.length && pages[index] ? pages[index].stream : null
    return stream && typeof stream[key] === "string" ? stream[key] : ""
}

// Renderer profile: Page 0 is the only board. Never load tile or detail state.
function rendererRefresh(page) {
    if (!page.pageActive) return
    if (page.dashboardLoading) {
        page.dashboardRefreshAgain = true
        return
    }
    page.dashboardLoading = true
    var generation = page.runtimeGeneration
    var path = "/homeassistant"
    if (page.revision && page.dashboardPages.length) path += "?revision=" + encodeURIComponent(page.revision)
    getJson(path, function(data) {
        if (generation !== page.runtimeGeneration) return
        page.dashboardLoading = false
        if (!data || data.not_modified !== true) {
            page.revision = data && data.revision !== undefined ? String(data.revision) : ""
            page.preventReturnToHomepage = !!data && data.preventReturnToHomepage === true
            var pages = dashboardPages(data)
            assignDashboardValue(page, "dashboardPages", dashboardStream(pages, 0, "camera") ? [pages[0]] : [])
        }
        if (page.dashboardRefreshAgain) {
            page.dashboardRefreshAgain = false
            rendererRefresh(page)
        }
    }, function() {
        if (generation !== page.runtimeGeneration) return
        page.dashboardLoading = false
        page.dashboardRefreshAgain = false
        page.watchFailed = true
        page.revision = ""
    })
}

var DASHBOARD_TOUCH_MOVE = 40
var DASHBOARD_TOUCH_WAIT = 2000
var DASHBOARD_TOUCH_HOLD = 2400
var DASHBOARD_TOUCH_QUEUE = 16
var DASHBOARD_BACK_WAIT = 2000
var dashboardTouchRequest = null
var dashboardTouchSent = 0
var dashboardTouchMoved = 0
var dashboardTouchQueue = []
var dashboardTouchView = ""
var dashboardTouchFinger = 0
var dashboardTouchTarget = ""
var dashboardTouchConfirmed = ""
var dashboardViewSerial = 0

function newDashboardTouchView() {
    var id = ""
    for (var i = 0; i < 3; i++)
        id += ("00000000" + Math.floor(Math.random() * 4294967296).toString(16)).slice(-8)
    return id + ("00000000" + (++dashboardViewSerial).toString(16)).slice(-8)
}

function dashboardTouchReset() {
    var pending = dashboardTouchRequest
    dashboardTouchRequest = null
    dashboardTouchQueue = []
    dashboardTouchTarget = ""
    dashboardTouchConfirmed = ""
    dashboardTouchView = ""
    dashboardTouchFinger = 0
    if (pending) pending.abort()
    dashboardBackDrop()
}

function dashboardNow() {
    return Date.now()
}

function dashboardPoint(value, size) {
    return Math.max(0, Math.min(size - 1, Math.round(Number(value) || 0)))
}

function reserveDashboardGesture() {
    var queue = dashboardTouchQueue
    while (queue.length + 3 > DASHBOARD_TOUCH_QUEUE) {
        var down = -1
        var up = -1
        for (var i = 0; i < queue.length; i++) {
            if (queue[i].type === "down") down = i
            else if (down >= 0 && queue[i].type === "up" && queue[i].gesture === queue[down].gesture) {
                up = i
                break
            }
        }
        if (up < 0) return false
        queue.splice(down, up - down + 1)
    }
    return true
}

function dashboardTouch(owner, url, type, x, y) {
    if (!dashboardTouchView || owner.touchView !== dashboardTouchView) return
    if (type === "down") {
        if (dashboardTouchTarget || dashboardBackPending || dashboardBackRequest || !reserveDashboardGesture()) return
        dashboardTouchFinger++
        dashboardTouchTarget = url
    }
    if (!dashboardTouchTarget) return
    var gesture = dashboardTouchView + "/" + dashboardTouchFinger
    var queue = dashboardTouchQueue
    var last = queue[queue.length - 1]
    if (type === "move" && last && last.gesture === gesture && last.type === "move") queue.pop()
    queue.push({url: dashboardTouchTarget, gesture: gesture,
        type: type, body: JSON.stringify({type: type, x: dashboardPoint(x, 800), y: dashboardPoint(y, 480)})})
    if (type === "up") dashboardTouchTarget = ""
    dashboardTouchPump()
}

function dashboardTouchPump() {
    var now = dashboardNow()
    if (dashboardTouchQueue.length === 0) {
        if (dashboardBackPending && !dashboardTouchRequest && !dashboardTouchTarget) {
            var pending = dashboardBackPending
            dashboardBackPending = null
            dashboardBack(pending.owner, pending.url, pending.alarm)
        }
        return
    }
    if (dashboardTouchRequest && now - dashboardTouchSent < DASHBOARD_TOUCH_WAIT) return
    if (dashboardTouchQueue[0].type === "move" && dashboardTouchQueue.length === 1 && now - dashboardTouchMoved < DASHBOARD_TOUCH_MOVE) return
    dashboardTouchSend(dashboardTouchQueue.shift())
}

function dashboardTouchStationary(owner) {
    if (!dashboardTouchView || owner.touchView !== dashboardTouchView) return
    dashboardTouchPump()
    if (!dashboardTouchTarget || dashboardTouchRequest || dashboardTouchQueue.length ||
        dashboardTouchConfirmed !== dashboardTouchView + "/" + dashboardTouchFinger ||
        dashboardNow() - dashboardTouchSent < DASHBOARD_TOUCH_HOLD) return
    dashboardTouchSend({url: dashboardTouchTarget, gesture: dashboardTouchConfirmed, type: "hold", body: '{"type":"hold"}'})
}

function dashboardTouchSend(next) {
    var old = dashboardTouchRequest
    dashboardTouchRequest = null
    if (old) old.abort()
    var request = new XMLHttpRequest()
    dashboardTouchRequest = request
    dashboardTouchSent = dashboardNow()
    if (next.type === "move") dashboardTouchMoved = dashboardTouchSent
    request.onreadystatechange = function() {
        if (request.readyState !== 4 || dashboardTouchRequest !== request) return
        dashboardTouchRequest = null
        dashboardTouchConfirmed = request.status === 204 && next.type !== "up" ? next.gesture : ""
        dashboardTouchPump()
    }
    request.open("POST", BASE_URL + "/ui/dashboard-touch", true)
    request.setRequestHeader("X-C300X-UI", "1")
    request.setRequestHeader("X-C300X-Touch-URL", next.url)
    request.setRequestHeader("X-C300X-Gesture", next.gesture)
    request.setRequestHeader("Content-Type", "application/json")
    request.send(next.body)
}

var dashboardBackRequest = null
var dashboardBackPending = null
var dashboardBackView = ""

function dashboardBackDrop() {
    var request = dashboardBackRequest
    dashboardBackRequest = null
    dashboardBackPending = null
    dashboardBackView = ""
    if (request) {
        request.onreadystatechange = function() {}
        if (request.readyState < 4) request.abort()
    }
}

function dashboardBack(owner, url, alarm) {
    if (dashboardBackRequest || dashboardBackPending) return
    if (!owner.playing || !url || !dashboardTouchView || owner.touchView !== dashboardTouchView) {
        owner.backDone(false)
        return
    }
    var view = dashboardTouchView
    if (dashboardTouchRequest || dashboardTouchTarget || dashboardTouchQueue.length) {
        dashboardBackPending = {owner: owner, url: url, alarm: alarm}
        dashboardBackView = view
        owner.backWait.interval = DASHBOARD_BACK_WAIT
        owner.backWait.restart()
        return
    }
    var request = new XMLHttpRequest()
    request.onreadystatechange = function() {
        if (request.readyState !== 4 || dashboardBackRequest !== request) return
        dashboardBackDrop()
        owner.backWait.stop()
        if (!owner.shown || owner.touchView !== view || dashboardTouchView !== view) return
        if (alarm) {
            owner.backDone(request.status === 204)
            return
        }
        var data = null
        try { data = JSON.parse(request.responseText) } catch (error) {}
        owner.backDone(request.status === 200 && !!data && data.ok === true && data.back === true)
    }
    dashboardBackRequest = request
    dashboardBackView = view
    owner.backWait.interval = DASHBOARD_BACK_WAIT
    owner.backWait.restart()
    try {
        request.open("POST", BASE_URL + "/ui/dashboard-touch", true)
        request.setRequestHeader("X-C300X-UI", "1")
        request.setRequestHeader("X-C300X-Touch-URL", url)
        request.setRequestHeader("X-C300X-Gesture", view + "/" + (++dashboardTouchFinger))
        request.setRequestHeader("Content-Type", "application/json")
        request.send(alarm ? '{"type":"alarm"}' : '{"type":"back"}')
    } catch (error) {
        dashboardBackDrop()
        owner.backWait.stop()
        owner.backDone(false)
    }
}

function dashboardBackWaited(owner) {
    if (!(dashboardBackRequest || dashboardBackPending) || owner.touchView !== dashboardBackView) return
    dashboardBackDrop()
    if (owner.shown && owner.touchView === dashboardTouchView) owner.backDone(false)
}

function dashboardRoundKeys(x, y, wide, high, width, height) {
    var left = Math.floor(x)
    var top = Math.floor(y)
    var size = Math.round(Math.min(wide, high))
    var middleX = 2 * left + size
    var middleY = 2 * top + size
    var keys = []
    var from = 0
    var start = -1
    var end = -1
    for (var row = 0; row <= height; row++) {
        var a = -1
        var b = -1
        var away = Math.max(0, 2 * row - middleY, middleY - 2 * row - 2)
        if (row < height && away < size) {
            var square = size * size - away * away
            var half = Math.floor(Math.sqrt(square))
            if (half * half < square) half++
            a = Math.max(0, Math.floor((middleX - half) / 2))
            b = Math.min(width, Math.ceil((middleX + half) / 2))
        }
        if (row < height && a === start && b === end) continue
        if (row > from && start < 0) keys.push([0, from, width, row - from])
        if (row > from && start > 0) keys.push([0, from, start, row - from])
        if (row > from && start >= 0 && end < width) keys.push([end, from, width - end, row - from])
        from = row
        start = a
        end = b
    }
    return keys
}
