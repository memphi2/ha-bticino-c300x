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

function library(net, name) {
    const context = vm.createContext({Date, XMLHttpRequest: net.Request});
    vm.runInContext(fs.readFileSync(path.join(gui, "js", name), "utf8")
        .replace(/^\.pragma library\s*/, ""), context);
    return context;
}

function timer() {
    return {running: false, interval: 0, stop() { this.running = false; }, restart() { this.running = true; }};
}

// The generated home page functions run as written, on a stand-in page object.
function home(net) {
    const source = fs.readFileSync(path.join(gui, "HomePage.qml"), "utf8");
    const HAConfig = library(net, "c300x_ha.js");
    const memoImport = /import "js\/c300x_memos\.js" as MemoSync/.test(source);
    const MemoSync = memoImport ? library(net, "c300x_memos.js") : undefined;
    const sandbox = {
        HAConfig, MemoSync, Math,
        buttonRetryTimer: timer(), memoRetryTimer: timer(),
        c300xDisplayPreferences: {bridgeProblem: "", bridgeShown: true, uiBaseUrl: "http://127.0.0.1:8090"},
        originalHomeSetup() {},
        visible: false, uiBaseUrl: "http://127.0.0.1:8090",
        externalUnreadMessages: -1, externalUnreadMemos: -1,
        alarmButtonVisible: false, haButtonVisible: false, buttonReadGeneration: 0, buttonRetries: 0,
        assistState: "", assistSending: false, screenOn: true,
    };
    const page = vm.createContext(sandbox);
    page.page = page;
    page.memoEventRetryTimer = page.memoRetryTimer;
    page.eventRetryTimer = page.memoRetryTimer;
    const functions = source.match(/^    function [A-Za-z]+\([^)]*\) \{[\s\S]*?^    \}/gm) || [];
    for (const body of functions) vm.runInContext(body, page);
    const visibility = source.match(/^    onVisibleChanged: \{([\s\S]*?)^    \}/m);
    assert.ok(visibility, "generated onVisibleChanged");
    vm.runInContext("function visibleChanged() {" + visibility[1] + "}", page);
    page.show = function() {
        // The vendor TabView: aboutToShow(), then visible = true.
        page.aboutToShow();
        page.visible = true;
        page.visibleChanged();
    };
    page.hide = function() {
        page.visible = false;
        page.visibleChanged();
    };
    return page;
}

const scenarios = {
    // Returning to the home page from another page.
    "home-return"() {
        const net = network();
        const page = home(net);
        page.show();
        return {
            messages: net.count("/ui/answering-machine/messages"),
            memos: net.count("/ui/memos"),
            state: net.count("/ui/state"),
            events: net.count("/ui/events/next"),
            total: net.sent.length,
        };
    },
};

assert.ok(scenarios[scenario], "unknown scenario " + scenario);
process.stdout.write(JSON.stringify(scenarios[scenario]()) + "\n");
