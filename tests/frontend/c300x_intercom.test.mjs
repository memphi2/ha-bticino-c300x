import assert from "node:assert/strict";
import test from "node:test";

import { callablePeer, intercomStatus, intercomStatusText }
  from "../../custom_components/bticino_c300x/frontend/c300x-intercom.js";

const now = Date.parse("2026-12-05T19:45:00Z");
const event = (type, attrs, at = now - 1000) => ({state: new Date(at).toISOString(),
  attributes: {event_type: type, kind: "internal", answered: false, reason: null, ...attrs}});

test("the status of one intercom unit follows the station's last intercom event", () => {
  const cases = [
    [null, {key: "idle", busy: false}],
    [{state: "unknown", attributes: {}}, {key: "idle", busy: false}],
    [{state: "unavailable", attributes: {restored: true}}, {key: "idle", busy: false}],
    [event("outgoing", {direction: "outgoing", peer: "18", phase: "ringing"}), {key: "calling", busy: true, mine: true}],
    [event("incoming", {direction: "incoming", peer: null, phase: "ringing"}), {key: "intercom_station_busy", busy: true, mine: false}],
    [event("peer_identified", {direction: "incoming", peer: "18", phase: "ringing"}), {key: "intercom_ringing", busy: true, mine: true}],
    [event("answered", {direction: "incoming", peer: "18", phase: "answered", answered: true}),
      {key: "intercom_conversation", busy: true, mine: true}],
    [event("answered", {direction: "outgoing", peer: "15", phase: "answered", answered: true}),
      {key: "intercom_station_busy", busy: true, mine: false}],
    [event("ended", {direction: "outgoing", peer: "15", phase: "ended", reason: "end_frame"}), {key: "idle", busy: false}],
    [event("ended", {direction: "outgoing", peer: "18", phase: "ended", answered: true, reason: "end_frame"}),
      {key: "intercom_last", busy: false, direction: "outgoing", answered: true, at: now - 1000}],
    [event("ended", {direction: "incoming", peer: "18", phase: "ended", reason: "timeout"}),
      {key: "intercom_last", busy: false, direction: "incoming", answered: false, at: now - 1000}],
    // A call whose end HA missed (a restart in the call) is over after ten minutes.
    [event("outgoing", {direction: "outgoing", peer: "18", phase: "ringing"}, now - 10 * 60 * 1000 - 1),
      {key: "idle", busy: false}],
    [event("outgoing", {direction: "sideways", peer: "18", phase: "ringing"}), {key: "idle", busy: false}],
  ];
  for (const [state, expected] of cases) assert.deepEqual(intercomStatus(state, "18", now), expected, JSON.stringify(state));
});

test("the last call names direction, answer and time, with the date when not today", () => {
  const label = key => ({intercom_last: "Last call", intercom_outgoing: "outgoing", intercom_incoming: "incoming",
    intercom_answered: "answered", intercom_missed: "not answered", calling: "Calling"})[key] || key;
  assert.equal(intercomStatusText(label, "en", {key: "calling"}, now), "Calling");
  const at = now - 60 * 1000;
  const today = intercomStatusText(label, "en", {key: "intercom_last", direction: "outgoing", answered: false, at}, now);
  assert.equal(today, "Last call: outgoing, not answered, "
    + new Date(at).toLocaleString("en", {hour: "2-digit", minute: "2-digit"}));
  const before = now - 3 * 24 * 3600 * 1000;
  const older = intercomStatusText(label, "en", {key: "intercom_last", direction: "incoming", answered: true, at: before}, now);
  assert.equal(older, "Last call: incoming, answered, "
    + new Date(before).toLocaleString("en", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}));
});

test("only an indoor unit the station can dial is callable", () => {
  for (const address of ["10", "18", "105", "199"]) assert.equal(callablePeer(address), true, address);
  for (const address of ["1", "1000", "28", "13#1", "", null, 18]) assert.equal(callablePeer(address), false, String(address));
});

test("every card language names the intercom states", async () => {
  const {C300X_TRANSLATIONS} = await import("../../custom_components/bticino_c300x/frontend/c300x-translations.js");
  const keys = ["intercom_call", "intercom_ringing", "intercom_conversation", "intercom_station_busy", "intercom_last",
    "intercom_incoming", "intercom_outgoing", "intercom_answered", "intercom_missed", "calling", "idle"];
  for (const language of ["en", "de", "fr", "it", "es"]) {
    for (const key of keys) assert.ok(C300X_TRANSLATIONS[language][key], language + " " + key);
  }
});
