import assert from "node:assert/strict";
import test from "node:test";

import { C300XHassChanges } from "../../custom_components/bticino_c300x/frontend/c300x-hass-changes.js";

const own = (translation_key) => ({ platform: "bticino_c300x", translation_key, device_id: "station" });

function fixture() {
  const hass = {
    language: "en",
    connection: {},
    entities: {
      "camera.door": own("doorbell_camera"),
      "button.lock": own("door"),
      "sensor.other": { platform: "other" },
      "camera.foreign": { platform: "other" },
    },
    states: {
      "camera.door": { state: "idle" },
      "button.lock": { state: "unknown" },
      "sensor.other": { state: "1" },
      "camera.foreign": { state: "idle" },
    },
  };
  const filter = new C300XHassChanges();
  const config = { entity: "camera.door", name: "not.an_entity really", mode: "auto" };
  // The first object is always processed.
  assert.equal(filter.relevant(undefined, hass, () => [config, undefined]), true);
  return { hass, filter, config };
}

const withState = (hass, id, state) => {
  const states = { ...hass.states };
  if (state) states[id] = state;
  else delete states[id];
  return { ...hass, states };
};

test("a state change of another entity is not relevant", () => {
  const { hass, filter, config } = fixture();
  const next = withState(hass, "sensor.other", { state: "2" });
  assert.equal(filter.relevant(hass, next, () => [config]), false);
  assert.equal(filter.relevant(next, withState(next, "sensor.new", { state: "x" }), () => [config]), false);
  assert.equal(filter.relevant(hass, withState(hass, "camera.foreign", { state: "x" }), () => [config]), false);
});

test("a changed, removed or added state of an own entity is relevant", () => {
  const { hass, filter, config } = fixture();
  assert.equal(filter.relevant(hass, withState(hass, "camera.door", { state: "streaming" }), () => [config]), true);
  assert.equal(filter.relevant(hass, withState(hass, "button.lock", { state: "unavailable" }), () => [config]), true);
  const removed = withState(hass, "button.lock", null);
  assert.equal(filter.relevant(hass, removed, () => [config]), true);
  assert.equal(filter.relevant(removed, withState(removed, "button.lock", { state: "unknown" }), () => [config]), true);
});

test("every other top-level key is compared by identity", () => {
  const { hass, filter, config } = fixture();
  for (const top of [{ language: "de" }, { locale: {} }, { themes: {} }, { connection: {} }, { user: {} },
    { config: {} }, { services: {} }, { devices: {} }, { connected: false }, { anythingNew: 1 }]) {
    assert.equal(filter.relevant(hass, { ...hass, ...top, states: { ...hass.states } }, () => [config]), true,
      Object.keys(top)[0]);
  }
  const { language: _dropped, ...fewer } = hass;
  assert.equal(filter.relevant(hass, { ...fewer, states: { ...hass.states } }, () => [config]), true, "removed key");
});

test("the set follows the registry and the configuration", () => {
  const { hass, filter } = fixture();
  let config = { entity: "camera.foreign", door_unlock_entity: "button.elsewhere" };
  filter.reset();
  assert.equal(filter.relevant(hass, withState(hass, "sensor.other", { state: "3" }), () => [config]), true, "after reset");
  assert.equal(filter.relevant(hass, withState(hass, "camera.foreign", { state: "x" }), () => [config]), true);
  assert.equal(filter.relevant(hass, withState(hass, "button.elsewhere", { state: "x" }), () => [config]), true);
  assert.equal(filter.relevant(hass, withState(hass, "sensor.other", { state: "4" }), () => [config]), false);
  // A second configuration (a call handed to the station) is read as well.
  filter.reset();
  config = { entity: "camera.door" };
  const handoff = { entity: "camera.foreign" };
  filter.relevant(hass, hass, () => [config, handoff]);
  assert.equal(filter.relevant(hass, withState(hass, "camera.foreign", { state: "y" }), () => [config, handoff]), true);
  // A registry entry added later: the object is new, so is the set.
  const grown = { ...hass, entities: { ...hass.entities, "sensor.ready": own("media_readiness") },
    states: { ...hass.states, "sensor.ready": { state: "ready" } } };
  assert.equal(filter.relevant(hass, grown, () => [config, handoff]), true);
  assert.equal(filter.relevant(grown, withState(grown, "sensor.ready", { state: "blocked" }), () => [config, handoff]), true);
  assert.equal(filter.relevant(grown, withState(grown, "sensor.other", { state: "5" }), () => [config, handoff]), false);
});

test("anything that cannot be told apart is processed", () => {
  const { hass, filter, config } = fixture();
  // The same object again: a caller's request to look again.
  assert.equal(filter.relevant(hass, hass, () => [config]), true);
  // A new object with the very same states object does not come from Home Assistant.
  assert.equal(filter.relevant(hass, { ...hass }, () => [config]), true);
  assert.equal(filter.relevant(hass, { ...hass, states: undefined }, () => [config]), true);
  assert.equal(filter.relevant(hass, undefined, () => [config]), true);
  // Without the entity registry nothing is skipped.
  const bare = { ...hass, entities: undefined, states: { ...hass.states } };
  assert.equal(filter.relevant(hass, bare, () => [config]), true);
  assert.equal(filter.relevant(bare, withState(bare, "sensor.other", { state: "9" }), () => [config]), true);
});
