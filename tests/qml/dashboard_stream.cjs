// The HA dashboard page of the Home Assistant display page, run with the page's
// own bindings and functions and the helper library; the agent and the station
// are stand-ins.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const root = path.resolve(__dirname, "../..");
const jsRoot = process.env.C300X_DEVICE_JS_ROOT || path.join(root, "device_qml/js");
const qmlRoot = process.env.C300X_DEVICE_QML_ROOT || path.join(root, "device_qml");
const qml = fs.readFileSync(path.join(qmlRoot, "HomeAssistant.qml"), "utf8");
const source = qml.slice(qml.indexOf("        id: streamView"), qml.indexOf("        id: liveView"));
const binding = name => source.match(new RegExp("\\n        property \\w+ " + name + ": (.+)\\n"))[1];
const handler = name => source.match(new RegExp("\\n        on" + name + "Changed: (.+)\\n"))[1];
const GARDEN = {title: "Garden", stream: {camera: "ha_dashboard.0123456789abcdef", still: "http://192.0.2.30:8080/dashboard.png"}};
const HALL = {title: "Hall", items: [{kind: "entity", entity_id: "light.hall", domain: "light", name: "Hall"}]};

function station() {
    let now = 100000;
    const sent = [], keyed = [], timers = [], pictures = [];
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
    const screen = {changes: [], enableState(state) { this.changes.push(["enable", state]); }, disableState(state) { this.changes.push(["disable", state]); }};
    // The view sits below the page heading; the column and its list are the stand-ins of the page's own.
    const column = {visible: true, y: 88};
    const scroll = {parent: column, y: 0, height: 327};
    const page = vm.createContext({Api, Math, visible: true, pageActive: false, dashboardPages: [GARDEN, HALL], currentPageIndex: 0,
        width: 800, height: 480, scroll, global: {screenState: screen, clearScreenForVde(x, y, w, h) { keyed.push([x, y, w, h]); }}});
    page.page = page;
    page.liveView = {alertShown: false, shown: false};
    // Qt 4.8 order of a one-shot timer: the handler runs, then it is marked stopped.
    const tick = {interval: 0, running: false, deadline: 0,
        restart() { this.running = true; this.deadline = now + this.interval; },
        stop() { this.running = false; },
        fire() { this.running = false; Api.liveCameraTick(view); }};
    timers.push(tick);
    const view = vm.createContext({Api, Math, page, global: page.global, shown: false, playing: false, waiting: false,
        reason: "", tick, wanted: false, camera: "", still: "", x: 0, y: 0, height: 0});
    // The still's source binding, evaluated whenever the view sets it anew.
    const pictureSource = source.match(/\n            source: (streamView\.fresh .+)\n/)[1];
    let fresh = false;
    Object.defineProperty(view, "fresh", {get() { return fresh; },
        set(value) { fresh = value; pictures.push(vm.runInContext(pictureSource, view)); }});
    view.streamView = view;
    for (const name of ["dashboardPages", "currentPageIndex", "pageActive", "visible", "liveView", "scroll"]) {
        Object.defineProperty(view, name, {get() { return page[name]; }});
    }
    vm.runInContext([...source.matchAll(/^        function [\s\S]*?^        }/gm)].map(m => m[0]).join("\n"), view);
    assert.deepEqual([...source.matchAll(/^        function (\w+)/gm)].map(m => m[1]), ["open", "close", "leave", "reveal", "rekey"]);
    // What Qt does when a property the bindings read changes: they are evaluated again. The page's
    // stream is found before its still, which is how Qt 4.8 ordered them on the station's image.
    function update() {
        view.camera = vm.runInContext(binding("camera"), view);
        const y = vm.runInContext(source.match(/\n        y: (.+)\n/)[1], view);
        const height = vm.runInContext(source.match(/\n        height: (.+)\n/)[1], view);
        const moved = y !== view.y || height !== view.height;
        view.y = y;
        view.height = height;
        if (moved) vm.runInContext(handler("Y"), view);
        const wanted = vm.runInContext(binding("wanted"), view);
        if (wanted !== view.wanted) {
            view.wanted = wanted;
            vm.runInContext(handler("Wanted"), view);
        }
        const still = vm.runInContext(binding("still"), view);
        if (still !== view.still) {
            view.still = still;
            if (fresh) pictures.push(vm.runInContext(pictureSource, view));
        }
    }
    function set(target, values) {
        Object.assign(target, values);
        update();
    }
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
    const stops = () => livecam().filter(request => request.url.endsWith("/stop")).length;
    const status = (state, result = "") => ({ok: true, supported: true, state, camera: state === "idle" ? null : GARDEN.stream.camera,
        plane: state === "idle" ? null : "page", result, max_cameras: 8, cameras: [GARDEN.stream.camera]});
    update();
    return {Api, page, view, column, scroll, sent, keyed, pictures, screen, tick, set, update, advance, livecam, stops, status};
}

// The pictures the still's image loads: each address it is set to after it had none.
function loads(sources) {
    return sources.filter((value, index) => value !== "" && (index === 0 || sources[index - 1] === ""));
}

function shown() {
    const s = station();
    s.set(s.page, {pageActive: true});
    return s;
}

function playing() {
    const s = shown();
    s.livecam()[0].answer(200, s.status("starting"));
    s.advance(500);
    s.livecam()[1].answer(200, s.status("playing"));
    return s;
}

// The page names its stream and still; any other page has none.
{
    const {Api} = station();
    assert.equal(Api.dashboardStream([GARDEN, HALL], 0, "camera"), GARDEN.stream.camera);
    assert.equal(Api.dashboardStream([GARDEN, HALL], 0, "still"), GARDEN.stream.still);
    for (const [pages, index] of [[[GARDEN, HALL], 1], [[GARDEN], 1], [[GARDEN], -1], [[], 0], [null, 0],
        [[{title: "x", stream: {camera: 1, still: null}}], 0], [[null], 0]]) {
        assert.equal(Api.dashboardStream(pages, index, "camera"), "", JSON.stringify([pages, index]));
        assert.equal(Api.dashboardStream(pages, index, "still"), "");
    }
}

// Nothing starts before the page is shown; then the still comes at once, fresh, and the stream is asked for.
{
    const s = station();
    assert.equal(s.view.camera, GARDEN.stream.camera);
    assert.equal(s.livecam().length, 0, "a page that is not shown starts nothing");
    s.set(s.page, {pageActive: true});
    assert.deepEqual(loads(s.pictures), [GARDEN.stream.still], "the still is loaded, not taken from a cache");
    assert.equal(s.view.shown, true);
    const start = s.livecam();
    assert.equal(start.length, 1);
    assert.equal(start[0].url, "http://127.0.0.1:8090/ui/livecam/start");
    assert.equal(start[0].headers["X-C300X-UI"], "1");
    assert.deepEqual(JSON.parse(start[0].body), {id: GARDEN.stream.camera, plane: "page"});
    assert.deepEqual(s.keyed, [], "nothing is keyed before a picture is there");
    s.view.open();
    assert.equal(s.livecam().length, 1, "a tap while the stream runs starts nothing");
}

// Playing keys the content area only, the full width between the heading and the navigation,
// and renews the key with every keepalive. The screen is not held.
{
    const s = playing();
    assert.equal(s.view.playing, true);
    assert.deepEqual(s.keyed, [], "the still is gone before the key");
    s.advance(100);
    assert.deepEqual(s.keyed, [[0, 88, 800, 327]]);
    s.livecam()[2].answer(200, s.status("playing"));
    s.advance(3000);
    assert.deepEqual(s.keyed, [[0, 88, 800, 327], [0, 88, 800, 327]]);
    assert.deepEqual(s.screen.changes, [], "the station's usual screen-off applies");
    assert.equal(s.stops(), 0);
    // A notification line above the content moves it down: keyed again at once, at its new place.
    s.livecam()[3].answer(200, s.status("playing"));
    s.set(s.scroll, {y: 53, height: 274});
    s.advance(100);
    assert.deepEqual(s.keyed[2], [0, 141, 800, 274]);
}

// Fractions are keyed inside the page and in whole pixels.
{
    const s = playing();
    s.set(s.column, {y: 87.6});
    s.advance(100);
    assert.deepEqual(s.keyed, [[0, 87, 800, 328]]);
}

// Leaving the page: another page, the More list, a detail, screen-off or a hidden page stop the stream once.
for (const [name, change] of [
    ["another page", s => s.set(s.page, {currentPageIndex: 1})],
    ["more pages", s => s.set(s.column, {visible: false})],
    ["hidden", s => s.set(s.page, {visible: false})],
    ["aboutToHide", s => s.set(s.page, {pageActive: false})],
    ["alert", s => s.set(s.page.liveView, {alertShown: true})],
]) {
    const s = playing();
    s.advance(100);
    const keepalive = s.livecam()[2];
    change(s);
    assert.equal(s.view.shown, false, name);
    assert.equal(s.view.playing, false, name + ": the still shows again");
    assert.equal(keepalive.aborted, true);
    assert.equal(s.livecam()[3].url, "http://127.0.0.1:8090/ui/livecam/stop");
    assert.equal(s.stops(), 1, name);
    const before = s.keyed.length;
    s.advance(60000);
    assert.equal(s.keyed.length, before, name + ": no key after the stream ended");
    assert.equal(s.livecam().length, 4, name);
}

// Back on the page, or the alert read: the stream starts again with a fresh still.
{
    const s = playing();
    s.set(s.page.liveView, {alertShown: true});
    s.set(s.page.liveView, {alertShown: false});
    assert.equal(s.view.shown, true);
    assert.deepEqual(loads(s.pictures), [GARDEN.stream.still, GARDEN.stream.still], "loaded again");
    const asked = s.livecam().map(request => request.url.split("/").pop());
    assert.deepEqual(asked, ["start", "keepalive", "stop", "start"]);
    assert.equal(JSON.parse(s.livecam()[3].body).id, GARDEN.stream.camera);
}

// A ring or the agent ends the stream: the still stays, nothing is stopped twice, a tap starts again.
for (const result of ["preempted", "abandoned", "stopped", "replaced"]) {
    const s = playing();
    s.advance(100);
    s.livecam()[2].answer(200, s.status("idle", result));
    assert.equal(s.view.shown, false, result);
    assert.equal(s.view.playing, false);
    assert.equal(s.view.reason, "");
    assert.equal(s.stops(), 0, "the agent ended it");
    s.advance(60000);
    assert.equal(s.livecam().length, 3, "no start of its own");
    s.view.open();
    assert.equal(s.livecam()[3].url, "http://127.0.0.1:8090/ui/livecam/start");
}

// A renderer that cannot be reached: said in one line over the still, which stays.
for (const [result, key] of [["unreachable", "live_camera_unreachable"], ["no_h264_video", "live_camera_no_picture"]]) {
    const s = playing();
    s.advance(100);
    s.livecam()[2].answer(200, s.status("idle", result));
    assert.equal(s.view.reason, key);
    assert.equal(s.view.playing, false);
    s.advance(5000);
    assert.equal(s.view.shown, false);
    assert.equal(s.view.reason, key, "the line stays with the still");
    assert.equal(s.livecam().length, 3);
    s.view.open();
    assert.equal(s.view.reason, "", "a tap tries again without the old line");
}

// An agent that does not answer, or refuses the start.
{
    const s = shown();
    s.advance(5000);
    assert.equal(s.view.reason, "live_camera_no_picture");
    assert.equal(s.stops(), 1, "stopped in case it lives");
    const busy = shown();
    busy.livecam()[0].answer(409, {ok: false, error: "livecam_device_busy"});
    assert.equal(busy.view.shown, false);
    assert.equal(busy.view.reason, "");
}

// Geometry that changes while a request waits for its answer keeps the answer's deadline.
{
    const s = shown();
    s.set(s.scroll, {y: 53});
    assert.equal(s.tick.interval, 5000);
}

// The tap area covers the content only; a tap does not reach a tile or a control.
{
    assert.match(source, /MouseArea \{\n            anchors\.fill: parent\n            onClicked: streamView\.open\(\)\n        \}/);
    assert.match(source, /\n        visible: camera !== "" && scroll\.parent\.visible\n/);
    assert.match(source, /cache: false/);
    assert.doesNotMatch(source, /hold|ForcedNormal|screenState/);
}

console.log("HA dashboard page: ok");
