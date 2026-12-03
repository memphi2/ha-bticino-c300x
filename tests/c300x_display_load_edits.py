"""The display files of 3.2.0 against the ones 3.1.0 installed, as text pairs.

Used by tests/test_c300x_same_as_2_10_0.py. Each pair is a text as the patch
writes it now and the text 3.1.0 wrote in its place; every current text occurs
exactly once in its file. Putting the 3.1.0 texts back gives the files the
older declared edits of that test then reduce to release 2.10.0.

What changed (3.2.0, display load):

- One event watch for all pages, in c300x_ha.js. It starts with one local
  request for the agent's revision, the page reads its state once when that
  is answered, and the long poll continues from that revision. The watch of
  c300x_memos.js and the second read on every page open are gone.
- A page names the topics it shows (`&topics=`), and the agent's answer names
  the ones that changed. The home page no longer wakes for dashboard events.
- The home page watches only while the screen is on and reads once when it
  comes back (the vendor's screen-state signal).
"""

DISPLAY_LOAD_EDITS: dict[str, tuple[tuple[str, str], ...]] = {
    "HomePage.qml": (
        (
            '    property alias eventRetryTimer: memoRetryTimer\n',
            '    property alias memoEventRetryTimer: memoRetryTimer\n',
        ),
        (
            '        onTriggered: HAConfig.retryEventWatch()\n',
            '        onTriggered: MemoSync.retryEventWatch()\n',
        ),
        (
            '        MemoSync.syncHomeNotifications(page, function(ok) {\n'
            '            if (!ok) HAConfig.failEventWatch(page)\n'
            '        })\n'
            '    }\n'
            '\n'
            '    function handleMessageNotificationEvent(event) {\n'
            '        if (!event) return\n'
            '        if (event.topic === "connection.error") {\n'
            '            MemoSync.cancelHomeNotifications()\n'
            '            page.externalUnreadMessages = -1\n'
            '            page.externalUnreadMemos = -1\n'
            '            return\n'
            '        }\n'
            '        var started = event.topic === "watch.sync"\n'
            '        var registrationPossible = event.changed["display_bridge.state"] === true\n'
            '        if (registrationPossible || (started && event.recovered) || event.changed["notifications"] || event.changed["assist"]) {\n',
            '        MemoSync.syncHomeNotifications(page)\n'
            '    }\n'
            '\n'
            '    function handleMessageNotificationEvent(event) {\n'
            '        var registrationPossible = event && (event.missedRevisions || event.topic === "display_bridge.state")\n'
            '        if (registrationPossible || (event && (event.topic === "notifications" || event.topic === "assist"))) {\n',
        ),
        (
            '        if (started || event.changed["memos"] || event.changed["answering_machine.messages"]) {\n',
            '        if (event && (event.topic === "memos" || event.topic === "answering_machine.messages")) {\n',
        ),
        (
            '        HAConfig.startEventWatch(handleMessageNotificationEvent, page,\n'
            '            ["notifications", "assist", "display_bridge.state", "memos", "answering_machine.messages"])\n'
            '    }\n'
            '\n'
            '    function stopMessageNotificationWatch() {\n'
            '        HAConfig.stopEventWatch(page)\n'
            '        MemoSync.cancelHomeNotifications()\n',
            '        stopMessageNotificationWatch()\n'
            '        refreshMessageNotifications()\n'
            '        MemoSync.startEventWatch(handleMessageNotificationEvent)\n'
            '    }\n'
            '\n'
            '    function stopMessageNotificationWatch() {\n'
            '        MemoSync.stopEventWatch()\n',
        ),
        (
            '    property bool screenOff: false\n'
            '    property bool watching: visible && !screenOff\n'
            '    onWatchingChanged: {\n'
            '        if (watching) {\n'
            '            page.startMessageNotificationWatch()\n'
            '            page.refreshDisplayBridgeButtons()\n',
            '    onVisibleChanged: {\n'
            '        if (visible) {\n'
            '            page.refreshDisplayBridgeButtons()\n'
            '            page.startMessageNotificationWatch()\n',
        ),
        (
            '    }\n'
            '\n'
            '    Connections {\n'
            '        target: global.screenState\n'
            '        onStateChangedInt: page.screenOff = new_state === ScreenState.ScreenOff\n',
            "",
        ),
    ),
    "Alarm.qml": (
        (
            '        if (visible) {\n'
            '            startStatusWatch()\n',
            '        if (visible) {\n'
            '            refreshAlarmStatus(false)\n'
            '            startStatusWatch()\n',
        ),
        (
            '        clearCommandFeedback()\n'
            '        startStatusWatch()\n',
            '        clearCommandFeedback()\n'
            '        refreshAlarmStatus(false)\n'
            '        startStatusWatch()\n',
        ),
        (
            '        Api.startEventWatch(handleStatusEvent, page, ["alarm", "notifications", "display_bridge.state"])\n'
            '    }\n'
            '\n'
            '    function stopStatusWatch() {\n'
            '        Api.stopEventWatch(page)\n',
            '        Api.startEventWatch(handleStatusEvent)\n'
            '    }\n'
            '\n'
            '    function stopStatusWatch() {\n'
            '        Api.stopEventWatch()\n',
        ),
        (
            '        if (event && event.topic === "watch.sync") {\n'
            '            refreshAlarmStatus(false)\n'
            '            return\n'
            '        }\n'
            '        if (event && event.topic === "watch.change") {\n',
            '        if (event && (event.missedRevisions === true || event.topic === "alarm" || event.topic === "notifications" || event.topic === "display_bridge.state")) {\n',
        ),
        (
            '            if (Api.eventWatchActive(page)) {\n'
            '                watchFailed = false\n'
            '                refreshAlarmStatus(true)\n'
            '            } else {\n'
            '                startStatusWatch()\n'
            '            }\n',
            '            startStatusWatch()\n'
            '            refreshAlarmStatus(true)\n',
        ),
    ),
    "HomeAssistant.qml": (
        (
            '        status.held = false\n'
            '        startWatch()\n',
            '        status.held = false\n'
            '        Api.dashboard(status, page)\n'
            '        startWatch()\n',
        ),
        (
            '        }, page, ["alarm", "notifications", "display_bridge.state", "media.closed"])\n',
            '        })\n',
        ),
        (
            '            if (Api.eventWatchActive(page)) {\n'
            '                watchFailed = false\n'
            '                Api.dashboard(status, page)\n'
            '            } else {\n'
            '                startWatch()\n'
            '            }\n',
            '            startWatch()\n'
            '            Api.dashboard(status, page)\n',
        ),
    ),
    "js/c300x_ha.js": (
        (
            'var eventOwner = null\n'
            'var eventRetryDelay = 1000\n'
            'var eventFailed = false\n'
            'var eventTopics = []\n',
            "",
        ),
        (
            'function startEventWatch(callback, owner, topics) {\n'
            '    if (owner && owner.uiBaseUrl) useBaseUrl(owner.uiBaseUrl)\n'
            '    if (eventWatching === true && eventOwner === (owner || null)) {\n'
            '        eventCallback = callback\n'
            '        return\n'
            '    }\n'
            '    stopEventWatch()\n'
            '    eventCallback = callback\n'
            '    eventTopics = topics\n'
            '    eventOwner = owner || null\n'
            '    eventRetryDelay = 1000\n'
            '    eventFailed = false\n'
            '    eventWatching = true\n'
            '    requestNextEvent(true)\n'
            '}\n'
            '\n'
            'function eventWatchActive(owner) {\n'
            '    return eventWatching === true && eventOwner === (owner || null)\n'
            '}\n'
            '\n'
            'function stopEventWatch(owner) {\n'
            '    if (owner && eventOwner !== owner) return\n'
            '    eventWatching = false\n'
            '    eventCallback = null\n'
            '    if (eventOwner && eventOwner.eventRetryTimer) eventOwner.eventRetryTimer.stop()\n'
            '    eventOwner = null\n'
            '    dropEventRequest()\n'
            '}\n'
            '\n'
            'function dropEventRequest() {\n',
            'function startEventWatch(callback) {\n'
            '    eventCallback = callback\n'
            '    if (eventWatching === true) {\n'
            '        return\n'
            '    }\n'
            '    eventWatching = true\n'
            '    requestNextEvent()\n'
            '}\n'
            '\n'
            'function stopEventWatch() {\n'
            '    eventWatching = false\n'
            '    eventCallback = null\n',
        ),
        (
            '}\n'
            '\n'
            'function eventWatchFailed() {\n'
            '    dropEventRequest()\n'
            '    eventFailed = true\n'
            '    var timer = eventOwner ? eventOwner.eventRetryTimer : null\n'
            '    if (!timer) {\n'
            '        eventWatching = false\n'
            '    } else if (!timer.running) {\n'
            '        timer.interval = eventRetryDelay\n'
            '        eventRetryDelay = Math.min(eventRetryDelay * 2, 30000)\n'
            '        timer.restart()\n'
            '    }\n'
            '    if (eventCallback) eventCallback({topic: "connection.error", changed: {}})\n'
            '}\n'
            '\n'
            'function failEventWatch(owner) {\n'
            '    if (eventWatchActive(owner)) eventWatchFailed()\n'
            '}\n'
            '\n'
            'function retryEventWatch() {\n'
            '    if (eventWatching === true && eventRequest === null) requestNextEvent(true)\n',
            "",
        ),
        (
            'function requestNextEvent(sync) {\n',
            'function requestNextEvent() {\n',
        ),
        (
            '    xhr.longPoll = !sync\n',
            '    xhr.longPoll = true\n',
        ),
        (
            '        if (eventRequest !== xhr || eventWatching !== true) return\n'
            '        eventRequest = null\n'
            '        var data = null\n'
            '        if (xhr.status === 200) {\n'
            '            try { data = JSON.parse(xhr.responseText) } catch (error) {}\n'
            '        }\n'
            '        if (!data || typeof data.revision !== "number") {\n'
            '            eventWatchFailed()\n'
            '            return\n'
            '        }\n'
            '        var event = null\n'
            '        if (sync) {\n'
            '            event = {topic: "watch.sync", recovered: eventFailed, changed: {}}\n'
            '            eventFailed = false\n'
            '        } else {\n'
            '            eventRetryDelay = 1000\n'
            '            if (data.changed === true) {\n'
            '                var named = data.reset === true || !data.topics ? eventTopics : data.topics\n'
            '                event = {topic: "watch.change", changed: {}}\n'
            '                for (var index = 0; index < named.length; index++) event.changed[named[index]] = true\n'
            '            }\n'
            '        }\n'
            '        eventRevision = data.revision\n'
            '        try {\n'
            '            if (event && eventCallback) eventCallback(event)\n'
            '        } catch (error) {\n'
            '            eventWatchFailed()\n'
            '            return\n'
            '        }\n'
            '        requestNextEvent(false)\n'
            '    }\n'
            '    xhr.open("GET", BASE_URL + (sync ? "/ui/events/status"\n'
            '        : "/ui/events/next?since=" + eventRevision + "&topics=" + eventTopics.join(",")))\n',
            '        if (eventRequest !== xhr) return\n'
            '        eventRequest = null\n'
            '        if (xhr.status === 200 && eventWatching === true) {\n'
            '            try {\n'
            '                var data = JSON.parse(xhr.responseText)\n'
            '                if (data && data.revision !== undefined) {\n'
            '                    data.missedRevisions = data.changed === true && Number(data.revision) !== eventRevision + 1\n'
            '                    eventRevision = Number(data.revision)\n'
            '                }\n'
            '                if (data && data.changed === true && eventCallback) {\n'
            '                    eventCallback(data)\n'
            '                }\n'
            '                requestNextEvent()\n'
            '            } catch (error) {\n'
            '                eventWatching = false\n'
            '                if (eventCallback) eventCallback({topic: "connection.error"})\n'
            '            }\n'
            '        } else if (eventWatching === true) {\n'
            '            eventWatching = false\n'
            '            if (eventCallback) eventCallback({topic: "connection.error"})\n'
            '        }\n'
            '    }\n'
            '    xhr.open("GET", BASE_URL + "/ui/events/next?since=" + eventRevision)\n',
        ),
    ),
    "js/c300x_memos.js": (
        (
            'var notificationGeneration = 0\n',
            'var eventRevision = 0\n'
            'var eventRequest = null\n'
            'var eventWatching = false\n'
            'var eventCallback = null\n'
            'var eventOwner = null\n'
            'var eventRetryTimer = null\n'
            'var eventRetryDelay = 1000\n'
            'var eventRecovering = false\n'
            'var eventConnected = false\n'
            'var eventRefreshInFlight = false\n'
            'var eventGeneration = 0\n'
            'var notificationGeneration = 0\n',
        ),
        (
            '    var generation = ++notificationGeneration\n'
            '    var pending = 2\n'
            '    var success = true\n'
            '\n'
            '    function current() {\n'
            '        return pageItem && generation === notificationGeneration\n'
            '    }\n',
            '    prepareEventRetry(pageItem)\n'
            '    var generation = ++notificationGeneration\n'
            '    var watchGeneration = eventGeneration\n'
            '    var pending = 2\n'
            '    var success = true\n',
        ),
        (
            '        if (pending === 0 && callback && current()) callback(success)\n',
            '        if (pending === 0 && callback) {\n'
            '            callback(success && generation === notificationGeneration && watchGeneration === eventGeneration)\n'
            '        }\n'
            '    }\n'
            '\n'
            '    function current() {\n'
            '        return pageItem && generation === notificationGeneration && watchGeneration === eventGeneration\n',
        ),
        (
            'function cancelHomeNotifications() {\n'
            '    notificationGeneration += 1\n',
            'function startEventWatch(callback) {\n'
            '    eventCallback = callback\n'
            '    if (eventWatching === true) {\n'
            '        return\n'
            '    }\n'
            '    if (eventRetryTimer) eventRetryTimer.stop()\n'
            '    eventRetryDelay = 1000\n'
            '    eventWatching = true\n'
            '    requestNextEvent()\n'
            '}\n'
            '\n'
            'function stopEventWatch() {\n'
            '    eventWatching = false\n'
            '    eventCallback = null\n'
            '    eventGeneration += 1\n'
            '    eventRecovering = false\n'
            '    eventConnected = false\n'
            '    eventRefreshInFlight = false\n'
            '    if (eventRetryTimer) eventRetryTimer.stop()\n'
            '    var request = eventRequest\n'
            '    eventRequest = null\n'
            '    if (request) {\n'
            '        request.onreadystatechange = function() {}\n'
            '        removeConnection(request)\n'
            '        if (request.readyState < 4) request.abort()\n'
            '    }\n'
            '}\n'
            '\n'
            'function prepareEventRetry(pageItem) {\n'
            '    if (!pageItem) return\n'
            '    var timer = pageItem.memoEventRetryTimer || null\n'
            '    if (eventOwner === pageItem && eventRetryTimer === timer) return\n'
            '    if (eventOwner) stopEventWatch()\n'
            '    eventOwner = pageItem\n'
            '    // Qt 4 crashes when a shared script dynamically creates a QML object.\n'
            '    // The page owns the declarative timer and its triggered handler instead.\n'
            '    eventRetryTimer = timer\n'
            '}\n'
            '\n'
            'function scheduleEventRetry() {\n'
            '    if (!eventWatching || !eventRetryTimer || eventRetryTimer.running) return\n'
            '    eventRetryTimer.interval = eventRetryDelay\n'
            '    eventRetryDelay = Math.min(eventRetryDelay * 2, 30000)\n'
            '    eventRetryTimer.restart()\n'
            '}\n'
            '\n'
            'function retryEventWatch() {\n'
            '    if (!eventWatching) return\n'
            '    if (!eventRequest) requestNextEvent()\n'
            '    else if (eventConnected && eventRecovering) refreshAfterReconnect()\n'
            '}\n'
            '\n'
            'function eventWatchFailed() {\n'
            '    eventConnected = false\n'
            '    if (eventOwner && eventOwner.externalUnreadMemos !== undefined) {\n'
            '        eventOwner.externalUnreadMessages = -1\n'
            '        eventOwner.externalUnreadMemos = -1\n'
            '    }\n'
            '    eventRecovering = true\n'
            '    scheduleEventRetry()\n'
            '}\n'
            '\n'
            'function refreshAfterReconnect() {\n'
            '    if (!eventOwner || eventRefreshInFlight || !eventWatching) return\n'
            '    eventRefreshInFlight = true\n'
            '    var generation = eventGeneration\n'
            '    // Events missed during an outage need a full unread-count snapshot, even\n'
            '    // when the first successful long poll reports changed=false.\n'
            '    syncHomeNotifications(eventOwner, function(ok) {\n'
            '        if (generation !== eventGeneration || !eventWatching) return\n'
            '        eventRefreshInFlight = false\n'
            '        if (!ok || !eventConnected) {\n'
            '            scheduleEventRetry()\n'
            '            return\n'
            '        }\n'
            '        eventRecovering = false\n'
            '        eventRetryDelay = 1000\n'
            '        if (eventRetryTimer) eventRetryTimer.stop()\n'
            '        if (eventCallback) eventCallback({topic: "notifications"})\n'
            '    })\n',
        ),
        (
            'function removeConnection(xhr) {\n',
            'function requestNextEvent() {\n'
            '    cleanupConnections()\n'
            '    if (eventWatching !== true || eventRequest !== null) {\n'
            '        return\n'
            '    }\n'
            '\n'
            '    var xhr = new XMLHttpRequest()\n'
            '    eventRequest = xhr\n'
            '    xhr.startTime = Date.now()\n'
            '    xhr.longPoll = true\n'
            '    connections.push(xhr)\n'
            '    xhr.onreadystatechange = function() {\n'
            '        if (xhr.readyState !== 4) {\n'
            '            return\n'
            '        }\n'
            '        removeConnection(xhr)\n'
            '        if (eventRequest !== xhr || !eventWatching) return\n'
            '        eventRequest = null\n'
            '        if (xhr.status === 200 && eventWatching === true) {\n'
            '            try {\n'
            '                var data = JSON.parse(xhr.responseText)\n'
            '                if (data && data.revision !== undefined) {\n'
            '                    // The agent retains only the last topic, not a revision history.\n'
            '                    data.missedRevisions = data.changed === true && Number(data.revision) !== eventRevision + 1\n'
            '                    eventRevision = Number(data.revision)\n'
            '                }\n'
            '                eventConnected = true\n'
            '                if (eventRecovering && (!eventRetryTimer || !eventRetryTimer.running)) refreshAfterReconnect()\n'
            '                if (data && data.changed === true && eventCallback) {\n'
            '                    eventCallback(data)\n'
            '                }\n'
            '                requestNextEvent()\n'
            '            } catch (error) {\n'
            '                eventWatchFailed()\n'
            '            }\n'
            '        } else if (eventWatching === true) {\n'
            '            eventWatchFailed()\n'
            '        }\n'
            '    }\n'
            '    xhr.open("GET", BASE_URL + "/ui/events/next?since=" + eventRevision)\n'
            '    xhr.send()\n'
            '}\n'
            '\n'
            'function removeConnection(xhr) {\n',
        ),
        (
            '        if (Date.now() - request.startTime > 3000) {\n',
            '        if (request.longPoll === true && request === eventRequest && eventWatching === true) {\n'
            '            continue\n'
            '        }\n'
            '        if (Date.now() - request.startTime > 3000) {\n',
        ),
    ),
}
