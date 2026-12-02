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
    timers.push(tick);
    const calls = [];
    const page = vm.createContext({Api, I18n, Math, uiLanguage: "en", visible: true, runtimeGeneration: 0,
        c300xDisplayPreferences: {load() {}}, status: {}, pageActive: false, pendingEntity: "", morePagesOpen: false,
        dashboardLoading: false, dashboardOnline: false, dashboardRefreshAgain: false, interactionActive: false,
        listScrolling: false, controlInFlight: false, pendingSettling: [], armedCommand: "", watchFailed: false,
        dashboardPages: [], items: [], currentPageIndex: 0, controlFeedback: [], feedbackExpiry: null,
        preventReturnToHomepage: true, backButton: BUTTON, ScreenState: {ScreenOff: 0, Normal: 1},
        global: {screenState: {state: 1}, clearScreenForVde(x, y, w, h) { keyed.push([x, y, w, h]); }}});
    page.page = page;
    vm.runInContext(pageMethods, page);
    for (const name of ["aboutToShow", "aboutToHide"]) {
        const real = page[name];
        page[name] = function() { calls.push(name); return real.apply(page, arguments); };
    }
    const view = vm.createContext({Api, Math, page, global: page.global, ScreenState: page.ScreenState,
        shown: false, playing: false, waiting: false, reason: "", tick, width: 800, height: 480});
    view.liveView = view;
    page.liveView = view;
    vm.runInContext(viewMethods.join("\n"), view);
    function advance(ms) {
        const end = now + ms;
        for (let rounds = 0; tick.running && tick.deadline <= end; rounds++) {
            assert.ok(rounds < 100, "no zero-delay timer loop");
            now = tick.deadline;
            tick.fire();
        }
        now = end;
    }
    const livecam = () => sent.filter(request => request.url.includes("/ui/livecam/"));
    const status = (state, result = "") => ({ok: true, supported: true, state, camera: state === "idle" ? null : "camera.front",
        plane: state === "idle" ? null : "page", result, max_cameras: 8, cameras: ["camera.front"]});
    return {Api, I18n, page, view, sent, keyed, calls, tick, advance, livecam, status};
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
