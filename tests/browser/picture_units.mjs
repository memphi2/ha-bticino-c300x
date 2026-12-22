import assert from "node:assert/strict";

// The picture controls and the card's media toolbar on their own: one blank
// page per case in the shared browser. A check waits for the state it names,
// never for a clock; a check that something did NOT happen runs after one
// task turn, when every promise reaction of the reply before it has run.
function pageHelpers() {
  window.check = (test, name) => { if (!test) throw Error("check failed: " + name); };
  window.until = async (test, name) => {
    for (let i = 0; i < 500; i++) {
      if (test()) return;
      await new Promise(r => setTimeout(r, 10));
    }
    throw Error("timed out waiting for: " + name);
  };
  window.turn = () => new Promise(r => setTimeout(r));
}

async function errorsAreToldApart() {
  await import("/frontend/c300x-picture-controls.js");
  const { C300X_MEDIA_TRANSLATIONS: T } = await import("/frontend/c300x-media-translations.js");
  for (const lang of Object.keys(T))
    for (const key of ["picture_not_applied", "picture_busy", "picture_unavailable"]) check(T[lang][key], lang + key);
  const el = document.createElement("c300x-picture-controls");
  document.body.append(el);
  const replies = [];
  const hass = {language: "de", callWS() { return new Promise((ok, fail) => replies.push({ok, fail})); }};
  const agent = code => ({code: "home_assistant_error",
    message: "C300X picture controls: device agent returned HTTP 409: " + code});
  const status = () => el.shadowRoot.querySelector("p").textContent;
  const ranges = () => [...el.shadowRoot.querySelectorAll("input")];
  const shown = () => ranges().every(r => !r.parentElement.hidden && !r.disabled);
  const gone = () => ranges().every(r => r.parentElement.hidden);
  el.configure(hass, "entry", "on_demand");
  el.button.click();
  replies.shift().ok({response: {brightness: 40, contrast: 50, saturation: 60}});
  const brightness = el.shadowRoot.querySelector("[data-key=brightness]");
  await until(() => shown() && brightness.value === "40", "first values");
  brightness.value = "90"; brightness.dispatchEvent(new Event("change"));
  replies.shift().fail(agent("picture_not_applied"));
  await until(() => status() === T.de.picture_not_applied && shown() && brightness.value === "40", "not applied");
  brightness.value = "70"; brightness.dispatchEvent(new Event("change"));
  replies.shift().fail(agent("media_busy"));
  await until(() => status() === T.de.picture_busy && shown() && brightness.value === "40", "busy");
  brightness.value = "70"; brightness.dispatchEvent(new Event("change"));
  replies.shift().fail(agent("picture_controls_unavailable"));
  await until(() => status() === T.de.picture_unavailable && gone(), "unavailable");
  el.button.click(); el.button.click();
  replies.shift().fail(agent("media_busy"));
  await until(() => status() === T.de.picture_busy && gone(), "busy without values");
  el.button.click(); el.button.click();
  replies.shift().fail(new Error("socket closed"));
  await until(() => status() === T.de.picture_unavailable && gone(), "other error");
  check(!replies.length, "one request per step");
}

async function slidersSubmitOnRelease() {
  await import("/frontend/c300x-picture-controls.js");
  const el = document.createElement("c300x-picture-controls");
  document.body.append(el);
  const sent = [];
  let reply;
  const hass = {language: "de", callWS(msg) { sent.push(msg); return new Promise(r => { reply = r; }); }};
  el.configure(hass, "entry", "ring");
  check(!sent.length, "no request before the button");
  el.button.click();
  check(sent.length === 1 && sent[0].service === "camera_picture" && sent[0].service_data.entity_id === "entry",
    "the button reads the values");
  reply({response: {brightness: 30, contrast: 40, saturation: 50}});
  const range = el.shadowRoot.querySelector("[data-key=contrast]");
  await until(() => !range.disabled && range.value === "40", "values shown");
  range.value = "20"; range.dispatchEvent(new Event("input"));
  check(sent.length === 1, "dragging sends nothing");
  range.dispatchEvent(new Event("change"));
  check(sent[1].service_data.control === "contrast" && sent[1].service_data.value === 20 && range.disabled,
    "the release sends the value");
  el.configure(hass, "entry", "on_demand");
  reply({response: {brightness: 50, contrast: 20, saturation: 10}});
  await turn();
  check(!el.hidden && el.panel.hidden && sent.length === 2 && !el.values && range.disabled,
    "a late reply after a session change is ignored");
  el.button.click();
  check(sent.length === 3 && sent[2].service === "camera_picture", "the new session reads again");
  el.configure(hass, "entry", null);
  reply({response: {brightness: 50, contrast: 20, saturation: 10}});
  await turn();
  check(el.hidden && el.panel.hidden, "a late reply after the session ended is ignored");
}

// The card configures the controls on every Home Assistant update.
async function domWrittenOnlyForAChange() {
  await import("/frontend/c300x-picture-controls.js");
  const { C300X_MEDIA_TRANSLATIONS: T } = await import("/frontend/c300x-media-translations.js");
  const el = document.createElement("c300x-picture-controls");
  document.body.append(el);
  const observed = {attributes: true, childList: true, characterData: true, subtree: true};
  const observer = new MutationObserver(() => {});
  observer.observe(el, observed);
  observer.observe(el.shadowRoot, observed);
  const writes = run => { observer.takeRecords(); run(); return observer.takeRecords().length; };
  const labels = () => [el.button.title, el.button.getAttribute("aria-label"),
    ...el.inputs.map(input => input.parentElement.firstElementChild.textContent), el.resetButton.textContent].join("|");
  const expected = lang => [T[lang].picture, T[lang].picture, T[lang].brightness, T[lang].contrast,
    T[lang].saturation, T[lang].picture_reset].join("|");
  const hass = {language: "de", callWS: async () => ({response: {brightness: 50, contrast: 50, saturation: 50}})};
  check(writes(() => el.configure(hass, "entry", "ring")) > 0 && labels() === expected("de") && !el.hidden, "first");
  check(writes(() => el.configure(hass, "entry", "ring")) === 0, "same object");
  check(writes(() => el.configure({...hass}, "entry", "ring")) === 0, "same values");
  // Title, its label, three slider names and the reset button.
  check(writes(() => el.configure({...hass, language: "en"}, "entry", "ring")) === 6
    && labels() === expected("en"), "language");
  // A session change also closes the panel, which writes its own state.
  check(writes(() => el.configure({...hass, language: "en"}, "entry", null)) > 0 && el.hidden, "session ends");
  check(writes(() => el.configure({...hass, language: "en"}, "entry", null)) === 0 && el.hidden, "still ended");
  check(writes(() => el.configure({...hass, language: "en"}, "entry", "ring")) > 0 && !el.hidden, "session back");
}

async function panelSurface(live) {
  await import("/frontend/c300x-picture-controls.js");
  const el = document.createElement("c300x-picture-controls");
  el.toggleAttribute("live", live);
  document.body.append(el);
  el.configure({language: "en", callWS: async () => ({response: {brightness: 50, contrast: 50, saturation: 50}})},
    "entry", "ring");
  el.button.click();
  await until(() => !el.panel.hidden && !el.inputs[0].disabled, "open");
  const style = getComputedStyle(el.panel);
  const alpha = (/rgba?\(([^)]*)\)/.exec(style.backgroundColor)?.[1].split(/[\s,/]+/).filter(Boolean)[3]) ?? "1";
  const surface = live
    ? Number(alpha) > 0 && Number(alpha) <= 0.6 && style.textShadow !== "none"
    : alpha === "1" && style.backgroundColor === "rgb(32, 33, 36)" && style.textShadow === "none";
  check(surface, "surface " + style.backgroundColor);
}

// How the open panel can close without its button: the stream ends (and a new
// one starts), the stream changes, the archive is browsed, or the card leaves
// the page.
const PANEL_CLOSES = {
  button: t => t.picture.button.click(),
  stream_end: t => {
    t.card._webrtc = null; t.state("idle"); t.media.configure();
    t.card._webrtc = {remoteStream: t.stream}; t.state("ring_active"); t.media.configure();
  },
  stream_switch: t => { t.state("on_demand_active"); t.media.configure(); },
  browsing: t => {
    t.controls.history.selected = {id: "clip", kind: "video", at: 1700000000, expires_at: 4e9};
    t.media.configure();
  },
  disconnect: t => { t.host.remove(); document.body.append(t.host); t.media.configure(); },
};

// A short picture puts the panel over the toolbar's volume controls.
async function toolbarUnderPanel(path, close) {
  const { C300XCardMedia } = await import("/frontend/c300x-card-media.js");
  const host = document.createElement("div");
  const root = host.attachShadow({mode: "open"});
  root.innerHTML = `<div style="position:relative;width:320px;height:180px">
    <c300x-media-controls></c300x-media-controls><c300x-picture-controls hidden></c300x-picture-controls></div>`;
  document.body.append(host);
  const stream = {getVideoTracks: () => [{readyState: "live"}], getAudioTracks: () => [{}]};
  let attributes = {media_state: path === "browsing" ? "on_demand_active" : "ring_active",
    picture_controls_supported: true, picture_controls_scope: "ring_and_on_demand"};
  const card = {shadowRoot: root, _config: {}, _lifecycle: {}, _webrtc: {remoteStream: stream},
    _hass: {language: "en", callWS: async () => ({response: {brightness: 50, contrast: 50, saturation: 50}})},
    _entryId: () => "entry", _resolvedCameraEntityId: () => "camera.door", _isHomeCallMode: () => false,
    _scheduleUpdate() {}, _cameraEntity: () => ({state: "streaming", attributes})};
  const media = new C300XCardMedia(card);
  media.configure();
  const controls = root.querySelector("c300x-media-controls");
  const picture = root.querySelector("c300x-picture-controls");
  const toolbar = controls.shadowRoot.querySelector(".toolbar");
  const focusable = () => [".mute", ".volume"].every(selector => {
    const node = controls.shadowRoot.querySelector(selector);
    node.focus();
    const focused = controls.shadowRoot.activeElement === node;
    node.blur();
    return focused;
  });
  const shown = () => !toolbar.hidden && getComputedStyle(toolbar).visibility === "visible" && focusable();
  const hidden = () => getComputedStyle(toolbar).visibility === "hidden" && !focusable();
  check(!picture.hidden && picture.panel.hidden && shown(), "toolbar before the panel");
  picture.button.click();
  await until(() => !picture.panel.hidden && hidden(), "toolbar under the open panel");
  check(picture.hasAttribute("live")
    && getComputedStyle(picture.panel).backgroundColor === "rgba(32, 33, 36, 0.5)", "live panel see-through");
  new Function("t", `(${close})(t)`)({picture, card, media, controls, host, stream,
    state: value => { attributes = {...attributes, media_state: value}; }});
  await until(() => picture.panel.hidden && getComputedStyle(toolbar).visibility === "visible",
    "toolbar after the close");
  // The next stream must find the toolbar, not a leftover hidden one.
  card._webrtc = {remoteStream: stream}; attributes = {...attributes, media_state: "ring_active"};
  controls.history.selected = null; media.configure();
  await until(() => !picture.hidden && picture.panel.hidden && shown(), "toolbar for the next stream");
}

export async function checkPictureUnits(browser, origin) {
  const cases = [
    ["errors are told apart", errorsAreToldApart],
    ["sliders submit on release, late replies are ignored", slidersSubmitOnRelease],
    ["DOM written only for a change", domWrittenOnlyForAChange],
    ["opaque panel without a live picture", panelSurface, false],
    ["see-through panel over a live picture", panelSurface, true],
    ...Object.entries(PANEL_CLOSES).map(([path, close]) =>
      [`toolbar hidden under the open panel until ${path} closes it`, toolbarUnderPanel, path, close.toString()]),
  ];
  for (const [name, run, ...args] of cases) {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => { if (message.type() === "error") errors.push(message.text()); });
    try {
      await page.evaluateOnNewDocument(pageHelpers);
      await page.goto(`${origin}/blank.html`);
      await page.bringToFront();
      try {
        await page.evaluate(run, ...args);
      } catch (error) {
        throw new Error(`Picture unit "${name}": ${error.message}`);
      }
      assert.deepEqual(errors, [], `Picture unit "${name}": page errors`);
    } finally {
      await page.close();
    }
  }
  console.log(`Picture units: ${cases.length} cases (error codes, release submit, late replies, DOM writes, panel surface, toolbar under the panel for ${Object.keys(PANEL_CLOSES).length} close paths)`);
}
