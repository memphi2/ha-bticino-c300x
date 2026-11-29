import assert from "node:assert/strict";
import test from "node:test";
import { C300XMediaHistory } from "../../custom_components/bticino_c300x/frontend/c300x-media-history.js";
import { C300XStreamSnapshots } from "../../custom_components/bticino_c300x/frontend/c300x-stream-snapshots.js";

const unit = {unit_id: "21_2"}, named = {source_id: "tvcc_21_2"};
const clip = {id: "a".repeat(64), kind: "video", at: 100, expires_at: Date.now() / 1000 + 3600, revision: "1"};
const photo = {...clip, id: "b".repeat(64), kind: "image", at: 99};
const list = scope => Response.json({scope, items: [clip, photo]});
const tick = () => new Promise(setImmediate);

function archive(t, fetch) {
  const urls = [], history = new C300XMediaHistory();
  const hass = {connection: {subscribeMessage: async () => () => {}}, fetchWithAuth(url, options) {
    urls.push(url);
    return fetch(new URL(url, "http://ha.invalid"), options);
  }};
  const configure = scope => history.configure({hass, entryId: "station", scope, connected: true});
  t.after(() => history.deactivate());
  return {history, urls, configure};
}

for (const scope of [unit, named]) test("scoped list and both file kinds: " + JSON.stringify(scope), async t => {
  const s = archive(t, url => url.pathname.endsWith("/station") ? list(scope) : new Response("data", {
    headers: {"Content-Type": url.pathname.endsWith(clip.id) ? "video/mp4" : "image/jpeg"},
  }));
  s.configure(scope);
  await s.history.step(1);
  await s.history.step(1);
  const base = "/api/bticino_c300x/media-history/station";
  assert.deepEqual(s.urls, ["", "/" + clip.id, "/" + photo.id].map(path => base + path + "?" + new URLSearchParams(scope)));
  assert.ok(s.history.url);
  s.configure(null);
  assert.equal(s.history.url, "");
  assert.deepEqual(s.history.items, []);
});

for (const echo of [undefined, named, {...unit, ...named}]) test("refuse missing or nonexact response scope: " + JSON.stringify(echo), async t => {
  const s = archive(t, () => list(echo));
  s.configure(unit);
  await s.history.step(1);
  assert.equal(s.urls.length, 1);
  assert.deepEqual(s.history.items, []);
  assert.equal(s.history.selected, null);
});

test("unknown or ambiguous camera scope never requests the station list", async t => {
  const s = archive(t, () => list(unit));
  for (const bad of [undefined, {}, {...unit, ...named}, {unit_id: "21__2"}, {source_id: "tvcc_21#2"}]) {
    s.configure(bad);
    await s.history.step(1);
  }
  assert.deepEqual(s.urls, []);
});

test("camera switch aborts a pending clip even within one station", async t => {
  let finish, signal;
  const s = archive(t, (url, options) => url.pathname.endsWith("/station") ? list(unit) : new Promise(resolve => {
    finish = resolve; signal = options.signal;
  }));
  s.configure(unit);
  const pending = s.history.step(1);
  await tick();
  s.configure(named);
  assert.equal(signal.aborted, true);
  finish(new Response("old", {headers: {"Content-Type": "video/mp4"}}));
  await pending;
  assert.equal(s.history.url, "");
  assert.deepEqual(s.history.items, []);
});

test("a missing scoped item clears the list and cannot fall back", async t => {
  const s = archive(t, url => url.pathname.endsWith("/station") ? list(unit) : new Response("", {status: 404}));
  s.configure(unit);
  await s.history.step(1);
  assert.deepEqual(s.history.items, []);
  assert.equal(s.history.selected, null);
  assert.equal(s.urls.length, 2);
});

test("fixed camera preview never substitutes the station-wide last snapshot", async t => {
  const urls = [], previews = [];
  const hass = {fetchWithAuth(url) { urls.push(url); return list(named); }};
  const still = new C300XStreamSnapshots({getHass: () => hass, showPreview: url => previews.push(url)});
  t.after(() => still.dispose());
  const attributes = {stream_snapshots: true, snapshot_latest: "foreign-latest", snapshot_captured_at: Date.now()/1000};
  still.update({entryId: "station", attributes});
  assert.deepEqual(urls, []);
  still.update({entryId: "station", scope: unit, attributes});
  await tick();
  assert.deepEqual(urls, ["/api/bticino_c300x/media-history/station?unit_id=21_2"]);
  assert.ok(!previews.some(Boolean));
});

test("idle station uses the authenticated station snapshot without exposing it to a fixed camera", async t => {
  const urls = [], previews = [];
  const hass = {fetchWithAuth(url) {
    urls.push(url);
    return url.includes("/snapshots/") ? new Response("jpeg", {
      headers: {"Content-Type": "image/jpeg", "X-Bticino-Snapshot-Id": "station-latest"},
    }) : list(named);
  }};
  const still = new C300XStreamSnapshots({getHass: () => hass, showPreview: url => previews.push(url)});
  t.after(() => still.dispose());
  const attributes = {stream_snapshots: true, snapshot_latest: "station-latest", snapshot_captured_at: Date.now()/1000};
  still.update({entryId: "station", scope: unit, stationPreview: true, attributes});
  await tick();
  assert.deepEqual(urls, ["/api/bticino_c300x/snapshots/station/latest"]);
  assert.match(previews.at(-1), /^blob:/);
  still.update({entryId: "station", scope: unit, attributes});
  assert.equal(previews.at(-1), "");
  await tick();
  assert.equal(previews.at(-1), "");
  assert.deepEqual(urls, [
    "/api/bticino_c300x/snapshots/station/latest",
    "/api/bticino_c300x/media-history/station?unit_id=21_2",
  ]);
});

for (const status of [429, 403]) test("fixed preview only retries scoped transient busy: " + status, async t => {
  const urls = [], previews = [];
  const hass = {fetchWithAuth(url) {
    urls.push(url);
    if (urls.length === 1) return new Response("", {status, headers: {"Retry-After": "0"}});
    if (url.includes(photo.id)) return new Response("jpeg", {headers: {"Content-Type": "image/jpeg"}});
    return Response.json({scope: unit, items: [{...photo, at: Date.now()/1000}]});
  }};
  const still = new C300XStreamSnapshots({getHass: () => hass, showPreview: url => previews.push(url)});
  t.after(() => still.dispose());
  still.update({entryId: "station", scope: unit, attributes: {
    stream_snapshots: true, snapshot_latest: "own-latest", snapshot_captured_at: Date.now()/1000,
  }});
  for (let i = 0; i < 20 && !previews.some(Boolean); i++) await tick();
  const base = "/api/bticino_c300x/media-history/station";
  const paths = status === 429 ? [base, base, base + "/" + photo.id] : [base];
  assert.deepEqual(urls, paths.map(path => path + "?unit_id=21_2"));
  assert.equal(previews.some(url => url.startsWith("blob:")), status === 429);
});

test("switching fixed cameras cancels a scheduled busy preview retry", async t => {
  t.mock.timers.enable({apis: ["setTimeout"]});
  const urls = [];
  const hass = {fetchWithAuth(url) {
    urls.push(url);
    return url.includes("unit_id") ? new Response("", {status: 429, headers: {"Retry-After": "2"}}) : list(unit);
  }};
  const still = new C300XStreamSnapshots({getHass: () => hass, showPreview() {}});
  t.after(() => still.dispose());
  const options = {entryId: "station", attributes: {
    stream_snapshots: true, snapshot_latest: "own-latest", snapshot_captured_at: Date.now()/1000,
  }};
  still.update({...options, scope: unit});
  await tick();
  still.update({...options, scope: named});
  t.mock.timers.tick(2000);
  await tick();
  assert.deepEqual(urls.map(url => url.split("?")[1]), ["unit_id=21_2", "source_id=tvcc_21_2"]);
});

test("station preview waits for the state of a newly saved photo before displaying it", async t => {
  const previews = [];
  const hass = {fetchWithAuth() {
    return new Response("new jpeg", {
      headers: {"Content-Type": "image/jpeg", "X-Bticino-Snapshot-Id": "second"},
    });
  }};
  const still = new C300XStreamSnapshots({getHass: () => hass, showPreview: (url, at) => previews.push([url, at])});
  t.after(() => still.dispose());
  const now = Date.now() / 1000;
  const options = {entryId: "station", stationPreview: true, attributes: {
    stream_snapshots: true, snapshot_latest: "first", snapshot_captured_at: now - 10,
  }};
  still.update(options);
  await tick();
  assert.ok(!previews.some(([url]) => url));
  still.update({...options, attributes: {...options.attributes, snapshot_latest: "second", snapshot_captured_at: now}});
  await tick();
  assert.match(previews.at(-1)[0], /^blob:/);
  assert.equal(previews.at(-1)[1], now);
});
