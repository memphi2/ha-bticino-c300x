// The live camera view of the Home Assistant display page, run with the page's
// own functions and the helper library; the agent and the station are stand-ins.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const root = path.resolve(__dirname, "../..");
const jsRoot = process.env.C300X_DEVICE_JS_ROOT || path.join(root, "device_qml/js");
const qmlRoot = process.env.C300X_DEVICE_QML_ROOT || path.join(root, "device_qml");
const qml = fs.readFileSync(path.join(qmlRoot, "HomeAssistant.qml"), "utf8");
const BUTTON = {x: 40, y: 18.1, width: 186.9, height: 41.8};
// The states of the vendor's ScreenState (libbtobjects.so of 1.7.19 and 2.0.2).
const SCREEN = {Invalid: -1, ScreenOff: 0, Screensaver: 1, Normal: 2, Freeze: 3, ForcedNormal: 4, PasswordCheck: 5, Calibration: 6};
// The page's handler of its hold timer; without one, nothing holds the screen.
// The view's watch of the project's alert overlay (C300XAlerts in MainApp), as the file has it.
const ALERT = qml.match(/\n        property bool alertShown: (.+)\n        onAlertShownChanged: (.+)\n/);
const HOLD = (qml.match(/id: liveHold\n            repeat: false\n            onRunningChanged: \{\n([\s\S]*?)\n            \}\n/) || [null, ""])[1];

// The vendor's screen state: the highest enabled state is the current one.
function screenState() {
    const enabled = new Set([SCREEN.Normal]);
    const changes = [];
    return {enabled, changes,
        get state() { return Math.max(SCREEN.ScreenOff, ...enabled); },
        enableState(state) { assert.notEqual(state, undefined); enabled.add(state); changes.push(["enable", state]); },
        disableState(state) { assert.notEqual(state, undefined); enabled.delete(state); changes.push(["disable", state]); }};
}

function station() {
    let now = 100000;
    const sent = [], keyed = [], timers = [];
    function Request() { this.readyState = 0; this.status = 0; this.headers = {}; }
    Request.prototype.open = function(method, url) { this.method = method; this.url = url; this.readyState = 1; };
    Request.prototype.setRequestHeader = function(name, value) { this.headers[name] = value; };
    Request.prototype.send = function(body) { this.body = body; sent.push(this); };
    Request.prototype.abort = function() { this.aborted = true; this.readyState = 4; this.onreadystatechange(); };
    Request.prototype.answer = function(status, data) {
        this.status = status; this.responseText = JSON.stringify(data); this.readyState = 4; this.onreadystatechange();
    };
    const Api = vm.createContext({Date: {now: () => now}, JSON, Math, XMLHttpRequest: Request});
    vm.runInContext(fs.readFileSync(path.join(jsRoot, "c300x_ha.js"), "utf8").replace(/^\.pragma library\s*/, ""), Api);
    Api.startEventWatch = () => {};
    const I18n = vm.createContext({});
    vm.runInContext(fs.readFileSync(path.join(jsRoot, "c300x_i18n.js"), "utf8").replace(/^\.pragma library\s*/, ""), I18n);

    // The page's own functions and the view's own functions, as the file has them.
    const pageMethods = [...qml.matchAll(/^    function [\s\S]*?^    }/gm)].map(m => m[0]).join("\n");
    const viewSource = qml.slice(qml.indexOf("        id: liveView"));
    const viewMethods = [...viewSource.matchAll(/^        function [\s\S]*?^        }/gm)].map(m => m[0]);
    assert.deepEqual(viewMethods.map(m => m.match(/function (\w+)/)[1]), ["open", "close", "leave", "reveal"]);

    // Qt 4.8 order of a one-shot timer: the handler runs, then it is marked stopped.
    const tick = {interval: 0, running: false, due: false, deadline: 0,
        restart() { this.running = true; this.deadline = now + this.interval; },
        stop() { this.running = false; },
        fire() { this.due = true; this.running = false; if (this.due) { this.due = false; Api.liveCameraTick(view); } }};
    // Qt 4.8 emits runningChanged on start, stop and the end of a one-shot timer; the page's handler runs then.
    const held = () => vm.runInContext("var running = " + hold.running + "\n" + HOLD, view);
    const hold = {interval: 0, running: false, deadline: 0,
        start() { if (this.running) return; this.running = true; this.deadline = now + this.interval; held(); },
        restart() { assert.fail("the hold is started once per view"); },
        stop() { if (!this.running) return; this.running = false; held(); },
        fire() { this.running = false; held(); }};
    timers.push(tick, hold);
    const screen = screenState();
    const calls = [];
    const page = vm.createContext({Api, I18n, Math, uiLanguage: "en", visible: true, runtimeGeneration: 0,
        c300xDisplayPreferences: {load() {}}, status: {}, pageActive: false, pendingEntity: "", morePagesOpen: false,
        dashboardLoading: false, dashboardOnline: false, dashboardRefreshAgain: false, interactionActive: false,
        listScrolling: false, controlInFlight: false, pendingSettling: [], armedCommand: "", watchFailed: false,
        dashboardPages: [], items: [], currentPageIndex: 0, controlFeedback: [], feedbackExpiry: null,
        preventReturnToHomepage: true, backButton: BUTTON, ScreenState: SCREEN, width: 800, height: 480,
        global: {screenState: screen, clearScreenForVde(x, y, w, h) { keyed.push([x, y, w, h]); }}});
    page.page = page;
    vm.runInContext(pageMethods, page);
    for (const name of ["aboutToShow", "aboutToHide"]) {
        const real = page[name];
        page[name] = function() { calls.push(name); return real.apply(page, arguments); };
    }
    const view = vm.createContext({Api, Math, page, global: page.global, ScreenState: page.ScreenState,
        shown: false, playing: false, waiting: false, reason: "", alertShown: false, tick, hold, width: 800, height: 480});
    view.liveView = view;
    // The overlay's notice and guard; the view's binding is evaluated again whenever one of them changes.
    const alerts = {notice: null, blocked: false};
    view.c300xAlerts = alerts;
    function alert(notice, blocked = false) {
        alerts.notice = notice;
        alerts.blocked = blocked;
        if (!ALERT) return;
        const value = vm.runInContext(ALERT[1], view);
        if (value === view.alertShown) return;
        view.alertShown = value;
        vm.runInContext(ALERT[2], view);
    }
    page.liveView = view;
    vm.runInContext(viewMethods.join("\n"), view);
    function advance(ms) {
        const end = now + ms;
        for (let rounds = 0; ; rounds++) {
            const due = timers.filter(timer => timer.running && timer.deadline <= end).sort((a, b) => a.deadline - b.deadline)[0];
            if (!due) break;
            assert.ok(rounds < 100, "no zero-delay timer loop");
            now = due.deadline;
            due.fire();
        }
        now = end;
    }
    const livecam = () => sent.filter(request => request.url.includes("/ui/livecam/"));
    const status = (state, result = "") => ({ok: true, supported: true, state, camera: state === "idle" ? null : "camera.front",
        plane: state === "idle" ? null : "page", result, max_cameras: 8, cameras: ["camera.front"]});
    return {Api, I18n, page, view, sent, keyed, calls, tick, hold, screen, advance, livecam, status, alert, clock: () => now};
}

function opened() {
    const s = station();
    s.page.aboutToShow();
    s.sent.length = 0;
    s.calls.length = 0;
    s.view.open("camera.front");
    return s;
}

function playing() {
    const s = opened();
    s.livecam()[0].answer(200, s.status("starting"));
    s.advance(500);
    s.livecam()[1].answer(200, s.status("playing"));
    return s;
}

// A camera tile keeps the camera's name; any other picture tile is as before.
{
    const {Api} = station();
    const tiles = Api.dashboardMixedItems([
        {kind: "image", source: "http://127.0.0.1:8090/a.jpg", caption: "Front", live_camera: "camera.front"},
        {kind: "image", source: "http://127.0.0.1:8090/b.jpg", caption: "Garden"},
    ]);
    assert.equal(tiles[0].live_camera, "camera.front");
    assert.equal("live_camera" in tiles[1], false);
    assert.deepEqual(Object.keys(tiles[1]).sort(), ["available", "caption", "height", "kind", "source", "width"]);
}

// Only a tile with a camera name takes a tap, and it opens the view of that camera.
{
    const tile = qml.slice(qml.indexOf("id: mixedImageTileComponent"), qml.indexOf("id: mixedEntityTileComponent"));
    const area = tile.match(/BeepingMouseArea \{[^}]*\}/g);
    assert.equal(area.length, 1);
    assert.match(area[0], /visible: imageTile\.tileItem\.live_camera \? true : false/);
    assert.match(area[0], /onClicked: liveView\.open\(imageTile\.tileItem\.live_camera\)/);
}

// Opening: the dashboard stops reading, the agent is asked for the page plane.
{
    const s = opened();
    assert.deepEqual(s.calls, ["aboutToHide"]);
    assert.equal(s.page.pageActive, false);
    assert.equal(s.view.shown, true);
    assert.equal(s.view.playing, false);
    const start = s.livecam();
    assert.equal(start.length, 1);
    assert.equal(start[0].method, "POST");
    assert.equal(start[0].url, "http://127.0.0.1:8090/ui/livecam/start");
    assert.equal(start[0].headers["X-C300X-UI"], "1");
    assert.deepEqual(JSON.parse(start[0].body), {id: "camera.front", plane: "page"});
    s.view.open("camera.other");
    assert.equal(s.livecam().length, 1, "a second tap starts nothing while a view is shown");
    assert.deepEqual(s.keyed, [], "nothing is keyed before a picture is there");
}

// Starting is asked twice a second; playing makes the video visible around the
// back button and is confirmed every three seconds, the key renewed each time.
{
    const s = opened();
    s.livecam()[0].answer(200, s.status("starting"));
    s.advance(499);
    assert.equal(s.livecam().length, 1);
    s.advance(1);
    assert.equal(s.livecam()[1].url, "http://127.0.0.1:8090/ui/livecam/keepalive");
    assert.equal(s.livecam()[1].headers["X-C300X-UI"], "1");
    s.livecam()[1].answer(200, s.status("playing"));
    assert.equal(s.view.playing, true);
    assert.deepEqual(s.keyed, [], "the page is painted before it is keyed");
    s.advance(100);
    assert.equal(s.keyed.length, 4);
    const grid = new Uint8Array(800 * 480);
    for (const [x, y, w, h] of s.keyed) {
        assert.ok(Number.isInteger(x) && Number.isInteger(y) && Number.isInteger(w) && Number.isInteger(h));
        assert.ok(x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= 800 && y + h <= 480, JSON.stringify([x, y, w, h]));
        for (let row = y; row < y + h; row++) grid.fill(1, row * 800 + x, row * 800 + x + w);
    }
    let open = 0;
    for (let row = 0; row < 480; row++) {
        for (let column = 0; column < 800; column++) {
            const button = column >= 37 && column < 230 && row >= 15 && row < 63;
            assert.equal(grid[row * 800 + column], button ? 0 : 1, `pixel ${column},${row}`);
            open += grid[row * 800 + column];
        }
    }
    assert.equal(open, 800 * 480 - 193 * 48);
    assert.equal(s.livecam().length, 3);
    s.livecam()[2].answer(200, s.status("playing"));
    s.advance(2999);
    assert.equal(s.livecam().length, 3);
    s.advance(1);
    assert.equal(s.livecam().length, 4);
    assert.equal(s.keyed.length, 8, "the key is renewed with every keepalive");
    assert.equal(s.livecam().filter(request => request.url.endsWith("/stop")).length, 0);
}

// A ring takes over, or the agent gave the view up: back to the page, no text, no stop.
for (const result of ["preempted", "abandoned", "stopped", "replaced"]) {
    const s = playing();
    s.advance(100);
    s.livecam()[2].answer(200, s.status("idle", result));
    assert.equal(s.view.shown, false, result);
    assert.equal(s.view.reason, "");
    assert.equal(s.tick.running, false);
    assert.deepEqual(s.calls, ["aboutToHide", "aboutToShow"]);
    assert.equal(s.page.pageActive, true);
    assert.equal(s.livecam().filter(request => request.url.endsWith("/stop")).length, 0);
    const before = s.keyed.length;
    s.advance(60000);
    assert.equal(s.keyed.length, before, "nothing is keyed after the view");
    assert.equal(s.livecam().length, 3);
}

// What a user can act on is said in one line, which leaves by itself.
for (const [result, key] of [["unreachable", "live_camera_unreachable"], ["timeout", "live_camera_unreachable"],
    ["refused", "live_camera_unreachable"], ["stalled", "live_camera_unreachable"], ["closed", "live_camera_unreachable"],
    ["auth_failed", "live_camera_unreachable"], ["not_found", "live_camera_unreachable"],
    ["no_picture", "live_camera_no_picture"], ["no_h264_video", "live_camera_no_picture"],
    ["player_failed", "live_camera_no_picture"], ["something_new", "live_camera_no_picture"]]) {
    const s = playing();
    s.advance(100);
    s.livecam()[2].answer(200, s.status("idle", result));
    assert.equal(s.view.shown, true, result);
    assert.equal(s.view.playing, false, "the page is painted again, the key is gone");
    assert.equal(s.view.reason, key, result);
    assert.deepEqual(s.calls, ["aboutToHide"]);
    const before = s.keyed.length;
    s.advance(4999);
    assert.equal(s.view.shown, true);
    s.advance(1);
    assert.equal(s.view.shown, false);
    assert.deepEqual(s.calls, ["aboutToHide", "aboutToShow"]);
    assert.equal(s.keyed.length, before);
    assert.equal(s.livecam().length, 3, "no keepalive and no stop for a view the agent ended");
    s.view.open("camera.front");
    assert.equal(s.view.reason, "", "the next view starts without the old line");
}

// A start the agent refuses.
for (const [code, error, key] of [[404, "livecam_unknown_camera", "live_camera_unreachable"],
    [502, "livecam_unreachable", "live_camera_unreachable"], [502, "livecam_player_failed", "live_camera_no_picture"],
    [409, "livecam_unsupported", "live_camera_no_picture"], [409, "livecam_device_busy", ""]]) {
    const s = opened();
    s.livecam()[0].answer(code, {ok: false, error});
    assert.equal(s.view.reason, key, error);
    assert.equal(s.view.shown, key !== "", error);
    assert.equal(s.livecam().length, 1, "nothing to stop");
    assert.deepEqual(s.keyed, []);
}

// Back or a touch: the view is stopped and the page reads again.
{
    const s = playing();
    s.advance(100);
    const keepalive = s.livecam()[2];
    vm.runInContext("backClicked = function() {" + qml.match(/onBackClicked: \{([\s\S]*?)\n    \}/)[1] + "}", s.page);
    s.page.tabView = {activateTab() { assert.fail("back closes the view, not the page"); }};
    s.page.backClicked();
    assert.equal(s.view.shown, false);
    assert.equal(keepalive.aborted, true);
    const stop = s.livecam()[3];
    assert.equal(stop.url, "http://127.0.0.1:8090/ui/livecam/stop");
    assert.equal(stop.method, "POST");
    assert.equal(stop.headers["X-C300X-UI"], "1");
    assert.deepEqual(s.calls, ["aboutToHide", "aboutToShow"]);
    stop.answer(200, s.status("idle", "stopped"));
    s.advance(60000);
    assert.equal(s.livecam().length, 4);
    assert.match(qml, /MouseArea \{\n            anchors\.fill: parent\n            onClicked: liveView\.close\(\)\n        \}/);
}

// Leaving the page (another page, a ring's call page, standby): stopped, and the page stays stopped.
for (const leave of ["hidden", "handleScreenOff", "aboutToHide"]) {
    const s = playing();
    s.advance(100);
    s.calls.length = 0;
    s.page[leave]();
    assert.equal(s.view.shown, false, leave);
    assert.equal(s.livecam()[3].url, "http://127.0.0.1:8090/ui/livecam/stop");
    assert.equal(s.calls.includes("aboutToShow"), false);
    assert.equal(s.page.pageActive, false);
    const before = s.keyed.length;
    s.advance(60000);
    assert.equal(s.keyed.length, before, "no key after the page was left");
    assert.equal(s.livecam().length, 4);
}

// The screen wakes or dims while the view is shown: the dashboard stays quiet.
{
    const s = playing();
    s.calls.length = 0;
    s.page.screenStateChanged(1);
    assert.deepEqual(s.calls, []);
    s.view.leave();
    s.page.screenStateChanged(1);
    assert.deepEqual(s.calls, ["aboutToShow"]);
}

// An agent that does not answer: the view ends after five seconds, and is stopped in case it lives.
for (const stage of ["start", "keepalive"]) {
    const s = stage === "start" ? opened() : playing();
    if (stage === "keepalive") s.advance(100);
    const pending = s.livecam().length;
    s.advance(4999);
    assert.equal(s.view.reason, "");
    s.advance(1);
    assert.equal(s.view.reason, "live_camera_no_picture", stage);
    assert.equal(s.view.playing, false);
    assert.equal(s.livecam()[pending - 1].aborted, true);
    assert.equal(s.livecam()[pending].url, "http://127.0.0.1:8090/ui/livecam/stop");
    s.advance(5000);
    assert.equal(s.view.shown, false);
    assert.equal(s.livecam().length, pending + 1);
}

// A connection that fails at once (agent restarting).
{
    const s = playing();
    s.advance(100);
    s.livecam()[2].answer(0, null);
    assert.equal(s.view.reason, "live_camera_no_picture");
    assert.equal(s.livecam()[3].url, "http://127.0.0.1:8090/ui/livecam/stop");
}

// The screen stays on while the view is shown, with the vendor's own ForcedNormal state,
// for at most three minutes from the view's start; then the station's own idle time applies.
const HELD = [["enable", SCREEN.ForcedNormal]];
const RELEASED = [["enable", SCREEN.ForcedNormal], ["disable", SCREEN.ForcedNormal]];
function answerPlaying(s) {
    for (const request of s.livecam()) if (request.readyState === 1) request.answer(200, s.status("playing"));
}
function released(s, label) {
    assert.deepEqual(s.screen.changes, RELEASED, label);
    assert.deepEqual([...s.screen.enabled], [SCREEN.Normal], label);
    assert.equal(s.screen.state, SCREEN.Normal, label);
    assert.equal(s.hold.running, false, label);
    s.advance(400000);
    assert.deepEqual(s.screen.changes, RELEASED, label + ": nothing holds the screen afterwards");
}
{
    const s = opened();
    const start = s.clock();
    assert.deepEqual(s.screen.changes, HELD, "held from the view's start");
    assert.equal(s.Api.LIVE_CAMERA_SCREEN_HOLD, 180000);
    assert.equal(s.screen.state, SCREEN.ForcedNormal);
    assert.equal(s.hold.interval, 180000);
    s.livecam()[0].answer(200, s.status("starting"));
    s.advance(500);
    answerPlaying(s);
    assert.equal(s.view.playing, true);
    while (s.clock() < start + 179900) { s.advance(100); answerPlaying(s); }
    s.advance(99);
    assert.deepEqual(s.screen.changes, HELD, "still held just before three minutes");
    s.advance(1);
    assert.deepEqual(s.screen.changes, RELEASED, "released three minutes after the start");
    assert.equal(s.screen.state, SCREEN.Normal, "the station's own idle time runs again");
    assert.equal(s.view.shown, true, "the view goes on until the screen goes off");
    const asked = s.livecam().length;
    s.advance(3100);
    answerPlaying(s);
    assert.ok(s.livecam().length > asked, "keepalives go on");
    s.page.handleScreenOff();
    assert.equal(s.view.shown, false);
    assert.equal(s.livecam()[s.livecam().length - 1].url, "http://127.0.0.1:8090/ui/livecam/stop");
    released(s, "screen off after the hold");
}

// Back, a touch, the agent's end, an error, no answer, a refused start or leaving the page: released at once.
for (const end of ["back", "touch", "preempted", "abandoned", "unreachable", "silent", "busy", "refused",
    "hidden", "handleScreenOff", "aboutToHide"]) {
    const s = end === "busy" || end === "refused" ? opened() : playing();
    assert.deepEqual(s.screen.changes, HELD, end);
    if (end === "back") {
        vm.runInContext("backClicked = function() {" + qml.match(/onBackClicked: \{([\s\S]*?)\n    \}/)[1] + "}", s.page);
        s.page.backClicked();
    } else if (end === "touch") {
        s.view.close();
    } else if (end === "preempted" || end === "abandoned" || end === "unreachable") {
        s.advance(100);
        s.livecam()[2].answer(200, s.status("idle", end));
    } else if (end === "silent") {
        s.advance(5100);
        assert.equal(s.view.reason, "live_camera_no_picture");
    } else if (end === "busy") {
        s.livecam()[0].answer(409, {ok: false, error: "livecam_device_busy"});
    } else if (end === "refused") {
        s.livecam()[0].answer(404, {ok: false, error: "livecam_unknown_camera"});
        assert.equal(s.view.shown, true, "the line is shown");
    } else {
        s.page[end]();
    }
    assert.deepEqual(s.screen.changes, RELEASED, end);
    released(s, end);
}

// The next view holds again, for three minutes from its own start.
{
    const s = playing();
    s.view.close();
    s.advance(60000);
    s.view.open("camera.front");
    assert.deepEqual(s.screen.changes, [...RELEASED, ...RELEASED.slice(0, 1)]);
    assert.equal(s.hold.deadline, s.clock() + 180000);
    s.view.close();
    assert.deepEqual(s.screen.changes, [...RELEASED, ...RELEASED]);
}

// An alert has priority: shown during a view, it ends the view at once, like a ring,
// and nothing is keyed over it afterwards; the screen hold is released.
const NOTICE = {notification_id: "n1", revision: 1, severity: "warning", title: "Water", message: "Leak in the cellar"};
for (const stage of ["starting", "playing", "line"]) {
    const s = stage === "starting" ? opened() : playing();
    if (stage !== "starting") s.advance(100);
    if (stage === "line") s.livecam()[2].answer(200, s.status("idle", "unreachable"));
    const before = s.livecam().length;
    const pending = s.livecam()[before - 1];
    const keyed = s.keyed.length;
    s.alert(NOTICE);
    assert.equal(s.view.shown, false, stage);
    assert.equal(s.view.reason, stage === "line" ? "live_camera_unreachable" : "", stage);
    assert.equal(s.view.playing, stage === "playing", stage);
    assert.equal(s.tick.running, false, stage);
    assert.deepEqual(s.calls, ["aboutToHide", "aboutToShow"], stage);
    assert.equal(s.page.pageActive, true, stage);
    const stops = s.livecam().filter(request => request.url.endsWith("/stop"));
    if (stage === "line") {
        assert.equal(s.livecam().length, before, "the agent had already ended this view");
    } else {
        assert.equal(pending.aborted, true, stage);
        assert.equal(s.livecam().length, before + 1, stage);
        assert.equal(stops.length, 1, stage);
        assert.equal(s.livecam()[before].url, "http://127.0.0.1:8090/ui/livecam/stop");
        assert.equal(s.livecam()[before].headers["X-C300X-UI"], "1");
        stops[0].answer(200, s.status("idle", "stopped"));
    }
    assert.deepEqual(s.screen.changes, RELEASED, stage);
    s.advance(60000);
    assert.equal(s.keyed.length, keyed, stage + ": nothing is keyed over the alert");
    assert.equal(s.livecam().length, before + (stage === "line" ? 0 : 1), stage);
    released(s, stage);
}

// While an alert is shown, a camera tile starts nothing; once it is read, the tile works again.
// An alert held back (a call, another page) leaves the view alone.
{
    const s = station();
    s.page.aboutToShow();
    s.alert(NOTICE);
    s.sent.length = 0;
    s.view.open("camera.front");
    assert.equal(s.view.shown, false);
    assert.deepEqual(s.livecam(), []);
    assert.deepEqual(s.screen.changes, []);
    s.alert(null);
    s.view.open("camera.front");
    assert.equal(s.view.shown, true);
    assert.equal(s.livecam()[0].url, "http://127.0.0.1:8090/ui/livecam/start");
    s.alert(NOTICE, true);
    assert.equal(s.view.shown, true, "a blocked alert is not shown");
    s.alert(NOTICE, false);
    assert.equal(s.view.shown, false, "shown once it is no longer blocked");
}

// Nothing of the dashboard is drawn under the view: Qt repaints a tile whose picture arrives during
// the view, with the view's black over it, until the next key (tests/test_qt4_live_camera.py).
{
    const dashboard = qml.match(/\n    Column \{\n        visible: (.+)\n        anchors\.top: header\.bottom\n/);
    assert.ok(dashboard, "the dashboard column");
    const shown = (view, open) => vm.runInContext(dashboard[1], vm.createContext({liveView: {shown: view},
        detailOpen: open, notificationsOpen: false, morePagesOpen: false}));
    assert.equal(shown(false, false), true);
    assert.equal(shown(true, false), false);
    assert.equal(shown(false, true), false);
}

// A page without the overlay (a test harness, an older main page) reads no alert and throws nothing.
if (ALERT) {
    assert.equal(vm.runInContext(ALERT[1], vm.createContext({})), false);
    assert.equal(ALERT[2], "if (alertShown) close()");
}

// Both lines exist in every display language, and nowhere is the alpha plane asked for.
{
    const {I18n} = station();
    for (const language of ["de", "en", "it", "fr", "es"]) {
        for (const key of ["live_camera_unreachable", "live_camera_no_picture"]) {
            const text = I18n.text(language, key);
            assert.notEqual(text, key, language);
            if (language !== "en") assert.notEqual(text, I18n.text("en", key), language + " " + key);
            assert.ok(text.length <= 34, text);
        }
    }
    assert.equal(/alpha/.test(qml.slice(qml.indexOf("id: liveView"))), false);
    assert.equal(fs.readFileSync(path.join(jsRoot, "c300x_ha.js"), "utf8").includes('"alpha"'), false);
}
console.log("live camera view: ok");
