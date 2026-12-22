// The smart home panel start: openPanel in c300x_ha.js with an owner like
// the c300xPanel item that qml_patch.sh writes into HomePage.qml, and the
// alert hook of C300XAlerts.qml, with stand-ins for Qt.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const root = path.join(__dirname, "../..");
const qml = fs.readFileSync(path.join(root, "device_qml/C300XAlerts.qml"), "utf8");
const apiSource = fs.readFileSync(path.join(root, "device_qml/js/c300x_ha.js"), "utf8");
const patch = fs.readFileSync(path.join(root, "native_agent/scripts/qml_patch.sh"), "utf8");
const methods = [...qml.matchAll(/^    function [\s\S]*?^    }/gm)].map(m => m[0]).join("\n");

// The generated item's timers, read from the generator.
function timer(id) {
    const source = patch.match(new RegExp('print "            id: ' + id + '"\\n.*interval: (\\d+)"\\n.*repeat: false"\\n.*onTriggered: HAConfig\\.(\\w+)\\(c300xPanel\\)"'));
    assert(source, "one-shot timer " + id);
    return {running: false, interval: Number(source[1]), handler: source[2],
        restart() { this.running = true; }, stop() { this.running = false; }};
}

function fixture(options) {
    const requests = [];
    const events = [];
    let failOpen = false;
    function XHR() {
        this.readyState = 0; this.status = 0; this.headers = {}; this.aborted = false; this.responseText = "";
        requests.push(this);
        this.open = (method, url, async) => {
            this.method = method; this.url = url; this.readyState = 1; assert.equal(async, true);
            if (failOpen) throw Error("open failed");
        };
        this.setRequestHeader = (name, value) => { this.headers[name] = value; };
        this.send = body => { this.sent = true; this.body = body; };
        this.abort = () => { this.aborted = true; this.readyState = 4; if (this.onreadystatechange) this.onreadystatechange(); };
        this.complete = (status, data) => {
            this.status = status; this.responseText = typeof data === "string" ? data : JSON.stringify(data);
            this.readyState = 4; this.onreadystatechange();
        };
    }
    // The page's clock, moved on by the tests.
    let now = 1000;
    const api = vm.createContext({XMLHttpRequest: XHR, Date: function() { return {getTime: () => now}; }});
    vm.runInContext(apiSource.replace(/^\.pragma library\s*/, ""), api);
    api.useBaseUrl("http://127.0.0.1:18123");
    const haPage = {name: "haPage"};
    const homePage = {name: "homePage"};
    const ScreenState = {ScreenOff: 0, Normal: 2, Freeze: 3, ForcedNormal: 4};
    const screenState = {state: ScreenState.Normal,
        simulateClick() { events.push("wake"); },
        // The station shows ForcedNormal as the state while it is held.
        enableState(state) {
            assert.equal(state, ScreenState.ForcedNormal); events.push("hold");
            this.state = ScreenState.ForcedNormal;
        },
        disableState(state) {
            assert.equal(state, ScreenState.ForcedNormal); events.push("release");
            this.state = ScreenState.Normal;
        }};
    const tabView = {current: homePage, activateTab(page) { this.current = page; events.push("page"); }};
    // C300XAlerts as MainApp places it: panelLaunch, onPanelRequested.
    const alerts = vm.createContext({
        blocked: false, stopped: false, visible: true, notice: null, acknowledging: false, panelLaunch: true,
        Alerts: {runtimeFor() { return {}; }}, Api: api, ScreenState, haPage, tabView, global: {screenState},
        panelRequested() { home.c300xOpenPanel(true); },
        ...options
    });
    alerts.root = alerts;
    vm.runInContext(methods, alerts);
    // The c300xPanel item of HomePage.qml.
    const panel = {
        opening: false, held: false, shown: false, fromAlert: false, stopped: false, failures: 0,
        pollDelay: timer("c300xPanelPoll"), answerDeadline: timer("c300xPanelTimeout"),
        open(alert) { api.openPanel(panel, alert); },
        hold() { if (panel.fromAlert) screenState.simulateClick(); screenState.enableState(ScreenState.ForcedNormal); },
        release() { screenState.disableState(ScreenState.ForcedNormal); },
        unavailable() { if (!panel.fromAlert) tabView.activateTab(haPage); else alerts.showAllowedSmartHome(); },
        destroy() { panel.stopped = true; api.releasePanel(panel); }
    };
    const home = {c300xOpenPanel(fromAlert) { panel.open(fromAlert); }};
    return {c: panel, alerts, api, requests, events, haPage, homePage, tabView, screenState, ScreenState,
        advance(ms) { now += ms; },
        failOpen(value) { failOpen = value; },
        fire(name) {
            const t = panel[name];
            assert.equal(t.running, true, name + " must be running");
            t.running = false;
            api[t.handler](panel);
        }};
}

{
    const f = fixture();
    assert.equal(f.c.pollDelay.interval, 2000);
    assert.equal(f.c.answerDeadline.interval, 5000);
}

{
    const f = fixture();
    f.api.openPanel(f.c, false, true);
    assert.equal(f.requests[0].url, "http://127.0.0.1:18123/ui/panel/alarm");
    f.c.open(false);
    assert.equal(f.requests.length, 1);
}

// 202: the screen is held on and the state read every 2 s until idle.
{
    const f = fixture();
    f.c.open(false);
    assert.equal(f.requests.length, 1);
    const open = f.requests[0];
    assert.equal(open.method, "POST");
    assert.equal(open.url, "http://127.0.0.1:18123/ui/panel/open");
    assert.equal(open.headers["X-C300X-GUI"], "alerts-v1");
    assert.equal(open.body, undefined);
    assert.equal(f.c.answerDeadline.running, true);
    // A second press while the request runs opens nothing.
    f.c.open(false);
    f.alerts.openSmartHome();
    assert.equal(f.requests.length, 1);
    open.complete(202, {state: "requested"});
    assert.deepEqual(f.events, ["hold"]);
    assert.equal(f.tabView.current, f.homePage);
    assert.equal(f.c.answerDeadline.running, false);
    assert.equal(f.c.pollDelay.running, true);
    // Presses while the panel runs open nothing either.
    f.c.open(false);
    assert.equal(f.requests.length, 1);
    for (const state of ["requested", "active", "active"]) {
        f.fire("pollDelay");
        const poll = f.requests[f.requests.length - 1];
        assert.equal(poll.method, "GET");
        assert.equal(poll.url, "http://127.0.0.1:18123/ui/panel/state");
        assert.equal(poll.headers["X-C300X-GUI"], "alerts-v1");
        assert.equal(f.c.answerDeadline.running, true);
        poll.complete(200, {state});
        assert.equal(f.c.pollDelay.running, true);
        assert.deepEqual(f.events, ["hold"]);
    }
    f.fire("pollDelay");
    f.requests[f.requests.length - 1].complete(200, {state: "idle"});
    assert.deepEqual(f.events, ["hold", "release"]);
    assert.equal(f.c.held, false);
    assert.equal(f.c.pollDelay.running, false);
    assert.equal(f.c.answerDeadline.running, false);
    assert.equal(f.tabView.current, f.homePage);
    // The next press asks again.
    f.c.open(false);
    assert.equal(f.requests.length, 6);
    assert.equal(f.requests[5].url, "http://127.0.0.1:18123/ui/panel/open");
}

// Any other answer, a network error or no answer: the page as before.
for (const ending of ["409", "200", "500", "network", "throw", "timeout"]) {
    const f = fixture();
    if (ending === "throw") f.failOpen(true);
    f.c.open(false);
    const request = f.requests[0];
    if (ending === "network") request.complete(0, "");
    else if (ending === "timeout") f.fire("answerDeadline");
    else if (ending !== "throw") request.complete(Number(ending), {state: "unavailable"});
    assert.equal(f.tabView.current, f.haPage, ending);
    assert.deepEqual(f.events, ["page"], ending);
    assert.equal(f.c.opening, false, ending);
    assert.equal(f.c.held, false, ending);
    assert.equal(f.c.pollDelay.running, false, ending);
    assert.equal(f.c.answerDeadline.running, false, ending);
    if (ending === "timeout") {
        assert.equal(request.aborted, true);
        // A late answer of the aborted request changes nothing.
        request.status = 202; request.onreadystatechange();
        assert.deepEqual(f.events, ["page"]);
    }
    f.c.open(false);
    assert.equal(f.requests.length, 2, ending);
}

// "Open Smart Home on display": the same request, then the old wake and page.
{
    const f = fixture();
    f.screenState.state = f.ScreenState.ScreenOff;
    f.alerts.openSmartHome();
    assert.equal(f.requests[0].url, "http://127.0.0.1:18123/ui/panel/open");
    assert.deepEqual(f.events, []);
    f.requests[0].complete(409, {state: "unavailable"});
    assert.deepEqual(f.events, ["wake", "page"]);
    assert.equal(f.tabView.current, f.haPage);
}
{
    const f = fixture();
    f.screenState.state = f.ScreenState.ScreenOff;
    f.alerts.openSmartHome();
    f.requests[0].complete(202, {state: "requested"});
    assert.deepEqual(f.events, ["wake", "hold"]);
    assert.equal(f.tabView.current, f.homePage);
}
{
    // A call that starts during the request keeps its page.
    const f = fixture();
    f.alerts.openSmartHome();
    f.alerts.blocked = true;
    f.requests[0].complete(409, {state: "unavailable"});
    assert.deepEqual(f.events, []);
}
for (const [name, change] of [["blocked", f => { f.alerts.blocked = true; }],
    ["notice", f => { f.alerts.notice = {}; }], ["forced", f => { f.screenState.state = 4; }]]) {
    const f = fixture();
    change(f);
    f.alerts.openSmartHome();
    assert.equal(f.requests.length, 0, name);
}
{
    // Without panelLaunch (the C100X loads this file too) nothing is asked.
    const f = fixture({panelLaunch: false});
    f.alerts.openSmartHome();
    assert.equal(f.requests.length, 0);
    assert.deepEqual(f.events, ["wake", "page"]);
}

// Home Assistant never connects: requested, then idle without the panel shown.
for (const alert of [false, true]) {
    const f = fixture();
    if (alert) f.alerts.openSmartHome(); else f.c.open(false);
    f.requests[0].complete(202, {state: "requested"});
    for (const state of ["requested", "idle"]) {
        f.fire("pollDelay");
        f.requests[f.requests.length - 1].complete(200, {state});
    }
    assert.deepEqual(f.events, alert ? ["wake", "hold", "release", "wake", "page"] : ["hold", "release", "page"]);
    assert.equal(f.tabView.current, f.haPage);
    assert.equal(f.c.held, false);
    assert.equal(f.c.shown, false);
}

// An agent that stops answering does not keep the screen on.
for (const failure of ["network", "timeout", "garbage", "404"]) {
    const f = fixture();
    f.c.open(false);
    f.requests[0].complete(202, {state: "requested"});
    for (let i = 0; i < 3; i++) {
        assert.deepEqual(f.events, ["hold"], failure + " " + i);
        f.fire("pollDelay");
        const poll = f.requests[f.requests.length - 1];
        if (failure === "network") poll.complete(0, "");
        else if (failure === "timeout") { f.fire("answerDeadline"); assert.equal(poll.aborted, true); }
        else if (failure === "garbage") poll.complete(200, "{");
        else poll.complete(404, {ok: false});
    }
    assert.deepEqual(f.events, ["hold", "release"], failure);
    assert.equal(f.c.pollDelay.running, false);
}
{
    // One good answer between failures starts the count again.
    const f = fixture();
    f.c.open(false);
    f.requests[0].complete(202, {state: "requested"});
    for (const status of [0, 0, 200, 0, 0]) {
        f.fire("pollDelay");
        f.requests[f.requests.length - 1].complete(status, status ? {state: "active"} : "");
    }
    assert.deepEqual(f.events, ["hold"]);
    assert.equal(f.c.pollDelay.running, true);
}

// The display program ends the page: the hold goes, the request with it.
{
    const f = fixture();
    f.c.open(false);
    f.requests[0].complete(202, {state: "requested"});
    f.fire("pollDelay");
    f.c.destroy();
    assert.equal(f.requests[1].aborted, true);
    assert.deepEqual(f.events, ["hold", "release"]);
    f.c.destroy();
    assert.deepEqual(f.events, ["hold", "release"]);
}
{
    const f = fixture();
    f.c.open(false);
    f.c.destroy();
    assert.equal(f.requests[0].aborted, true);
    assert.deepEqual(f.events, []);
    f.c.open(false);
    assert.equal(f.requests.length, 1);
}

for (const busy of ["none", "c300xCallActive", "c300xRinging", "forced", "off"]) {
    const f = fixture();
    const method = patch.match(/print "        function sleepScreen.*\n(?: +print ".*\n)*? +print "        \}"/);
    const body = method[0].trim().split("\n").map(line => JSON.parse(line.trim().slice(6))).join("\n");
    f.c.sleepScreen = vm.runInNewContext("(" + body + ")", {
        eventManager: {[busy]: true}, ScreenState: {ScreenOff: "off", Normal: "normal"},
        global: {guiReadyToReceiveCalls: true, screenState: {
            state: ["forced", "off"].includes(busy) ? busy : "normal",
            disableState: state => f.events.push("release " + state),
            enableState: state => f.events.push(state)
        }}
    });
    f.c.open(false);
    f.requests[0].complete(202, {state: "requested"});
    f.fire("pollDelay");
    f.requests[1].complete(200, {state: "sleep"});
    assert.deepEqual(f.events, busy === "none" ? ["hold", "release", "release normal", "off"] : ["hold", "release"]);
    assert.equal(f.c.pollDelay.running, false);
}

// "Open Smart Home on display" as the shown panel closes on its idle limit.
// The press comes while the panel holds the screen (state ForcedNormal),
// shortly before or right at the end, and the next state reads say
// "active" and then "sleep": the panel is asked for again and the screen
// does not go to sleep. A press long before the end opens nothing then.
for (const [name, before] of [["at the end", []], ["just before", ["active"]],
                              ["long before", ["active", "active", "active", "active"]]]) {
    const f = fixture();
    f.c.sleepScreen = () => f.events.push("sleep");
    f.alerts.openSmartHome();
    f.requests[0].complete(202, {state: "requested"});
    f.fire("pollDelay");
    f.requests[1].complete(200, {state: "active"});
    assert.equal(f.screenState.state, f.ScreenState.ForcedNormal);
    f.alerts.openSmartHome();
    assert.equal(f.requests.length, 2, name);
    for (const state of before) {
        f.advance(2000);
        f.fire("pollDelay");
        f.requests[f.requests.length - 1].complete(200, {state});
    }
    f.advance(2000);
    f.fire("pollDelay");
    f.requests[f.requests.length - 1].complete(200, {state: "sleep"});
    if (name === "long before") {
        assert.deepEqual(f.events, ["wake", "hold", "release", "sleep"], name);
        assert.equal(f.requests.length, 3 + before.length, name);
        continue;
    }
    assert.deepEqual(f.events, ["wake", "hold", "release"], name);
    const again = f.requests[f.requests.length - 1];
    assert.equal(again.method, "POST", name);
    assert.equal(again.url, "http://127.0.0.1:18123/ui/panel/open", name);
    again.complete(202, {state: "requested"});
    assert.deepEqual(f.events, ["wake", "hold", "release", "wake", "hold"], name);
    assert.equal(f.c.held, true, name);
    assert.equal(f.c.pollDelay.running, true, name);
    // The next idle end sleeps as before.
    f.fire("pollDelay");
    f.requests[f.requests.length - 1].complete(200, {state: "sleep"});
    assert.deepEqual(f.events, ["wake", "hold", "release", "wake", "hold", "release", "sleep"], name);
}
{
    // ForcedNormal of something else than the panel still blocks the press.
    const f = fixture();
    f.screenState.state = f.ScreenState.ForcedNormal;
    f.alerts.openSmartHome();
    assert.equal(f.requests.length, 0);
}

// Execute the app profile's generated key handler, including a pending state poll.
{
    const f = fixture();
    const key = patch.match(/print "            onPressed: \{"\n( +print " +if \(code !== HwKeys\.Autoswitching.*\n(?: +print " +HAConfig\..*\n)+)/);
    assert(key);
    const body = key[1].trim().split("\n").map(line => JSON.parse(line.trim().slice(6))).join("\n");
    const press = vm.runInNewContext("(function(code) {" + body + "})", {
        global: {guiReadyToReceiveCalls: true}, HwKeys: {Autoswitching: 3},
        HAConfig: f.api, c300xPanel: f.c
    });
    f.c.open(false);
    f.requests[0].complete(202, {state: "requested"});
    f.fire("pollDelay");
    press(1);
    press(2);
    assert.equal(f.requests.length, 2);
    assert.equal(f.c.held, true);
    press(3);
    assert.equal(f.requests[1].aborted, true);
    assert.equal(f.requests[2].method, "POST");
    assert(f.requests[2].url.endsWith("/ui/panel/camera"));
    assert.deepEqual(f.events, ["hold", "release"]);
    assert.equal(f.c.pollDelay.running, false);
}

for (const [image, name] of [["file:///images/background/Rain.png", "rain"], ["/home.jpg", "home"], ["", undefined]]) {
    const f = fixture();
    f.c.wallpaper = image;
    f.c.open(false);
    assert.equal(f.requests[0].headers["X-C300X-Theme"], name);
}
console.log("panel launch ok");
