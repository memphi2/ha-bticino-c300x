import assert from "node:assert/strict";
import test from "node:test";

import { c300xSubscribeStateChanged } from "../../custom_components/bticino_c300x/frontend/c300x-state-events.js";

function fakeConnection({ fail = 0, hold = false } = {}) {
  const connection = {
    subscriptions: [], open: new Set(), pending: [],
    subscribeMessage(callback, message) {
      connection.subscriptions.push(message);
      if (fail-- > 0) return Promise.reject(new Error("refused"));
      const entry = { callback, ids: message.entity_ids };
      const unsubscribe = () => connection.open.delete(entry);
      const done = () => { connection.open.add(entry); return unsubscribe; };
      if (!hold) return Promise.resolve().then(done);
      return new Promise((resolve) => connection.pending.push(() => resolve(done())));
    },
    send(message) { for (const entry of [...connection.open]) entry.callback(message); },
  };
  return connection;
}
const settle = () => new Promise((resolve) => setTimeout(resolve));
const compact = (s, lc, extra = {}) => ({ s, a: {}, c: "ctx", lc, ...extra });

test("listeners of a connection share one subscription limited to the entities they follow", async () => {
  const connection = fakeConnection();
  const seen = { a: [], b: [] };
  const releaseA = c300xSubscribeStateChanged(connection, ["camera.door", "", "sensor.unit"], (event) => seen.a.push(event.data.entity_id));
  const releaseB = c300xSubscribeStateChanged(connection, ["camera.door"], (event) => seen.b.push(event.data.entity_id));
  await settle();
  assert.deepEqual(connection.subscriptions, [{ type: "subscribe_entities", entity_ids: ["camera.door", "sensor.unit"] }]);
  connection.send({ a: { "camera.door": compact("idle", 1), "sensor.unit": compact("on", 1) } });
  assert.deepEqual(seen, { a: [], b: [] }, "the snapshot is no change");
  connection.send({ c: { "camera.door": { "+": { s: "streaming", lc: 2 } }, "sensor.unit": { "+": { lu: 2 } } } });
  assert.deepEqual(seen, { a: ["camera.door", "sensor.unit"], b: ["camera.door"] });

  releaseA();
  await settle();
  assert.deepEqual(connection.subscriptions.at(-1).entity_ids, ["camera.door"], "a smaller set is subscribed anew");
  assert.equal(connection.open.size, 1, "the previous subscription is released");
  releaseA();
  releaseB();
  await settle();
  assert.equal(connection.open.size, 0, "released with the last listener");
  assert.equal(connection.subscriptions.length, 2, "never subscribed without entity ids");
});

test("changes within one burst renew the subscription once", async () => {
  const connection = fakeConnection();
  const release = c300xSubscribeStateChanged(connection, ["camera.door"], () => {});
  await settle();
  release();
  const releaseAgain = c300xSubscribeStateChanged(connection, ["camera.door"], () => {});
  const releaseOther = c300xSubscribeStateChanged(connection, ["camera.side"], () => {});
  const releaseGone = c300xSubscribeStateChanged(connection, ["camera.gone"], () => {});
  releaseGone();
  await settle();
  assert.deepEqual(connection.subscriptions.map((message) => message.entity_ids), [["camera.door"], ["camera.door", "camera.side"]]);
  releaseAgain();
  releaseOther();
  await settle();
  assert.equal(connection.open.size, 0);
});

test("compact diffs arrive in the state_changed shape with microsecond timestamps", async () => {
  const connection = fakeConnection();
  const events = [];
  const release = c300xSubscribeStateChanged(connection, ["camera.door"], (event) => events.push(event));
  await settle();
  connection.send({ a: { "camera.door": { s: "idle", a: { media_state: "idle", door: "front" }, c: "c1", lc: 1764324000.000001 } } });
  connection.send({ c: { "camera.door": { "+": { lu: 1764324000.000002, a: { media_state: "ring_pending" }, c: { id: "c2", user_id: "u" } }, "-": { a: ["door"] } } } });
  const [change] = events;
  assert.equal(change.time_fired, "2025-11-28T10:00:00.000002Z");
  assert.deepEqual(change.data.new_state, {
    entity_id: "camera.door", state: "idle", attributes: { media_state: "ring_pending" },
    context: { id: "c2", parent_id: null, user_id: "u" },
    last_changed: "2025-11-28T10:00:00.000001Z", last_updated: "2025-11-28T10:00:00.000002Z",
  });
  assert.equal(change.data.old_state.attributes.door, "front");
  connection.send({ r: ["camera.door"] });
  assert.deepEqual(events[1], {
    time_fired: "2025-11-28T10:00:00.000002Z",
    data: { entity_id: "camera.door", new_state: null, old_state: change.data.new_state },
  });
  connection.send({ a: { "camera.door": compact("idle", 1764324001.5) } });
  assert.equal(events[2].data.new_state.last_updated, "2025-11-28T10:00:01.500000Z", "a recreated entity is a change");
  assert.equal(events[2].data.old_state, null);
  release();
});

test("a renewed subscription reports what changed in between, and nothing else", async () => {
  const connection = fakeConnection();
  const events = [];
  const release = c300xSubscribeStateChanged(connection, ["camera.door", "camera.side"], (event) => events.push(event.data));
  await settle();
  connection.send({ a: { "camera.door": compact("idle", 1), "camera.side": compact("idle", 1) } });
  const releaseNew = c300xSubscribeStateChanged(connection, ["camera.new"], () => {});
  await settle();
  assert.equal([...connection.open].filter((entry) => entry.ids.length === 2).length, 0, "the old subscription is released");
  connection.send({ a: { "camera.door": compact("streaming", 2), "camera.new": compact("idle", 1) } });
  assert.deepEqual(events.map((data) => [data.entity_id, data.new_state?.state ?? null]), [["camera.door", "streaming"], ["camera.side", null]]);
  connection.send({ a: { "camera.door": compact("streaming", 2) } });
  assert.equal(events.length, 2, "a repeated snapshot after a reconnect is no change");
  release();
  releaseNew();
});

test("every connection has its own subscription", async () => {
  const first = fakeConnection(), second = fakeConnection();
  const seen = [];
  const releaseFirst = c300xSubscribeStateChanged(first, ["camera.door"], (event) => seen.push(["first", event.data.new_state.state]));
  const releaseSecond = c300xSubscribeStateChanged(second, ["camera.door"], (event) => seen.push(["second", event.data.new_state.state]));
  await settle();
  for (const connection of [first, second]) connection.send({ a: { "camera.door": compact("idle", 1) } });
  first.send({ c: { "camera.door": { "+": { s: "one", lc: 2 } } } });
  second.send({ c: { "camera.door": { "+": { s: "two", lc: 2 } } } });
  assert.deepEqual(seen, [["first", "one"], ["second", "two"]]);
  releaseFirst();
  await settle();
  assert.deepEqual([first.open.size, second.open.size], [0, 1]);
  releaseSecond();
});

test("a subscription that completes after its last listener left is released", async () => {
  const connection = fakeConnection({ hold: true });
  const release = c300xSubscribeStateChanged(connection, ["camera.door"], () => { throw new Error("must not be called"); });
  await settle();
  release();
  await settle();
  const seen = [];
  const releaseNext = c300xSubscribeStateChanged(connection, ["camera.door"], (event) => seen.push(event.data.new_state.state));
  await settle();
  assert.equal(connection.subscriptions.length, 2);
  connection.pending.shift()();
  await settle();
  assert.equal(connection.open.size, 0, "the late subscription of the released listener is closed");
  connection.pending.shift()();
  await settle();
  connection.send({ a: { "camera.door": compact("idle", 1) } });
  connection.send({ c: { "camera.door": { "+": { s: "x", lc: 2 } } } });
  assert.deepEqual(seen, ["x"]);
  releaseNext();
  await settle();
  assert.equal(connection.open.size, 0);
});

test("a failing listener does not keep the event from the others, a refused subscription is tried again", async (t) => {
  t.mock.method(console, "error", () => {});
  t.mock.method(console, "warn", () => {});
  const connection = fakeConnection({ fail: 1 });
  const seen = [];
  const releaseBroken = c300xSubscribeStateChanged(connection, ["camera.door"], () => { throw new Error("broken card"); });
  await settle();
  assert.equal(connection.open.size, 0);
  const release = c300xSubscribeStateChanged(connection, ["camera.door"], (event) => seen.push(event.data.new_state.state));
  await settle();
  assert.equal(connection.subscriptions.length, 2, "the next listener retries for all");
  connection.send({ a: { "camera.door": compact("idle", 1) } });
  connection.send({ c: { "camera.door": { "+": { s: "y", lc: 2 } } } });
  assert.deepEqual(seen, ["y"]);
  assert.equal(console.error.mock.callCount(), 1);
  // A connection that throws at once leaves the listener releasable.
  const throwing = { subscribeMessage() { throw new Error("no socket"); } };
  c300xSubscribeStateChanged(throwing, ["camera.door"], () => {})();
  await settle();
  releaseBroken();
  release();
  await settle();
  assert.equal(connection.open.size, 0);
});

test("entity ids are followed in Home Assistant's form; one it would refuse is left out", async () => {
  const connection = fakeConnection();
  const seen = [];
  const release = c300xSubscribeStateChanged(
    connection,
    ["Camera.Door", " sensor.unit ", "camera.door", "not an id", "camera._x", "camera.a__b", "switch", null, 7],
    (event) => seen.push(event.data.entity_id),
  );
  const releaseOther = c300xSubscribeStateChanged(connection, ["SENSOR.UNIT"], () => {});
  await settle();
  assert.deepEqual(connection.subscriptions, [{ type: "subscribe_entities", entity_ids: ["camera.door", "sensor.unit"] }]);
  connection.send({ a: { "camera.door": compact("idle", 1) } });
  connection.send({ c: { "camera.door": { "+": { s: "streaming", lc: 2 } } } });
  assert.deepEqual(seen, ["camera.door"], "the upper-case id gets the events of its entity");
  release();
  releaseOther();
  await settle();
});

test("while the connection is down the subscription waits for it to be ready", async () => {
  const connection = fakeConnection();
  const listeners = new Map();
  connection.connected = true;
  connection.addEventListener = (name, callback) => listeners.set(name, callback);
  connection.removeEventListener = (name, callback) => { if (listeners.get(name) === callback) listeners.delete(name); };
  const release = c300xSubscribeStateChanged(connection, ["camera.door"], () => {});
  await settle();
  assert.equal(connection.subscriptions.length, 1);

  connection.connected = false;
  const releaseOther = c300xSubscribeStateChanged(connection, ["camera.side"], () => {});
  await settle();
  assert.equal(connection.subscriptions.length, 1, "no renewal while the connection is down");
  assert.equal(connection.open.size, 1, "the running subscription is kept for the connection to renew");
  assert.ok(listeners.has("ready"));

  connection.connected = true;
  listeners.get("ready")();
  await settle();
  assert.deepEqual(connection.subscriptions.at(-1).entity_ids, ["camera.door", "camera.side"]);
  assert.equal(listeners.size, 0, "the wait ends with the ready event");
  release();
  releaseOther();
  await settle();
  assert.equal(connection.open.size, 0);
});
