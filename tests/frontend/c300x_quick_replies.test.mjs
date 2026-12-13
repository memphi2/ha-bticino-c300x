import assert from "node:assert/strict";
import test from "node:test";

import {
  C300XQuickReplies,
  C300X_QUICK_REPLY_LIMIT,
  c300xQuickReplies,
} from "../../custom_components/bticino_c300x/frontend/c300x-quick-replies.js";

class Button {
  constructor() { this.listeners = []; this.disabled = false; }
  addEventListener(type, listener) { this.listeners.push([type, listener]); }
  click() { return Promise.all(this.listeners.filter(([type]) => type === "click").map(([, run]) => run())); }
}

globalThis.document = { createElement: () => new Button() };

function lab(overrides = {}) {
  const calls = [];
  let finish;
  const attributes = { call_id: "0badc0de-1", call_state: "ringing", quick_reply_supported: true };
  const card = {
    _config: { quick_replies: ["Please wait.", "Leave it at the door."] },
    _error: "",
    _notice: "",
    _lifecycle: {},
    _hass: {
      services: { bticino_c300x: { reply_to_call: {} } },
      callService(...args) {
        calls.push(args);
        return new Promise((resolve, reject) => { finish = { resolve, reject }; });
      },
    },
    _isHomeCallMode: () => false,
    _sourceRole: () => "media",
    _cameraEntity: () => ({ attributes }),
    _callData() { return attributes.call_id ? { entity_id: "camera.door", call_id: attributes.call_id } : null; },
    _label: (key) => key,
    _clearNotice() { this._notice = ""; },
    _showTemporaryNotice(notice) { this._notice = notice; this.temporary = notice; },
    _updateState() { replies.render(); },
    ...overrides,
  };
  const element = { hidden: true, children: [], replaceChildren(...items) { this.children = items; } };
  const replies = new C300XQuickReplies(card, element);
  return { card, element, replies, calls, attributes, finish: () => finish };
}

test("the configured sentences are cleaned, unique and limited", () => {
  assert.deepEqual(c300xQuickReplies({}), []);
  assert.deepEqual(c300xQuickReplies({ quick_replies: "Please wait." }), []);
  assert.deepEqual(
    c300xQuickReplies({ quick_replies: [" Please  wait. ", "", 7, "Please wait.", "x".repeat(201), "Later."] }),
    ["Please wait.", "Later."],
  );
  const many = Array.from({ length: 9 }, (_item, index) => `Sentence ${index}`);
  assert.equal(c300xQuickReplies({ quick_replies: many }).length, C300X_QUICK_REPLY_LIMIT);
});

test("a ringing call shows one button per sentence and a tap replies to that call", async () => {
  const { card, element, replies, calls, finish } = lab();
  replies.render();
  assert.equal(element.hidden, false);
  assert.deepEqual(element.children.map((button) => button.textContent), ["Please wait.", "Leave it at the door."]);
  const tapped = element.children[1].click();
  assert.deepEqual(calls, [[
    "bticino_c300x", "reply_to_call",
    { entity_id: "camera.door", call_id: "0badc0de-1", message: "Leave it at the door." },
    undefined, false, true,
  ]]);
  // While Home Assistant speaks: the notice says so and no second reply starts.
  assert.equal(card._notice, "reply_sending");
  assert.equal(replies.pending, "0badc0de-1");
  assert.ok(element.children.every((button) => button.disabled));
  await element.children[0].click();
  assert.equal(calls.length, 1);
  finish().resolve({ response: { played: true, duration: 2.1 } });
  await tapped;
  assert.equal(card.temporary, "reply_sent");
  assert.equal(card._error, "");
  assert.equal(replies.pending, "");
});

test("the buttons exist only for a ring at the station card that can be replied to", () => {
  for (const change of [
    (l) => { l.attributes.call_state = "answered"; },
    (l) => { l.attributes.call_state = "viewing"; },
    (l) => { delete l.attributes.call_id; },
    (l) => { l.card._config = {}; },
    (l) => { l.card._isHomeCallMode = () => true; },
    (l) => { l.card._sourceRole = () => "unit"; },
    (l) => { l.card._handoff = {}; },
    (l) => { l.card._hass.services = { bticino_c300x: {} }; },
    // The station runs a codec Home Assistant cannot speak in, or has not named its codec.
    (l) => { l.attributes.quick_reply_supported = false; },
    (l) => { delete l.attributes.quick_reply_supported; },
  ]) {
    const l = lab();
    l.replies.render();
    assert.equal(l.element.hidden, false);
    change(l);
    l.replies.render();
    assert.equal(l.element.hidden, true);
    assert.deepEqual(l.element.children, []);
  }
});

test("a button of an earlier ring does not reply to the next one", async () => {
  const { element, replies, calls, attributes } = lab();
  replies.render();
  const stale = element.children[0];
  attributes.call_id = "0badc0de-2";
  await stale.click();
  assert.deepEqual(calls, []);
  replies.render();
  element.children[0].click();
  assert.equal(calls[0][2].call_id, "0badc0de-2");
});

test("a refused reply shows the error of the action and frees the buttons", async () => {
  const { card, element, replies, finish } = lab();
  replies.render();
  const tapped = element.children[0].click();
  finish().reject({ message: "The text-to-speech engine made no sound." });
  await tapped;
  assert.equal(card._error, "The text-to-speech engine made no sound.");
  assert.equal(card._notice, "");
  assert.equal(replies.pending, "");
  assert.ok(element.children.every((button) => !button.disabled));
});

test("a refused reply is shown in the language of Home Assistant", async () => {
  const { card, element, replies, finish } = lab();
  const asked = [];
  card._hass.loadBackendTranslation = async (...args) => {
    asked.push(args);
    return (key, values) => key === "component.bticino_c300x.exceptions.reply_language_unsupported.message"
      ? `Die Sprache ${values.language} geht nicht.` : "";
  };
  replies.render();
  let tapped = element.children[0].click();
  finish().reject({
    message: "Validation error: The engine cannot speak the language nl.", translation_domain: "bticino_c300x",
    translation_key: "reply_language_unsupported", translation_placeholders: { language: "nl" },
  });
  await tapped;
  assert.deepEqual(asked, [["exceptions", "bticino_c300x"]]);
  assert.equal(card._error, "Die Sprache nl geht nicht.");
  // A text Home Assistant does not have: its English message.
  tapped = element.children[0].click();
  finish().reject({ message: "Not known.", translation_domain: "bticino_c300x", translation_key: "other" });
  await tapped;
  assert.equal(card._error, "Not known.");
});

test("a call that ended before the reply is said so, and a replaced card stays untouched", async () => {
  const first = lab();
  first.replies.render();
  const tapped = first.element.children[0].click();
  first.finish().resolve({ response: { played: false, duration: 0 } });
  await tapped;
  assert.equal(first.card.temporary, "reply_call_ended");

  const second = lab();
  second.replies.render();
  const later = second.element.children[0].click();
  second.card._lifecycle = {};
  second.card._notice = "other";
  second.finish().reject(new Error("late"));
  await later;
  assert.equal(second.card._error, "");
  assert.equal(second.card._notice, "other");
});
