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
    [event("outgoing", {direction: "sideways", peer: "18", phase: "ringing"}), {key: "idle", busy: false}],
  ];
  for (const [state, expected] of cases) {
    if (expected.busy) expected.expiresAt = Date.parse(state.state) + (state.attributes.phase === "answered" ? 1_800_000 : 90_000);
    assert.deepEqual(intercomStatus(state, "18", now), expected, JSON.stringify(state));
  }
});

test("the card uses the native lost-end deadline of each intercom phase", () => {
  const status = (phase, age) => intercomStatus(event("peer_identified", {
    direction: "incoming", peer: "18", phase, answered: phase === "answered",
  }, now - age), "18", now);
  assert.equal(status("ringing", 90_000 - 1).key, "intercom_ringing");
  assert.equal(status("ringing", 90_000).key, "idle");
  assert.equal(status("answered", 30 * 60_000 - 1).key, "intercom_conversation");
  assert.equal(status("answered", 30 * 60_000).key, "idle");
  const ended = event("ended", {direction: "incoming", peer: "18", phase: "ended", answered: true});
  for (const age of [0, 31 * 60_000]) {
    assert.deepEqual(intercomStatus(ended, "18", now + age), {
      key: "intercom_last", busy: false, direction: "incoming", answered: true, at: now - 1000,
    });
  }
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
  for (const address of ["1", "1000", "28", "13#1", "18#2", "", null, 18]) assert.equal(callablePeer(address), false, String(address));
  // An external unit: on the public riser (#2) or as its archive names it without the level.
  for (const address of ["18", "18#2", "105#2"]) assert.equal(callablePeer(address, "external_intercom"), true, address);
  for (const address of ["18#3", "18#", "1#2", "28#2", "18#2#2"]) {
    assert.equal(callablePeer(address, "external_intercom"), false, address);
  }
  assert.equal(callablePeer("18", "switchboard"), false);
});

test("an external unit's call that rang as an internal one says so", () => {
  const external = (type, attrs) => event(type, {kind: "internal", requested_kind: "external", ...attrs});
  assert.deepEqual(intercomStatus(external("answered", {direction: "outgoing", peer: "18#2", phase: "answered", answered: true}),
    "18#2", now, "external_intercom"), {key: "intercom_conversation", busy: true, mine: true,
    expiresAt: now - 1000 + 1_800_000, downgraded: true});
  assert.deepEqual(intercomStatus(external("ended", {direction: "outgoing", peer: "18#2", phase: "ended", reason: "end_frame"}),
    "18#2", now, "external_intercom"),
  {key: "intercom_last", busy: false, direction: "outgoing", answered: false, at: now - 1000, downgraded: true});
  // The internal unit at 18 is another unit.
  assert.deepEqual(intercomStatus(external("ended", {direction: "outgoing", peer: "18#2", phase: "ended", reason: "end_frame"}),
    "18", now), {key: "idle", busy: false});
  const label = key => ({intercom_last: "Last call", intercom_outgoing: "outgoing", intercom_missed: "not answered",
    intercom_downgraded: "rang as an internal call: no apartment interface answered"})[key] || key;
  const at = now - 60 * 1000;
  assert.equal(intercomStatusText(label, "en", {key: "intercom_last", direction: "outgoing", answered: false, at,
    downgraded: true}, now), "Last call: outgoing, not answered, "
    + new Date(at).toLocaleString("en", {hour: "2-digit", minute: "2-digit"})
    + ", rang as an internal call: no apartment interface answered");
});

test("known local-riser peers and the external #2 alias do not grant other cards ownership", () => {
  const status = (kind, peer, cardKind, address) => intercomStatus(event("answered", {
    direction: "outgoing", kind, peer, phase: "answered", answered: true,
  }), address, now, cardKind);
  for (const kind of ["general", "pager"]) {
    assert.equal(status(kind, "18", "internal_intercom", "18").mine, true, kind);
    assert.equal(status(kind, "18", "external_intercom", "18").mine, false, kind);
  }
  for (const cardKind of ["internal_intercom", "external_intercom"]) {
    assert.deepEqual(status(null, "18", cardKind, "18"),
      {key: "intercom_station_busy", busy: true, mine: false, expiresAt: now - 1000 + 1_800_000});
  }
  for (const [peer, address] of [["18#2", "18"], ["18", "18#2"]]) {
    assert.equal(status("external", peer, "external_intercom", address).mine, true);
  }
  assert.equal(status("external", "18#3", "external_intercom", "18").mine, false);
});

test("two stations at one address: the call with the unit at the own address is that unit's", () => {
  // Both stations at where 11 (both ring for the door): the agent reports the
  // other station as peer 11, on the calling side from the start, on the
  // called side once its caller frame came.
  const status = (type, attrs) => intercomStatus(event(type, attrs), "11", now);
  assert.equal(status("outgoing", {direction: "outgoing", peer: "11", phase: "ringing"}).key, "calling");
  assert.deepEqual(status("answered", {direction: "outgoing", peer: "11", phase: "answered", answered: true}),
    {key: "intercom_conversation", busy: true, mine: true, expiresAt: now - 1000 + 1_800_000});
  assert.equal(status("incoming", {direction: "incoming", peer: null, phase: "ringing"}).key, "intercom_station_busy");
  assert.deepEqual(status("peer_identified", {direction: "incoming", peer: "11", phase: "ringing"}),
    {key: "intercom_ringing", busy: true, mine: true, expiresAt: now - 1000 + 90_000});
  assert.deepEqual(status("ended", {direction: "outgoing", peer: "11", phase: "ended", reason: "end_frame"}),
    {key: "intercom_last", busy: false, direction: "outgoing", answered: false, at: now - 1000});
});

test("every card language names the intercom states", async () => {
  const {C300X_TRANSLATIONS} = await import("../../custom_components/bticino_c300x/frontend/c300x-translations.js");
  const keys = ["intercom_call", "intercom_ringing", "intercom_conversation", "intercom_station_busy", "intercom_last",
    "intercom_incoming", "intercom_outgoing", "intercom_answered", "intercom_missed", "calling", "idle",
    "intercom_internal", "intercom_external", "intercom_downgraded", "station_busy"];
  for (const language of ["en", "de", "fr", "it", "es"]) {
    for (const key of keys) assert.ok(C300X_TRANSLATIONS[language][key], language + " " + key);
  }
});
