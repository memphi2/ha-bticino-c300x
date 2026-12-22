import assert from "node:assert/strict";
import test from "node:test";

import {
  C300XEventHistory,
  C300X_EVENT_HISTORY_LIMIT,
  eventHistoryEntityIds,
  eventHistoryRows,
} from "../../custom_components/bticino_c300x/frontend/c300x-event-history.js";

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.textContent = ""; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(name, value) { this.attributes[name] = value; }
}

globalThis.document = { createElement: tag => new Node(tag) };

const at = minutes => new Date(Date.UTC(2026, 11, 18, 12, minutes)).toISOString();

function fakeHass(overrides = {}) {
  const entity = (device_id, translation_key) => ({ platform: "bticino_c300x", device_id, translation_key });
  return {
    language: "en",
    locale: { language: "en", time_zone: "server" },
    config: { time_zone: "UTC" },
    devices: {
      station: { name: "Hallway" },
      unit: { name: "Front gate", via_device_id: "station" },
      other: { name: "Garage" },
    },
    entities: {
      "camera.door": entity("station", "doorbell_camera"),
      "event.hallway_station_ring": entity("station", "ring"),
      "event.hallway_floor_bell": entity("station", "floor_bell"),
      "event.front_gate_door": entity("unit", "door"),
      "event.garage_station_ring": entity("other", "ring"),
      "event.foreign": { platform: "other", device_id: "station" },
      "sensor.hallway_device_cpu": entity("station", "device_cpu"),
    },
    states: {
      "camera.door": { state: "idle", attributes: {} },
      "event.hallway_station_ring": { state: at(3), attributes: { friendly_name: "Hallway Station ring", event_type: "ring" } },
      "event.hallway_floor_bell": { state: "unknown", attributes: { friendly_name: "Hallway Floor bell" } },
      "event.front_gate_door": { state: at(2), attributes: { friendly_name: "Front gate Door", event_type: "opened" } },
      "event.garage_station_ring": { state: at(1), attributes: { friendly_name: "Garage Station ring" } },
      "event.foreign": { state: at(1), attributes: {} },
      "sensor.hallway_device_cpu": { state: "3", attributes: {} },
    },
    formatEntityAttributeValue: (state, attribute, value) =>
      attribute === "event_type" && value === "ring" ? "Ring" : attribute === "event_type" && value === "opened" ? "Opened" : value,
    ...overrides,
  };
}

const STATION_EVENTS = ["event.front_gate_door", "event.hallway_floor_bell", "event.hallway_station_ring"];

function lab({ config = { show_event_history: true }, hass = fakeHass(), reply } = {}) {
  const calls = [];
  hass.callWS = async message => {
    calls.push(message);
    if (reply) return reply(message);
    return {
      "event.hallway_station_ring": [
        { s: at(0), a: { event_type: "ring" }, lu: 1 },
        // The same event again: only an attribute changed.
        { s: at(0), a: { event_type: "ring", camera_entity_id: "camera.door" }, lu: 2 },
        { s: at(3), a: { event_type: "ring" }, lu: 3 },
      ],
      "event.front_gate_door": [{ state: at(2), attributes: { event_type: "opened" } }, { s: "unavailable", a: {} }],
      "event.hallway_floor_bell": [{ s: "unknown", a: {} }],
    };
  };
  const card = {
    _config: config, _hass: hass, isConnected: true,
    _sourceRole: () => "media",
    _resolvedCameraEntityId: () => "camera.door",
  };
  const element = {
    hidden: true, open: false, listeners: {},
    summary: new Node("summary"), list: new Node("ol"),
    addEventListener(type, run) { this.listeners[type] = run; },
    querySelector(selector) { return selector === "summary" ? this.summary : selector === "ol" ? this.list : null; },
  };
  const history = new C300XEventHistory(card, element);
  return { card, hass, element, history, calls };
}

const settle = () => new Promise(resolve => setTimeout(resolve, 0));
const rowsOf = element => element.list.children.map(item => item.children.map(field => field.textContent));

test("the history reads the event entities of the station and its outdoor units only", () => {
  const hass = fakeHass();
  assert.deepEqual(eventHistoryEntityIds(hass, "station"), STATION_EVENTS);
  assert.deepEqual(eventHistoryEntityIds(hass, "unit"), ["event.front_gate_door"]);
  assert.deepEqual(eventHistoryEntityIds(hass, ""), []);
  delete hass.states["event.front_gate_door"];
  assert.deepEqual(eventHistoryEntityIds(hass, "station"), ["event.hallway_floor_bell", "event.hallway_station_ring"]);
});

test("with the option off the card reads no history and shows no list", async () => {
  for (const config of [{}, { show_event_history: false }, { show_event_history: "true" }]) {
    const { history, element, calls } = lab({ config });
    element.hidden = false;
    history.render();
    await settle();
    assert.equal(history.key(), "");
    assert.equal(element.hidden, true);
    assert.deepEqual(calls, []);
    assert.deepEqual(element.list.children, []);
  }
  // Not a station card, detached, or during a handoff: no query either.
  for (const change of [c => { c._sourceRole = () => "unit"; }, c => { c.isConnected = false; },
    c => { c._disposed = true; }, c => { c._handoff = {}; }]) {
    const { card, history, element, calls } = lab();
    change(card);
    history.render();
    await settle();
    assert.equal(element.hidden, true);
    assert.deepEqual(calls, []);
  }
});

test("the list asks the recorder for the station's events and shows the newest first", async () => {
  const { history, element, calls } = lab();
  const before = Date.now();
  history.render();
  await settle();
  assert.equal(element.hidden, false);
  assert.equal(calls.length, 1);
  const [message] = calls;
  assert.deepEqual({ ...message, start_time: undefined }, {
    type: "history/history_during_period", start_time: undefined, entity_ids: STATION_EVENTS,
    minimal_response: false, no_attributes: false, significant_changes_only: false,
  });
  const start = Date.parse(message.start_time);
  assert.ok(start <= before - 7 * 24 * 3600 * 1000 + 1000 && start >= before - 7 * 24 * 3600 * 1000 - 1000);
  assert.equal(element.summary.textContent, "Events (3)");
  const rows = rowsOf(element);
  assert.deepEqual(rows.map(([, event, detail]) => [event, detail]),
    [["Ring", "Station ring"], ["Opened", "Front gate Door"], ["Ring", "Station ring"]]);
  const clock = new Intl.DateTimeFormat("en", { dateStyle: "short", timeStyle: "medium", timeZone: "UTC" });
  assert.equal(rows[0][0], clock.format(new Date(at(3))));
  assert.equal(element.list.children[0].children[0].attributes.datetime, at(3));
});

test("the list keeps the 25 newest events", () => {
  const history = {
    "event.a": Array.from({ length: 20 }, (_, i) => ({ s: at(2 * i), a: { event_type: "ring" } })),
    "event.b": Array.from({ length: 20 }, (_, i) => ({ s: at(2 * i + 1), a: { event_type: "opened" } })),
    "event.c": [{ s: at(99), a: { event_type: "ring" } }],
  };
  const rows = eventHistoryRows(history, ["event.a", "event.b"]);
  assert.equal(C300X_EVENT_HISTORY_LIMIT, 25);
  assert.equal(rows.length, 25);
  assert.deepEqual(rows.slice(0, 3).map(row => row.id), ["event.b", "event.a", "event.b"]);
  assert.equal(rows[0].at, Date.parse(at(39)));
  assert.equal(rows[24].at, Date.parse(at(15)));
  assert.ok(rows.every((row, i) => i === 0 || rows[i - 1].at >= row.at));
  assert.deepEqual(eventHistoryRows(null, ["event.a"]), []);
});

test("an event the recorder has not written yet shows from its current state", () => {
  const history = { "event.a": [{ s: at(1), a: { event_type: "ring" } }] };
  const current = {
    "event.a": { state: at(5), attributes: { event_type: "ring" } },
    "event.b": { state: at(4), attributes: { event_type: "opened" } },
  };
  const rows = eventHistoryRows(history, ["event.a", "event.b"], current);
  assert.deepEqual(rows.map(row => [row.id, row.at]),
    [["event.a", Date.parse(at(5))], ["event.b", Date.parse(at(4))], ["event.a", Date.parse(at(1))]]);
  // Once written, the recorder's row and the current state are one event.
  history["event.a"].push({ s: at(5), a: { event_type: "ring" } });
  assert.equal(eventHistoryRows(history, ["event.a"], current).length, 2);
});

test("event names come from Home Assistant's translations, else the raw type", async () => {
  const hass = fakeHass({
    language: "de", locale: { language: "de", time_zone: "local" },
    formatEntityAttributeValue: (state, attribute, value) => (value === "ring" ? "Klingeln" : ""),
  });
  const { history, element } = lab({ hass });
  history.render();
  await settle();
  assert.equal(element.summary.textContent, "Ereignisse (3)");
  assert.deepEqual(rowsOf(element).map(row => row[1]), ["Klingeln", "opened", "Klingeln"]);
  delete hass.formatEntityAttributeValue;
  history.render();
  assert.deepEqual(rowsOf(element).map(row => row[1]), ["ring", "opened", "ring"]);
});

test("a new event reloads the list, an unchanged hass does not, opening it does", async () => {
  const { history, hass, element, calls } = lab();
  history.render();
  await settle();
  const key = history.key();
  history.render();
  await settle();
  assert.equal(calls.length, 1);
  hass.states = { ...hass.states, "event.front_gate_door": { ...hass.states["event.front_gate_door"], state: at(9) } };
  assert.notEqual(history.key(), key);
  history.render();
  await settle();
  assert.equal(calls.length, 2);
  element.open = true;
  element.listeners.toggle();
  await settle();
  assert.equal(calls.length, 3);
  element.open = false;
  element.listeners.toggle();
  await settle();
  assert.equal(calls.length, 3);
});

test("a failed query leaves only the current events, and a stale answer is dropped", async () => {
  const failing = lab({ reply: () => Promise.reject(new Error("unauthorized")) });
  failing.history.render();
  await settle();
  assert.equal(failing.element.hidden, false);
  // The two events whose current state is a time.
  assert.equal(failing.element.summary.textContent, "Events (2)");
  assert.equal(failing.element.list.children.length, 2);

  let answer;
  const slow = lab({ reply: () => new Promise(resolve => { answer = resolve; }) });
  slow.history.render();
  slow.history.reset();
  answer({ "event.hallway_station_ring": [{ s: at(5), a: { event_type: "ring" } }] });
  await settle();
  assert.equal(slow.element.hidden, true);
  assert.deepEqual(slow.element.list.children, []);
});
