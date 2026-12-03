// The HA dashboard page of the Home Assistant display page, run with the page's
// own bindings and functions and the helper library; the agent, the renderer and
// the station are stand-ins.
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
const imageBlock = id => source.slice(source.indexOf("id: " + id), source.indexOf("\n        }", source.indexOf("id: " + id)));
const mouseArea = source.slice(source.indexOf("        MouseArea {"), source.indexOf("\n        }", source.indexOf("        MouseArea {")));
const TOUCH = "http://192.0.2.30:8080/touch";
const GARDEN = {title: "Garden", stream: {camera: "ha_dashboard.0123456789abcdef", still: "http://192.0.2.30:8080/dashboard.png", touch: TOUCH}};
const POOL = {title: "Pool", stream: {camera: "ha_dashboard.fedcba9876543210", still: "http://192.0.2.31:8080/pool.png"}};
const HALL = {title: "Hall", items: [{kind: "entity", entity_id: "light.hall", domain: "light", name: "Hall"}]};

function station(pages = [GARDEN, HALL, POOL]) {
    let now = 100000;
    const sent = [], keyed = [], timers = [];
    function Request() { this.readyState = 0; this.status = 0; this.headers = {}; }
    Request.prototype.open = function(method, url) { this.method = method; this.url = url; this.readyState = 1; };
    Request.prototype.setRequestHeader = function(name, value) { this.headers[name] = value; };
    Request.prototype.send = function(body) { this.body = body; sent.push(this); };
    Request.prototype.abort = function() { this.aborted = true; this.readyState = 4; if (this.onreadystatechange) this.onreadystatechange(); };
    Request.prototype.answer = function(status, data) {
        this.status = status; this.responseText = JSON.stringify(data); this.readyState = 4; this.onreadystatechange();
    };
    const Api = vm.createContext({Date: {now: () => now}, JSON, Math, Number, XMLHttpRequest: Request});
    vm.runInContext(fs.readFileSync(path.join(jsRoot, "c300x_ha.js"), "utf8").replace(/^\.pragma library\s*/, ""), Api);
    const screen = {changes: [], enableState(state) { this.changes.push(["enable", state]); }, disableState(state) { this.changes.push(["disable", state]); }};
    const column = {visible: true};
    const scroll = {parent: column};
    const page = vm.createContext({Api, Math, visible: true, pageActive: false, dashboardPages: pages, currentPageIndex: 0,
        width: 800, height: 480, scroll, global: {screenState: screen, clearScreenForVde(x, y, w, h) { keyed.push([x, y, w, h]); }}});
    page.page = page;
    page.liveView = {alertShown: false, shown: false};
    // Qt 4.8 order of a one-shot timer: the handler runs, then it is marked stopped.
    const tick = {interval: 0, running: false, deadline: 0,
        restart() { this.running = true; this.deadline = now + this.interval; },
        stop() { this.running = false; },
        fire() { this.running = false; Api.liveCameraTick(view); }};
    timers.push(tick);
    const view = vm.createContext({Api, Math, String, page, global: page.global, shown: false, playing: false, waiting: false,
        reason: "", tick, wanted: false, camera: "", still: "", touch: "", front: 0});
    view.streamView = view;
    // The two still pictures: what each was set to, and whether the station has loaded it.
    const loads = [];
    function image(id) {
        let value = "";
        return {id, status: 0, get source() { return value; },
            set source(url) { value = url; this.status = url === "" ? 0 : 2; loads.push([id, url]); }};
    }
    view.stillA = image("stillA");
    view.stillB = image("stillB");
    for (const name of ["dashboardPages", "currentPageIndex", "pageActive", "visible", "liveView", "scroll"]) {
        Object.defineProperty(view, name, {get() { return page[name]; }});
    }
    vm.runInContext([...source.matchAll(/^        function [\s\S]*?^        }/gm)].map(m => m[0]).join("\n"), view);
    assert.deepEqual([...source.matchAll(/^        function (\w+)/gm)].map(m => m[1]), ["open", "close", "leave", "reveal", "gesture"]);
    function shownBy(item) {
        // The page has an item called status: the picture's own status is read by its id.
        const context = vm.createContext({streamView: view, String, Image: {Ready: 1}, [item.id]: item, status: {}, source: ""});
        return vm.runInContext(imageBlock(item.id).match(/\n            visible: (.+)\n/)[1], context);
    }
    function loaded(item) {
        item.status = 1;
        const context = vm.createContext({streamView: view, Image: {Ready: 1}, [item.id]: item, status: {}});
        vm.runInContext(imageBlock(item.id).match(/\n            onStatusChanged: (.+)/)[1], context);
    }
    // What the screen shows below the key: the still pictures painted; none is black.
    const picture = () => [view.stillA, view.stillB].filter(shownBy).map(item => item.source);
    // What Qt does when a property the bindings read changes: they are evaluated again. The page's
    // stream is found before its still, which is how Qt 4.8 ordered them on the station's image.
    function update() {
        const camera = vm.runInContext(binding("camera"), view);
        if (camera !== view.camera) {
            view.camera = camera;
            vm.runInContext(handler("Camera"), view);
        }
        const wanted = vm.runInContext(binding("wanted"), view);
        if (wanted !== view.wanted) {
            view.wanted = wanted;
            vm.runInContext(handler("Wanted"), view);
        }
        view.still = vm.runInContext(binding("still"), view);
        view.touch = vm.runInContext(binding("touch"), view);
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
    // A finger on the picture: pressed at one point, released at another after some time.
    const area = vm.createContext({streamView: view, Api, startX: 0, startY: 0, startAt: 0});
    function touchScreen(x1, y1, x2, y2, ms) {
        area.mouse = {x: x1, y: y1};
        vm.runInContext(mouseArea.match(/\n            onPressed: \{(.+)\}\n/)[1], area);
        now += ms;
        area.mouse = {x: x2, y: y2};
        vm.runInContext(mouseArea.match(/\n            onReleased: (.+)/)[1], area);
    }
    const livecam = () => sent.filter(request => request.url.includes("/ui/livecam/"));
    const touches = () => sent.filter(request => request.url === TOUCH);
    const stops = () => livecam().filter(request => request.url.endsWith("/stop")).length;
    const status = (state, result = "") => ({ok: true, supported: true, state, camera: state === "idle" ? null : GARDEN.stream.camera,
        plane: state === "idle" ? null : "page", result, max_cameras: 8, cameras: [GARDEN.stream.camera]});
    update();
    return {Api, page, view, column, sent, keyed, loads, screen, tick, set, update, advance, livecam, touches, stops, status,
        picture, loaded, touchScreen};
}

function shown(pages) {
    const s = station(pages);
    s.set(s.page, {pageActive: true});
    return s;
}

function playing(pages) {
    const s = shown(pages);
    s.loaded(s.view.stillB);
    s.livecam()[0].answer(200, s.status("starting"));
    s.advance(500);
    s.livecam()[1].answer(200, s.status("playing"));
    return s;
}

// The page names its stream, still and touch address; any other page has none.
{
    const {Api} = station();
    assert.equal(Api.dashboardStream([GARDEN, HALL], 0, "camera"), GARDEN.stream.camera);
    assert.equal(Api.dashboardStream([GARDEN, HALL], 0, "still"), GARDEN.stream.still);
    assert.equal(Api.dashboardStream([GARDEN, HALL], 0, "touch"), TOUCH);
    assert.equal(Api.dashboardStream([POOL], 0, "touch"), "");
    for (const [pages, index] of [[[GARDEN, HALL], 1], [[GARDEN], 1], [[GARDEN], -1], [[], 0], [null, 0],
        [[{title: "x", stream: {camera: 1, still: null}}], 0], [[null], 0]]) {
        assert.equal(Api.dashboardStream(pages, index, "camera"), "", JSON.stringify([pages, index]));
        assert.equal(Api.dashboardStream(pages, index, "still"), "");
    }
}

// Nothing starts before the page is shown; then the still is loaded fresh and the stream is asked for.
{
    const s = station();
    assert.equal(s.view.camera, GARDEN.stream.camera);
    assert.equal(s.livecam().length, 0, "a page that is not shown starts nothing");
    s.set(s.page, {pageActive: true});
    assert.deepEqual(s.loads, [["stillB", ""], ["stillB", GARDEN.stream.still]],
        "the still is loaded again, not taken from a cache, even before Qt has the page's still binding");
    assert.equal(s.view.shown, true);
    const start = s.livecam();
    assert.equal(start.length, 1);
    assert.equal(start[0].url, "http://127.0.0.1:8090/ui/livecam/start");
    assert.deepEqual(JSON.parse(start[0].body), {id: GARDEN.stream.camera, plane: "page"});
    assert.deepEqual(s.picture(), [], "black until the first still is there");
    s.loaded(s.view.stillB);
    assert.deepEqual(s.picture(), [GARDEN.stream.still], "the still fills the screen as soon as it is loaded");
    assert.deepEqual(s.keyed, [], "nothing is keyed before the stream plays");
}

// Playing keys the whole screen, a tick after the answer; the still stays painted under the key,
// so no frame between the still and the video is black. The screen is not held.
{
    const s = playing();
    assert.equal(s.view.playing, true);
    assert.deepEqual(s.picture(), [GARDEN.stream.still], "the still is not taken away when the stream plays");
    assert.deepEqual(s.keyed, []);
    s.advance(100);
    assert.deepEqual(s.keyed, [[0, 0, 800, 480]]);
    s.livecam()[2].answer(200, s.status("playing"));
    s.advance(3000);
    assert.deepEqual(s.keyed, [[0, 0, 800, 480], [0, 0, 800, 480]]);
    assert.deepEqual(s.picture(), [GARDEN.stream.still]);
    assert.deepEqual(s.screen.changes, [], "the station's usual screen-off applies");
    assert.equal(s.stops(), 0);
    assert.match(source, /Rectangle \{\n            anchors\.fill: parent\n            color: "transparent"\n            visible: streamView\.playing\n        \}/,
        "the end of the stream repaints the screen over the key");
}

// Back on the page: the last still shows at once while the fresh one loads into the other picture.
{
    const s = playing();
    s.set(s.page, {pageActive: false});
    s.set(s.page, {pageActive: true});
    assert.deepEqual(s.loads.slice(-2), [["stillA", ""], ["stillA", GARDEN.stream.still]]);
    assert.deepEqual(s.picture(), [GARDEN.stream.still], "the last still, never black");
    s.loaded(s.view.stillA);
    assert.deepEqual(s.picture(), [GARDEN.stream.still], "one picture at a time");
    assert.equal(s.view.front, 0);
    assert.deepEqual(s.livecam().map(request => request.url.split("/").pop()), ["start", "keepalive", "stop", "start"]);
}

// From one HA dashboard page to another: the other stream is started, and the first page's still is not shown.
{
    const s = playing();
    s.set(s.page, {currentPageIndex: 2});
    assert.equal(s.view.camera, POOL.stream.camera);
    assert.deepEqual(s.livecam().map(request => request.url.split("/").pop()), ["start", "keepalive", "stop", "start"]);
    assert.deepEqual(JSON.parse(s.livecam()[3].body), {id: POOL.stream.camera, plane: "page"});
    assert.deepEqual(s.picture(), [], "black, not the Garden's still");
    s.loaded(s.view.stillA);
    assert.deepEqual(s.picture(), [POOL.stream.still]);
}

// With a touch address every gesture goes to the renderer, in the 800x480 picture.
{
    const s = playing();
    s.touchScreen(400.4, 240.6, 405, 236, 120);
    s.touchScreen(100, 300, 600, 290, 350);
    const [tap] = s.touches();
    assert.equal(tap.method, "POST");
    assert.equal(tap.headers["Content-Type"], "application/json");
    assert.deepEqual(JSON.parse(tap.body), {type: "tap", x: 400, y: 241});
    assert.equal(s.touches().length, 1, "one request at a time");
    tap.answer(200, {});
    assert.deepEqual(JSON.parse(s.touches()[1].body), {type: "swipe", x1: 100, y1: 300, x2: 600, y2: 290, ms: 350});
    s.touches()[1].answer(204, {});
    s.touchScreen(50, 60, 52, 61, 700);
    assert.deepEqual(JSON.parse(s.touches()[2].body), {type: "hold", x: 50, y: 60, ms: 700});
    s.touches()[2].answer(500, {});
    s.touchScreen(-3, 900, 799.6, -1, 80);
    assert.deepEqual(JSON.parse(s.touches()[3].body), {type: "swipe", x1: 0, y1: 479, x2: 799, y2: 0, ms: 80});
    s.touches()[3].answer(200, {});
    // Less than 16 px is a tap, 16 px a swipe; less than 600 ms a tap, 600 ms a hold.
    for (const [x2, y2, ms, type] of [[415, 200, 599, "tap"], [416, 200, 100, "swipe"], [400, 215, 600, "hold"], [409, 211, 50, "tap"]]) {
        s.touchScreen(400, 200, x2, y2, ms);
        const request = s.touches()[s.touches().length - 1];
        assert.equal(JSON.parse(request.body).type, type, JSON.stringify([x2, y2, ms]));
        request.answer(200, {});
    }
    assert.deepEqual(s.livecam().map(request => request.url.split("/").pop()).filter(name => name !== "keepalive"), ["start"],
        "a touch does nothing to the stream");
    assert.equal(s.view.shown, true);
}

// Gestures while one waits: only the last is sent, when the renderer has answered; one that
// never answers is given up after two seconds.
{
    const s = playing();
    s.touchScreen(10, 10, 10, 10, 50);
    s.touchScreen(20, 20, 20, 20, 50);
    s.touchScreen(30, 30, 30, 30, 50);
    assert.equal(s.touches().length, 1);
    s.touches()[0].answer(200, {});
    assert.equal(s.touches().length, 2);
    assert.deepEqual(JSON.parse(s.touches()[1].body), {type: "tap", x: 30, y: 30});
    s.advance(2000);
    s.touchScreen(40, 40, 40, 40, 50);
    assert.equal(s.touches()[1].aborted, true);
    assert.deepEqual(JSON.parse(s.touches()[2].body), {type: "tap", x: 40, y: 40});
    s.touches()[1].onreadystatechange();
    assert.equal(s.touches().length, 3, "the given-up request sends nothing more");
}

// Without a touch address a gesture does nothing.
{
    const s = playing([POOL, HALL]);
    s.advance(100);
    const before = s.sent.length;
    s.touchScreen(400, 240, 400, 240, 100);
    s.touchScreen(400, 10, 400, 300, 200);
    s.touchScreen(400, 240, 400, 240, 900);
    assert.equal(s.sent.length, before);
    assert.equal(s.view.shown, true);
}

// Leaving the page: another page, the More list, a detail, screen-off, a hidden page or an alert stop the stream once.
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
    assert.equal(s.view.playing, false, name);
    assert.equal(keepalive.aborted, true);
    assert.equal(s.livecam()[3].url, "http://127.0.0.1:8090/ui/livecam/stop");
    assert.equal(s.stops(), 1, name);
    const before = s.keyed.length;
    s.advance(60000);
    assert.equal(s.keyed.length, before, name + ": no key after the stream ended");
    assert.equal(s.livecam().length, 4, name);
}

// The alert read, or the screen on again on the page: the stream starts again.
{
    const s = playing();
    s.set(s.page.liveView, {alertShown: true});
    s.set(s.page.liveView, {alertShown: false});
    assert.equal(s.view.shown, true);
    assert.deepEqual(s.livecam().map(request => request.url.split("/").pop()), ["start", "keepalive", "stop", "start"]);
}

// A ring or the agent ends the stream: the still stays, nothing is stopped twice; the next touch
// starts the stream again and is not sent.
for (const result of ["preempted", "abandoned", "stopped", "replaced"]) {
    const s = playing();
    s.advance(100);
    s.livecam()[2].answer(200, s.status("idle", result));
    assert.equal(s.view.shown, false, result);
    assert.equal(s.view.playing, false);
    assert.deepEqual(s.picture(), [GARDEN.stream.still]);
    assert.equal(s.stops(), 0, "the agent ended it");
    s.advance(60000);
    assert.equal(s.livecam().length, 3, "no start of its own");
    s.touchScreen(400, 240, 400, 240, 100);
    assert.equal(s.livecam()[3].url, "http://127.0.0.1:8090/ui/livecam/start");
    assert.equal(s.touches().length, 0);
}

// A renderer that cannot be reached: said in one line over the still, which stays.
for (const [result, key] of [["unreachable", "live_camera_unreachable"], ["no_h264_video", "live_camera_no_picture"]]) {
    const s = playing();
    s.advance(100);
    s.livecam()[2].answer(200, s.status("idle", result));
    assert.equal(s.view.reason, key);
    s.advance(5000);
    assert.equal(s.view.shown, false);
    assert.equal(s.view.reason, key, "the line stays with the still");
    assert.equal(s.livecam().length, 3);
    s.touchScreen(400, 240, 400, 240, 100);
    assert.equal(s.view.reason, "", "a touch tries again without the old line");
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

// The whole screen, nothing above it to tap, no screen hold, no cache.
{
    assert.match(source, /\n        anchors\.fill: parent\n        z: 2\n/);
    assert.match(source, /\n        visible: camera !== "" && scroll\.parent\.visible\n/);
    assert.equal((source.match(/cache: false/g) || []).length, 2);
    assert.doesNotMatch(source, /hold\b|ForcedNormal|screenState|Timer \{\n\s+id: streamNavigation/);
}

console.log("HA dashboard page: ok");
