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
const TOUCH = "https://192.0.2.30:8566/touch";
// The page's own round back button, and the key around it while it is shown (as the live camera view
// keys around the vendor's); hidden, the whole screen is keyed.
const backBlock = qml.slice(qml.indexOf("            id: streamBackButton"), qml.indexOf("\n        }", qml.indexOf("            id: streamBackButton")));
const geometry = name => Number(backBlock.match(new RegExp("\\n            " + name.replace(".", "\\.") + ": (\\d+)\\n"))[1]);
// Bottom left, clear of the dashboard's own controls at the top.
assert.match(backBlock, /\n            anchors\.left: parent\.left\n            anchors\.leftMargin: 12\n            anchors\.bottom: parent\.bottom\n            anchors\.bottomMargin: 12\n/);
const CIRCLE = {x: geometry("anchors.leftMargin"), y: 480 - geometry("anchors.bottomMargin") - geometry("height"),
    width: geometry("width"), height: geometry("height")};
const FULL = [[0, 0, 800, 480]];
const GARDEN = {title: "Garden", stream: {camera: "ha_dashboard.0123456789abcdef", still: "http://192.0.2.30:8080/dashboard.png", touch: TOUCH}};
const POOL = {title: "Pool", stream: {camera: "ha_dashboard.fedcba9876543210", still: "http://192.0.2.31:8080/pool.png"}};
const HALL = {title: "Hall", items: [{kind: "entity", entity_id: "light.hall", domain: "light", name: "Hall"}]};

function station(pages = [GARDEN, HALL, POOL]) {
    let now = 100000;
    const sent = [], keyed = [], timers = [];
    function Request() { this.readyState = 0; this.status = 0; this.headers = {}; }
    Request.prototype.open = function(method, url) { this.method = method; this.url = url; this.readyState = 1; };
    Request.prototype.setRequestHeader = function(name, value) { this.headers[name] = value; };
    Request.prototype.send = function(body) { this.body = body; this.at = now; sent.push(this); };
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
        width: 800, height: 480, scroll,
        global: {screenState: screen, clearScreenForVde(x, y, w, h) { keyed.push([x, y, w, h]); }}});
    page.page = page;
    vm.runInContext(qml.match(/^    function revealAround\(item\) \{[\s\S]*?^    \}/m)[0], page);
    vm.runInContext(qml.match(/^    function revealRound\(item\) \{[\s\S]*?^    \}/m)[0], page);
    const left = [];
    page.left = left;
    page.backClicked = function() { left.push(now); set(page, {visible: false}); set(page, {pageActive: false}); };
    page.liveView = {alertShown: false, shown: false};
    // Qt 4.8 order of a one-shot timer: the handler runs, then it is marked stopped.
    const tick = {interval: 0, running: false, deadline: 0,
        restart() { this.running = true; this.deadline = now + this.interval; },
        stop() { this.running = false; },
        fire() { this.running = false; Api.liveCameraTick(view); }};
    // The round back button's one-shot timer: Qt 4.8 runs its handler, then marks it stopped, and the
    // page acts on the stop.
    const back = {interval: 0, running: false, deadline: 0,
        restart() { this.running = true; this.deadline = now + this.interval; },
        fire() { this.running = false; view.backTick(); }};
    // The page's own timers, run with the handlers the page gives them.
    const own = (id, context) => {
        const block = source.slice(source.indexOf("id: " + id), source.indexOf("\n        }", source.indexOf("id: " + id)));
        const interval = block.match(/\n            interval: (\d+)\n/);
        return {interval: interval ? Number(interval[1]) : 0, running: false, deadline: 0,
            restart() { this.running = true; this.deadline = now + this.interval; },
            stop() { this.running = false; },
            fire() { this.running = false; vm.runInContext(block.match(/\n            onTriggered: (.+)/)[1], context); }};
    };
    const timerContext = vm.createContext({Api});
    const round = own("streamRound", timerContext);
    const backWait = own("streamBackWait", timerContext);
    timers.push(tick, back, round, backWait);
    const view = vm.createContext({Api, Math, String, page, global: page.global, shown: false, playing: false, waiting: false,
        reason: "", tick, wanted: false, camera: "", still: "", touch: "", front: 0, touching: false, moveX: 0, moveY: 0, sentX: 0, sentY: 0,
        backShown: false, streamBackButton: CIRCLE, streamBack: back, streamRound: round, backWait});
    view.streamView = view;
    timerContext.streamView = view;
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
    assert.deepEqual([...source.matchAll(/^        function (\w+)/gm)].map(m => m[1]),
        ["open", "close", "leave", "reveal", "showBack", "backTick", "back", "backDone", "press", "drag", "moveTick", "release"]);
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
    // The finger on the picture, through the page's own mouse area and its 40 ms move timer.
    const area = vm.createContext({streamView: view, Api});
    const moveBlock = source.slice(source.indexOf("        Timer {\n            interval: 40"));
    const moveTimer = {deadline: 0, was: false,
        get running() { return vm.runInContext(moveBlock.match(/\n            running: (.+)\n/)[1], area); },
        fire() { this.deadline = now + 40; vm.runInContext(moveBlock.match(/\n            onTriggered: (.+)\n/)[1], area); }};
    assert.equal(Number(moveBlock.match(/\n            interval: (\d+)\n/)[1]), 40);
    assert.match(moveBlock, /\n            repeat: true\n/);
    timers.push(moveTimer);
    function finger(name, x, y) {
        area.mouse = {x, y};
        vm.runInContext(mouseArea.match(new RegExp("\\n            on" + name + ": (.+)"))[1], area);
        // Qt starts a timer whose running turns true; the first round ends one interval later.
        if (moveTimer.running && !moveTimer.was) moveTimer.deadline = now + 40;
        moveTimer.was = moveTimer.running;
    }
    const press = (x, y) => finger("Pressed", x, y);
    const drag = (x, y) => finger("PositionChanged", x, y);
    const lift = (x, y) => finger("Released", x, y);
    function touchScreen(x1, y1, x2, y2, ms) {
        press(x1, y1);
        advance(ms);
        lift(x2, y2);
    }
    const livecam = () => sent.filter(request => request.url.includes("/ui/livecam/"));
    const touches = () => sent.filter(request => request.url === "http://127.0.0.1:8090/ui/dashboard-touch");
    const stops = () => livecam().filter(request => request.url.endsWith("/stop")).length;
    const status = (state, result = "") => ({ok: true, supported: true, state, camera: state === "idle" ? null : GARDEN.stream.camera,
        plane: state === "idle" ? null : "page", result, max_cameras: 8, cameras: [GARDEN.stream.camera]});
    // The round button's own mouse area: the vendor's, which reports a click on every release.
    const button = vm.createContext({streamView: view, page, held: false, pressed: false});
    const handle = name => vm.runInContext(backBlock.match(new RegExp("\\n                on" + name + ": (.+)\\n"))[1], button);
    function backButton(ms) {
        button.pressed = true;
        handle("PressedChanged");
        if (ms >= 800) {
            advance(800);
            handle("PressAndHold");
            advance(ms - 800);
        } else {
            advance(ms);
        }
        button.pressed = false;
        handle("Clicked");
        handle("PressedChanged");
    }
    update();
    return {Api, page, view, backButton, left, column, sent, keyed, loads, screen, tick, set, update, advance, livecam, touches, stops, status,
        picture, loaded, touchScreen, press, drag, lift, cancel: () => finger("Canceled"), now: () => now};
}

const ROUND = JSON.parse(JSON.stringify(station().Api.dashboardRoundKeys(CIRCLE.x, CIRCLE.y, CIRCLE.width, CIRCLE.height, 800, 480)));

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

// Playing keys the whole screen but the round back button while it is shown, a tick after the answer;
// the still stays painted under the key, so no frame between the still and the video is black. The
// screen is not held.
{
    const s = playing();
    assert.equal(s.view.playing, true);
    assert.deepEqual(s.picture(), [GARDEN.stream.still], "the still is not taken away when the stream plays");
    assert.deepEqual(s.keyed, []);
    s.advance(100);
    assert.deepEqual(s.keyed, ROUND, "around the round back button while it is shown");
    s.livecam()[2].answer(200, s.status("playing"));
    s.advance(2399);
    assert.equal(s.view.backShown, true);
    s.advance(1);
    assert.equal(s.view.backShown, false, "hidden 3 s after the page opened");
    assert.deepEqual(s.keyed, ROUND);
    s.advance(100);
    assert.deepEqual(s.keyed, [...ROUND, ...FULL], "once Qt has painted over the button, the whole screen");
    s.advance(500);
    assert.deepEqual(s.keyed, [...ROUND, ...FULL, ...FULL]);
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

// With a touch address the finger goes to the renderer as it moves, in the 800x480 picture:
// down, the newest position at most every 40 ms while it moves, up.
{
    const s = playing();
    const body = request => JSON.parse(request.body);
    s.press(400.4, 240.6);
    const [down] = s.touches();
    assert.equal(down.method, "POST");
    assert.equal(down.headers["X-C300X-Touch-URL"], TOUCH);
    assert.equal(down.headers["X-C300X-UI"], "1");
    const view = s.livecam()[0].headers["X-C300X-Touch-View"];
    assert.match(view, /^[a-f0-9]{32}$/);
    assert.equal(s.livecam()[1].headers["X-C300X-Touch-View"], view);
    assert.equal(down.headers["X-C300X-Gesture"], view + "/1");
    assert.equal(down.headers["Content-Type"], "application/json");
    assert.deepEqual(body(down), {type: "down", x: 400, y: 241});
    down.answer(200, {});
    s.drag(405, 245);
    s.drag(410, 250);
    assert.equal(s.touches().length, 1, "a move waits for the timer");
    s.advance(40);
    assert.deepEqual(body(s.touches()[1]), {type: "move", x: 410, y: 250});
    s.touches()[1].answer(204, {});
    s.drag(420, 260);
    s.advance(39);
    assert.equal(s.touches().length, 2);
    s.advance(1);
    assert.deepEqual(body(s.touches()[2]), {type: "move", x: 420, y: 260});
    s.touches()[2].answer(500, {});
    s.advance(400);
    assert.equal(s.touches().length, 3, "a finger that rests sends nothing");
    s.lift(-3, 900);
    assert.deepEqual(body(s.touches()[3]), {type: "up", x: 0, y: 479});
    s.touches()[3].answer(200, {});
    s.drag(500, 100);
    s.advance(400);
    assert.equal(s.touches().length, 4, "nothing after the release");
    assert.deepEqual(s.livecam().map(request => request.url.split("/").pop()).filter(name => name !== "keepalive"), ["start"],
        "a touch does nothing to the stream");
    assert.equal(s.view.shown, true);
}

// A scroll: the finger moves every 5 ms for a second; moves go out no closer than 40 ms apart.
{
    const s = playing();
    s.press(100, 400);
    for (let step = 1; step <= 200; step++) {
        s.drag(100, 400 - step);
        s.advance(5);
        s.touches().filter(request => request.readyState !== 4).forEach(request => request.answer(204, {}));
    }
    s.lift(100, 200);
    const sent = s.touches();
    const moves = sent.filter(request => JSON.parse(request.body).type === "move");
    assert.deepEqual(sent.map(request => JSON.parse(request.body).type), ["down", ...moves.map(() => "move"), "up"]);
    assert.ok(moves.length >= 24 && moves.length <= 25, String(moves.length));
    for (let i = 1; i < moves.length; i++) assert.ok(moves[i].at - moves[i - 1].at >= 40, String(moves[i].at - moves[i - 1].at));
    assert.ok(moves.every((request, i) => i === 0 || JSON.parse(request.body).y < JSON.parse(moves[i - 1].body).y));
    assert.deepEqual(JSON.parse(sent[sent.length - 1].body), {type: "up", x: 100, y: 200});
}

// A delayed down must not turn a swipe into a tap, even if a second finger is already queued.
{
    const s = playing();
    s.press(10, 20);
    s.drag(30, 40);
    s.advance(40);
    s.drag(50, 60);
    s.lift(51, 61);
    s.press(90, 80);
    s.drag(70, 60);
    s.advance(40);
    s.lift(69, 59);
    const view = s.livecam()[0].headers["X-C300X-Touch-View"];
    for (const [i, [finger, type, x, y]] of [
        [1, "down", 10, 20], [1, "move", 50, 60], [1, "up", 51, 61],
        [2, "down", 90, 80], [2, "move", 70, 60], [2, "up", 69, 59],
    ].entries()) {
        assert.equal(s.touches().length, i + 1);
        const request = s.touches()[i];
        assert.equal(request.headers["X-C300X-Gesture"], view + "/" + finger);
        assert.deepEqual(JSON.parse(request.body), {type, x, y}, "each finger keeps its last actual move before up");
        request.answer(204, {});
    }
    assert.equal(s.touches().length, 6);
}

// Backpressure may discard whole unsent gestures, never the release of a finger already on the wire.
for (const pending of ["down", "move"]) {
    const s = playing();
    s.press(11, 12);
    if (pending === "move") {
        s.touches()[0].answer(204, {});
        s.drag(21, 22);
        s.advance(40);
    }
    s.lift(23, 24);
    const count = 32;
    for (let n = 2; n <= count; n++) {
        s.press(n, 30);
        s.drag(n, 40);
        if (n === count) s.cancel(); else s.lift(n, 42);
        assert.ok(s.Api.dashboardTouchQueue.length <= s.Api.DASHBOARD_TOUCH_QUEUE);
    }
    for (let i = s.touches().length - 1; i < s.touches().length; i++) s.touches()[i].answer(204, {});
    const byFinger = new Map(), view = s.livecam()[0].headers["X-C300X-Touch-View"];
    for (const request of s.touches()) {
        const [owner, finger] = request.headers["X-C300X-Gesture"].split("/");
        assert.equal(owner, view);
        const n = Number(finger);
        if (!byFinger.has(n)) byFinger.set(n, []);
        byFinger.get(n).push(JSON.parse(request.body));
    }
    assert.deepEqual(byFinger.get(1).at(-1), {type: "up", x: 23, y: 24}, "keep the started finger's release");
    const kept = [...byFinger.keys()].slice(1);
    assert.ok(kept.length > 1 && kept.length < count - 1);
    assert.deepEqual(kept, Array.from({length: kept.length}, (_, i) => count - kept.length + 1 + i));
    for (const n of kept) {
        assert.deepEqual(byFinger.get(n), [
            {type: "down", x: n, y: 30}, {type: "move", x: n, y: 40}, {type: "up", x: n, y: n === count ? 40 : 42},
        ]);
    }
}

// A stray second press cannot replace the first finger or its last physical position on cancel.
{
    const s = playing();
    s.press(10, 20);
    s.drag(30, 40);
    s.press(80, 90);
    s.cancel();
    for (let i = 0; i < s.touches().length; i++) s.touches()[i].answer(204, {});
    assert.deepEqual(s.touches().map(r => JSON.parse(r.body)), [
        {type: "down", x: 10, y: 20}, {type: "move", x: 30, y: 40}, {type: "up", x: 30, y: 40},
    ]);
    assert.equal(new Set(s.touches().map(r => r.headers["X-C300X-Gesture"])).size, 1);
}

// A slow renderer: one request at a time, the newest position only, the release after the move
// that waits; one that never answers is given up after two seconds.
{
    const s = playing();
    s.press(100, 400);
    let open = 0;
    for (let step = 1; step <= 200; step++) {
        s.drag(100, 400 - step);
        s.advance(5);
        const waiting = s.touches().filter(request => request.readyState !== 4);
        assert.ok(waiting.length <= 1, "one request at a time");
        if (waiting.length && s.now() - waiting[0].at >= 300) waiting[0].answer(204, {});
        open = waiting.length;
    }
    assert.equal(open, 1);
    s.lift(100, 150);
    const before = s.touches().length;
    s.touches()[before - 1].answer(204, {});
    const lastMove = s.touches().at(-1);
    assert.equal(s.touches().length, before + 1);
    assert.deepEqual(JSON.parse(lastMove.body), {type: "move", x: 100, y: 200});
    lastMove.answer(204, {});
    const sent = s.touches();
    assert.equal(sent.length, before + 2, "the last move precedes the release");
    assert.deepEqual(JSON.parse(sent[sent.length - 1].body), {type: "up", x: 100, y: 150});
    const moves = sent.filter(request => JSON.parse(request.body).type === "move");
    assert.ok(moves.length >= 3 && moves.length <= 4, String(moves.length));
    for (const request of moves) {
        const y = JSON.parse(request.body).y;
        assert.ok(y <= 400 - Math.floor((request.at - sent[0].at) / 5) + 8, "the newest position when it went out");
    }
    sent[sent.length - 1].answer(204, {});
    s.press(10, 10);
    const stuck = s.touches()[s.touches().length - 1];
    assert.deepEqual(JSON.parse(stuck.body), {type: "down", x: 10, y: 10});
    s.drag(20, 20);
    s.advance(1999);
    assert.equal(s.touches().length, sent.length + 1);
    s.advance(41);
    assert.equal(stuck.aborted, true);
    assert.deepEqual(JSON.parse(s.touches()[s.touches().length - 1].body), {type: "move", x: 20, y: 20});
    const count = s.touches().length;
    stuck.onreadystatechange();
    assert.equal(s.touches().length, count, "the given-up request sends nothing more");
}

// The original connection stays available for an acknowledged, unmoving finger only.
{
    const s = playing();
    const advance = ms => {
        for (let n = 0; n < ms; n += 40) {
            s.advance(40);
            s.livecam().filter(r => r.readyState !== 4).forEach(r => r.answer(200, s.status("playing")));
        }
    };
    advance(6000);
    assert.equal(s.touches().length, 0, "idle playback produces no touch traffic");
    s.press(16, 24);
    advance(3200);
    const [down] = s.touches();
    assert.equal(s.touches().length, 1, "no hold before down is acknowledged");
    down.answer(204, {});
    for (let i = 0; i < 3; i++) {
        advance(3000);
        const hold = s.touches()[i + 1];
        assert.ok(hold, "a stationary finger keeps the same renderer connection available");
        assert.deepEqual(JSON.parse(hold.body), {type: "hold"});
        assert.equal(hold.headers["X-C300X-Gesture"], down.headers["X-C300X-Gesture"]);
        assert.equal(hold.headers["X-C300X-Touch-URL"], TOUCH);
        if (i === 2) s.cancel();
        hold.answer(204, {});
    }
    const up = s.touches().at(-1);
    assert.deepEqual(JSON.parse(up.body), {type: "up", x: 16, y: 24});
    assert.equal(up.headers["X-C300X-Gesture"], down.headers["X-C300X-Gesture"]);
    up.answer(204, {});
    advance(6000);
    assert.equal(s.touches().length, 5, "no further traffic after cancel");
}

// Without a touch address a gesture does nothing.
{
    const s = playing([POOL, HALL]);
    s.advance(100);
    const before = s.sent.length;
    s.touchScreen(400, 240, 400, 240, 100);
    s.press(400, 10);
    s.drag(400, 300);
    s.advance(200);
    s.lift(400, 300);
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
    s.press(400, 240);
    s.drag(300, 200);
    s.advance(200);
    s.lift(300, 200);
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

// The page's round back button: shown when the page opens and after every touch on the stream, hidden
// 3 s after the last one. The vendor's back button stays under the stream. A press on the round one is
// back, as on any page: the stream stops once, nothing is keyed after it, and the renderer gets nothing.
{
    assert.match(qml, /\n    backButton\.z: liveView\.shown \? 21 : 0\n/, "the vendor's button stays below the stream (z 2)");
    assert.match(backBlock, /\n            radius: 22\n/);
    assert.match(backBlock, /\n            visible: streamView\.backShown\n/);
    assert.ok(source.indexOf("id: streamBackButton") > source.indexOf("        MouseArea {"), "above the stream's mouse area");
    const s = playing();
    // The agent confirms every keepalive.
    const run = ms => {
        for (let step = 0; step < ms; step++) {
            s.advance(1);
            s.livecam().filter(request => request.readyState !== 4).forEach(request => request.answer(200, s.status("playing")));
        }
    };
    run(2100);
    assert.equal(s.view.backShown, true);
    s.press(400, 300);
    s.touches()[0].answer(204, {});
    s.lift(400, 300);
    assert.deepEqual(s.touches().map(request => JSON.parse(request.body).type), ["down", "up"], "a touch elsewhere still goes on");
    run(2999);
    assert.equal(s.view.backShown, true, "each touch starts the 3 s again");
    run(1);
    assert.equal(s.view.backShown, false);
    run(100);
    assert.deepEqual(s.keyed.slice(-1), FULL);
    s.press(30, 450);
    assert.equal(s.view.backShown, true, "a touch where it was brings it back");
    assert.deepEqual(JSON.parse(s.touches()[s.touches().length - 1].body), {type: "down", x: 30, y: 450}, "and goes to the renderer");
    s.touches()[s.touches().length - 1].answer(204, {});
    s.lift(30, 450);
    s.touches()[s.touches().length - 1].answer(204, {});
    run(3000);
    assert.deepEqual(s.keyed.slice(-ROUND.length), ROUND, "the next key leaves the button out");
    s.press(400, 300);
    s.touches()[s.touches().length - 1].answer(204, {});
    s.lift(400, 300);
    s.touches()[s.touches().length - 1].answer(204, {});
    s.touches()[s.touches().length - 1].answer(204, {});
    const sent = s.touches().length;
    const left = [];
    const back = vm.createContext({liveView: s.page.liveView, notificationsOpen: false, selectedItem: null, morePagesOpen: false,
        homePage: "home", tabView: {activateTab(tab) { left.push(tab); s.set(s.page, {visible: false}); s.set(s.page, {pageActive: false}); }}});
    vm.runInContext("backClicked = function() {" + qml.match(/onBackClicked: \{([\s\S]*?)\n    \}/)[1] + "}", back);
    s.page.backClicked = back.backClicked;
    s.backButton(100);
    assert.deepEqual(JSON.parse(s.touches()[sent].body), {type: "back"}, "a press asks the renderer to go back first");
    s.touches()[sent].answer(200, {ok: true, back: false});
    assert.deepEqual(left, ["home"], "nothing to go back to: back goes to the station's home page");
    assert.equal(s.view.shown, false);
    assert.equal(s.stops(), 1);
    const keys = s.keyed.length;
    s.advance(60000);
    assert.equal(s.keyed.length, keys, "no key after the page was left");
    assert.equal(s.touches().length, sent + 1);
}

// The native view stop owns the release. A late move or finger lift is not new page input.
for (const [name, end] of [
    ["hidden", s => s.set(s.page, {visible: false})],
    ["aboutToHide", s => s.set(s.page, {pageActive: false})],
    ["alert", s => s.set(s.page.liveView, {alertShown: true})],
    ["preempted", s => s.livecam()[2].answer(200, s.status("idle", "preempted"))],
]) {
    const s = playing();
    s.advance(100);
    s.press(100, 300);
    s.touches()[0].answer(204, {});
    s.drag(100, 250);
    s.advance(40);
    s.touches()[1].answer(204, {});
    s.drag(100, 240);
    end(s);
    assert.equal(s.view.shown, false, name);
    const types = () => s.touches().map(request => JSON.parse(request.body).type);
    assert.deepEqual(types(), ["down", "move"], name);
    s.drag(100, 200);
    s.advance(400);
    s.lift(100, 200);
    s.advance(400);
    assert.deepEqual(types(), ["down", "move"], name + ": no second release");
}

// Changing the touch address does not move a finger. Queued work and a late
// acknowledgment from the old view cannot advance the new view's queue.
{
    const s = playing();
    s.press(10, 20);
    s.view.touch = "https://192.0.2.31:8566/touch";
    s.touches()[0].answer(204, {});
    s.lift(10, 20);
    const old = s.touches()[1];
    assert.equal(old.headers["X-C300X-Touch-URL"], TOUCH);
    const first = s.livecam()[0].headers["X-C300X-Touch-View"];
    assert.equal(old.headers["X-C300X-Gesture"], first + "/1");
    s.press(30, 40);
    s.lift(30, 40);
    s.set(s.page, {pageActive: false});
    s.set(s.page, {pageActive: true});
    assert.equal(s.livecam().at(-2).headers["X-C300X-Touch-View"], first);
    const second = s.livecam().at(-1).headers["X-C300X-Touch-View"];
    assert.notEqual(first, second);
    s.livecam().at(-1).answer(200, s.status("starting"));
    s.advance(500);
    s.livecam().at(-1).answer(200, s.status("playing"));
    s.press(50, 60);
    s.lift(50, 60);
    old.answer(204, {});
    assert.equal(s.touches().length, 3);
    s.touches()[2].answer(204, {});
    assert.deepEqual(s.touches().slice(2).map(r => [r.headers["X-C300X-Gesture"], JSON.parse(r.body).type]),
        [[second + "/1", "down"], [second + "/1", "up"]]);
}

// A late hide/lift from a different QML page instance must not use the new owner's token.
{
    const s = playing();
    s.press(10, 20);
    s.touches()[0].answer(204, {});
    const other = {shown: true, reason: "", tick: {restart() {}, stop() {}}};
    s.Api.liveCameraStart(other, "ha_dashboard", true);
    s.Api.dashboardTouch(other, TOUCH, "down", 50, 60);
    const down = s.touches().at(-1);
    down.answer(204, {});
    s.lift(10, 20);
    s.view.leave();
    assert.equal(s.touches().at(-1), down);
    assert.equal(s.stops(), 0);
    s.Api.dashboardTouch(other, TOUCH, "up", 50, 60);
    assert.equal(s.touches().at(-1).headers["X-C300X-Gesture"], down.headers["X-C300X-Gesture"]);
}

// A sideways swipe is the renderer's, which switches between its own dashboards: it gets the whole
// touch, down, the moves and up, as for any other touch, and the station stays on the page with the
// stream playing. The same for a scroll, a tap, a hold and a slow drag.
for (const [name, x1, y1, x2, y2, ms] of [["right to left", 600, 240, 400, 250, 300], ["left to right", 200, 240, 400, 250, 300],
    ["long", 780, 240, 20, 240, 200], ["scroll", 400, 400, 460, 100, 400], ["tap", 400, 240, 402, 241, 80],
    ["hold", 400, 240, 400, 240, 900], ["slow", 600, 240, 300, 240, 1200]]) {
    const s = playing();
    s.advance(100);
    const answer = () => s.touches().filter(request => request.readyState !== 4).forEach(request => request.answer(204, {}));
    s.press(x1, y1);
    answer();
    const steps = 4;
    for (let step = 1; step <= steps; step++) {
        s.drag(x1 + (x2 - x1) * step / steps, y1 + (y2 - y1) * step / steps);
        s.advance(ms / steps);
        answer();
    }
    s.lift(x2, y2);
    answer();
    s.update();
    const bodies = s.touches().map(request => JSON.parse(request.body));
    assert.deepEqual(bodies[0], {type: "down", x: x1, y: y1}, name);
    assert.deepEqual(bodies[bodies.length - 1], {type: "up", x: x2, y: y2}, name);
    assert.deepEqual(bodies.map(body => body.type), ["down", ...bodies.slice(1, -1).map(() => "move"), "up"], name);
    if (ms >= 160 && (x1 !== x2 || y1 !== y2)) assert.ok(bodies.length >= 4, name + ": the moves on the way");
    assert.equal(s.page.currentPageIndex, 0, name + ": the station's page stays");
    assert.equal(s.view.camera, GARDEN.stream.camera, name);
    assert.equal(s.view.shown, true, name);
    assert.equal(s.stops(), 0, name);
    s.advance(60000);
    assert.equal(s.touches().length, bodies.length, name + ": nothing more to the renderer");
}

// The station's page arrows are not behind any touch on the stream: no swipe of its own.
{
    assert.doesNotMatch(source, /dashboardNextPage|dashboardPreviousPage|Swipe/);
    assert.equal(station().Api.dashboardSwipeStart, undefined);
    assert.equal(station().Api.dashboardSwipeEnd, undefined);
    assert.match(mouseArea, /\n            onReleased: streamView\.release\(mouse\.x, mouse\.y\)\n/);
}

// The whole screen, no screen hold, no cache.
{
    assert.match(source, /\n        anchors\.fill: parent\n        z: 2\n/);
    assert.match(source, /\n        visible: camera !== "" && scroll\.parent\.visible\n/);
    assert.equal((source.match(/cache: false/g) || []).length, 2);
    assert.doesNotMatch(source, /hold\b|ForcedNormal|screenState|Timer \{\n\s+id: streamNavigation/);
}

// The key is cut round the button: every pixel the circle touches is left for Qt, every other pixel
// keyed exactly once, the corners of the button's square included, with whole pixel rectangles.
{
    const {Api} = station();
    for (const [x, y, size, width, height] of [[CIRCLE.x, CIRCLE.y, CIRCLE.width, 800, 480], [100, 50, 31, 800, 480],
        [0, 0, 44, 800, 480], [770, 450, 44, 800, 480], [10, 10, 1, 40, 30]]) {
        const keys = Api.dashboardRoundKeys(x, y, size, size, width, height);
        assert.ok(keys.length <= 2 * size + 2, x + ": " + keys.length + " keys");
        const count = new Uint8Array(width * height);
        for (const [left, top, wide, high] of keys) {
            for (const value of [left, top, wide, high]) assert.ok(Number.isInteger(value), JSON.stringify(keys));
            assert.ok(left >= 0 && top >= 0 && wide > 0 && high > 0 && left + wide <= width && top + high <= height, JSON.stringify([left, top, wide, high]));
            for (let row = top; row < top + high; row++) for (let column = left; column < left + wide; column++) count[row * width + column]++;
        }
        const r = size / 2, cx = x + r, cy = y + r;
        for (let row = 0; row < height; row++) {
            for (let column = 0; column < width; column++) {
                const dx = Math.max(0, column - cx, cx - column - 1), dy = Math.max(0, row - cy, cy - row - 1);
                const touched = dx * dx + dy * dy < r * r;
                assert.equal(count[row * width + column], touched ? 0 : 1, [x, y, size, column, row].join(","));
            }
        }
    }
    const corner = (column, row) => ROUND.some(([left, top, wide, high]) => column >= left && column < left + wide && row >= top && row < top + high);
    for (const [column, row] of [[CIRCLE.x, CIRCLE.y], [CIRCLE.x + 43, CIRCLE.y], [CIRCLE.x, CIRCLE.y + 43], [CIRCLE.x + 43, CIRCLE.y + 43],
        [CIRCLE.x + 5, CIRCLE.y + 3]]) assert.ok(corner(column, row), "the square's corner shows the video: " + column + "," + row);
    for (const [column, row] of [[CIRCLE.x + 22, CIRCLE.y], [CIRCLE.x, CIRCLE.y + 22], [CIRCLE.x + 22, CIRCLE.y + 22]])
        assert.ok(!corner(column, row), "the circle itself stays: " + column + "," + row);
}

// The vendor's back button over the live camera view keeps the square key.
{
    const s = station();
    s.page.revealAround(s.page.backButton = {x: 10, y: 20, width: 30, height: 40});
    assert.deepEqual(s.keyed, [[0, 0, 800, 17], [0, 17, 7, 46], [43, 17, 757, 46], [0, 63, 800, 417]]);
    assert.match(qml, /\n            page\.revealAround\(page\.backButton\)\n/);
    assert.equal((qml.match(/revealAround\(/g) || []).length, 2);
    assert.equal((qml.match(/revealRound\(streamBackButton\)/g) || []).length, 1);
}

// One plain fill: a press repaints nothing outside the circle, so the cut corners stay cut.
{
    assert.match(backBlock, /\n            color: "#[0-9a-f]{6}"\n/);
    assert.match(backBlock, /\n            border\.color: "#[0-9a-f]{6}"\n/);
    assert.doesNotMatch(backBlock.slice(0, backBlock.indexOf("Image {")), /pressed/);
}

// A touch that brings the button back cuts the corners as soon as Qt has painted it, not only at the
// next keepalive.
{
    const s = playing();
    const keepalive = () => s.livecam().filter(request => request.readyState !== 4).forEach(request => request.answer(200, s.status("playing")));
    for (let i = 0; i < 4000; i += 50) { s.advance(50); keepalive(); }
    assert.equal(s.view.backShown, false);
    s.press(400, 300);
    s.touches()[0].answer(204, {});
    s.lift(400, 300);
    s.touches()[1].answer(204, {});
    const before = s.keyed.length;
    s.advance(99);
    assert.equal(s.keyed.length, before);
    s.advance(1);
    assert.deepEqual(s.keyed.slice(before), ROUND);
}

// A short press on the round button is one page back in the renderer: the agent's answer says whether
// it went back. Back: the station stays on the page and the button stays its 3 s again. Nothing to go
// back to, any other answer, no answer within 2 s, an agent that cannot be reached or a page without a
// touch address: the station leaves the page, so the button always gets out.
for (const [name, answer, stays] of [
    ["went back", r => r.answer(200, {ok: true, back: true}), true],
    ["nothing to go back to", r => r.answer(200, {ok: true, back: false}), false],
    ["refused", r => r.answer(409, {ok: false, error: "busy"}), false],
    ["not ok", r => r.answer(200, {ok: false, back: true}), false],
    ["no body", r => { r.status = 200; r.responseText = "nope"; r.readyState = 4; r.onreadystatechange(); }, false],
    ["unreachable", r => r.answer(0, null), false],
    ["silent", () => {}, false],
]) {
    const s = playing();
    s.advance(100);
    s.advance(2000);
    const keepalive = () => s.livecam().filter(request => request.readyState !== 4).forEach(request => request.answer(200, s.status("playing")));
    keepalive();
    assert.equal(s.view.backShown, true, name);
    const view = s.livecam()[0].headers["X-C300X-Touch-View"];
    s.backButton(100);
    const [request] = s.touches();
    assert.equal(s.touches().length, 1, name);
    assert.equal(request.method, "POST");
    assert.equal(request.headers["X-C300X-UI"], "1");
    assert.equal(request.headers["X-C300X-Touch-URL"], TOUCH);
    assert.equal(request.headers["X-C300X-Gesture"], view + "/1", name + ": a gesture of its own");
    assert.equal(request.headers["Content-Type"], "application/json");
    assert.deepEqual(JSON.parse(request.body), {type: "back"});
    assert.deepEqual(s.left, [], name + ": not before the answer");
    s.backButton(100);
    assert.equal(s.touches().length, 1, name + ": a second press while waiting sends nothing more");
    answer(request);
    if (name === "silent") {
        s.advance(1899);
        assert.deepEqual(s.left, [], "waits up to 2 s");
        s.advance(1);
        assert.equal(request.aborted, true);
    }
    assert.equal(s.left.length, stays ? 0 : 1, name);
    assert.equal(s.view.shown, stays, name);
    assert.equal(s.stops(), stays ? 0 : 1, name);
    if (stays) {
        s.advance(2999);
        keepalive();
        assert.equal(s.view.backShown, true, "the button's 3 s start again");
        s.advance(1);
        assert.equal(s.view.backShown, false);
        s.press(400, 300);
        assert.equal(s.touches()[1].headers["X-C300X-Gesture"], view + "/2", "touches go on after it");
        s.lift(400, 300);
    }
    s.advance(10000);
    assert.equal(s.left.length, stays ? 0 : 1, name + ": left once");
}

// Back shares the gesture relay. Even a second tap cannot overtake the release.
for (const leave of [false, true]) {
    const s = playing();
    s.press(200, 200);
    s.touches()[0].answer(204, {});
    s.lift(200, 200);
    const up = s.touches()[1];
    s.backButton(100);
    s.backButton(100);
    assert.equal(s.touches().length, 2);
    if (leave) s.set(s.page, {pageActive: false});
    up.answer(204, {});
    assert.equal(s.touches().length, leave ? 2 : 3);
    if (!leave) {
        const back = s.touches()[2];
        assert.deepEqual(JSON.parse(back.body), {type: "back"});
        back.answer(200, {ok: true, back: true});
        assert.equal(s.view.shown, true);
    }
}

// A back waiting behind a release the renderer never answers leaves after 2 s, like an open back.
{
    const s = playing();
    s.press(200, 200);
    s.touches()[0].answer(204, {});
    s.lift(200, 200);
    s.backButton(100);
    assert.equal(s.touches().length, 2);
    s.advance(2000);
    assert.equal(s.left.length, 1, "the waiting back leaves the page");
    assert.equal(s.touches().length, 2, "nothing is sent after it");
}

// Without a touch address, or before the stream plays, the press leaves at once.
for (const [name, make] of [["view only", () => playing([POOL, HALL])], ["starting", () => shown()]]) {
    const s = make();
    s.backButton(100);
    assert.equal(s.touches().length, 0, name);
    assert.equal(s.left.length, 1, name);
    assert.equal(s.view.shown, false, name);
}

// A long press (800 ms, still held) leaves the page at once, without asking the renderer, and its
// release does nothing more; a long press while a back is open leaves too, and the late answer is
// ignored.
{
    const s = playing();
    s.backButton(900);
    assert.equal(s.touches().length, 0);
    assert.equal(s.left.length, 1);
    assert.equal(s.view.shown, false);
    s.advance(10000);
    assert.equal(s.left.length, 1);
    const late = playing();
    late.backButton(100);
    const [request] = late.touches();
    late.backButton(850);
    assert.equal(late.left.length, 1);
    assert.equal(request.aborted, true, "the open back is dropped with the page");
    request.answer(200, {ok: true, back: false});
    late.advance(10000);
    assert.equal(late.left.length, 1, "the late answer is not a second back");
    assert.match(backBlock, /\n                onPressedChanged: if \(pressed\) held = false\n/, "the next press is a short one again");
}

// A late answer after the page was left, or for an older view, does nothing.
for (const [name, change] of [
    ["left", s => s.set(s.page, {pageActive: false})],
    ["another view", s => { s.set(s.page, {pageActive: false}); s.set(s.page, {pageActive: true}); }],
]) {
    const s = playing();
    s.backButton(100);
    const [request] = s.touches();
    change(s);
    const shownNow = s.view.shown;
    request.answer(200, {ok: true, back: false});
    s.advance(3000);
    assert.deepEqual(s.left, [], name);
    assert.equal(s.view.shown, shownNow, name);
}

console.log("HA dashboard page: ok");
