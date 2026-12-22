const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const root = path.resolve(__dirname, "../..");
const jsRoot = process.env.C300X_DEVICE_JS_ROOT || path.join(root, "device_qml/js");

function library(name) {
    const context = vm.createContext({Date, JSON, Math, XMLHttpRequest() {}});
    vm.runInContext(fs.readFileSync(path.join(jsRoot, name), "utf8")
        .replace(/^\.pragma library\s*/, ""), context);
    return context;
}
const Api = library("c300x_ha.js");
const I18n = library("c300x_i18n.js");
const qml = fs.readFileSync(path.join(root, "device_qml/Alarm.qml"), "utf8");
const methods = [...qml.matchAll(/^    function [\s\S]*?^    }/gm)]
    .map(match => match[0]).join("\n");

function page() {
    const noop = () => {};
    const context = vm.createContext({
        Api, I18n, Date, Math, uiLanguage: "en", pinCode: "", pinRequested: false,
        feedbackColorsEnabled: true, c300xDisplayPreferences: {load() {}},
        alarmOnline: true, alarmConfigured: true, alarmRawState: "disarmed",
        alarmCommands: ["arm_home", "arm_away", "disarm"], alarmCommandDetails: [],
        alarmOpenSensors: [], alarmOpenSensorCount: 0, alarmDelayRemaining: 0,
        selectedCommand: "arm_home", selectedCommandReady: true,
        selectedCommandBlockedBySensors: false, selectedCommandStatus: "",
        bypassOffered: false, bypassUnlisted: false, activeFeedbackCommand: "", commandFeedback: "",
        commandFeedbackColor: "", commandPending: false, commandInFlight: false, commandAwaitedState: "",
        runtimeGeneration: 0, statusGeneration: 0, lastStatusRefreshMs: 0,
        alarmPageItem: null, pageActive: true, watchFailed: false,
        preventReturnToHomepage: false, status: {}, alarmState: {}, activeSince: {},
        modeFeedbackTimer: {restart: noop}, delayedStatusRefresh: {restart: noop, stop: noop},
    });
    context.page = context;
    vm.runInContext(methods, context);
    return context;
}

let pending = [];
Api.getJson = (url, success, error) => pending.push({url, success, error});
// Both entry points are recorded: a shared read takes the same slot and is
// only folded with another request for the identical path.
Api.getJsonShared = Api.getJson;
function state(p, raw = "disarmed") {
    Api.status(p.status, p, p.alarmState, p.activeSince);
    pending.pop().success({alarm: {state: raw, commands: p.alarmCommandDetails},
        preventReturnToHomepage: false, alarm_page_entity: null});
}
const p = page();
p.alarmCommandDetails = [
    {command: "arm_home", code_required: false},
    {command: "arm_away", code_required: true},
    {command: "disarm", code_required: true},
];
assert.equal(p.keypadVisible(), false);
p.selectCommand("arm_away");
assert.equal(p.keypadVisible(), true);
assert.equal(pending.length, 0);
p.appendDigit("1");
state(p);
assert.equal(p.selectedCommand, "arm_away", "unchanged status preserves chosen PIN mode");
assert.equal(p.pinCode, "1");
p.submitPin();
const command = pending.shift();
assert.match(command.url, /command=arm_away&code=1$/);
assert.equal(p.pinCode, "");
assert.equal(p.commandPending, true);
state(p);
assert.equal(p.commandPending, true, "status cannot unlock an in-flight command");
p.selectCommand("arm_home");
assert.equal(pending.length, 0, "no duplicate or competing command");
command.success({ok: true, state: "arming"});
assert.equal(p.commandPending, true, "wait for confirmed status, not just ACK");
state(p);
assert.equal(p.commandPending, true, "an unchanged state is no confirmation of the command");
p.selectCommand("arm_home");
assert.equal(pending.length, 0, "no second command while the first one is not confirmed");
state(p, "arming");
assert.equal(p.commandPending, false);
assert.equal(p.keypadVisible(), false);
state(p, "pending");
assert.equal(p.selectedCommand, "disarm");
assert.equal(p.keypadVisible(), true);
p.appendDigit("2");
p.pausePage();
assert.equal(p.pinCode, "");
assert.equal(p.keypadVisible(), false);
assert.equal(p.pageActive, false);

const q = page();
q.alarmCommandDetails = p.alarmCommandDetails;
q.selectCommand("arm_home");
assert.equal(pending.length, 1, "no-code mode executes directly");
const late = pending.shift();
q.pausePage();
late.success({ok: true});
assert.equal(q.commandPending, false, "late command callback ignored after hide");
q.alarmOnline = true;
q.pageActive = true;
Api.status(q.status, q, q.alarmState, q.activeSince);
const stale = pending.shift();
state(q, "armed_away");
stale.success({alarm: {state: "disarmed", commands: q.alarmCommandDetails}});
assert.equal(q.alarmRawState, "armed_away", "out-of-order status ignored");
Api.status(q.status, q, q.alarmState, q.activeSince);
pending.shift().error("offline");
assert.equal(q.alarmOnline, false);
assert.equal(q.watchFailed, true, "status failure schedules recovery even with a healthy event watch");
assert.equal(q.alarmState.text, "Offline");
// The status line is the only one that used to print the raw transport string,
// so a translated interface showed English technical text. The sentence is now
// localised and the transport code is kept, because it names the cause exactly.
assert.equal(q.status.text, I18n.text("en", "status_error"));
assert.notEqual(q.status.text, "offline", "no raw transport string reaches the display");
assert.equal(q.status.color, "#ff6b6b");
Api.status(q.status, q, q.alarmState, q.activeSince);
pending.shift().error("API error: 503");
assert.equal(q.status.text, I18n.text("en", "status_error") + " (503)");
for (const lang of ["de", "fr", "it", "es"]) {
    assert.notEqual(I18n.text(lang, "status_error"), "status_error", lang);
    assert.notEqual(I18n.text(lang, "status_error"), I18n.text("en", "status_error"), lang);
}
q.selectCommand("arm_home");
assert.equal(pending.length, 0);
assert.equal(Api.alarmPageItem(null), null, "no implicit stair light action");
q.executeAlarmPageItem();
assert.equal(pending.length, 0);

q.alarmOnline = true;
q.alarmRawState = "disarmed";
q.alarmCommandDetails = p.alarmCommandDetails;
q.selectCommand("arm_away");
q.appendDigit("3");
q.alarmCommandDetails = [{command: "disarm", code_required: true}];
state(q);
assert.equal(q.pinCode, "", "changing available commands clears a partly entered PIN");
q.alarmPageItem = {domain: "c300x", entity_id: "switch.porch", kind: "switch"};
q.executeAlarmPageItem();
q.executeAlarmPageItem();
assert.equal(pending.length, 1, "quick action is also single-flight");
pending.shift().error("offline");
assert.equal(q.quickActionPending, false);

// An arm command during a delay may leave the state as it is. The next status
// frees the keypad then; it does not wait for a change that never comes.
const alarmModes = [
    {command: "arm_home", code_required: false},
    {command: "arm_away", code_required: true},
    {command: "disarm", code_required: true},
];
for (const delay of ["arming", "pending"]) {
    const d = page();
    d.alarmRawState = delay;
    d.alarmCommandDetails = alarmModes;
    d.selectCommand("arm_home");
    pending.shift().success({ok: true, state: delay});
    state(d, delay);
    assert.equal(d.commandPending, false, delay);
    d.selectCommand("disarm");
    d.appendDigit("4");
    assert.equal(d.pinCode, "4", delay);
}

{
    const d = page();
    d.alarmCommandDetails = alarmModes;
    state(d, "pending");
    d.appendDigit("1");
    d.appendDigit("2");
    state(d, "triggered");
    assert.equal(d.pinCode, "12");
    d.appendDigit("3");
    d.appendDigit("4");
    d.submitPin();
    assert.match(pending.shift().url, /command=disarm&code=1234/);
    assert.equal(d.pinCode, "");
}

// Digits typed for an arm mode never become the disarm code.
for (const alert of ["pending", "triggered"]) {
    const d = page();
    d.alarmRawState = alert;
    d.selectedCommand = "disarm";
    d.alarmCommandDetails = alarmModes;
    d.selectCommand("arm_away");
    d.appendDigit("9");
    state(d, alert);
    assert.equal(d.selectedCommand, "disarm", alert);
    assert.equal(d.pinCode, "", alert);
    d.appendDigit("5");
    state(d, alert);
    assert.equal(d.pinCode, "5", "a refresh keeps the digits of the disarm code");
}

// The status leaves out an open motion sensor the arm command stopped at: the
// offered bypass stays until the alarm state changes.
const openMotion = [{entity_id: "binary_sensor.hall", name: "Hall", state: "on"}];
const readyModes = () => [{command: "arm_home", ready: true}, {command: "disarm"}];
const refresh = (d, raw, commands) => {
    Api.status(d.status, d, d.alarmState, d.activeSince);
    pending.pop().success({alarm: {state: raw, commands}, alarm_page_entity: null});
};
const b = page();
b.alarmCommandDetails = readyModes();
b.selectCommand("arm_home");
pending.shift().success({ok: false, error: "not_ready_to_arm", ready: false,
    blocking_sensors: openMotion, blocking_sensor_count: 1});
assert.equal(b.bypassVisible(), true);
refresh(b, "disarmed", readyModes());
refresh(b, "disarmed", readyModes());
assert.equal(b.bypassVisible(), true, "a refresh keeps the offered bypass");
refresh(b, "armed_home", readyModes());
assert.equal(b.bypassVisible(), false);

// A sensor the status itself reports ends the offer once it is closed.
const c = page();
c.alarmCommandDetails = [{command: "arm_home", ready: false, blocking_sensors: openMotion}];
c.selectCommand("arm_home");
pending.shift().success({ok: false, error: "not_ready_to_arm", ready: false,
    blocking_sensors: openMotion, blocking_sensor_count: 1});
assert.equal(c.bypassVisible(), true);
refresh(c, "disarmed", readyModes());
assert.equal(c.bypassVisible(), false);

const events = library("c300x_ha.js");
let aborted = 0;
events.connections = [1, 2, 3].map(() => ({readyState: 1,
    onreadystatechange() { throw Error("cancelled callback ran"); },
    abort() { aborted++; this.onreadystatechange(); },
}));
events.stopDashboardRuntime();
assert.equal(aborted, 3);
assert.equal(events.connections.length, 0);

// The agent forwards each of these requests to Home Assistant and keeps one in
// flight, answering a second one with 503 display_command_pending. This
// library is the only producer, so the collision is removed by serialising
// here instead of reporting or retrying it.
function forwardLibrary() {
    const context = library("c300x_ha.js");
    const sent = [];
    context.XMLHttpRequest = function () {
        const xhr = this;
        sent.push(xhr);
        xhr.readyState = 1;
        xhr.status = 0;
        xhr.responseText = "";
        xhr.open = (method, url) => { xhr.url = url; };
        xhr.send = () => {};
        xhr.abort = () => { xhr.readyState = 4; xhr.onreadystatechange(); };
        xhr.finish = (status, body) => {
            xhr.readyState = 4;
            xhr.status = status;
            xhr.responseText = body;
            xhr.onreadystatechange();
        };
    };
    return [context, sent];
}

const [forward, sent] = forwardLibrary();
const seen = [];
forward.getJson("/ui/state", () => seen.push("state"), () => seen.push("state-error"));
forward.getJson("/homeassistant", () => seen.push("dashboard"), () => seen.push("dashboard-error"));
forward.getJson("/ui/alarm/command?command=disarm", () => seen.push("command"), null);
assert.equal(sent.length, 1, "only one request may hold the agent's display slot");
assert.match(sent[0].url, /\/ui\/state$/);
sent[0].finish(200, '{"ok":true}');
assert.equal(sent.length, 2, "the queued request starts once the slot is free");
assert.match(sent[1].url, /\/homeassistant$/);
sent[1].finish(200, '{"ok":true}');
assert.match(sent[2].url, /\/ui\/alarm\/command/);
sent[2].finish(200, '{"ok":true}');
assert.deepEqual(seen, ["state", "dashboard", "command"], "order is preserved");
assert.equal(forward.forwardActive, null);
assert.equal(forward.forwardQueue.length, 0);
assert.equal(forward.connections.length, 0, "no request is left registered");

// A failing request must hand the slot on, or the display would stop talking
// to the agent after the first error.
const [failing, failingSent] = forwardLibrary();
const errors = [];
failing.getJson("/ui/state", () => {}, error => errors.push(error));
failing.getJson("/homeassistant", () => errors.push("dashboard"), null);
failingSent[0].finish(503, "");
assert.deepEqual(errors, ["API error: 503"]);
assert.equal(failingSent.length, 2, "a refused request still releases the slot");
failingSent[1].finish(200, "{}");
assert.deepEqual(errors, ["API error: 503", "dashboard"]);

// Not even a throwing page callback may keep the slot, and it must not take
// the rest of the display down with it.
const [throwing, throwingSent] = forwardLibrary();
let ran = false;
throwing.getJson("/ui/state", () => { throw Error("page bug"); }, () => { throw Error("handler bug"); });
throwing.getJson("/homeassistant", () => { ran = true; }, null);
throwingSent[0].finish(200, "{}");
assert.equal(throwingSent.length, 2, "the slot is released through finally");
throwingSent[1].finish(200, "{}");
assert.equal(ran, true);
assert.equal(throwing.forwardActive, null);

// The queue is bounded, and an overflow is reported rather than dropped so a
// pressed button never goes silent.
const [bounded, boundedSent] = forwardLibrary();
const refused = [];
for (let i = 0; i < 1 + bounded.FORWARD_QUEUE_LIMIT; i++) {
    bounded.getJson("/ui/state?i=" + i, () => {}, error => refused.push(error));
}
assert.equal(bounded.forwardQueue.length, bounded.FORWARD_QUEUE_LIMIT);
assert.deepEqual(refused, []);
bounded.getJson("/ui/state?over", () => {}, error => refused.push(error));
assert.deepEqual(refused, ["queue full"]);
assert.equal(boundedSent.length, 1);

// Waking from standby asks /ui/state from the home page and from the page being
// opened. An idempotent read answers both the same way, so they share one round
// trip instead of queueing a second one.
const [shared, sharedSent] = forwardLibrary();
const answered = [];
shared.getJsonShared("/ui/state", d => answered.push(["home", d.ok]), null);
shared.getJsonShared("/ui/state", d => answered.push(["alarm", d.ok]), null);
shared.getJsonShared("/ui/state", d => answered.push(["dashboard", d.ok]), null);
assert.equal(sharedSent.length, 1, "one round trip answers every caller");
assert.equal(shared.forwardQueue.length, 0, "a shared read is not queued again");
sharedSent[0].finish(200, '{"ok":true}');
assert.deepEqual(answered, [["home", true], ["alarm", true], ["dashboard", true]]);
assert.equal(sharedSent.length, 1);

// A read that is only queued collects waiters too, and a different path does
// not fold into it.
const [queued, queuedSent] = forwardLibrary();
const got = [];
queued.getJson("/ui/alarm/command?command=disarm", () => got.push("command"), null);
queued.getJsonShared("/ui/state", () => got.push("state-a"), null);
queued.getJsonShared("/ui/state", () => got.push("state-b"), null);
queued.getJsonShared("/homeassistant", () => got.push("dashboard"), null);
assert.equal(queued.forwardQueue.length, 2, "same path folds, another path does not");
queuedSent[0].finish(200, "{}");
queuedSent[1].finish(200, "{}");
queuedSent[2].finish(200, "{}");
assert.deepEqual(got, ["command", "state-a", "state-b", "dashboard"]);
assert.equal(queuedSent.length, 3);

// Commands must never fold: that would execute one and drop the other.
const [commands, commandSent] = forwardLibrary();
let executed = 0;
commands.getJson("/ui/alarm/command?command=disarm", () => { executed++; }, null);
commands.getJson("/ui/alarm/command?command=disarm", () => { executed++; }, null);
assert.equal(commands.forwardQueue.length, 1, "an identical command is queued, not folded");
commandSent[0].finish(200, "{}");
commandSent[1].finish(200, "{}");
assert.equal(executed, 2);
assert.equal(commandSent.length, 2);

// A failure reaches every caller, and one broken handler must not silence the
// others sharing the answer.
const [sharedFail, sharedFailSent] = forwardLibrary();
const failures = [];
sharedFail.getJsonShared("/ui/state", () => {}, () => { throw Error("home bug"); });
sharedFail.getJsonShared("/ui/state", () => {}, error => failures.push(error));
sharedFailSent[0].finish(502, "");
assert.deepEqual(failures, ["API error: 502"]);
assert.equal(sharedFail.forwardActive, null, "the slot is free after a shared failure");

// Tearing the runtime down must not start what it is tearing down.
const [stopped, stoppedSent] = forwardLibrary();
stopped.getJson("/ui/state", () => {}, null);
stopped.getJson("/homeassistant", () => { throw Error("torn down request ran"); }, null);
stopped.stopDashboardRuntime();
assert.equal(stopped.forwardQueue.length, 0);
assert.equal(stopped.forwardActive, null);
assert.equal(stoppedSent.length, 1, "no queued request is started by the teardown");
assert.equal(stopped.connections.length, 0);
console.log("Alarm QML production controls passed");
require("./display_runtime.cjs");

{
const early = page();
early.alarmCommandDetails = [{command: "arm_home", code_required: false}];
early.selectCommand("arm_home");
const sent = pending.shift();
assert.match(sent.url, /command=arm_home$/);
state(early, "armed_home");
assert.equal(early.commandPending, true, "the state read during the request cannot unlock it");
sent.success({ok: true, state: "armed_home"});
assert.equal(early.commandAwaitedState, "", "a state that already changed is not waited for");
state(early, "armed_home");
assert.equal(early.commandPending, false, "nothing left to wait for after the change was seen");
}

for (const [command, raw] of [["arm_home", "armed_home"], ["disarm", "disarmed"]]) {
    const satisfied = page();
    satisfied.alarmRawState = raw;
    satisfied.alarmCommandDetails = [{command, code_required: false}];
    Api.alarmCommand(command, "", satisfied.status, satisfied, satisfied.alarmState, satisfied.activeSince, false);
    pending.shift().success({ok: true, state: raw});
    state(satisfied, raw);
    assert.equal(satisfied.commandPending, false, "already-satisfied command releases controls on unchanged status");
    assert.equal(satisfied.commandAwaitedState, "");
}
