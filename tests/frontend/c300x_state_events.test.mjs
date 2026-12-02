import assert from "node:assert/strict";
import test from "node:test";

import { c300xSubscribeStateChanged } from "../../custom_components/bticino_c300x/frontend/c300x-state-events.js";

function fakeConnection({ fail = 0, hold = false } = {}) {
  const connection = {
    subscriptions: [], open: new Set(), pending: [],
    subscribeEvents(callback, type) {
      connection.subscriptions.push(type);
      if (fail-- > 0) return Promise.reject(new Error("refused"));
      const unsubscribe = () => connection.open.delete(callback);
      const done = () => { connection.open.add(callback); return unsubscribe; };
      if (!hold) return Promise.resolve().then(done);
      return new Promise((resolve) => connection.pending.push(() => resolve(done())));
    },
    fire(event) { for (const callback of [...connection.open]) callback(event); },
  };
  return connection;
}
const settle = () => new Promise((resolve) => setTimeout(resolve));

test("all listeners of a connection share one subscription until the last one leaves", async () => {
  const connection = fakeConnection();
  const seen = [[], [], []];
  const release = seen.map((list) => c300xSubscribeStateChanged(connection, (event) => list.push(event)));
  await settle();
  assert.deepEqual(connection.subscriptions, ["state_changed"]);
  connection.fire("a");
  assert.deepEqual(seen, [["a"], ["a"], ["a"]]);
  release[0]();
  release[0]();
  release[1]();
  assert.equal(connection.open.size, 1, "the subscription stays for the remaining listener");
  connection.fire("b");
  assert.deepEqual(seen, [["a"], ["a"], ["a", "b"]]);
  release[2]();
  assert.equal(connection.open.size, 0, "released with the last listener");
  // A later listener opens a new one.
  const again = [];
  const releaseAgain = c300xSubscribeStateChanged(connection, (event) => again.push(event));
  await settle();
  assert.equal(connection.subscriptions.length, 2);
  connection.fire("c");
  assert.deepEqual(again, ["c"]);
  assert.deepEqual(seen[2], ["a", "b"]);
  releaseAgain();
  assert.equal(connection.open.size, 0);
});

test("every connection has its own subscription", async () => {
  const first = fakeConnection(), second = fakeConnection();
  const seen = [];
  const releaseFirst = c300xSubscribeStateChanged(first, (event) => seen.push(["first", event]));
  const releaseSecond = c300xSubscribeStateChanged(second, (event) => seen.push(["second", event]));
  await settle();
  first.fire(1);
  second.fire(2);
  assert.deepEqual(seen, [["first", 1], ["second", 2]]);
  releaseFirst();
  assert.deepEqual([first.open.size, second.open.size], [0, 1]);
  releaseSecond();
});

test("a subscription that completes after its last listener left is released", async () => {
  const connection = fakeConnection({ hold: true });
  const release = c300xSubscribeStateChanged(connection, () => { throw new Error("must not be called"); });
  release();
  // A listener that arrives meanwhile gets its own subscription.
  const seen = [];
  const releaseNext = c300xSubscribeStateChanged(connection, (event) => seen.push(event));
  assert.equal(connection.subscriptions.length, 2);
  connection.pending.shift()();
  await settle();
  assert.equal(connection.open.size, 0, "the late subscription of the released listener is closed");
  connection.pending.shift()();
  await settle();
  connection.fire("x");
  assert.deepEqual(seen, ["x"]);
  releaseNext();
  assert.equal(connection.open.size, 0);
});

test("a failing listener does not keep the event from the others, a refused subscription is tried again", async (t) => {
  t.mock.method(console, "error", () => {});
  t.mock.method(console, "warn", () => {});
  const connection = fakeConnection({ fail: 1 });
  const seen = [];
  const releaseBroken = c300xSubscribeStateChanged(connection, () => { throw new Error("broken card"); });
  await settle();
  assert.equal(connection.open.size, 0);
  const release = c300xSubscribeStateChanged(connection, (event) => seen.push(event));
  await settle();
  assert.equal(connection.subscriptions.length, 2, "the next listener retries for all");
  connection.fire("y");
  assert.deepEqual(seen, ["y"]);
  assert.equal(console.error.mock.callCount(), 1);
  // A connection that throws at once leaves the listener releasable.
  const throwing = { subscribeEvents() { throw new Error("no socket"); } };
  c300xSubscribeStateChanged(throwing, () => {})();
  releaseBroken();
  release();
  assert.equal(connection.open.size, 0);
});
