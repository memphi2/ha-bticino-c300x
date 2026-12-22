// Counts the requests the generated home page and the real display libraries
// send. Usage: node display_load.cjs <patched gui dir> <scenario>; prints JSON.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const gui = process.argv[2];
const scenario = process.argv[3];

function network() {
    const sent = [];
    function Request() { this.readyState = 0; this.status = 0; }
    Request.prototype.open = function(method, url) { this.method = method; this.url = url; this.readyState = 1; };
    Request.prototype.setRequestHeader = function() {};
    Request.prototype.send = function() { sent.push(this); };
    Request.prototype.abort = function() { this.aborted = true; this.readyState = 4; };
    Request.prototype.finish = function(status, data) {
        this.status = status;
        this.responseText = typeof data === "string" ? data : JSON.stringify(data);
        this.readyState = 4;
        this.onreadystatechange();
    };
    function pathOf(request) { return request.url.replace(/^http:\/\/127\.0\.0\.1:[0-9]+/, ""); }
    return {
        sent, Request, pathOf,
        pending(prefix) {
            return sent.filter(r => r.readyState !== 4 && pathOf(r).startsWith(prefix));
        },
        count(prefix) { return sent.filter(r => pathOf(r).startsWith(prefix)).length; },
        paths() { return sent.map(pathOf); },
    };
}

// The agent as the display sees it: the event revision and its long poll,
// the local reads, and the routes it forwards to Home Assistant.
function agent(net, options) {
    const state = Object.assign({revision: 0, topic: "", topics: {}, woken: 0}, options);
    const waiting = [];
    // As changed_topics() in ui_events.c: the topics of the request that had an
    // event after `since`; every topic for a request that names none.
    function matching(request, since) {
        return Object.keys(state.topics).filter(topic => state.topics[topic] > since
            && (!request.topics || request.topics.includes(topic)));
    }
    function answerNext(request) {
        const query = net.pathOf(request).split("?")[1] || "";
        const since = /(?:^|&)since=(\d+)/.exec(query);
        const topics = /(?:^|&)topics=([^&]*)/.exec(query);
        request.topics = topics && topics[1] ? decodeURIComponent(topics[1]).split(",") : null;
        if (!since) return request.finish(400, {ok: false, error: "invalid_revision"});
        const number = Number(since[1]);
        const reset = number > state.revision;
        const changed = reset ? [] : matching(request, number);
        if (!reset && changed.length === 0) { request.since = number; waiting.push(request); return; }
        request.finish(200, {ok: true, changed: true, revision: state.revision, topics: changed, reset});
    }
    const routes = {
        "/ui/events/status": request => request.finish(200, {ok: true, revision: state.revision}),
        "/ui/events/next": answerNext,
        "/ui/answering-machine/messages": request => request.finish(200, {ok: true, available: true, unread: 1}),
        "/ui/memos": request => request.finish(200, {ok: true, available: true, unread: 2, memos: []}),
        "/ui/state": request => request.finish(200, {alarm_configured: true, dashboard_available: true,
            alarm: {state: "disarmed"}}),
        "/homeassistant": request => request.finish(200, /[?&]revision=r1(&|$)/.test(net.pathOf(request))
            ? {not_modified: true}
            : {revision: "r1", data: {pages: [{title: "Home", items: []}]}, notifications: []}),
    };
    const api = {
        state, waiting,
        // Answers everything that is on its way, in the order it was sent.
        serve() {
            for (let guard = 0; guard < 100; guard++) {
                const request = net.sent.find(r => r.readyState === 1 && !r.held);
                if (!request) return;
                const route = net.pathOf(request).split("?")[0];
                assert.ok(routes[route], "request to an unknown route " + net.pathOf(request));
                request.held = true;
                routes[route](request);
            }
            assert.fail("the display keeps sending requests");
        },
        // An event as c300x_ui_events_notify handles it: a waiter is answered
        // when one of its topics changed (every waiter without topics).
        event(topic) {
            state.revision++;
            state.topic = topic;
            state.topics[topic] = state.revision;
            for (const request of waiting.splice(0)) {
                if (request.readyState === 4) continue;
                const changed = matching(request, request.since);
                if (changed.length === 0) { waiting.push(request); continue; }
                state.woken++;
                request.finish(200, {ok: true, changed: true, revision: state.revision, topics: changed, reset: false});
            }
            api.serve();
        },
        counts() {
            const paths = net.paths();
            const count = prefix => paths.filter(p => p.split("?")[0] === prefix).length;
            return {
                forwarded: count("/homeassistant") + count("/ui/state"),
                dashboard: count("/homeassistant"), state: count("/ui/state"),
                not_modified: paths.filter(p => /^\/homeassistant\?revision=/.test(p)).length,
                messages: count("/ui/answering-machine/messages"), memos: count("/ui/memos"),
                long_polls: count("/ui/events/next"), handshakes: count("/ui/events/status"),
                total: paths.length,
            };
        },
    };
    return api;
}

function library(net, name) {
    const context = vm.createContext({Date, XMLHttpRequest: net.Request});
    vm.runInContext(fs.readFileSync(path.join(gui, "js", name), "utf8")
        .replace(/^\.pragma library\s*/, ""), context);
    return context;
}

function timer() {
    return {running: false, interval: 0, stop() { this.running = false; }, restart() { this.running = true; }};
}

// Declared properties with a literal value, and every function, of a page.
function pageSource(source, page) {
    for (const match of source.matchAll(/^    property \w+ (\w+): (.+)$/gm)) {
        try { page[match[1]] = vm.runInNewContext("(" + match[2] + ")"); } catch (error) { page[match[1]] = undefined; }
    }
    for (const body of source.match(/^    function [A-Za-z]+\([^)]*\) \{[\s\S]*?^    \}/gm) || []) vm.runInContext(body, page);
    const visibility = source.match(/^    onVisibleChanged: \{([\s\S]*?)^    \}/m);
    vm.runInContext("function visibleChanged() {" + (visibility ? visibility[1] : "") + "}", page);
}

// The vendor TabView: aboutToShow(), then visible; hiding sets visible and calls hidden().
function tabView(page) {
    page.show = function() {
        if (page.aboutToShow) page.aboutToShow();
        page.visible = true;
        page.visibleChanged();
        if (page.bindings) page.bindings();
    };
    page.hide = function() {
        page.visible = false;
        page.visibleChanged();
        if (page.bindings) page.bindings();
        if (page.hidden) page.hidden();
    };
    return page;
}

// The generated home page functions run as written, on a stand-in page object.
function home(net, libraries) {
    const source = fs.readFileSync(path.join(gui, "HomePage.qml"), "utf8");
    const page = vm.createContext({
        HAConfig: libraries.ha, MemoSync: libraries.memos, Math,
        buttonRetryTimer: timer(), memoRetryTimer: timer(),
        c300xDisplayPreferences: {bridgeProblem: "", bridgeShown: true, uiBaseUrl: "http://127.0.0.1:8090"},
        global: {screenState: {state: 2}}, ScreenState: {ScreenOff: 0, Normal: 2},
        originalHomeSetup() {}, visible: false,
    });
    page.page = page;
    pageSource(source, page);
    page.uiBaseUrl = "http://127.0.0.1:8090";
    page.memoEventRetryTimer = page.memoRetryTimer;
    page.eventRetryTimer = page.memoRetryTimer;
    // `property bool watching: visible && !screenOff` and its change handler.
    const binding = source.match(/^    property bool watching: (.*)$/m);
    const handler = source.match(/^    onWatchingChanged: \{([\s\S]*?)^    \}/m);
    if (binding) {
        page.watching = false;
        vm.runInContext("function watchingChanged() {" + handler[1] + "}", page);
        page.bindings = function() {
            const value = vm.runInContext(binding[1], page);
            if (value === page.watching) return;
            page.watching = value;
            page.watchingChanged();
        };
    }
    // The vendor's screen-state signal, as the page's Connections takes it.
    const screen = source.match(/^        onStateChangedInt: (.*)$/m);
    page.screenState = function(state) {
        page.global.screenState.state = state;
        if (screen) vm.runInContext("(function(new_state) { " + screen[1] + " })", page)(state);
        if (page.bindings) page.bindings();
    };
    return tabView(page);
}

// HomeAssistant.qml and Alarm.qml: their own functions on a stand-in page.
function installedPage(name, libraries) {
    const page = vm.createContext({
        Api: libraries.ha, Math, JSON, Date,
        I18n: {text(language, key) { return key; }, language(value) { return value; }},
        status: {held: false, text: "", color: ""}, alarmState: {text: ""}, activeSince: {text: ""},
        delayedStatusRefresh: timer(), modeFeedbackTimer: timer(),
        c300xDisplayPreferences: {load() {}, feedbackEnabled: true},
        trsl: {language: "en", empty: ""}, visible: false,
        ScreenState: {ScreenOff: 0, Normal: 2},
        // No live camera view is shown in these runs; tests/qml/live_camera.cjs runs the view itself.
        optionalPages: {visitExpanded: false},
        liveView: {shown: false, leave() {}, close() {}},
    });
    page.page = page;
    pageSource(fs.readFileSync(path.join(gui, name), "utf8"), page);
    return tabView(page);
}

function station(options) {
    const net = network();
    const libraries = {ha: library(net, "c300x_ha.js"), memos: library(net, "c300x_memos.js")};
    const device = agent(net, options);
    return {
        net, device, libraries,
        home: home(net, libraries),
        dashboard: installedPage("HomeAssistant.qml", libraries),
        alarm: installedPage("Alarm.qml", libraries),
        // What a step added to the counts.
        during(step) {
            const before = device.counts();
            step();
            device.serve();
            const after = device.counts();
            for (const key of Object.keys(after)) after[key] -= before[key];
            return after;
        },
    };
}

const scenarios = {
    // Returning to the home page from another page, the vendor TabView way.
    "home-return"() {
        const s = station({revision: 3, topic: "memos", topics: {memos: 3}});
        return s.during(() => s.home.show());
    },
    // The pages one after the other. Before each change of page the agent
    // sees an event the page shown does not act on, as it does all day.
    "page-opens"() {
        const s = station({revision: 7, topic: "media.closed", topics: {"media.closed": 7}});
        const result = {};
        const step = (name, action) => {
            result[name] = s.during(action);
            s.device.event("media.closed");
        };
        step("home_first", () => s.home.show());
        step("home_to_dashboard", () => { s.home.hide(); s.dashboard.show(); });
        step("dashboard_to_home", () => { s.dashboard.hide(); s.home.show(); });
        step("home_to_alarm", () => { s.home.hide(); s.alarm.show(); });
        step("alarm_to_dashboard", () => { s.alarm.hide(); s.dashboard.show(); });
        step("dashboard_to_alarm", () => { s.dashboard.hide(); s.alarm.show(); });
        step("alarm_to_home", () => { s.alarm.hide(); s.home.show(); });
        result.shown = {
            unread: [s.home.externalUnreadMessages, s.home.externalUnreadMemos],
            buttons: [s.home.alarmButtonVisible, s.home.haButtonVisible],
            alarm_state: s.alarm.alarmRawState,
            dashboard_pages: s.dashboard.pageCount,
        };
        return result;
    },
    // What each page reads for an event while it is shown.
    "page-events"() {
        const s = station({});
        const result = {};
        for (const name of ["home", "dashboard", "alarm"]) {
            s.during(() => s[name].show());
            for (const topic of ["alarm", "notifications", "assist", "display_bridge.state", "memos",
                "answering_machine.messages", "media.closed"]) {
                const counts = s.during(() => s.device.event(topic));
                result[name + ":" + topic] = [counts.forwarded, counts.messages + counts.memos, counts.long_polls];
            }
            s.during(() => s[name].hide());
        }
        return result;
    },
    // Home Assistant reports dashboard changes all day while a page is shown.
    "idle-events"() {
        const s = station({});
        const result = {};
        const burst = () => { for (let i = 0; i < 100; i++) s.device.event("alarm"); };
        for (const name of ["home", "dashboard", "alarm"]) {
            s.during(() => s[name].show());
            const woken = s.device.state.woken;
            result[name] = s.during(burst);
            result[name].woken = s.device.state.woken - woken;
            result[name].waiting = s.device.waiting.filter(r => r.readyState !== 4).length;
            s.during(() => s[name].hide());
        }
        // The home page's own topic still arrives after the burst.
        s.home.show();
        result.home_own = s.during(() => s.device.event("memos"));
        return result;
    },
    // The screen goes off on the home page and comes back.
    "home-screen"() {
        const s = station({});
        const result = {};
        s.home.show();
        result.off = s.during(() => s.home.screenState(0));
        result.waiting_off = s.device.waiting.filter(r => r.readyState !== 4).length;
        result.dark = s.during(() => {
            for (const topic of ["memos", "notifications", "alarm", "assist"]) s.device.event(topic);
        });
        result.on = s.during(() => s.home.screenState(2));
        result.waiting_on = s.device.waiting.filter(r => r.readyState !== 4).length;
        // Hidden while dark, shown while dark: nothing until the screen is on.
        s.home.screenState(0);
        result.dark_switch = s.during(() => { s.home.hide(); s.home.show(); });
        result.on_again = s.during(() => s.home.screenState(2));
        result.unread = [s.home.externalUnreadMessages, s.home.externalUnreadMemos];
        return result;
    },
    // The agent is gone while the home page is shown, then back.
    "home-outage"() {
        const s = station({revision: 2});
        s.during(() => s.home.show());
        const poll = s.net.pending("/ui/events/next")[0];
        const outage = s.during(() => poll.finish(0, ""));
        const during = {unread: [s.home.externalUnreadMessages, s.home.externalUnreadMemos],
            retry: [s.home.memoRetryTimer.running, s.home.memoRetryTimer.interval]};
        const back = s.during(() => {
            s.home.memoRetryTimer.running = false;
            vm.runInContext("HAConfig.retryEventWatch()", s.home);
        });
        return {outage, during, back, unread: [s.home.externalUnreadMessages, s.home.externalUnreadMemos]};
    },
};

assert.ok(scenarios[scenario], "unknown scenario " + scenario);
process.stdout.write(JSON.stringify(scenarios[scenario]()) + "\n");
