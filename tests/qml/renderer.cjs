// Execute the page's actual handlers with the shared Qt Quick JS library.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "../../device_qml");
const qml = fs.readFileSync(path.join(root, "C300XRenderer.qml"), "utf8");
const js = fs.readFileSync(path.join(root, "js/c300x_ha.js"), "utf8").replace(/^\.pragma library\s*/, "");
const stream = {camera: "ha_dashboard.0123456789abcdef", still: "http://192.0.2.1/still", touch: "https://192.0.2.1:8566/touch"};
const timer = () => ({restart() { this.running = true; }, stop() { this.running = false; }});

function launch(alarm, source = stream) {
    const sent = [], keys = [];
    class Request {
        constructor() { this.headers = {}; }
        open(method, url) { this.method = method; this.path = new URL(url).pathname; }
        setRequestHeader(key, value) { this.headers[key] = value; }
        send(body) { this.body = body && JSON.parse(body); sent.push(this); }
        abort() { this.aborted = true; this.answer(0); }
        answer(status, data) {
            this.readyState = 4;
            this.status = status;
            this.responseText = JSON.stringify(data);
            this.onreadystatechange();
        }
    }
    const Api = vm.createContext({XMLHttpRequest: Request});
    vm.runInContext(js, Api);
    const prefs = {load() {}, rendererAlarm: alarm};
    const page = vm.createContext({Api, c300xDisplayPreferences: prefs, pageActive: false, visible: true,
        runtimeGeneration: 0, dashboardPages: [], launchAlarm: false, width: 800, height: 480,
        global: {clearScreenForVde(...args) { keys.push(args); }}, ScreenState: {ScreenOff: 0}});
    page.page = page;
    page.backClicked = () => { page.left = true; page.hidden(); };
    vm.runInContext(qml.match(/^    function [\s\S]*?^    }/gm).join("\n"), page);
    const view = vm.createContext({Api, page, global: page.global, shown: false, navigating: false,
        tick: timer(), streamBackWait: timer(), streamRound: timer(), streamBack: timer(),
        backShown: false, touching: false, waiting: false, touchView: "", reason: "",
        streamBackButton: {x: 12, y: 424, width: 44, height: 44}, stillB: {}, stillA: {}, front: 0});
    view.streamView = page.streamView = view;
    view.backWait = view.streamBackWait;
    vm.runInContext(qml.match(/^        function [\s\S]*?^        }/gm).join("\n"), view);
    const changed = name => vm.runInContext(qml.match(new RegExp("on" + name + "Changed: (.+)"))[1], view);
    let playing = false;
    Object.defineProperty(view, "playing", {get() { return playing; }, set(value) {
        if (playing !== value) { playing = value; changed("Playing"); }
    }});
    const requests = path => sent.filter(r => r.path === path);
    const touches = () => requests("/ui/dashboard-touch");
    const starts = () => requests("/ui/livecam/start");
    const stops = () => requests("/ui/livecam/stop");
    page.aboutToShow();
    assert.equal(prefs.rendererAlarm, false);
    requests("/ui/events/status")[0].answer(200, {revision: 1});
    requests("/homeassistant")[0].answer(200, {revision: "one", preventReturnToHomepage: true,
        data: {pages: [{stream: source}]}});
    function update() {
        Object.assign(view, {dashboardPages: page.dashboardPages, pageActive: page.pageActive});
        for (const key of ["camera", "touch", "still", "wanted"]) {
            view[key] = vm.runInContext(qml.match(new RegExp("property \\w+ " + key + ": (.+)"))[1], view);
        }
        changed("Wanted");
    }
    update();
    assert.equal(starts().length, 1);
    assert.equal(touches().length, 0);
    starts()[0].answer(200, {ok: true, state: "starting"});
    assert.equal(touches().length, 0);
    Api.liveCameraTick(view);
    requests("/ui/livecam/keepalive")[0].answer(200, {ok: true, state: "playing"});
    return {view, page, keys, touches, starts, stops, update, Api, requests, id: starts()[0].headers["X-C300X-Touch-View"]};
}

{
    const {view, page, keys, touches, starts, stops, id} = launch(true);
    assert.equal(view.stillA.source, "");
    assert.equal(view.stillB.source, "");
    const alarm = touches()[0];
    assert.equal(alarm.method, "POST");
    assert.deepEqual(alarm.body, {type: "alarm"});
    assert.equal(alarm.headers["X-C300X-Touch-URL"], stream.touch);
    assert.equal(alarm.headers["X-C300X-Gesture"], id + "/1");
    assert.equal(alarm.headers["X-C300X-UI"], "1");
    view.reveal();
    view.press(5, 6);
    assert.equal(keys.length, 0);
    assert.equal(touches().length, 1);
    alarm.answer(204);
    assert.ok(keys.length);
    assert.equal(starts().length, 1);
    view.press(5, 6);
    assert.equal(touches()[1].headers["X-C300X-Gesture"], id + "/2");
    view.drag(42, 43);
    view.release(45, 46);
    for (let n = 1; n <= 3; n++) touches()[n].answer(204);
    assert.deepEqual(touches().map(r => r.body.type), ["alarm", "down", "move", "up"]);
    view.back();
    touches()[4].answer(200, {ok: true, back: true});
    assert.ok(!page.left);
    view.back();
    touches()[5].answer(200, {ok: true, back: false});
    assert.ok(page.left);
    assert.equal(stops()[0].headers["X-C300X-Touch-View"], id);
}

for (const outcome of [409, 502, 200, "timeout", "hide", "unpaired"]) {
    const {view, page, keys, touches, stops, Api} = launch(true, outcome === "unpaired" ? {...stream, touch: ""} : stream);
    const request = touches()[0];
    if (outcome === "hide") page.hidden();
    else if (outcome === "timeout") Api.dashboardBackWaited(view);
    else if (request) request.answer(outcome, {ok: true, back: true});
    if (request) request.answer(204);
    assert.equal(stops().length, 1, outcome);
    assert.equal(keys.length, 0);
    assert.equal(view.playing, false);
    if (outcome !== "hide") assert.equal(view.reason, "action_error");
}

{
    const {view, page, touches, starts, stops, update} = launch(false);
    assert.equal(view.stillB.source, stream.still);
    assert.equal(touches().length, 0);
    page.alertShown = true;
    update();
    assert.equal(stops().length, 1);
    page.alertShown = false;
    update();
    assert.equal(starts().length, 2);
    assert.equal(page.handleScreenOff(), true);
    page.hidden();
    assert.equal(stops().length, 2);
    assert.equal(page.pageActive, false);
}

{
    const {page, starts, update, requests} = launch(false);
    const signal = qml.match(/Connections\s*\{\s*target: global\.screenState\s+onStateChangedInt: (.+)/);
    assert.ok(signal, "renderer listens for screen wake");
    function screen(state) {
        page.new_state = state;
        vm.runInContext(signal[1], page);
    }
    assert.equal(page.handleScreenOff(), true);
    update();
    screen(0);
    page.visible = false;
    screen(1);
    assert.equal(page.pageActive, false);
    page.visible = true;
    screen(1);
    screen(1);
    assert.equal(requests("/ui/events/status").length, 2);
    requests("/ui/events/status")[1].answer(200, {revision: 2});
    requests("/homeassistant")[1].answer(200, {revision: "two", data: {pages: [{stream}]}});
    update();
    assert.equal(starts().length, 2);
}
