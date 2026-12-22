import assert from "node:assert/strict";
import test from "node:test";
import { C300X_MEDIA_TRANSLATIONS } from "../../custom_components/bticino_c300x/frontend/c300x-media-translations.js";

// Just enough DOM for the panel: its buttons, status line and three sliders.
class Node extends EventTarget {
  hidden = false;
  disabled = false;
  textContent = "";
  value = "";
  dataset = {};
  attributes = new Map();
  setAttribute(key, value) { this.attributes.set(key, String(value)); }
  getAttribute(key) { return this.attributes.get(key) ?? null; }
}
function shadowRoot() {
  const nodes = {button: new Node(), section: new Node(), p: new Node(), "#reset": new Node()};
  const inputs = ["brightness", "contrast", "saturation"].map(key => {
    const input = new Node(), label = new Node();
    input.dataset.key = key;
    input.parentElement = label;
    input.previousElementSibling = new Node();
    label.firstElementChild = new Node();
    return input;
  });
  return {set innerHTML(_html) {}, querySelector: selector => nodes[selector], querySelectorAll: () => inputs};
}
globalThis.HTMLElement = class extends EventTarget {
  attachShadow() { return this.shadowRoot = shadowRoot(); }
};
globalThis.customElements = { get() {}, define() {} };
const { C300XPictureControls } = await import("../../custom_components/bticino_c300x/frontend/c300x-picture-controls.js");
const tick = () => new Promise(setImmediate);
const STATION = {brightness: 50, contrast: 50, saturation: 50};

function panel(language, answer) {
  const calls = [];
  const hass = {language, callWS: async message => {
    calls.push(message.service_data);
    return {response: answer(message.service_data)};
  }};
  const controls = new C300XPictureControls();
  controls.configure(hass, "camera.door", "ring");
  return {controls, calls};
}

test("the reset button is named in every card language", () => {
  for (const language of Object.keys(C300X_MEDIA_TRANSLATIONS)) {
    const {controls} = panel(language, () => STATION);
    assert.equal(controls.resetButton.textContent, C300X_MEDIA_TRANSLATIONS[language].picture_reset);
    assert.ok(controls.resetButton.textContent && controls.resetButton.textContent !== "picture_reset");
  }
  assert.equal(C300X_MEDIA_TRANSLATIONS.de.picture_reset, "Zurücksetzen");
});

test("reset asks Home Assistant to forget the kept values and shows the station's", async () => {
  const kept = {brightness: 70, contrast: 50, saturation: 30};
  const {controls, calls} = panel("en", data => (data.reset ? STATION : kept));
  controls.button.onclick();
  await tick();
  assert.deepEqual(controls.inputs.map(input => input.value), [70, 50, 30]);
  controls.resetButton.onclick();
  assert.ok(controls.resetButton.disabled);
  await tick();
  assert.deepEqual(calls, [{entity_id: "camera.door"}, {entity_id: "camera.door", reset: true}]);
  assert.deepEqual(controls.inputs.map(input => input.value), [50, 50, 50]);
  assert.equal(controls.resetButton.disabled, false);
  assert.equal(controls.status.textContent, "");
});

test("a reset that only forgot reads what the station shows", async () => {
  const {controls, calls} = panel("en", data => (data.reset ? {} : STATION));
  controls.button.onclick();
  await tick();
  controls.resetButton.onclick();
  await tick();
  assert.deepEqual(calls.slice(1), [{entity_id: "camera.door", reset: true}, {entity_id: "camera.door"}]);
  assert.deepEqual(controls.inputs.map(input => input.value), [50, 50, 50]);
});
