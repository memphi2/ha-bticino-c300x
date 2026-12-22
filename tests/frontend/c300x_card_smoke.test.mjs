import assert from "node:assert/strict";
import test from "node:test";

function installFakeDom() {
  const registry = new Map();
  const globalListeners = new Map();

  class FakeElement {
    replaceChildren() {}

    constructor(selector = "") {
      this.selector = selector;
      this.attributes = new Map();
      const classes = new Set();
      this.classList = {
        toggle(name, force) {
          const enabled = force ?? !classes.has(name);
          if (enabled) classes.add(name);
          else classes.delete(name);
          return enabled;
        },
        contains: (name) => classes.has(name),
      };
      this.disabled = false;
      this.listeners = new Map();
      this.readyState = 0;
      this.srcObject = null;
      this.style = {};
      this.textContent = "";
    }

    addEventListener(type, listener) {
      this.listeners.set(type, listener);
    }

    removeEventListener(type, listener) {
      if (this.listeners.get(type) === listener) {
        this.listeners.delete(type);
      }
    }

    dispatch(type) {
      return this.listeners.get(type)?.({ stopPropagation() {} });
    }

    play() {
      return Promise.resolve();
    }

    configure(value) { this.configuration = value; }
    clearMedia() { this.browsing = false; this.cleared = true; }
    deactivate() { this.clearMedia(); this.deactivated = true; }

    querySelector(selector) {
      return this.children?.get(selector) || null;
    }

    append(el) { this.lastChild = el; el.parentElement = this; }
    remove() { if (this.parentElement?.lastChild === this) this.parentElement.lastChild = null; }

    setAttribute(name, value) {
      this.attributes.set(name, value);
    }

    removeAttribute(name) {
      this.attributes.delete(name);
    }
  }

  class FakeShadowRoot extends FakeElement {
    set innerHTML(value) {
      this.html = value;
      this.children = new Map(
        [
          "video",
          ".transition-video",
          "audio",
          ".media",
          ".empty",
          ".snapshot-preview",
          ".body",
          ".row-action",
          ".action-icon",
          ".home-action",
          ".home-action-icon",
          ".mic-action",
          ".mic-icon",
          ".door-action",
          ".light-action",
          ".device-actions",
          ".title",
          ".secondary",
          ".readiness",
          ".readiness-icon",
          ".readiness-text",
          "c300x-media-controls",
          "ha-card",
          "dialog",
          ".session-panel",
          ".event-history",
        ].map((selector) => [selector, new FakeElement(selector)]),
      );
    }

    get innerHTML() {
      return this.html;
    }
  }

  globalThis.HTMLElement = class {
    style = {
      properties: new Map(),
      setProperty(name, value) { this.properties.set(name, value); },
      removeProperty(name) { this.properties.delete(name); },
    };

    attachShadow() {
      this.shadowRoot = new FakeShadowRoot();
      return this.shadowRoot;
    }
  };
  globalThis.customElements = {
    define(name, element) {
      registry.set(name, element);
    },
    get(name) {
      return registry.get(name);
    },
  };
  globalThis.document = {
    createElement(name) {
      return new FakeElement(name);
    },
  };
  globalThis.Event = class {
    constructor(type) {
      this.type = type;
    }
  };
  globalThis.addEventListener = (type, listener) => {
    const listeners = globalListeners.get(type) || new Set();
    listeners.add(listener);
    globalListeners.set(type, listeners);
  };
  globalThis.removeEventListener = (type, listener) => {
    const listeners = globalListeners.get(type);
    listeners?.delete(listener);
  };
  globalThis.dispatchEvent = (event) => {
    for (const listener of globalListeners.get(event?.type) || []) {
      listener.call(globalThis, event);
    }
    return true;
  };
  globalThis.HTMLMediaElement = { HAVE_CURRENT_DATA: 2 };
  globalThis.history = { pushState() {} };
  globalThis.window = globalThis;
  globalThis.window.customCards = [];
  globalThis.window.clearTimeout = clearTimeout;
  globalThis.window.setTimeout = setTimeout;
  delete globalThis.requestAnimationFrame;
  delete globalThis.cancelAnimationFrame;

  return registry;
}

test("diagnostics binds one station and forgets stale observations", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?diagnostics");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({card_type:"diagnostics", entry_id:"a", entity:"sensor.renamed"});
  const panel = card.shadowRoot.querySelector(".session-panel");
  const nodes = [], create = document.createElement;
  document.createElement = tag => {
    const node = create(tag);
    nodes.push(node);
    return node;
  };
  panel.replaceChildren = () => { nodes.length = 0; };
  const text = () => nodes.map(n => n.textContent).join("|");
  const row = {platform:"bticino_c300x", translation_key:"active_session", config_entry_id:"a"};
  const sensor = {state:"outdoor_call",attributes:{phase:"ringing", unit:"21",
    previous_session:{kind:"view",unit:"20",duration_seconds:0,end_reason:"timeout"}}};
  const h = {states:{"sensor.renamed":sensor,
    "sensor.call":{state:"idle",attributes:{code:0}}, "sensor.other":{state:"foreign"}},
    entities:{"sensor.renamed":row, "sensor.other":{...row,translation_key:"station_call_state",config_entry_id:"b"},
      "sensor.call":{...row,translation_key:"station_call_state"}},
    formatEntityState: (_, value) => "state:" + value};
  try {
    card.hass = h;
    assert.match(text(), /state:outdoor_call.*ringing.*21.*state:idle \(0\).*previous session.*state:view.*20.*0 s.*timeout/);
    assert.doesNotMatch(text(), /foreign/);
    card.hass = {...h,states:{...h.states,"sensor.call":{state:"conversation",attributes:{code:6}}}};
    assert.match(text(), /state:conversation \(6\)/);
    assert.equal(card.shadowRoot.querySelector("dialog").hidden, true);
    assert.equal(card.getGridOptions().rows, "auto");
    card.hass = {...h,states:{"sensor.renamed":{state:"idle",attributes:{}}}};
    assert.match(text(), /state:idle/);
    assert.doesNotMatch(text(), /timeout|ringing/);
    card.hass = {...h,states:{"sensor.renamed":{...sensor,state:"unavailable"}}};
    assert.match(text(), /Unavailable/);
    card.hass = {...h,entities:{"sensor.renamed":{...row,config_entry_id:"b"}}};
    assert.doesNotMatch(text(), /timeout|ringing/);
    card.setConfig({card_type:"station"});
    assert.equal(panel.hidden, true);
    assert.equal(card.shadowRoot.querySelector("dialog").hidden, false);
  } finally { card.disconnectedCallback(); }
});

test("a bare card asks for a station camera and disables actions when a second station is offline", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?station-choice");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const h = fakeHass();
  h.entities["camera.offline_station"] = {platform: "bticino_c300x", translation_key: "doorbell_camera",
    config_entry_id: "entry-offline", device_id: "station-offline"};
  card.setConfig({});
  card.hass = h;
  try {
    assert.match(card._secondaryEl.textContent, /choose a station camera/i);
    assert.equal(card._doorButtonEl.disabled, true);
    assert.equal(card._actionButtonEl.disabled, true);
  } finally { card.disconnectedCallback(); }
});

test("an explicitly selected independent camera uses its own HA viewer, never station actions", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?independent");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const h = fakeHass();
  h.entities["camera.drive"] = {platform: "onvif", device_id: "drive"};
  h.states["camera.drive"] = {state: "idle", attributes: {friendly_name: "Drive", entity_picture: "/api/camera_proxy/camera.drive"}};
  card.setConfig({entity: "camera.drive", mode: "home_call"});
  card.hass = h;
  const events = [];
  card.dispatchEvent = e => events.push(e);
  try {
    assert.equal(card._titleEl.textContent, "Drive");
    assert.equal(card._snapshotEl.src, h.states["camera.drive"].attributes.entity_picture);
    assert.equal(card._homeActionButtonEl.classList.contains("hidden"), true);
    assert.equal(card._doorButtonEl.classList.contains("hidden"), true);
    assert.equal(card._cardMedia.controls.configuration.enabled, false);
    await card._actionButtonEl.dispatch("click");
    assert.equal(events.at(-1)?.type, "hass-more-info");
    assert.deepEqual(events.at(-1)?.detail, {entityId: "camera.drive"});
    assert.equal(await card._startTalkback(), false);
  } finally { card.disconnectedCallback(); }
});

test("ring unlock uses only the rendered confirmed caller and never retries a physical press", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?ring-unlock");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const h = fakeHass();
  const camera = "camera.bticino_c300x_doorbell_camera";
  const a = h.states[camera].attributes;
  Object.assign(a, {call_kind: "ring", call_id: "aabbccdd-1", call_state: "ringing", call_attribution: "caller_frame",
    call_unit: "22_1", door_entity_id: "button.side"});
  h.entities["button.side"] = {platform: "bticino_c300x", translation_key: "door", device_id: "unit22"};
  h.devices.unit22 = {via_device_id: "device-1", config_entry_id: "entry-1"};
  h.states["button.side"] = {state: "unknown", attributes: {unit_id: "22_1"}};
  const calls = [];
  h.services = {bticino_c300x: {unlock_call: {}}};
  h.callService = async (...args) => { calls.push(args); throw new Error("call ended"); };
  card.setConfig({entity: camera});
  card.hass = h;
  try {
    await card._doorButtonEl.dispatch("click");
    assert.deepEqual(calls, [["bticino_c300x", "unlock_call", {entity_id: "button.side", call_id: "aabbccdd-1"}]]);
    a.call_id = "aabbccdd-2";
    await card._doorButtonEl.dispatch("click");
    assert.equal(calls.length, 1, "unrendered replacement caller");
    a.call_attribution = "default_fallback";
    card.hass = h;
    assert.equal(card._doorButtonEl.disabled, true);
    await card._doorButtonEl.dispatch("click");
    assert.equal(calls.length, 1);
  } finally { card.disconnectedCallback(); }
});

test("a rendered named physical action cannot move to a sibling station behind the same router", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?router-sibling");
  const h = fakeHass(), calls = [];
  h.devices["device-1"].via_device_id = "router";
  h.devices["device-1"].identifiers = [["bticino_c300x", "front"]];
  h.devices.sibling = {...h.devices["device-1"]};
  h.entities["camera.sibling"] = {...h.entities[stationCamera], device_id: "sibling"};
  h.callService = async (...args) => calls.push(args);
  const card = new (registry.get("c300x-doorbell-call-card"))();
  try {
    for (const [key, type] of [["door_unlock", "lock"], ["stair_light", "stair_light"]]) {
      const id = "button.named_" + key;
      h.entities[id] = {platform: "bticino_c300x", device_id: "device-1"};
      h.states[id] = {state: "unknown", attributes: {activation_id: "42", activation_type: type}};
      card.setConfig({entity: stationCamera, [key + "_entity"]: id});
      card.hass = h;
      const button = key === "door_unlock" ? card._doorButtonEl : card._lightButtonEl;
      assert.equal(button.disabled, false);
      await button.dispatch("click");
      assert.deepEqual(calls.splice(0), [["button", "press", {entity_id: id}]]);
      h.devices.accessory = {config_entry_id: "entry-1", via_device_id: "device-1",
        identifiers: [["bticino_c300x", `front:accessory:${type}:21#2`]]};
      h.entities[id].device_id = "accessory";
      Object.assign(h.states[id].attributes, {source: "station", address: "21#2", unit: null});
      card.hass = h;
      assert.equal(button.disabled, false);
      await button.dispatch("click");
      assert.deepEqual(calls.splice(0), [["button", "press", {entity_id: id}]]);
      h.devices.accessory.via_device_id = "sibling";
      await button.dispatch("click");
      assert.deepEqual(calls, [], "recheck the rendered accessory's station on click");
      h.entities[id].device_id = "sibling";
      await button.dispatch("click");
      assert.deepEqual(calls, []);
      card.hass = h;
      assert.equal(button.disabled, true);
    }
  } finally { card.disconnectedCallback(); }
});

test("pinned entrance guards idle activation, ring handoff and stop against the exact source", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?pin");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const h = fakeHass();
  const media = "camera.bticino_c300x_doorbell_camera";
  h.devices.front = {config_entry_id: "entry-1", via_device_id: "device-1"};
  h.devices.side = {...h.devices.front};
  h.entities["camera.side"] = {platform: "bticino_c300x", device_id: "side", translation_key: "unit_camera"};
  h.entities["button.side"] = {...h.entities["camera.side"], translation_key: "door"};
  h.states["camera.side"] = {state: "idle", attributes: {friendly_name: "Side", unit_id: "22", entity_picture: "/api/camera_proxy/camera.side"}};
  h.states["button.side"] = {state: "unknown", attributes: {unit_id: "22", lock_name: "Gate"}};
  const attrs = h.states[media].attributes;
  h.devices["device-1"].via_device_id = "router";
  attrs.default_unit = "20";
  h.services = {bticino_c300x: {activate_doorbell_video: {}, answer_call: {}, hangup_call: {}, unlock_call: {}}};
  const calls = [];
  h.callService = async (...args) => calls.push(args);
  card.setConfig({entity: media, unit_id: "22"});
  card.hass = h;
  try {
    assert.equal(card._titleEl.textContent, "Side");
    assert.equal(card._actionButtonEl.hidden, true);
    h.states["camera.side"].attributes.on_demand_supported = true;
    card.hass = h;
    assert.equal(card._actionButtonEl.hidden, true, "unit activation alone proves no scoped receiving path");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls, []);
    assert.equal(await card._startTalkback(), false);
    Object.assign(attrs, {media_state: "ring_pending", media_primary_action: "answer_ring", call_id: "aabbccdd-1",
      call_kind: "ring", call_state: "ringing", call_unit: "20", call_attribution: "caller_frame", door_entity_id: "button.front"});
    card.hass = h;
    await card._doorButtonEl.dispatch("click");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls, []);
    Object.assign(attrs, {call_unit: "22", call_attribution: "default_fallback", door_entity_id: "button.side"});
    card.hass = h;
    assert.equal(card._doorButtonEl.disabled, true);
    assert.equal(card._actionButtonEl.hidden, true);
    attrs.call_attribution = "caller_frame";
    card.hass = h;
    h.entities["button.side"].config_entry_id = "foreign-entry";
    await card._doorButtonEl.dispatch("click");
    assert.deepEqual(calls, [], "even the exact child cannot authorize a foreign entity owner");
    delete h.entities["button.side"].config_entry_id;
    await card._doorButtonEl.dispatch("click");
    assert.deepEqual(calls.pop(), ["bticino_c300x", "unlock_call", {entity_id: "button.side", call_id: "aabbccdd-1"}]);
    assert.equal(card._actionButtonEl.title, "Answer");
    card._ensureDoorbellPreview = () => {};
    card._startTalkback = async () => true;
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls.splice(0), [["bticino_c300x", "answer_call", {device_id: "side", call_id: "aabbccdd-1"}]]);
    assert.equal(card._sourceRole(), "media");
    Object.assign(attrs, {call_state: "answered", media_state: "ring_active", media_primary_action: "hangup"});
    card.hass = h;
    const webrtc = card._webrtc;
    const handoff = card._handoff;
    card.setConfig(structuredClone({entity: media, unit_id: "22"}));
    assert.equal(card._webrtc, webrtc, "Lovelace must not tear down an answered call for unchanged YAML");
    assert.equal(card._handoff, handoff);
    for (const wrongDevice of [h.entities[media].device_id, "front"]) {
      h.entities["button.side"].device_id = wrongDevice;
      await card._doorButtonEl.dispatch("click");
      card.hass = h;
      assert.equal(card._doorButtonEl.disabled, true, "handoff cannot adopt a door moved off the caller's device");
      assert.deepEqual(calls, []);
    }
    h.entities["button.side"].device_id = "side";
    card.hass = h;
    assert.equal(card._doorButtonEl.disabled, false);
    assert.equal(card._actionButtonEl.title, "Hang Up");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls.splice(0), [["bticino_c300x", "hangup_call", {device_id: "side", call_id: "aabbccdd-1"}]]);
    Object.assign(attrs, {call_kind: "view", call_state: "viewing", call_id: "aabbccdd-2", media_state: "on_demand_active", media_primary_action: "stop_stream", video_owner: "agent"});
    card.hass = h;
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls, []);
    assert.equal(card._sourceRole(), "unit", "ended/replaced call restores original pin before offering an idle stream");
    card.setConfig({entity: "camera.side"});
    assert.equal(card._homeActionButtonEl.disabled, true);
    assert.equal(card._titleEl.textContent, "Side");
    card.setConfig({entity: media, source_id: "tvcc_81"});
    assert.equal(card._actionButtonEl.hidden, true, "no shared fallback for an unguarded native source");
    assert.equal(card._doorButtonEl.disabled, true);
  } finally { card.disconnectedCallback(); }
});

test("a newer subscription snapshot controls routing across stale hass updates and handoff", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?event-door");
  const media = "camera.bticino_c300x_doorbell_camera";
  for (const selected of [media, "camera.side"]) {
    const card = new (registry.get("c300x-doorbell-call-card"))();
    const h = fakeHass();
    const foot = h.states[media];
    Object.assign(foot.attributes, {default_unit: "20", door_entity_id: "button.front"});
    foot.last_updated = "2026-11-28T10:00:00.000001+00:00";
    for (const [d, unit] of [["front", "20"], ["side", "21"]]) {
      h.devices[d] = {config_entry_id: "entry-1", via_device_id: "device-1"};
      h.entities["button."+d] = {platform: "bticino_c300x", translation_key: "door", device_id: d};
      h.states["button."+d] = {state: "unknown", attributes: {unit_id: unit}};
    }
    h.entities["camera.side"] = {...h.entities["button.side"], translation_key: "unit_camera"};
    h.states["camera.side"] = {state: "idle", attributes: {unit_id: "21"}};
    const ring = {...foot, last_updated: "2026-11-28T10:00:00.000002+00:00",
      attributes: {...foot.attributes, call_unit: "21", call_attribution: "caller_frame", call_kind: "ring",
        call_id: "aabbccdd-1", call_state: "ringing", door_entity_id: "button.side", media_state: "ring_pending", media_primary_action: "answer_ring"}};
    const calls = [];
    h.services = {bticino_c300x: {unlock_call: {}}};
    h.callService = async (...args) => calls.push(args);
    card.setConfig({entity: selected});
    card._ensureDoorbellPreview = () => {};
    card.hass = h;
    try {
      card._handleStateChanged({data: {entity_id: media, new_state: ring}});
      card.hass = {...h};
      await card._doorButtonEl.dispatch("click");
      assert.deepEqual(calls, [["bticino_c300x", "unlock_call", {entity_id: "button.side", call_id: "aabbccdd-1"}]]);
      if (selected !== media) {
        assert.equal(card._actionButtonEl.title, "Answer");
        card._startTalkback = async () => true;
        await card._actionButtonEl.dispatch("click");
        assert.deepEqual(calls.pop(), ["bticino_c300x", "answer_call", {device_id: "side", call_id: "aabbccdd-1"}]);
        assert.equal(card._titleEl.textContent, "Station call");
        assert.equal(card._actionButtonEl.title, "Hang Up");
        card.hass = {...h};
        assert.equal(card._actionButtonEl.title, "Hang Up");
      }
      card._handleStateChanged({time_fired: "2026-11-28T10:00:01Z", data: {entity_id: media, new_state: null}});
      card.hass = {...h};
      await card._doorButtonEl.dispatch("click");
      assert.equal(calls.length, 1, "deleted camera must not revive its stale door");
    } finally { card.disconnectedCallback(); }
  }
});

test("a camera removed from hass cannot press its cached idle door", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?missing-observation");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const h = fakeHass();
  const id = "camera.bticino_c300x_doorbell_camera";
  h.states[id].attributes.door_entity_id = "button.front";
  h.devices.front = {config_entry_id: "entry-1", via_device_id: "device-1"};
  h.entities["button.front"] = {...h.entities[id], translation_key: "door", device_id: "front"};
  h.states["button.front"] = {state: "unknown", attributes: {}};
  const calls = [];
  h.callService = async (...args) => calls.push(args);
  card.setConfig({entity: id});
  card.hass = h;
  try {
    card._handleStateChanged({data: {entity_id: id, new_state: h.states[id]}});
    assert.equal(card._doorButtonEl.disabled, false);
    delete h.states[id];
    card.hass = {...h};
    await card._doorButtonEl.dispatch("click");
    assert.deepEqual(calls, []);
    assert.equal(card._doorButtonEl.disabled, true);
  } finally { card.disconnectedCallback(); }
});

const stationCamera = "camera.bticino_c300x_doorbell_camera";
function pinFixture() {
  const h = fakeHass();
  h.devices["device-1"].via_device_id = "router";
  const attrs = h.states[stationCamera].attributes;
  attrs.default_unit = "20";
  const calls = [], ws = [], offers = [], closed = [], peers = [];
  for (const [unit, name] of [["20", "front"], ["21", "garten"], ["22", "garage"]]) {
    h.devices[name] = {config_entry_id: "entry-1", via_device_id: "device-1"};
    const entry = {platform: "bticino_c300x", device_id: name};
    const id = "camera." + name + "_camera";
    h.entities[id] = {...entry, translation_key: "unit_camera"};
    h.states[id] = {entity_id: id, state: "idle", attributes: {unit_id: unit, supported_features: 2}};
  }
  h.callService = async (...args) => calls.push(args);
  h.callWS = async msg => { ws.push(msg); return {}; };
  h.connection = {subscribeMessage: async (receive, offer, options) => {
    if (offer.type === "subscribe_entities") return () => {};
    offers.push({offer, options, receive});
    receive({type: "answer", answer: "answer"});
    return () => closed.push(offer.entity_id);
  }};
  globalThis.RTCPeerConnection = class {
    constructor() { this.tracks = []; this.senders = []; peers.push(this); }
    addTransceiver(kind, options) { this.tracks.push({kind, ...options}); }
    addTrack(track) {
      const sent = {kind: track.kind, direction: "sendonly"};
      this.tracks.push(sent);
      this.senders.push({sender: {track}, set direction(value) { sent.direction = value; }});
    }
    getTransceivers() { return this.senders; }
    async createOffer() { return {type: "offer", sdp: "offer"}; }
    async setLocalDescription(sdp) { this.localDescription = sdp; }
    async setRemoteDescription(sdp) { this.remoteDescription = sdp; }
    close() { this.closed = true; }
  };
  globalThis.MediaStream = class { getTracks() { return []; } };
  return {h, attrs, calls, ws, offers, closed, peers};
}

test("pinned unit starts its HA inline stream only on Play and stops only this viewer", async () => {
  const registry = installFakeDom();
  registry.set("ha-hls-player", class {});
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-play");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, calls, ws, offers, closed, peers} = pinFixture();
  const microphones = fakeMicrophones({granted: true});
  try {
    for (const [entity, unit, id] of [
      ["camera.garten_camera", "21", "camera.garten_camera"], [stationCamera, "22", "camera.garage_camera"],
      ["camera.front_camera", "20", "camera.front_camera"], [stationCamera, "20", "camera.front_camera"],
    ]) {
      card.setConfig({entity, unit_id: unit});
      card.hass = h;
      assert.equal(card._secondaryEl.textContent, "Idle", "poster is not activity");
      assert.equal(card._actionButtonEl.title, card._label("stream"));
      assert.equal(card._actionButtonEl.attributes.get("aria-label"), card._label("stream"));
      assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:play");
      assert.equal(card._actionButtonEl.hidden, false);
      assert.equal(card._mediaEl.lastChild || null, null);
      await card._actionButtonEl.dispatch("click");
      assert.deepEqual(ws.splice(0), [{type: "camera/webrtc/get_client_config", entity_id: id}]);
      assert.deepEqual(offers.at(-1).offer, {type: "camera/webrtc/offer", entity_id: id, offer: "offer"});
      assert.deepEqual(offers.at(-1).options, {resubscribe: false});
      // As on the station's view: the unit's live view sends the microphone and receives the door audio.
      assert.deepEqual(peers.at(-1).tracks, [{kind: "video", direction: "recvonly"}, {kind: "audio", direction: "sendrecv"}]);
      const microphone = microphones.streams.at(-1).getTracks()[0];
      assert.equal(peers.at(-1).senders[0].sender.track, microphone);
      const player = card._mediaEl.lastChild;
      assert.equal(player.selector, "video");
      assert.equal(player.autoplay && player.playsInline, true);
      assert.equal(card._secondaryEl.textContent, "Connecting");
      Object.assign(player, {videoWidth: 400, videoHeight: 288});
      player.dispatch("playing");
      assert.equal(card.style.properties.get("--c300x-fixed-picture-ratio"), "1.3889");
      assert.equal(card._secondaryEl.textContent, "Live");
      assert.equal(card._actionButtonEl.title, "Stop");
      assert.equal(card._micButtonEl.classList.contains("hidden"), false);
      await card._micButtonEl.dispatch("click");
      assert.equal(microphone.enabled, false, "the mic button mutes the unit view's microphone");
      await card._micButtonEl.dispatch("click");
      assert.equal(microphone.enabled, true);
      await card._actionButtonEl.dispatch("click");
      assert.equal(microphone.stopped, true, "stopping the view releases the microphone");
      assert.equal(card._micStream, null);
      assert.equal(card._micButtonEl.classList.contains("hidden"), true);
      assert.equal(peers.at(-1).closed, true);
      assert.equal(closed.at(-1), id);
      assert.equal(card.style.properties.has("--c300x-fixed-picture-ratio"), false);
      assert.equal(card._mediaEl.lastChild, null);
      assert.equal(card._secondaryEl.textContent, "Idle");
      assert.equal(card._actionButtonEl.title, "Stream");
    }
    assert.deepEqual(calls, []);
  } finally { card.disconnectedCallback(); microphones.restore(); }
});

test("a unit without a camera is a call with audio only, also when the station tells it during the first start", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?audio-unit");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, peers} = pinFixture();
  trackStreams();
  const microphones = fakeMicrophones({granted: true});
  let audioPackets = 0;
  const stats = () => new Map([["a", {type: "inbound-rtp", kind: "audio", packetsReceived: audioPackets}],
    ["v", {type: "inbound-rtp", kind: "video", framesDecoded: 0}]]);
  try {
    // Known: Home Assistant's unit camera says the unit has no camera.
    h.states["camera.garten_camera"].attributes.video = false;
    card.setConfig({entity: "camera.garten_camera", unit_id: "21"});
    card.hass = h;
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(peers.at(-1).tracks, [{kind: "audio", direction: "sendrecv"}], "no video is asked for");
    const player = card._mediaEl.lastChild;
    assert.equal(card._secondaryEl.textContent, "Connecting");
    player.dispatch("playing");
    assert.equal(card._secondaryEl.textContent, "Connected, audio only");
    assert.equal(player.hidden, true);
    assert.equal(card._emptyEl.textContent, "Audio only: this outdoor unit has no camera");
    assert.equal(card._emptyEl.style.display, "");
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone-hangup");
    assert.equal(card._micButtonEl.classList.contains("hidden"), false, "it talks like the station");
    await card._actionButtonEl.dispatch("click");
    assert.equal(card._mediaEl.lastChild, null);

    // Unknown: the start asks for video; the station declines it, the agent goes
    // on with audio and Home Assistant learns it during this same start.
    card.setConfig({entity: "camera.front_camera", unit_id: "20"});
    card.hass = h;
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:play");
    await card._actionButtonEl.dispatch("click");
    const peer = peers.at(-1);
    assert.deepEqual(peer.tracks, [{kind: "video", direction: "recvonly"}, {kind: "audio", direction: "sendrecv"}]);
    const video = {kind: "video", id: "v", stop() {}}, audio = {kind: "audio", id: "a", stop() {}};
    peer.ontrack({track: video, streams: [new MediaStream([video, audio])]});
    const unitPlayer = card._mediaEl.lastChild;
    assert.deepEqual(unitPlayer.srcObject.getTracks(), [video, audio]);
    peer.getStats = async () => stats();
    await new Promise(resolve => setTimeout(resolve, 600));
    assert.equal(card._secondaryEl.textContent, "Connecting", "no audio yet");
    audioPackets = 25;
    h.states["camera.front_camera"].attributes.video = false;
    await new Promise(resolve => setTimeout(resolve, 600));
    assert.equal(card._secondaryEl.textContent, "Connected, audio only");
    assert.equal(peers.at(-1), peer, "the first start goes on, nothing starts again");
    assert.equal(unitPlayer.hidden, true);
    // Chromium never starts an element whose video track stays without a picture.
    assert.deepEqual(unitPlayer.srcObject.getTracks(), [audio], "the element plays the door audio alone");
    await card._actionButtonEl.dispatch("click");
  } finally {
    delete h.states["camera.front_camera"].attributes.video;
    card.disconnectedCallback();
    microphones.restore();
  }
});

test("a unit waits for 4 s of incoming audio, not stale stats, and returns to a late picture", async (t) => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-picture");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, peers} = pinFixture();
  trackStreams();
  const microphones = fakeMicrophones({granted: true});
  t.mock.timers.enable({apis: ["setInterval"]});
  let packets = 25, frames = 0;
  const probe = async () => {
    t.mock.timers.tick(500);
    for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  };
  try {
    // Not known yet: the start asks for video, the audio comes first.
    card.setConfig({entity: "camera.front_camera", unit_id: "20"});
    card.hass = h;
    await card._actionButtonEl.dispatch("click");
    const peer = peers.at(-1);
    assert.deepEqual(peer.tracks, [{kind: "video", direction: "recvonly"}, {kind: "audio", direction: "sendrecv"}]);
    const video = {kind: "video", id: "v", stop() {}}, audio = {kind: "audio", id: "a", stop() {}};
    peer.ontrack({track: video, streams: [new MediaStream([video, audio])]});
    const player = card._mediaEl.lastChild;
    let finishStats, reads = 0;
    peer.getStats = () => { reads++; return new Promise(resolve => { finishStats = resolve; }); };
    await probe();
    await probe();
    assert.equal(reads, 1, "do not compare counter samples out of order");
    finishStats(new Map());
    await tick();
    peer.getStats = async () => new Map([["a", {type: "inbound-rtp", kind: "audio", packetsReceived: packets}],
      ["v", {type: "inbound-rtp", kind: "video", framesDecoded: frames}]]);
    for (let i = 0; i < 8; i++) await probe();
    assert.equal(card._secondaryEl.textContent, "Connecting", "a single burst is not four seconds of received audio");
    for (let i = 0; i < 3; i++) { packets += 25; await probe(); }
    await probe(); // The stream stalled. Wait for continuous progress again.
    for (let i = 0; i < 7; i++) { packets += 25; await probe(); }
    assert.equal(card._secondaryEl.textContent, "Connecting");
    packets += 25;
    await probe();
    assert.equal(card._secondaryEl.textContent, "Connected, audio only", "4 s of audio without a picture");
    assert.equal(player.hidden, true);
    assert.deepEqual(player.srcObject.getTracks(), [audio]);
    // The unit has a camera after all: its first picture makes the view live.
    frames = 1;
    await probe();
    assert.equal(card._secondaryEl.textContent, "Live");
    assert.equal(player.hidden, false);
    assert.deepEqual(player.srcObject.getTracks(), [video, audio], "the player gets the full stream again");
    assert.equal(peers.at(-1), peer, "the same start goes on");
    await card._actionButtonEl.dispatch("click");
  } finally {
    t.mock.timers.reset();
    card.disconnectedCallback();
    microphones.restore();
  }
});

function trackStreams() {
  globalThis.MediaStream = class {
    constructor(tracks = []) { this.tracks = [...tracks]; }
    addTrack(track) { this.tracks.push(track); }
    getTracks() { return this.tracks; }
    getAudioTracks() { return this.tracks.filter(track => track.kind === "audio"); }
    getVideoTracks() { return this.tracks.filter(track => track.kind === "video"); }
  };
}

test("a fallback to an audio-only default does not change the current ring's media", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?fallback-ring-media");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs, peers} = pinFixture();
  trackStreams();
  const microphones = fakeMicrophones({granted: true});
  h.states["camera.front_camera"].attributes.video = false;
  Object.assign(attrs, {media_state: "ring_preview_active", media_primary_action: "answer_ring",
    call_id: "abcdef01-1", call_state: "ringing", call_kind: "ring", call_unit: "20",
    call_attribution: "default_fallback"});
  try {
    card.setConfig({entity: stationCamera});
    card.hass = h;
    await tick();
    assert.equal(card._videoEl.hidden, false);
    assert.deepEqual(peers.at(-1)?.tracks, [{kind: "video", direction: "recvonly"}]);
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(peers.at(-1).tracks, [{kind: "video", direction: "recvonly"}, {kind: "audio", direction: "sendrecv"}]);
  } finally { card.disconnectedCallback(); microphones.restore(); }
});

for (const proof of [false, undefined, "true"]) {
  test(`an ambiguous or unverified caller preserves station preview and answer tracks (${proof})`, async () => {
    const registry = installFakeDom();
    await import(`../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?ambiguous-ring-${proof}`);
    const card = new (registry.get("c300x-doorbell-call-card"))();
    const {h, attrs, peers} = pinFixture();
    trackStreams();
    const microphones = fakeMicrophones({granted: true});
    Object.assign(h.states["camera.garten_camera"].attributes, {unit_id: "21_2", bus_address: "21#2", video: false});
    Object.assign(h.states["camera.garage_camera"].attributes, {unit_id: "21_3", bus_address: "21#3", video: true});
    Object.assign(attrs, {media_state: "ring_preview_active", media_primary_action: "answer_ring",
      call_id: "abcdef01-1", call_state: "ringing", call_kind: "ring", call_unit: "21_2",
      call_attribution: "caller_frame", call_media_unit_confirmed: proof});
    try {
      card.setConfig({entity: stationCamera});
      card.hass = h;
      await tick();
      assert.equal(card._videoEl.hidden, false);
      assert.deepEqual(peers.at(-1)?.tracks, [{kind: "video", direction: "recvonly"}]);
      await card._actionButtonEl.dispatch("click");
      assert.deepEqual(peers.at(-1).tracks, [{kind: "video", direction: "recvonly"}, {kind: "audio", direction: "sendrecv"}]);
    } finally { card.disconnectedCallback(); microphones.restore(); }
  });
}

test("the ring of a unit without a camera shows no picture and starts no video preview", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?audio-ring");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs, peers} = pinFixture();
  // A tester's layout: the unit at 22 here stands for "Scala A", the one without a camera.
  h.states["camera.garage_camera"].attributes.video = false;
  trackStreams();
  const microphones = fakeMicrophones({granted: true});
  const ring = unit => Object.assign(attrs, {media_state: "ring_pending", media_primary_action: "answer_ring",
    call_kind: "ring", call_state: "ringing", call_attribution: "caller_frame", call_unit: unit,
    call_id: `abcdef0${unit.at(-1)}-1`, call_media_unit_confirmed: true});
  try {
    card.setConfig({entity: "camera.garage_camera"});
    card.hass = h;
    assert.equal(card._emptyEl.textContent, "Audio only: this outdoor unit has no camera");
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone");
    ring("22");
    card.hass = h;
    assert.equal(card._unitRoute().ringPreview, null, "no picture to preview");
    assert.equal(card._emptyEl.textContent, "Audio only: this outdoor unit has no camera");

    card.setConfig({entity: stationCamera});
    card.hass = h;
    await tick();
    assert.equal(card._emptyEl.textContent, "Audio only: this outdoor unit has no camera");
    assert.equal(card._emptyEl.style.display, "");
    assert.equal(card._videoEl.hidden, true);
    assert.equal(card._actionButtonEl.title, "Answer");
    assert.equal(peers.length, 0, "no video-only ring preview");
    // Answered here: the door audio and the microphone, no video asked for. The
    // element gets the stream with its first track, not empty before it.
    assert.equal(await card._startTalkback(), true);
    assert.deepEqual(peers.at(-1).tracks, [{kind: "audio", direction: "sendrecv"}]);
    assert.equal(card._videoEl.srcObject, null);
    const door = {kind: "audio", id: "a", stop() {}};
    peers.at(-1).ontrack({track: door, streams: [new MediaStream([door])]});
    assert.deepEqual(card._videoEl.srcObject.getTracks(), [door]);
    card._closePeer(true);

    // A unit with a camera rings as before: its picture, and its preview starts.
    card.setConfig({entity: stationCamera});
    ring("21");
    card.hass = h;
    await tick();
    assert.equal(card._videoEl.hidden, false);
    assert.equal(card._emptyEl.textContent, card._label("no_active_door_call"));
  } finally { card.disconnectedCallback(); microphones.restore(); }
});

for (const timing of ["preview starting", "preview", "answer pending", "answer before preview", "answer negotiated", "answer playing"]) {
  test(`late audio-only caller information during ${timing} preserves the call and plays its audio`, async () => {
    const registry = installFakeDom();
    await import(`../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-audio-${timing}`);
    const card = new (registry.get("c300x-doorbell-call-card"))();
    const {h, attrs, peers, calls} = pinFixture();
    trackStreams();
    const microphones = fakeMicrophones({granted: true});
    const callId = "abcdef01-3";
    Object.assign(attrs, {media_state: "ring_preview_active", media_primary_action: "answer_ring",
      call_kind: "ring", call_state: "ringing", call_attribution: "caller_frame", call_unit: "21", call_id: callId,
      call_media_unit_confirmed: true});
    let acknowledge, answering;
    if (timing === "answer pending") {
      h.callService = (...args) => { calls.push(args); return new Promise(resolve => { acknowledge = resolve; }); };
    }
    let latePreviewAnswer;
    if (timing === "preview starting" || timing === "answer before preview") {
      const subscribe = h.connection.subscribeMessage;
      h.connection.subscribeMessage = async (...args) => {
        if (latePreviewAnswer) return subscribe(...args);
        latePreviewAnswer = () => args[0]({type: "answer", answer: "late preview"});
        return () => {};
      };
    }
    const door = {kind: "audio", id: "door", stop() {}};
    const video = {kind: "video", id: "video", stop() {}};
    try {
      card.setConfig({entity: stationCamera});
      card.hass = h;
      await tick();
      const preview = peers[0];
      assert.deepEqual(preview.tracks, [{kind: "video", direction: "recvonly"}]);
      if (!timing.startsWith("preview")) answering = card._actionButtonEl.dispatch("click");
      const negotiated = ["answer before preview", "answer negotiated", "answer playing"].includes(timing);
      if (negotiated) {
        await answering;
        const peer = peers[1];
        assert.deepEqual(peer.tracks.map(t => t.kind), ["video", "audio"]);
        const tracks = timing === "answer negotiated" ? [door] : [video, door];
        peer.ontrack({track: door, streams: [new MediaStream(tracks)]});
      }
      // Only the child inventory changed; the ring's HA state did not.
      h.states["camera.garten_camera"].attributes.video = false;
      card.hass = h;
      assert.equal(preview.closed, true, "retire the passive video peer");
      assert.equal(card._videoEl.hidden, true);
      if (timing.startsWith("preview")) answering = card._actionButtonEl.dispatch("click");
      latePreviewAnswer?.();
      preview.ontrack({track: video, streams: []}); // A queued event from the retired preview.
      acknowledge?.();
      await answering;
      assert.equal(peers.length, 2, "one preview and one answer");
      const peer = peers[1];
      if (!negotiated) {
        assert.deepEqual(peer.tracks, [{kind: "audio", direction: "sendrecv"}]);
        peer.ontrack({track: door, streams: [new MediaStream([door])]});
      }
      Object.assign(attrs, {media_state: "ring_active", media_primary_action: "hangup", call_state: "answered"});
      card.hass = h;
      assert.deepEqual(card._videoEl.srcObject?.getTracks(), [door], "do not wait for or attach an empty video track");
      assert.equal(card._webrtc.pc, peer);
      assert.equal(card._transitionWebrtc, null);
      assert.equal(card._actionButtonEl.title, "Hang Up");
      assert.equal(microphones.streams[0].getTracks()[0].stopped, false);
      assert.deepEqual(calls, [["bticino_c300x", "answer_call", {device_id: "device-1", call_id: callId}]]);
    } finally { acknowledge?.(); card.disconnectedCallback(); microphones.restore(); }
  });
}

test("a late audio-only caller retires the silent preview of a ring answered elsewhere", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-passive-audio");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs, peers, calls} = pinFixture();
  trackStreams();
  Object.assign(attrs, {media_state: "ring_preview_active", media_primary_action: "answer_ring",
    call_kind: "ring", call_state: "ringing", call_attribution: "caller_frame", call_unit: "21", call_id: "abcdef01-3",
    call_media_unit_confirmed: true});
  try {
    card.setConfig({entity: stationCamera});
    card.hass = h;
    await tick();
    Object.assign(attrs, {media_state: "ring_active", media_primary_action: "wait", call_state: "answered"});
    card.hass = h;
    await tick();
    assert.equal(peers.length, 2);
    h.states["camera.garten_camera"].attributes.video = false;
    card.hass = h;
    await tick();
    assert.ok(peers.every(p => p.closed));
    assert.equal(peers.length, 2, "do not listen in on another answer");
    assert.deepEqual(calls, []);
    assert.equal(card._error, "");
  } finally { card.disconnectedCallback(); }
});

// A card of one outdoor unit as the card editor saves it: card_type
// outdoor_unit, or audio_unit for a unit without a camera.
function unitCardConfig(h, cardType, name = "garten", unit = "21") {
  const id = "camera." + name + "_camera";
  h.devices["device-1"].identifiers = [["bticino_c300x", "station-a"]];
  Object.assign(h.devices[name], {name, identifiers: [["bticino_c300x", "station-a:unit:" + unit]]});
  Object.assign(h.entities[id], {entity_id: id, config_entry_id: "entry-1", unique_id: `station-a_unit_${unit}_camera`});
  return {card_type: cardType, entity: id, entry_id: "entry-1", device_id: name};
}

test("an audio unit card calls its unit with audio only from the first press, before Home Assistant knows it", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?audio-unit-card");
  const {archiveScope} = await import("../../custom_components/bticino_c300x/frontend/c300x-unit-route.js");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, peers} = pinFixture();
  trackStreams();
  const microphones = fakeMicrophones({granted: true});
  try {
    // Not learned yet: the unit camera's video attribute is empty.
    assert.equal(h.states["camera.garten_camera"].attributes.video, undefined);
    card.setConfig(unitCardConfig(h, "audio_unit"));
    card.hass = h;
    assert.equal(card._sourceRole(), "unit");
    assert.equal(card._titleEl.textContent, "garten");
    assert.equal(card._emptyEl.textContent, "Audio only: this outdoor unit has no camera");
    assert.equal(card._emptyEl.style.display, "");
    assert.equal(archiveScope(card, "unit", card._unitRoute()), null, "no still and no saved pictures to browse");
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(peers.at(-1).tracks, [{kind: "audio", direction: "sendrecv"}], "no video is asked for");
    const player = card._mediaEl.lastChild;
    player.dispatch("playing");
    assert.equal(card._secondaryEl.textContent, "Connected, audio only");
    assert.equal(player.hidden, true);
    assert.equal(card._emptyEl.style.display, "");
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone-hangup");
    assert.equal(card._micButtonEl.classList.contains("hidden"), false, "it talks like the station");
    await card._actionButtonEl.dispatch("click");
    assert.equal(card._mediaEl.lastChild, null);
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone");

    // The outdoor unit card of the same unit is unchanged: video and its pictures.
    card.setConfig(unitCardConfig(h, "outdoor_unit"));
    card.hass = h;
    assert.equal(card._emptyEl.textContent, card._label("no_active_door_call"));
    assert.deepEqual(archiveScope(card, "unit", card._unitRoute()), {unit_id: "21"});
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:play");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(peers.at(-1).tracks, [{kind: "video", direction: "recvonly"}, {kind: "audio", direction: "sendrecv"}]);
    const live = card._mediaEl.lastChild;
    live.dispatch("playing");
    assert.equal(card._secondaryEl.textContent, "Live");
    assert.equal(live.hidden, false);
    await card._actionButtonEl.dispatch("click");
  } finally { card.disconnectedCallback(); microphones.restore(); }
});

test("an audio unit card answers its unit's ring with audio only and previews no picture", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?audio-unit-ring");
  const Card = registry.get("c300x-doorbell-call-card");
  const {h, attrs, calls, peers} = pinFixture();
  trackStreams();
  const microphones = fakeMicrophones({granted: true});
  // A ring of unit 21 whose picture preview and picture controls Home Assistant offers.
  Object.assign(attrs, {media_state: "ring_preview_active", media_primary_action: "answer_ring", video_owner: "ring",
    call_kind: "ring", call_state: "ringing", call_attribution: "caller_frame", call_unit: "21", call_id: "abcdef01-3",
    call_media_unit_confirmed: true, picture_controls_supported: true});
  h.states["camera.garten_camera"].attributes.ring_preview_call_id = "abcdef01-3";
  const plain = new Card(), card = new Card();
  try {
    // The outdoor unit card previews the ring and keeps the picture controls, as before.
    plain.setConfig(unitCardConfig(h, "outdoor_unit"));
    plain.hass = h;
    assert.notEqual(plain._unitRoute().ringPreview, null);
    await plain._openStationCall(plain._unitRoute().action, "open_station_call");
    assert.equal(plain._cardMedia.pictureSession(plain._cameraEntity()), "ring");
    plain.disconnectedCallback();
    peers.length = 0;

    card.setConfig(unitCardConfig(h, "audio_unit"));
    card.hass = h;
    await tick();
    assert.equal(card._unitRoute().ringPreview, null, "no picture to preview");
    assert.equal(card._emptyEl.textContent, "Audio only: this outdoor unit has no camera");
    assert.equal(peers.length, 0, "no video-only ring preview");
    assert.equal(card._actionButtonEl.title, "Answer");
    await card._actionButtonEl.dispatch("click");
    await tick();
    assert.deepEqual(calls.at(-1), ["bticino_c300x", "answer_call", {device_id: "garten", call_id: "abcdef01-3"}]);
    // Answered from this card: the door audio and the microphone, no video asked for.
    assert.deepEqual(peers.at(-1).tracks, [{kind: "audio", direction: "sendrecv"}]);
    assert.equal(card._videoEl.hidden, true);
    assert.equal(card._emptyEl.textContent, "Audio only: this outdoor unit has no camera");
    assert.equal(card._cardMedia.pictureSession(card._cameraEntity()), null, "no picture to adjust");
  } finally {
    plain.disconnectedCallback(); card.disconnectedCallback(); microphones.restore();
  }
});

test("a Home Call gives its audio element the stream with the first track", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?home-call-attach");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, offers, peers} = pinFixture();
  trackStreams();
  const microphones = fakeMicrophones({granted: true});
  try {
    card.setConfig({entity: stationCamera, mode: "home_call"});
    card.hass = h;
    // Chromium does not start an element given the stream while it was still
    // empty when only an audio track arrives later: the call stays silent.
    assert.equal(await card._startTalkback({homeCall: true}), true);
    assert.equal(offers.at(-1).offer.type, "bticino_c300x/home_call/webrtc/offer");
    assert.deepEqual(peers.at(-1).tracks, [{kind: "audio", direction: "sendrecv"}]);
    assert.equal(card._audioEl.srcObject, null);
    const caller = {kind: "audio", id: "a", stop() {}};
    peers.at(-1).ontrack({track: caller, streams: [new MediaStream([caller])]});
    assert.deepEqual(card._audioEl.srcObject.getTracks(), [caller]);
    card._closePeer(true);
  } finally { card.disconnectedCallback(); microphones.restore(); }
});

test("the unit live view without a microphone listens under the card's volume and asks for a tap when sound is refused", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-sound");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, peers} = pinFixture();
  globalThis.MediaStream = class {
    tracks = [];
    addTrack(track) { this.tracks.push(track); }
    getTracks() { return this.tracks; }
    getAudioTracks() { return this.tracks.filter(track => track.kind === "audio"); }
    getVideoTracks() { return this.tracks.filter(track => track.kind === "video"); }
  };
  card.setConfig({entity: "camera.front_camera"});
  card.hass = h;
  const controls = card.shadowRoot.querySelector("c300x-media-controls");
  const volume = (value, muted) => controls.listeners.get("media-volume")({detail: {volume: value, muted}, stopPropagation() {}});
  try {
    volume(0.4, false);
    await card._actionButtonEl.dispatch("click");
    const peer = peers.at(-1), player = card._mediaEl.lastChild;
    assert.deepEqual(peer.tracks, [{kind: "video", direction: "recvonly"}, {kind: "audio", direction: "recvonly"}],
      "without a microphone the view receives sound and sends none");
    assert.equal(card._secondaryEl.textContent, card._label("microphone_required"));
    assert.equal(card._micButtonEl.classList.contains("hidden"), true);
    card._notice = "";
    // The browser refuses sound without a gesture: the picture plays muted.
    let refused = true;
    player.play = () => refused ? Promise.reject(Object.assign(new Error("no gesture"), {name: "NotAllowedError"}))
      : Promise.resolve();
    peer.ontrack({track: {kind: "video", id: "v", stop() {}}});
    peer.ontrack({track: {kind: "audio", id: "a", stop() {}}});
    await new Promise(setImmediate);
    assert.equal(player.muted, true);
    assert.equal(player.volume, 0.4);
    assert.equal(controls.configuration.hasAudio, true, "the card's volume control serves the unit view");
    assert.equal(card._secondaryEl.textContent, card._label("tap_for_sound"));
    assert.equal(card._secondaryEl.classList.contains("notice"), true);
    refused = false;
    card.shadowRoot.dispatch("click");
    await new Promise(setImmediate);
    assert.equal(player.muted, false);
    player.dispatch("playing");
    assert.equal(card._secondaryEl.textContent, "Live");
    assert.equal(card._secondaryEl.classList.contains("notice"), false);
    volume(0.25, true);
    assert.deepEqual([player.volume, player.muted], [0.25, true]);
    volume(0.7, false);
    assert.deepEqual([player.volume, player.muted], [0.7, false]);
    await card._actionButtonEl.dispatch("click");
    assert.equal(peer.closed, true);
    assert.equal(controls.configuration.hasAudio, false);
  } finally { card.disconnectedCallback(); }
});

test("default pin never substitutes the indoor station for a missing outdoor camera", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?single-pin");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const h = fakeHass();
  const attrs = h.states[stationCamera].attributes;
  Object.assign(attrs, {default_unit: "20", supported_features: 2, door_entity_id: "button.front"});
  h.devices.front = {config_entry_id: "entry-1", via_device_id: "device-1"};
  h.entities["button.front"] = {platform: "bticino_c300x", translation_key: "door", device_id: "front"};
  h.states["button.front"] = {state: "unknown", attributes: {unit_id: "20"}};
  const calls = [];
  h.callWS = async msg => calls.push(msg);
  h.callService = async (...args) => calls.push(args);
  h.services = {bticino_c300x: {unlock_call: {}}};
  card.setConfig({entity: stationCamera, unit_id: "20"});
  try {
    for (const ring of [false, true]) {
      if (ring) Object.assign(attrs, {media_state: "ring_pending", media_primary_action: "answer_ring",
        call_kind: "ring", call_state: "ringing", call_attribution: "caller_frame", call_unit: "20", call_id: "abcdef00-1"});
      card.hass = h;
      assert.equal(card._actionButtonEl.hidden, true);
      assert.equal(card._doorButtonEl.disabled, true);
      await card._doorButtonEl.dispatch("click");
      await card._actionButtonEl.dispatch("click");
      assert.deepEqual(calls, []);
    }
    h.entities["camera.front"] = {...h.entities["button.front"], translation_key: "unit_camera"};
    h.states["camera.front"] = {state: "idle", attributes: {unit_id: "20"}};
    delete attrs.default_unit;
    card.hass = h;
    assert.equal(card._actionButtonEl.title, "Answer");
    await card._doorButtonEl.dispatch("click");
    assert.deepEqual(calls, [["bticino_c300x", "unlock_call",
      {entity_id: "button.front", call_id: "abcdef00-1"}]]);
    assert.equal(card._unitRoute().action.deviceId, "front");
  } finally { card.disconnectedCallback(); }
});

test("a unit card only listens beside a view the agent names as its unit's, and talks otherwise", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?unit-join-listens");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs, peers} = pinFixture();
  const microphones = fakeMicrophones({granted: true});
  const running = {media_state: "on_demand_active", media_primary_action: "stop_stream", video_owner: "agent"};
  const view = {call_kind: "view", call_id: "abcdef01-1", call_state: "viewing", call_unit: "20",
    call_attribution: "caller_frame"};
  const start = async (unit, facts) => {
    for (const key of [...Object.keys(running), ...Object.keys(view), "view_unit"]) delete attrs[key];
    Object.assign(attrs, {media_state: "idle", media_primary_action: "start_stream", video_owner: "idle"}, facts);
    card.setConfig({entity: `camera.${unit}_camera`});
    card.hass = h;
    const asked = microphones.streams.length;
    await card._actionButtonEl.dispatch("click");
    card._mediaEl.lastChild.dispatch("playing");
    const talks = microphones.streams.length > asked;
    assert.equal(card._micButtonEl.classList.contains("hidden"), !talks);
    assert.deepEqual(peers.at(-1).tracks.filter(t => t.kind === "audio").map(t => t.direction),
      talks ? ["sendrecv"] : ["recvonly"]);
    await card._actionButtonEl.dispatch("click");
    return talks;
  };
  try {
    // The reviewer's case: a running view without a call (a TVCC camera, or
    // another unit's view just started) is no proof it shows the default unit.
    assert.equal(await start("front", running), true, "unit 20 takes the view over and talks");
    assert.equal(await start("front", {...running, view_unit: "21"}), true);
    assert.equal(await start("garten", {...running, ...view, call_unit: "21"}), true, "a call is no proof either");
    // The agent names the running view as unit 20's: the unit 20 card joins it and only listens.
    assert.equal(await start("front", {...running, view_unit: "20"}), false);
    assert.equal(await start("front", {...running, ...view, view_unit: "20"}), false);
    assert.equal(await start("front", {media_state: "on_demand_starting", media_primary_action: "stop_stream",
      video_owner: "agent", view_unit: "20"}), false);
    // A stale name after the view ended counts for nothing.
    assert.equal(await start("front", {view_unit: "20"}), true);
  } finally { card.disconnectedCallback(); microphones.restore(); }
});

test("a station card only listens beside a fixed view its start joins, and talks when it takes one over", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?station-join-listens");
  const {h, attrs} = pinFixture();
  const microphones = fakeMicrophones({granted: true});
  const start = async facts => {
    for (const key of ["view_unit", "view_station_joins", "call_kind", "call_unit"]) delete attrs[key];
    Object.assign(attrs, {media_state: "on_demand_active", media_primary_action: "stop_stream", video_owner: "agent"}, facts);
    const card = new (registry.get("c300x-doorbell-call-card"))();
    card.setConfig({entity: stationCamera});
    card.hass = h;
    let asked = false, offered;
    card._prepareMicrophone = async () => { asked = true; card._micStream = {getTracks: () => []}; };
    card._webrtc = {running: false, start: async options => { offered = options; }, close() {}};
    await card._startTalkback();
    card.disconnectedCallback();
    assert.equal(asked, !!offered?.microphoneStream);
    return asked;
  };
  try {
    // The default unit's fixed view: the agent says the station path joins it as a guest.
    assert.equal(await start({view_station_joins: true, view_unit: "20", call_kind: "view", call_unit: "20"}), false);
    // A TVCC camera's or another unit's fixed view: the station start ends it and talks.
    assert.equal(await start({view_station_joins: false}), true);
    assert.equal(await start({view_station_joins: false, view_unit: "21", call_kind: "view", call_unit: "21"}), true);
    // The station path's own view, or none: the station card talks.
    assert.equal(await start({view_station_joins: false, view_unit: "20"}), true);
    assert.equal(await start({media_state: "idle", media_primary_action: "start_stream", video_owner: "idle",
      view_station_joins: true}), true, "a stale fact after the view counts for nothing");
  } finally { microphones.restore(); }
});

test("a station start that joined a fixed view drops the microphone a stale fact gave it", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?station-joined-after-start");
  const {h, attrs} = pinFixture();
  const microphones = fakeMicrophones({granted: true});
  try {
    // Read before the start: the agent would take the view over, so the card talks.
    Object.assign(attrs, {media_state: "on_demand_active", media_primary_action: "stop_stream", video_owner: "agent",
      view_station_joins: false, view_joined: false});
    const card = new (registry.get("c300x-doorbell-call-card"))();
    card.setConfig({entity: stationCamera});
    card.hass = h;
    let stopped = 0;
    const track = {stop: () => { stopped += 1; }, enabled: true};
    card._prepareMicrophone = async () => { card._micStream = {getTracks: () => [track], getAudioTracks: () => [track]}; };
    card._webrtc = {running: false, start: async () => { card._webrtc.running = true; }, close() {}};
    await card._startTalkback();
    assert.equal(card._hasMicrophoneTrack(), true);
    // An unrelated update keeps it.
    card.hass = {...h};
    assert.equal(card._hasMicrophoneTrack(), true);
    // The activation answered that the start joined the view: it only listens.
    attrs.view_joined = true;
    card.hass = {...h};
    assert.equal(card._hasMicrophoneTrack(), false);
    assert.equal(stopped, 1);
    card.disconnectedCallback();
  } finally { microphones.restore(); }
});

test("a canceled or replaced unit stream cannot mount after stop, reconnect or a ring", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-races");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs, calls, offers} = pinFixture();
  const microphones = fakeMicrophones();
  const pending = [];
  h.callWS = () => new Promise(resolve => pending.push(resolve));
  const click = () => card._actionButtonEl.dispatch("click");
  try {
    card.setConfig({entity: "camera.garten_camera"});
    card.hass = h;
    const old = click();
    await click();
    const next = click();
    const answer = {};
    microphones.prompts[1]();
    await tick();
    // Each start asks for the client configuration beside its microphone
    // prompt; the canceled one's request stays unanswered.
    assert.equal(pending.length, 2);
    pending[1](answer);
    await next;
    const player = card._mediaEl.lastChild;
    microphones.prompts[0]();
    await old;
    assert.equal(card._mediaEl.lastChild, player);
    assert.equal(pending.length, 2);
    assert.equal(offers.length, 1, "the canceled start never offers");
    assert.equal(microphones.streams[1].getTracks()[0].stopped, true, "its late microphone is released");
    assert.equal(card._micStream, microphones.streams[0]);
    Object.assign(attrs, {media_state: "on_demand_starting", media_primary_action: "wait", video_owner: "agent"});
    card.hass = h;
    assert.equal(card._mediaEl.lastChild, player);
    Object.assign(attrs, {call_kind: "view", call_id: "abcdef01-1", call_state: "viewing", call_unit: "21"});
    card.hass = h;
    assert.equal(card._mediaEl.lastChild, player);
    Object.assign(attrs, {media_state: "ring_pending", media_primary_action: "answer_ring"});
    card.hass = h;
    assert.equal(card._mediaEl.lastChild, null);
    player.dispatch("playing");
    assert.notEqual(card._secondaryEl.textContent, "Live");
    Object.assign(attrs, {media_state: "idle", media_primary_action: "start_stream", call_id: null, call_kind: null, call_state: null});
    card.hass = h;
    for (const change of [() => { h.connection = {}; card.hass = h; },
      () => card.setConfig({entity: "camera.garage_camera"}), () => card.disconnectedCallback()]) {
      const asked = microphones.prompts.length;
      const opening = click();
      change();
      pending.at(-1)(answer);
      await tick();
      for (const grant of microphones.prompts.splice(asked)) grant();
      await opening;
      await tick();
      assert.equal(card._mediaEl.lastChild, null);
      assert.ok(microphones.streams.every(stream => stream.getTracks()[0].stopped), "no canceled start keeps a microphone");
    }
    assert.deepEqual(calls, []);
  } finally { card.disconnectedCallback(); microphones.restore(); }
});

test("an exact view echo before the station reports active keeps the existing outside stream", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?view-echo");
  const {stationPosterAllowed} = await import("../../custom_components/bticino_c300x/frontend/c300x-unit-route.js");
  const Card = registry.get("c300x-doorbell-call-card");
  const outdoor = new Card(), station = new Card();
  const {h, attrs, offers, peers} = pinFixture();
  const id = "camera.front_camera";
  h.devices["device-1"].identifiers = [["bticino_c300x", "station-a"]];
  h.devices.front.identifiers = [["bticino_c300x", "station-a:unit:20"]];
  Object.assign(h.entities[id], {entity_id: id, config_entry_id: "entry-1", unique_id: "station-a_unit_20_camera"});
  outdoor.setConfig({entity: id, card_type: "outdoor_unit", entry_id: "entry-1", device_id: "front"});
  station.setConfig({mode: "auto"});
  outdoor.hass = station.hass = h;
  try {
    await outdoor._actionButtonEl.dispatch("click");
    const player = outdoor._mediaEl.lastChild;
    assert.ok(player);
    Object.assign(attrs, {media_state: "idle", media_primary_action: "start_stream", video_owner: "idle",
      call_kind: "view", call_id: "abcdef01-1", call_state: "viewing", call_unit: "20", call_attribution: "caller_frame"});
    outdoor.hass = station.hass = h;
    assert.equal(outdoor._mediaEl.lastChild, player);
    assert.equal(stationPosterAllowed(station, "media"), true, "the left card keeps its own poster");
    assert.equal(outdoor._actionButtonEl.title, "Stop");
    assert.equal(peers[0].closed, undefined);
    assert.deepEqual(offers.map(x => x.offer.entity_id), ["camera.front_camera"]);
    await outdoor._actionButtonEl.dispatch("click");
    assert.equal(peers[0].closed, true);
    assert.equal(outdoor._actionButtonEl.hidden, true, "the view echo does not allow a new Play");
    Object.assign(attrs, {call_kind: "ring", call_state: "ringing"});
    station.hass = h;
    assert.equal(stationPosterAllowed(station, "media"), false, "a ring still clears the idle poster");
  } finally { outdoor.disconnectedCallback(); station.disconnectedCallback(); }
});

test("the ringing entrance previews independently without starting the other entrance", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?outside-ring-preview");
  const Card = registry.get("c300x-doorbell-call-card");
  const station = new Card(), ringing = new Card(), other = new Card();
  const a = pinFixture(), b = pinFixture();
  station.setConfig({mode:"auto"});
  ringing.setConfig({entity:"camera.garten_camera"});
  other.setConfig({entity:"camera.garage_camera"});
  const call = {media_state:"ring_pending", media_primary_action:"answer_ring", video_owner:"ring",
    call_id:"abcdef01-9", call_kind:"ring", call_state:"ringing", call_attribution:"pending"};
  Object.assign(a.attrs, call);
  Object.assign(b.attrs, call);
  try {
    // The outside browser must not wait for a card in the station browser.
    ringing.hass = other.hass = b.h;
    assert.equal(b.offers.length, 0);
    for (const f of [a,b]) {
      Object.assign(f.attrs, {call_unit:"21", call_attribution:"caller_frame"});
      for (const id of ["camera.garten_camera","camera.garage_camera"]) {
        f.h.states[id].attributes.ring_preview_call_id = call.call_id;
      }
    }
    ringing.hass = other.hass = b.h;
    await new Promise(setImmediate);
    assert.equal(b.offers.length, 0, "caller attribution is not RTSP readiness");
    Object.assign(b.attrs, {media_state:"ring_preview_active"});
    ringing.hass = other.hass = b.h;
    await new Promise(setImmediate);
    assert.deepEqual(b.offers.map(x=>x.offer), [{type:"bticino_c300x/ring_preview/webrtc/offer",
      entity_id:"camera.garten_camera", call_id:call.call_id, offer:"offer"}]);
    assert.deepEqual(b.peers.at(-1).tracks, [{kind:"video", direction:"recvonly"}], "HA takes only a video ring offer");
    assert.equal(other._secondaryEl.textContent, "Idle");
    assert.ok(!other._unitPlayer);
    assert.equal(a.offers.length, 0);
    station.hass = a.h;
    await new Promise(setImmediate);
    assert.deepEqual(a.offers.map(x=>x.offer.entity_id), [stationCamera]);
    b.attrs.call_unit = "22";
    ringing.hass = b.h;
    assert.equal(ringing._unitPlayer, null);
    assert.deepEqual(b.closed, ["camera.garten_camera"]);
  } finally {station.disconnectedCallback(); ringing.disconnectedCallback(); other.disconnectedCallback();}
});

test("an entrance resumes the same preview after reattachment and one transport loss", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?preview-return");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs, offers} = pinFixture();
  const listeners = new Map();
  h.connection.addEventListener = (name, fn) => listeners.set(name, fn);
  h.connection.removeEventListener = name => listeners.delete(name);
  const entity = "camera.garten_camera";
  Object.assign(attrs, {media_state:"ring_preview_active", media_primary_action:"answer_ring", video_owner:"ring",
    call_id:"abcdef01-9", call_kind:"ring", call_state:"ringing", call_unit:"21", call_attribution:"caller_frame"});
  h.states[entity].attributes.ring_preview_call_id = attrs.call_id;
  card.setConfig({entity});
  try {
    card.hass = h;
    await tick();
    assert.equal(offers.length, 1);
    card.disconnectedCallback();
    card.connectedCallback();
    await tick();
    assert.equal(offers.length, 2);
    h.connection.connected = false;
    offers.at(-1).receive({type:"closed", reason:"disconnected"});
    await tick();
    assert.equal(offers.length, 2);
    h.connection.connected = true;
    listeners.get("ready")();
    assert.equal(listeners.has("ready"), false);
    await tick();
    assert.equal(offers.length, 3);
    offers.at(-1).receive({type:"closed", reason:"failed"});
    await tick();
    assert.equal(offers.length, 3, "no retry loop");
  } finally { card.disconnectedCallback(); }
});

test("unit Play fails closed on unavailable, non-STREAM, ambiguous and stale fixed cameras", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-eligibility");
  for (const change of [
    h => { h.states["camera.front_camera"].state = "unavailable"; },
    h => { h.states["camera.front_camera"].attributes.supported_features = "2"; },
    h => { h.states["camera.front_camera"].attributes.supported_features = 0; },
    h => { h.entities["camera.duplicate"] = h.entities["camera.front_camera"];
      h.states["camera.duplicate"] = {...h.states["camera.front_camera"], entity_id: "camera.duplicate"}; },
    h => { delete h.states["camera.front_camera"]; },
    h => { h.connected = false; },
  ]) {
    const card = new (registry.get("c300x-doorbell-call-card"))();
    const {h, ws, calls} = pinFixture();
    card.setConfig({entity: "camera.front_camera"});
    card.hass = h;
    try {
      assert.equal(card._actionButtonEl.title, "Stream");
      change(h);
      await card._actionButtonEl.dispatch("click");
      card.hass = h;
      assert.equal(card._actionButtonEl.hidden, true);
      assert.deepEqual(ws, []);
      assert.deepEqual(calls, []);
    } finally { card.disconnectedCallback(); }
  }
});

test("pin Answer validates rendered identity and cannot start a microphone on a replacement ring", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?pin-answer-replaced");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs} = pinFixture();
  const calls = [];
  let ack, starts = 0;
  h.callService = (...args) => { calls.push(args); return new Promise(resolve => { ack = resolve; }); };
  Object.assign(attrs, {media_state: "ring_pending", media_primary_action: "answer_ring", call_kind: "ring",
    call_state: "ringing", call_attribution: "caller_frame", call_unit: "21", call_id: "abcd1234-1"});
  card.setConfig({entity: "camera.garten_camera"});
  card.hass = h;
  card._startTalkback = async () => { starts++; };
  try {
    assert.equal(card._actionButtonEl.title, "Answer");
    attrs.call_id = "abcd1234-2";
    await card._actionButtonEl.dispatch("click");
    assert.equal(calls.length, 0);
    card.hass = h;
    const action = card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls, [["bticino_c300x", "answer_call", {device_id: "garten", call_id: "abcd1234-2"}]]);
    attrs.call_unit = "22"; // Even a reused call ID is insufficient for this pin.
    card.hass = h;
    ack();
    await action;
    assert.equal(starts, 0);
    assert.equal(card._sourceRole(), "unit");
    assert.equal(card._actionButtonEl.hidden, true);
    assert.equal(card._doorButtonEl.disabled, true);
  } finally { card.disconnectedCallback(); }
});

test("a pinned answered ring only offers direct Hang Up for this browser's exact ownership", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?pin-hangup");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs, calls} = pinFixture();
  const oldStore = globalThis.sessionStorage;
  const stored = new Map();
  globalThis.sessionStorage = {getItem: k => stored.get(k), setItem: (k,v) => stored.set(k,v), removeItem: k => stored.delete(k)};
  h.language = "de";
  Object.assign(attrs, {media_state: "ring_active", media_primary_action: "hangup", call_kind: "ring",
    call_state: "answered", call_attribution: "caller_frame", call_unit: "21", call_id: "abcd1234-4"});
  let microphones = 0;
  card._startTalkback = async () => { microphones++; };
  try {
    card.setConfig({entity: "camera.garten_camera"});
    card.hass = h;
    assert.equal(card._secondaryEl.textContent, "Belegt");
    assert.equal(card._actionButtonEl.title, "Stationsruf öffnen");
    const own = () => stored.set("c300x_answered_ring:" + stationCamera, stationCamera + "#" + attrs.call_id);
    own();
    card.hass = h;
    assert.equal(card._actionButtonEl.title, "Auflegen");
    attrs.call_id = "abcd1234-5";
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls, []);
    assert.equal(card._sourceRole(), "unit");
    own();
    card.hass = h;
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls, [["bticino_c300x", "hangup_call", {device_id: "garten", call_id: "abcd1234-5"}]]);
    assert.equal(microphones, 0);
  } finally { card.disconnectedCallback(); globalThis.sessionStorage = oldStore; }
});

test("an implicitly pinned fixed camera cannot become the station camera on registry replacement", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?fixed-role");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, ws, calls} = pinFixture();
  card.setConfig({entity: "camera.garten_camera"});
  card.hass = h;
  try {
    await card._actionButtonEl.dispatch("click");
    const id = "camera.garten_camera";
    h.entities[id] = h.entities[stationCamera];
    h.states[id] = {...h.states[stationCamera], entity_id: id};
    card.hass = h;
    assert.equal(card._mediaEl.lastChild, null);
    assert.equal(card._actionButtonEl.hidden, true, "never reinterpret a fixed card as the following camera");
    assert.equal(await card._startTalkback(), false);
    assert.equal(ws.length, 1);
    assert.deepEqual(calls, []);
  } finally { card.disconnectedCallback(); }
});

test("a closed fixed WebRTC viewer is released without an HLS fallback", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-failed-hls");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, ws, offers, peers, closed} = pinFixture();
  card.setConfig({entity: "camera.garten_camera"});
  card.hass = h;
  try {
    await card._actionButtonEl.dispatch("click");
    offers[0].receive({type: "closed"});
    assert.equal(peers[0].closed, true);
    assert.deepEqual(closed, ["camera.garten_camera"]);
    assert.deepEqual(ws, [{type: "camera/webrtc/get_client_config", entity_id: "camera.garten_camera"}]);
    assert.equal(card._mediaEl.lastChild, null);
    assert.equal(card._actionButtonEl.title, "Stream");
  } finally { card.disconnectedCallback(); }
});

test("a fixed viewer whose view another start took over says so", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-taken-over");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, offers, peers} = pinFixture();
  card.setConfig({entity: "camera.garten_camera"});
  card.hass = h;
  try {
    await card._actionButtonEl.dispatch("click");
    offers[0].receive({type: "closed", reason: "view_taken_over"});
    assert.equal(peers[0].closed, true);
    assert.equal(card._error, "Ended: another entrance is shown");
    assert.equal(card._mediaEl.lastChild, null);
  } finally { card.disconnectedCallback(); }
});

test("a station view that a unit's start took over says so", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?station-taken-over");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({entity: stationCamera});
  card.hass = fakeHass();
  try {
    let closed = false;
    card._webrtc = {running: true, close() { closed = true; }};
    card._handleWebrtcClosed("view_taken_over");
    assert.equal(closed, true);
    assert.equal(card._error, "Ended: another entrance is shown");
  } finally { card.disconnectedCallback(); }
});

test("a start refused for an unanswered outdoor unit says so in the card's language, once", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?unit-retry-wait");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({entity: stationCamera});
  const refusal = Object.assign(new Error("The outdoor unit did not answer the station's request"),
    {code: "view_unit_retry_wait"});
  let starts = 0;
  let failure = refusal;
  card._webrtc.start = async () => { starts++; throw failure; };
  try {
    for (const [language, text] of [
      ["en", "The outdoor unit did not answer. Try again in a minute."],
      ["de", "Die Außenstelle hat nicht geantwortet. In einer Minute erneut versuchen."],
    ]) {
      card.hass = {...fakeHass(), language};
      starts = 0;
      assert.equal(await card._startTalkback({microphone: false}), false);
      assert.equal(card._error, text);
      // The error rerenders the card; nothing starts the stream again.
      for (let i = 0; i < 5; i++) card._updateState();
      await new Promise((resolve) => setImmediate(resolve));
      assert.equal(starts, 1);
      assert.equal(card._secondaryEl.textContent, text);
    }
    // Any other failure keeps the words Home Assistant sent.
    failure = Object.assign(new Error("provider unavailable"), {code: "go2rtc_webrtc_offer_failed"});
    assert.equal(await card._startTalkback({microphone: false}), false);
    assert.equal(card._error, "provider unavailable");
  } finally { card.disconnectedCallback(); }
});

test("archive follows only the resolved pin, catalog camera or positively identified main entrance", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?archive-routing");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs} = pinFixture();
  const selected = config => {
    card.setConfig(config);
    card.hass = h;
    let controls;
    card._cardMedia.controls.configure = input => { controls = input; };
    card._cardMedia.configure();
    return controls.enabled ? controls.scope : null;
  };
  try {
    assert.deepEqual(selected({entity: stationCamera}), {unit_id: "20"});
    assert.deepEqual(selected({}), {unit_id: "20"});
    assert.deepEqual(selected({entity: "camera.garten_camera"}), {unit_id: "21"});
    assert.deepEqual(selected({entity: stationCamera, unit_id: "22"}), {unit_id: "22"});
    assert.equal(selected({entity: stationCamera, unit_id: "23"}), null);
    assert.equal(selected({entity: stationCamera, source_id: "tvcc_21_2"}), null);
    attrs.default_unit = "23";
    assert.equal(selected({entity: stationCamera}), null);
    attrs.default_unit = "20";
    Object.assign(attrs, {call_id: "abcd1234-7", call_state: "ringing", call_kind: "ring", call_unit: "21",
      call_attribution: "default_fallback", media_state: "ring_pending"});
    assert.equal(selected({entity: stationCamera}), null);
    attrs.call_attribution = "caller_frame";
    assert.deepEqual(selected({entity: stationCamera}), {unit_id: "21"});
    const id = "camera.courtyard";
    h.devices["device-1"].identifiers = [["bticino_c300x","station-a"]];
    h.entities[id] = {entity_id:id, device_id:"device-1", platform:"bticino_c300x",config_entry_id:"entry-1",
      unique_id:"station-a_camera_tvcc_21_2"};
    h.states[id] = {state: "idle", attributes: {source_type: "tvcc", source_id: "tvcc_21_2", supported_features:2}};
    assert.deepEqual(selected({entity: id}), {source_id: "tvcc_21_2"});
    const named = h.entities[id];
    h.entities[id] = h.entities[stationCamera];
    h.states[id] = h.states[stationCamera];
    card.hass = h;
    assert.equal(card._sourceRole(), "missing", "a replaced named camera is not a following station card");
    h.entities[id] = named;
    h.states[id] = {state: "idle", attributes: {source_type: "tvcc", source_id: "tvcc_21_2"}};
    assert.equal(selected({entity: id, entry_id: "other"}), null);
    h.entities[id].platform = "generic";
    assert.equal(selected({entity: id}), null);
  } finally { card.disconnectedCallback(); }
});

test("unit pin refreshes its poster from its camera only, never from the station", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?archive-poster");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, attrs} = pinFixture();
  const fixed = h.states["camera.garten_camera"];
  const now = Date.now()/1000, id = "c".repeat(64), urls = [];
  Object.assign(attrs, {stream_snapshots: true, snapshot_latest: "later-at-another-door", snapshot_captured_at: now});
  h.fetchWithAuth = async url => {
    urls.push(url);
    return url.includes(id) ? new Response("ours", {headers: {"Content-Type": "image/jpeg"}}) :
      Response.json({scope: {unit_id: "21"}, items: [{id, kind: "image", at: now-100, expires_at: now+100, revision: "1"}]});
  };
  try {
    card.setConfig({entity: "camera.garten_camera"});
    card.hass = h;
    await new Promise(setImmediate);
    assert.deepEqual(urls, []);
    h.states["camera.garten_camera"] = {...fixed, attributes: {...fixed.attributes,
      stream_snapshots: true, snapshot_latest: "fixed-one", snapshot_captured_at: now}};
    card.hass = h;
    await new Promise(setImmediate);
    assert.deepEqual(urls, ["", "/" + id].map(suffix => "/api/bticino_c300x/media-history/entry-1" + suffix + "?unit_id=21"));
    assert.ok(card._snapshotEl.src.startsWith("blob:"));
    assert.equal(card._snapshotCapturedAt, now-100);
    await card._cardMedia.controls.dispatch("archive-refused");
    card.hass = h;
    assert.equal(card._snapshotUrl, "", "a scoped list/item refusal also clears the poster");
    assert.equal(urls.length, 2, "unchanged signals must not automatically retry a refusal");
    h.states["camera.garten_camera"] = {...fixed, attributes: {...fixed.attributes,
      stream_snapshots: true, snapshot_latest: "fixed-two", snapshot_captured_at: now}};
    card.hass = h;
    await new Promise(setImmediate);
    assert.equal(urls.length, 4, "a new image for the same camera can invalidate its poster independently");
    assert.ok(urls.every(url => url.endsWith("?unit_id=21")));
    assert.ok(card._snapshotEl.src.startsWith("blob:"), "new scoped photo can be shown after revalidation");
    card.setConfig({entity: "camera.garage_camera"});
    card.hass = h;
    await new Promise(setImmediate);
    assert.equal(card._snapshotUrl, "");
    assert.equal(card._snapshotEl.hidden, true);
  } finally { card.disconnectedCallback(); }
});

for (const type of ["tvcc", "vde_camera"]) test(type + " Repair card uses the selected entity's friendly name and viewer only", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?named-repair-" + type);
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h, calls, ws, addCamera} = equipmentFixture(type,"44"), id = "camera.renamed_courtyard", name = "Courtyard <west>";
  const source = type + "_44";
  addCamera(id); h.states[id].attributes.friendly_name = name;
  const events = [];
  card.dispatchEvent = event => events.push(event);
  try {
    card.setConfig({entity: id});
    card.hass = h;
    assert.equal(card._titleEl.textContent, name);
    assert.deepEqual(card._cardMedia.controls.configuration.scope, {source_id: source});
    assert.equal(card._doorButtonEl.disabled && card._lightButtonEl.disabled && card._micButtonEl.disabled, true);
    assert.equal(card._deviceActionEntity("door_unlock"), "");
    assert.equal(card._deviceActionEntity("stair_light"), "");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(events.filter(e => e.type === "hass-more-info"), []);
    assert.equal(await card._startTalkback(), false);
    assert.deepEqual(calls, []);
    assert.deepEqual(ws, [{type:"camera/webrtc/get_client_config", entity_id:id}]);
    assert.equal(card._mediaEl.lastChild.selector, "video");
    delete h.states[id].attributes.friendly_name;
    card.hass = h;
    assert.equal(card._titleEl.textContent, id, "an unnamed catalog camera never takes the station name");
    h.entities[id].disabled_by = "user";
    card.hass = h;
    assert.equal(card._cardMedia.controls.configuration.enabled, false);
    assert.equal(card._actionButtonEl.disabled, true);
  } finally { card.disconnectedCallback(); }
});

function equipmentFixture(kind, address = "21#2", base = pinFixture()) {
  const {h} = base;
  const station = "c300x-001122334455", child = kind + "-device", entry = "entry-1";
  const sensor = "sensor.renamed_" + kind, camera = "camera.renamed_catalog", button = "button.renamed_output";
  const source = kind + "_" + address.replaceAll("#", "_");
  const transport = h.callWS;
  h.callWS = msg => msg.type === "config/entity_registry/get_entries"
    ? Promise.resolve(Object.fromEntries(msg.entity_ids.map(id => [id,h.entities[id]]))) : transport(msg);
  Object.assign(h.devices["device-1"], {identifiers: [["bticino_c300x", station]], name: "Indoor"});
  h.devices[child] = {identifiers: [["bticino_c300x", station + ":accessory:" + kind + ":" + address]],
    config_entries: [entry], via_device_id: "device-1", name: "Real <configured>"};
  const add = (id, key, uid, state, attributes) => {
    h.entities[id] = {entity_id: id, device_id: child, config_entry_id: entry, platform: "bticino_c300x",
      translation_key: key, unique_id: station + "_" + uid};
    h.states[id] = {state, attributes};
  };
  add(sensor, "bus_address", "accessory_" + kind + "_" + address + "_bus_address", address, {});
  const addCamera = (id = camera) => add(id, null, "camera_" + source, "idle",
    {source_type: kind, source_id: source, friendly_name: "Live <camera>", supported_features: 2});
  const activation = "station_actuator_" + address.replaceAll("#", "_");
  const addButton = () => add(button, null, "device_activation_" + activation, "unknown",
    {activation_id: activation, activation_type: "actuator", source: "station", unit: null, address});
  return {...base, entry, child, camera, sensor, button, addCamera, addButton};
}

test("camera device promotes only its single exact catalog stream and stops locally", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?equipment-camera");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = equipmentFixture("tvcc");
  const config = {card_type:"camera", entity:f.sensor, entry_id:f.entry, grid_options:{columns:6,rows:"auto"}};
  const microphones = fakeMicrophones({granted: true});
  try {
    card.setConfig(config); card.hass = f.h;
    assert.equal(card._titleEl.textContent, "Real <configured>");
    assert.match(card._secondaryEl.textContent, /21#2/);
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:information-outline");
    f.addCamera(); card.hass = f.h;
    assert.equal(card._actionButtonEl.title, "Stream");
    await card._actionButtonEl.dispatch("click");
    const player = card._mediaEl.lastChild;
    assert.deepEqual(f.ws, [{type:"camera/webrtc/get_client_config",entity_id:f.camera}]);
    assert.equal(microphones.streams.length, 0, "a camera has no speaker: its view never asks for the microphone");
    assert.equal(player.selector, "video");
    player.dispatch("playing");
    assert.match(card._secondaryEl.textContent, /Live/);
    card.setConfig({...config,grid_options:{rows:"auto",columns:6}});
    assert.equal(card._mediaEl.lastChild, player, "unrelated dashboard patch cannot close the same manual player");
    assert.equal(card._actionButtonEl.title, "Stop");
    await card._actionButtonEl.dispatch("click");
    assert.equal(card._mediaEl.lastChild, null);
    f.addCamera("camera.second"); card.hass = f.h;
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:information-outline");
    assert.equal(card._cardMedia.controls.configuration.enabled, false);
    delete f.h.entities["camera.second"]; delete f.h.states["camera.second"];
    card.setConfig({...config,entity:f.camera}); card.hass = f.h;
    assert.equal(card._actionButtonEl.title,"Stream");
    f.h.states[f.camera] = {state:"unavailable",attributes:{}}; card.hass = f.h;
    assert.equal(card._actionIconEl.attributes.get("icon"),"mdi:information-outline");
    assert.equal(card._titleEl.textContent,"Real <configured>");
    assert.equal(card._cardMedia.controls.configuration.enabled,false);
    assert.deepEqual(f.calls, []);
  } finally {card.disconnectedCallback(); microphones.restore();}
});

test("intercom is exact device details only; actuator dispatches only its verified bound HA button", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?equipment-actions");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const paths = [];
  globalThis.history = {pushState: (_s,_t,path) => paths.push(path)};
  try {
    for (const kind of ["internal_intercom","external_intercom","switchboard","actuator"]) {
      const f = equipmentFixture(kind, kind === "switchboard" ? "31" : kind === "actuator" ? "21" : "13");
      const type = kind === "actuator" ? kind : "intercom";
      card.setConfig({card_type:type, entity:f.sensor, entry_id:f.entry}); card.hass = f.h;
      await card._actionButtonEl.dispatch("click");
      assert.equal(paths.at(-1), "/config/devices/device/" + f.child);
      assert.equal(card._micButtonEl.disabled && card._doorButtonEl.disabled && card._lightButtonEl.disabled, true);
      assert.deepEqual([f.calls, f.ws], [[], []]);
      if (type !== "actuator") continue;
      f.addButton(); card.hass = f.h;
      await card._actionButtonEl.dispatch("click");
      assert.deepEqual(f.calls, [["button","press",{entity_id:f.button}]]);
      f.h.callWS = async () => ({[f.sensor]:f.h.entities[f.sensor],[f.button]:{...f.h.entities[f.button],unique_id:"wrong"}});
      await card._actionButtonEl.dispatch("click");
      assert.equal(f.calls.length,1, "a refused fresh registry UID never dispatches button.press");
      f.h.states[f.button].attributes.unit = "20"; card.hass = f.h;
      assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:information-outline");
      f.h.entities[f.sensor].unique_id += "_wrong"; card.hass = f.h;
      assert.equal(card._actionButtonEl.disabled, true);
      assert.equal(f.calls.length, 1);
    }
  } finally {card.disconnectedCallback();}
});

function intercomFixture(kind = "internal_intercom", address = "18", base) {
  const f = equipmentFixture(kind, address, base), {h} = f, station = "c300x-001122334455";
  const call = "button.call_" + kind, event = "event.indoor_intercom_call";
  h.entities[call] = {entity_id: call, device_id: f.child, config_entry_id: f.entry, platform: "bticino_c300x",
    translation_key: "intercom_call", unique_id: station + "_accessory_" + kind + "_" + address + "_call"};
  h.states[call] = {state: "unknown", attributes: {}};
  h.entities[event] = {entity_id: event, device_id: "device-1", config_entry_id: f.entry, platform: "bticino_c300x",
    translation_key: "intercom_call", unique_id: station + "_intercom_call"};
  h.states[event] = {state: "unknown", attributes: {}};
  const hangup = "button.indoor_hang_up_intercom_call";
  // Available whenever the agent is: the station refuses a hang-up without a call.
  const addHangup = (state = "unknown") => {
    h.entities[hangup] = {entity_id: hangup, device_id: "device-1", config_entry_id: f.entry, platform: "bticino_c300x",
      translation_key: "intercom_hangup", unique_id: station + "_intercom_hangup"};
    h.states = {...h.states, [hangup]: {state, attributes: {}}};
  };
  const fire = (type, attrs, at = new Date()) => {
    h.states = {...h.states, [event]: {state: at.toISOString(), attributes: {event_type: type, kind: "internal",
      answered: false, reason: null, intercom_call_id: "aabbccdd-1", ...attrs}}};
  };
  const callState = "sensor.indoor_station_call_state";
  const setCallState = state => {
    h.entities[callState] = {entity_id: callState, device_id: "device-1", config_entry_id: f.entry,
      platform: "bticino_c300x", translation_key: "station_call_state", unique_id: station + "_station_call_state"};
    h.states = {...h.states, [callState]: {state, attributes: {}}};
  };
  return {...f, call, event, fire, hangup, addHangup, setCallState};
}

test("an intercom card hangs up its displayed instance with its station button as the permission target", async (t) => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?intercom-hangup");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = intercomFixture(), h = f.h;
  const icon = () => card._actionIconEl.attributes.get("icon");
  try {
    t.mock.timers.enable({apis: ["setTimeout"]});
    f.addHangup();
    card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry}); card.hass = h;
    assert.equal(icon(), "mdi:phone-outgoing", "no hang-up without a call");
    // Whenever the card shows a live call with its unit, also one HA saw start
    // before a restart or a reload: the button needs no intercom event.
    for (const [type, attrs] of [
      ["outgoing", {direction: "outgoing", peer: "18", phase: "ringing"}],
      ["peer_identified", {direction: "incoming", peer: "18", phase: "ringing"}],
      ["answered", {direction: "incoming", peer: "18", phase: "answered", answered: true}],
    ]) {
      f.fire(type, attrs); card.hass = h;
      assert.equal(icon(), "mdi:phone-hangup", type);
      assert.equal(card._actionButtonEl.title, "Hang Up");
      assert.equal(card._actionButtonEl.disabled, false);
    }
    await card._actionButtonEl.dispatch("click");
    const hangups = () => f.ws.filter(msg => msg.type === "bticino_c300x/intercom/hangup");
    assert.deepEqual(hangups(), [{type: "bticino_c300x/intercom/hangup", entity_id: f.hangup,
      entry_id: f.entry, intercom_call_id: "aabbccdd-1"}]);
    assert.deepEqual(f.calls, []);
    // A live call with another unit, or before the caller is known: not this card's call.
    for (const peer of ["15", null]) {
      f.fire("outgoing", {direction: peer ? "outgoing" : "incoming", peer, phase: "ringing"}); card.hass = h;
      assert.equal(icon(), "mdi:phone-outgoing", String(peer));
      assert.equal(card._actionButtonEl.disabled, true);
    }
    // The agent away: the control stays and cannot be pressed.
    f.fire("answered", {direction: "outgoing", peer: "18", phase: "answered", answered: true});
    f.addHangup("unavailable"); card.hass = h;
    assert.equal(icon(), "mdi:phone-hangup");
    assert.equal(card._actionButtonEl.disabled, true);
    await card._actionButtonEl.dispatch("click");
    assert.equal(hangups().length, 1);
    // Another station's button: no hang-up.
    f.addHangup("unknown"); h.entities[f.hangup].unique_id = "c300x-other_intercom_hangup"; card.hass = {...h};
    assert.equal(icon(), "mdi:phone-outgoing");
    f.addHangup("unknown"); card.hass = {...h};
    // A refused registry recheck never presses.
    const transport = f.h.callWS;
    f.h.callWS = async () => ({[f.sensor]: h.entities[f.sensor], [f.hangup]: {...h.entities[f.hangup], unique_id: "wrong"}});
    card.hass = h;
    assert.equal(icon(), "mdi:phone-hangup");
    await card._actionButtonEl.dispatch("click");
    assert.equal(hangups().length, 1);
    // A call that is already over: the station's refusal, for a short time.
    f.h.callWS = transport; card.hass = h;
    h.callWS = async msg => {
      if (msg.type === "bticino_c300x/intercom/hangup") throw {code:"home_assistant_error", message:"The station has no intercom call."};
      return transport(msg);
    };
    await card._actionButtonEl.dispatch("click");
    assert.equal(card._secondaryEl.textContent.split(" / ")[0], "The station has no intercom call.");
    t.mock.timers.tick(2000);
    assert.equal(card._secondaryEl.textContent.split(" / ")[0], "In conversation");
    // The ended call ends the hang-up control.
    f.fire("ended", {direction: "outgoing", peer: "18", phase: "ended", answered: true, reason: "end_frame"});
    card.hass = h;
    assert.equal(icon(), "mdi:phone-outgoing");
    assert.equal(card._actionButtonEl.disabled, false);
  } finally { t.mock.timers.reset(); card.disconnectedCallback(); }
});

test("the intercom card keeps Hang Up at minute eleven and drops it at the native timeout", async (t) => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?intercom-deadline");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = intercomFixture();
  const at = Date.parse("2026-12-05T19:45:00Z");
  let now = at;
  t.mock.method(Date, "now", () => now);
  try {
    f.addHangup();
    f.fire("answered", {direction: "incoming", peer: "18", phase: "answered", answered: true}, new Date(at));
    card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry});
    now = at + 11 * 60_000; card.hass = f.h;
    assert.match(card._secondaryEl.textContent, /^In conversation \/ /);
    assert.equal(card._actionButtonEl.title, "Hang Up");
    assert.equal(card._actionButtonEl.disabled, false);
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(f.ws, [{type:"bticino_c300x/intercom/hangup", entity_id:f.hangup, entry_id:f.entry, intercom_call_id:"aabbccdd-1"}]);
    now = at + 30 * 60_000;
    await card._actionButtonEl.dispatch("click");
    assert.equal(f.ws.length, 1, "the rendered Hang Up is no longer valid");
    card.hass = f.h;
    assert.match(card._secondaryEl.textContent, /^Idle \/ /);
    assert.equal(card._actionButtonEl.title, "Call");
    assert.equal(card._actionButtonEl.disabled, false);
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(f.calls, [["button", "press", {entity_id: f.call}]]);
  } finally { card.disconnectedCallback(); }
});

async function expiryFixture(t, name) {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?expiry-" + name);
  t.mock.timers.enable({apis: ["Date", "setTimeout"], now: Date.parse("2026-12-05T19:45:00Z")});
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = intercomFixture();
  f.addHangup();
  card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry});
  card.hass = f.h;
  t.after(() => card.disconnectedCallback());
  const show = (phase, seq = 1, age = 0) => {
    f.fire(phase === "ringing" ? "incoming" : phase, {direction: "incoming", peer: "18", phase,
      answered: phase !== "ringing", intercom_call_id: "aabbccdd-" + seq}, new Date(Date.now() - age));
    card.hass = f.h;
  };
  return {card, f, show, status: () => card._secondaryEl.textContent.split(" / ")[0]};
}

for (const [phase, lifetime, live] of [["ringing", 90_000, "Incoming call"], ["answered", 1_800_000, "In conversation"]]) {
  test("intercom deadline repaints " + phase + " exactly once without an HA update", async t => {
    const {card, f, show, status} = await expiryFixture(t, phase);
    show(phase, 1, 15_000);
    const render = t.mock.method(card, "_updateState"), ws = t.mock.method(f.h, "callWS");
    const event = f.h.states[f.event];
    t.mock.timers.tick(lifetime - 15_000 - 1);
    assert.equal(status(), live);
    assert.equal(card._actionButtonEl.title, "Hang Up");
    assert.equal(render.mock.callCount(), 0, "no polling while live");
    t.mock.timers.tick(1);
    assert.equal(status(), "Idle");
    assert.equal(card._actionButtonEl.title, "Call");
    assert.equal(card._actionButtonEl.disabled, false);
    t.mock.timers.tick(lifetime);
    assert.equal(render.mock.callCount(), 1);
    assert.equal(ws.mock.callCount(), 0);
    assert.deepEqual(f.calls, []);
    assert.equal(f.h.states[f.event], event);
    assert.equal(event.attributes.phase, phase, "expiry is not an ended event");
  });
}

test("intercom deadline follows a replacement even when its label does not change", async t => {
  const {card, f, show, status} = await expiryFixture(t, "replacement");
  show("ringing");
  t.mock.timers.tick(40_000);
  show("ringing", 2);
  const render = t.mock.method(card, "_updateState");
  t.mock.timers.tick(50_000);
  assert.equal(render.mock.callCount(), 0, "the first call's deadline was cancelled");
  t.mock.timers.tick(39_999);
  assert.equal(status(), "Incoming call");
  t.mock.timers.tick(1);
  assert.equal(status(), "Idle");
  assert.equal(render.mock.callCount(), 1);
  assert.deepEqual(f.calls, []);
});

test("intercom deadline cancels the old callback when two calls have the same expiry", async t => {
  const {card, f, show, status} = await expiryFixture(t, "same-expiry");
  const arm = t.mock.method(window, "setTimeout"), clear = t.mock.method(window, "clearTimeout");
  show("ringing");
  const old = arm.mock.calls.find(call => call.arguments[1] === 90_000);
  assert.ok(old, "the first event owns a deadline");
  show("ringing", 2);
  assert.ok(clear.mock.calls.some(call => call.arguments[0] === old.result), "the old timeout was cancelled");
  const render = t.mock.method(card, "_updateState");
  old.arguments[0]();
  assert.equal(render.mock.callCount(), 0, "a stale callback cannot repaint the replacement");
  t.mock.timers.tick(90_000);
  assert.equal(status(), "Idle");
  assert.equal(render.mock.callCount(), 1);
  assert.deepEqual(f.calls, []);
});

test("intercom deadline follows answer, end, detach and reattach", async t => {
  const {card, f, show, status} = await expiryFixture(t, "lifecycle");
  show("ringing");
  t.mock.timers.tick(1000);
  show("answered");
  const render = t.mock.method(card, "_updateState");
  t.mock.timers.tick(89_000);
  assert.equal(status(), "In conversation");
  assert.equal(render.mock.callCount(), 0, "no wake for the replaced ringing phase");
  show("ended");
  const afterEnd = render.mock.callCount();
  t.mock.timers.tick(1_800_000);
  assert.match(status(), /^Last call:/);
  assert.equal(render.mock.callCount(), afterEnd, "no wake for an ended call");
  show("ringing", 2);
  card.disconnectedCallback();
  const detached = render.mock.callCount();
  t.mock.timers.tick(90_000);
  assert.equal(render.mock.callCount(), detached, "no wake after teardown");
  card.connectedCallback();
  assert.equal(status(), "Idle");
  show("ringing", 3);
  card.disconnectedCallback();
  t.mock.timers.tick(10_000);
  card.connectedCallback();
  t.mock.timers.tick(79_999);
  assert.equal(status(), "Incoming call");
  t.mock.timers.tick(1);
  assert.equal(status(), "Idle", "reattachment uses the original deadline");
  assert.deepEqual(f.calls, []);
});

test("an intercom card shows the calls with its unit and calls it through its HA button", async (t) => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?intercom-call");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = intercomFixture(), h = f.h;
  const status = () => card._secondaryEl.textContent.split(" / ")[0];
  try {
    card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry}); card.hass = h;
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone-outgoing");
    assert.equal(card._actionButtonEl.title, "Call");
    assert.equal(card._actionButtonEl.disabled, false);
    assert.equal(card._secondaryEl.textContent, "Idle / Internal intercom / Bus address: 18");
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(f.calls, [["button", "press", {entity_id: f.call}]]);
    // Outgoing to this unit: calling, then the talk; the button waits.
    f.fire("outgoing", {direction: "outgoing", peer: "18", phase: "ringing"}); card.hass = h;
    assert.equal(status(), "Calling");
    assert.equal(card._actionButtonEl.disabled, true);
    await card._actionButtonEl.dispatch("click");
    assert.equal(f.calls.length, 1, "no second call while the station is in one");
    f.fire("answered", {direction: "outgoing", peer: "18", phase: "answered", answered: true}); card.hass = h;
    assert.equal(status(), "In conversation");
    assert.equal(card._actionButtonEl.disabled, true);
    const at = new Date();
    f.fire("ended", {direction: "outgoing", peer: "18", phase: "ended", answered: false, reason: "end_frame"}, at);
    card.hass = h;
    const time = at.toLocaleString("en", {hour: "2-digit", minute: "2-digit"});
    assert.equal(status(), "Last call: outgoing, not answered, " + time);
    assert.equal(card._actionButtonEl.disabled, false);
    // Incoming from this unit, before and after its caller frame.
    f.fire("incoming", {direction: "incoming", peer: null, phase: "ringing"}); card.hass = h;
    assert.equal(status(), "Station in an intercom call");
    assert.equal(card._actionButtonEl.disabled, true);
    f.fire("peer_identified", {direction: "incoming", peer: "18", phase: "ringing"}); card.hass = h;
    assert.equal(status(), "Incoming call");
    f.fire("ended", {direction: "incoming", peer: "18", phase: "ended", answered: true, reason: "station_idle"}, at);
    card.hass = h;
    assert.equal(status(), "Last call: incoming, answered, " + time);
    // A call with another unit keeps the station busy but is not this unit's call.
    f.fire("outgoing", {direction: "outgoing", peer: "15", phase: "ringing"}); card.hass = h;
    assert.equal(status(), "Station in an intercom call");
    assert.equal(card._actionButtonEl.disabled, true);
    f.fire("ended", {direction: "outgoing", peer: "15", phase: "ended", reason: "end_frame"}); card.hass = h;
    assert.equal(status(), "Idle");
    // A live call HA never saw end does not block the card for good.
    f.fire("outgoing", {direction: "outgoing", peer: "18", phase: "ringing"}, new Date(Date.now() - 11 * 60 * 1000));
    card.hass = h;
    assert.equal(status(), "Idle");
    assert.equal(card._actionButtonEl.disabled, false);
    // A refusal shows the translated error of HA for a short time, without a new intercom event.
    t.mock.timers.enable({apis: ["setTimeout"]});
    const calls = h.callService;
    h.callService = async () => { throw {code: "home_assistant_error", message: "The station is busy."}; };
    await card._actionButtonEl.dispatch("click");
    assert.equal(status(), "The station is busy.");
    assert.equal(card._secondaryEl.classList.contains("error"), true);
    t.mock.timers.tick(1999);
    assert.equal(status(), "The station is busy.");
    t.mock.timers.tick(1);
    assert.equal(status(), "Idle");
    assert.equal(card._secondaryEl.classList.contains("error"), false);
    assert.equal(card._actionButtonEl.disabled, false);
    // Or until the next intercom event.
    await card._actionButtonEl.dispatch("click");
    assert.equal(status(), "The station is busy.");
    f.fire("ended", {direction: "outgoing", peer: "18", phase: "ended", reason: "timeout"}); card.hass = h;
    assert.match(status(), /^Last call: outgoing, not answered, /);
    assert.equal(card._secondaryEl.classList.contains("error"), false);
    // A refusal does not outlive the card leaving the page and coming back.
    await card._actionButtonEl.dispatch("click");
    assert.equal(status(), "The station is busy.");
    card.disconnectedCallback();
    t.mock.timers.tick(500);
    card.connectedCallback(); card.hass = h;
    t.mock.timers.tick(60000);
    assert.match(status(), /^Last call: outgoing, not answered, /);
    // The station in another call (a door ring, a view, the answering machine, a playback) refuses
    // to call: no press, and the status says why Call waits.
    h.callService = calls; f.calls.length = 0;
    for (const state of ["ringing", "viewing", "conversation", "answering_machine", "playback"]) {
      f.setCallState(state); card.hass = h;
      assert.equal(card._actionButtonEl.disabled, true, state);
      await card._actionButtonEl.dispatch("click");
      assert.equal(status(), "Station busy", state);
    }
    assert.deepEqual(f.calls, []);
    // Idle, or not known (a code without a name, the agent restarted): the station decides.
    for (const state of ["idle", "unknown"]) {
      f.setCallState(state); card.hass = h;
      assert.equal(card._actionButtonEl.disabled, false, state);
      assert.match(status(), /^Last call: /, state);
    }
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(f.calls, [["button", "press", {entity_id: f.call}]]);
  } finally { t.mock.timers.reset(); card.disconnectedCallback(); }
});

test("an external intercom card says so, calls its unit and tells a call that rang as an internal one", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?intercom-external");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = intercomFixture("external_intercom", "18#2");
  const h = f.h, status = () => card._secondaryEl.textContent.split(" / ")[0];
  const downgraded = "rang as an internal call: no apartment interface answered";
  try {
    card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry}); card.hass = h;
    assert.equal(card._secondaryEl.textContent, "Idle / External intercom / Bus address: 18#2");
    assert.equal(card._actionButtonEl.title, "Call");
    assert.equal(card._actionButtonEl.disabled, false);
    await card._actionButtonEl.dispatch("click");
    assert.deepEqual(f.calls, [["button", "press", {entity_id: f.call}]]);
    f.fire("outgoing", {direction: "outgoing", kind: "external", requested_kind: null, peer: "18#2", phase: "ringing"});
    card.hass = h;
    assert.equal(status(), "Calling");
    assert.equal(card._actionButtonEl.disabled, true);
    // No apartment interface took it: the station rang the unit as an internal call.
    f.fire("answered", {direction: "outgoing", kind: "internal", requested_kind: "external", peer: "18#2",
      phase: "answered", answered: true}); card.hass = h;
    assert.equal(status(), "In conversation, " + downgraded);
    const at = new Date(), time = at.toLocaleString("en", {hour: "2-digit", minute: "2-digit"});
    f.fire("ended", {direction: "outgoing", kind: "internal", requested_kind: "external", peer: "18#2",
      phase: "ended", answered: true, reason: "end_frame"}, at); card.hass = h;
    assert.equal(status(), "Last call: outgoing, answered, " + time + ", " + downgraded);
    // Through an apartment interface: an external call, nothing to add.
    f.fire("ended", {direction: "outgoing", kind: "external", requested_kind: null, peer: "18#2",
      phase: "ended", answered: false, reason: "end_frame"}, at); card.hass = h;
    assert.equal(status(), "Last call: outgoing, not answered, " + time);
    // A caller whose archive lacks the level is this unit in an external call, not in an internal one.
    f.fire("peer_identified", {direction: "incoming", kind: "external", peer: "18", phase: "ringing"}); card.hass = h;
    assert.equal(status(), "Incoming call");
    f.fire("peer_identified", {direction: "incoming", kind: "internal", peer: "18", phase: "ringing"}); card.hass = h;
    assert.equal(status(), "Station in an intercom call");
  } finally { card.disconnectedCallback(); }
});

test("an internal intercom card is not the external unit at the same number", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?intercom-internal-18");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = intercomFixture(), h = f.h;
  try {
    card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry}); card.hass = h;
    f.fire("answered", {direction: "outgoing", kind: "internal", requested_kind: "external", peer: "18#2",
      phase: "answered", answered: true}); card.hass = h;
    assert.equal(card._secondaryEl.textContent.split(" / ")[0], "Station in an intercom call");
  } finally { card.disconnectedCallback(); }
});

test("intercom cards at the same display address cannot hang up one another's calls", async (t) => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?intercom-shared-address");
  const inside = intercomFixture(), outside = intercomFixture("external_intercom", "18", inside);
  const makeCard = f => {
    const card = new (registry.get("c300x-doorbell-call-card"))();
    card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry});
    return card;
  };
  const internal = makeCard(inside), external = makeCard(outside);
  inside.addHangup();
  try {
    for (const [kind, requested, owner, other] of [
      ["internal", null, internal, external],
      ["external", null, external, internal],
      ["internal", "external", external, internal],
    ]) await t.test(requested ? "external call downgraded to internal" : kind, async () => {
      const attrs = {direction: "outgoing", kind, requested_kind: requested, peer: "18", answered: true};
      inside.fire("answered", {...attrs, phase: "answered"});
      internal.hass = external.hass = inside.h;
      assert.equal(other._actionButtonEl.title, "Call");
      assert.equal(other._actionButtonEl.disabled, true);
      assert.match(other._secondaryEl.textContent, /^Station in an intercom call \/ /);
      inside.calls.length = inside.ws.length = 0;
      await other._actionButtonEl.dispatch("click");
      assert.deepEqual([inside.calls, inside.ws], [[], []]);
      assert.equal(owner._actionButtonEl.title, "Hang Up");
      assert.equal(owner._actionButtonEl.disabled, false);
      await owner._actionButtonEl.dispatch("click");
      assert.deepEqual(inside.calls, []);
      assert.deepEqual(inside.ws, [{type:"bticino_c300x/intercom/hangup", entity_id:inside.hangup,
        entry_id:inside.entry, intercom_call_id:"aabbccdd-1"}]);
      inside.fire("ended", {...attrs, phase: "ended", reason: "end_frame"});
      internal.hass = external.hass = inside.h;
      assert.match(owner._secondaryEl.textContent, /^Last call: outgoing, answered,/);
      assert.match(other._secondaryEl.textContent, /^Idle \/ /);
    });
  } finally { internal.disconnectedCallback(); external.disconnectedCallback(); }
});

test("an intercom card without its usable Call button cannot call", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?intercom-no-call");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = intercomFixture(), h = f.h;
  try {
    card.setConfig({card_type: "intercom", entity: f.sensor, entry_id: f.entry}); card.hass = h;
    h.states = {...h.states, [f.call]: {state: "unavailable", attributes: {}}}; card.hass = h;
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:phone-outgoing");
    assert.equal(card._actionButtonEl.disabled, true, "the agent is away");
    await card._actionButtonEl.dispatch("click");
    // Another station's button, or no capability (no button): only the device details.
    h.states = {...h.states, [f.call]: {state: "unknown", attributes: {}}};
    h.entities[f.call] = {...h.entities[f.call], unique_id: "c300x-other_accessory_internal_intercom_18_call"};
    card.hass = {...h};
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:information-outline");
    delete h.entities[f.call]; delete h.states[f.call]; card.hass = {...h};
    assert.equal(card._actionIconEl.attributes.get("icon"), "mdi:information-outline");
    // The station event still shows the calls with this unit.
    f.fire("outgoing", {direction: "outgoing", peer: "18", phase: "ringing"}); card.hass = {...h};
    assert.match(card._secondaryEl.textContent, /^Calling/);
    assert.deepEqual(f.calls, []);
  } finally { card.disconnectedCallback(); }
});

test("a compact HA registry requires current extended IDs and ignores superseded replies", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?equipment-extended");
  const card = new (registry.get("c300x-doorbell-call-card"))(), f = equipmentFixture("tvcc");
  f.addCamera();
  const replies = [], lookups = [], extended = {...f.h.entities};
  for (const id of [f.camera,f.sensor]) {
    f.h.entities[id] = {...extended[id]}; delete f.h.entities[id].unique_id; delete f.h.entities[id].config_entry_id;
  }
  f.h.callWS = msg => {
    lookups.push(msg); return new Promise(resolve => replies.push(resolve));
  };
  try {
    const cfg = {card_type:"camera",entity:f.sensor,entry_id:f.entry};
    card.setConfig(cfg); card.hass = f.h;
    for (let i=0;i<10;i++) card.hass = {...f.h};
    await Promise.resolve();
    assert.equal(card._actionButtonEl.disabled,true);
    assert.deepEqual(lookups,[{type:"config/entity_registry/get_entries",entity_ids:[f.sensor,f.camera]}]);
    f.h.connection = {}; card.hass = f.h; await Promise.resolve();
    replies[0](extended); await new Promise(setImmediate);
    assert.equal(card._actionButtonEl.disabled,true);
    replies[1](extended); await new Promise(setImmediate);
    assert.equal(card._actionButtonEl.title,"Stream");
    const playing = card._actionButtonEl.dispatch("click"); await Promise.resolve();
    assert.deepEqual(lookups[2],{type:"camera/webrtc/get_client_config",entity_id:f.camera});
    card._handleStateChanged({data:{entity_id:f.camera,new_state:null},time_fired:"2026-11-29T20:00:00Z"});
    assert.equal(card._unitPlayer,null);
    replies[2]({}); await playing;
    assert.equal(card._mediaEl.lastChild || null,null);
    assert.equal(card._actionIconEl.attributes.get("icon"),"mdi:information-outline");
    assert.deepEqual(f.calls,[]);
  } finally {card.disconnectedCallback();}
});

test("explicit outdoor cards keep the status free of bus addresses", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?equipment-unit");
  const card = new (registry.get("c300x-doorbell-call-card"))(), {h} = pinFixture(), id = "camera.front_camera";
  h.devices["device-1"].identifiers=[["bticino_c300x","station-a"]];
  Object.assign(h.devices.front,{name:"Street",identifiers:[["bticino_c300x","station-a:unit:20"]]});
  Object.assign(h.entities[id],{entity_id:id,config_entry_id:"entry-1",unique_id:"station-a_unit_20_camera"});
  try {
    card.setConfig({card_type:"outdoor_unit",entity:id,entry_id:"entry-1",device_id:"front"}); card.hass=h;
    assert.equal(card._titleEl.textContent,"Street");
    assert.doesNotMatch(card._secondaryEl.textContent,/Bus|20/);
    h.states[id].attributes.bus_address="20#2"; card.hass=h;
    assert.equal(card._equipmentRoute().address, "20#2");
    assert.equal(card._secondaryEl.textContent, "Idle");
    assert.equal(card._deviceActionEntity("stair_light"),"");
    Object.assign(h.states[stationCamera].attributes,{call_id:"aabbccdd-7",call_kind:"ring",call_state:"ringing",
      call_attribution:"caller_frame",call_unit:"20",media_state:"ring_pending",media_primary_action:"wait"});
    card.hass=h;
    const ring=card._unitRoute().action;
    await card._openStationCall(ring,"open_station_call");
    assert.equal(card._sourceRole(),"media");
    assert.equal(card._deviceActionEntity("stair_light"),"");
    h.states[stationCamera].attributes.call_state="ended"; card.hass=h;
    assert.equal(card._sourceRole(),"unit");
    h.entities[id].unique_id="station-a_unit_21_camera"; card.hass=h;
    assert.equal(card._actionButtonEl.disabled,true);
  } finally {card.disconnectedCallback();}
});

for (const type of ["station","legacy","outdoor_unit","fallback_pin","camera","intercom","actuator"]) {
  test(type + " refuses a saved entity ID reused by another station, including its state and subscription", async () => {
    const registry = installFakeDom();
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?foreign-" + type);
    const card = new (registry.get("c300x-doorbell-call-card"))();
    const f = equipmentFixture(type === "intercom" ? "external_intercom" : type === "actuator" ? type : "tvcc");
    const h = f.h, outdoor = type === "outdoor_unit", equip = ["camera","intercom","actuator"].includes(type);
    const id = equip ? f.sensor : outdoor ? "camera.front_camera" : stationCamera;
    const config = {entity:id,entry_id:f.entry};
    if (type !== "legacy" && type !== "fallback_pin") config.card_type = type;
    else config.mode = "doorbell_call";
    if (type === "fallback_pin") config.unit_id = "20";
    if (outdoor) {
      h.devices.front.identifiers = [["bticino_c300x","c300x-001122334455:unit:20"]];
      Object.assign(h.entities[id],{entity_id:id,config_entry_id:f.entry,unique_id:"c300x-001122334455_unit_20_camera"});
    }
    try {
      card.setConfig(config); card.hass=h;
      assert.equal(card._resolvedCameraEntityId(),id);
      const old = h.entities[id], renamed = id.split(".")[0] + ".renamed_within_a";
      h.entities[renamed] = {...old,entity_id:renamed}; h.states[renamed] = h.states[id];
      h.devices.foreign = {config_entry_id:"entry-b",identifiers:[["bticino_c300x","station-b"]]};
      h.entities[id] = {...old,device_id:"foreign",config_entry_id:"entry-b"};
      h.states[id] = {state:"idle",attributes:{friendly_name:"Private station B",media_state:"idle"}};
      card.hass=h;
      assert.equal(card._resolvedCameraEntityId(),"", "never read reused B or silently choose renamed A");
      assert.ok(card._cameraEntity() == null);
      assert.ok(!card._stateSubscriptionEntityId);
      assert.equal(card._cardMedia.controls.configuration.enabled,false);
      assert.equal(card._doorButtonEl.disabled && card._actionButtonEl.disabled,true);
      assert.equal(await card._startTalkback(),false);
      await card._actionButtonEl.dispatch("click");
      assert.deepEqual([f.calls,f.ws],[[],[]]);
      // The same refusal applies on first render, before an old observation exists.
      const fresh = new (registry.get("c300x-doorbell-call-card"))();
      try {fresh.setConfig(config); fresh.hass=h; assert.equal(fresh._resolvedCameraEntityId(),"");}
      finally {fresh.disconnectedCallback();}
    } finally {card.disconnectedCallback();}
  });
}

test("an explicit station cannot silently ignore a saved source, unit or conflicting device pin", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?conflicting-station");
  const card = new (registry.get("c300x-doorbell-call-card"))(), {h,ws,calls} = pinFixture();
  try {
    for (const pin of [{source_id:"tvcc_21"},{unit_id:"21"},{device_id:"garten"}]) {
      card.setConfig({card_type:"station",entity:stationCamera,entry_id:"entry-1",...pin}); card.hass=h;
      assert.equal(card._sourceRole(),"missing");
      assert.equal(card._resolvedCameraEntityId(),"");
      assert.equal(card._cardMedia.controls.configuration.enabled,false);
      assert.equal(card._actionButtonEl.disabled,true);
      await card._actionButtonEl.dispatch("click");
    }
    assert.deepEqual([ws,calls],[[],[]]);
  } finally {card.disconnectedCallback();}
});

function fakeHass({ cameraEntity, connection } = {}) {
  return {
    connection,
    devices: { "device-1": { config_entry_id: "entry-1" } },
    entities: {
      "camera.bticino_c300x_doorbell_camera": {
        device_id: "device-1",
        platform: "bticino_c300x",
        translation_key: "doorbell_camera",
      },
      "sensor.bticino_c300x_media_readiness": {
        device_id: "device-1",
        platform: "bticino_c300x",
        translation_key: "media_readiness",
      },
    },
    states: {
      "camera.bticino_c300x_doorbell_camera": cameraEntity || {
        attributes: {
          friendly_name: "Door",
          media_primary_action: "start_stream",
          media_state: "idle",
        },
        state: "idle",
      },
      "sensor.bticino_c300x_media_readiness": {
        attributes: {
          failed_checks: [],
        },
        state: "ready",
      },
    },
    formatEntityName(entity) {
      return entity.attributes.friendly_name;
    },
  };
}

test("the card is suggested for the doorbell camera's registry role, never for an entity id", async () => {
  installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card-metadata.js?suggestion-test");
  const Card = customElements.get("c300x-doorbell-call-card");
  const [{ getEntitySuggestion }] = window.customCards;
  const hass = {
    language: "en",
    states: { "camera.front": {}, "camera.bticino_c300x_doorbell_camera": {}, "camera.gate": {} },
    entities: {
      "camera.front": { platform: "bticino_c300x", device_id: "station", translation_key: "doorbell_camera" },
      "camera.gate": { platform: "bticino_c300x", device_id: "unit21", translation_key: "unit_camera" },
    },
  };
  for (const suggest of [getEntitySuggestion, Card.getEntitySuggestion.bind(Card)]) {
    assert.equal(suggest(hass, "camera.front")[0].config.entity, "camera.front");
    assert.equal(suggest({ ...hass, language: "fr" }, "camera.front")[0].label, "Carte de la station");
    // The 2.x entity id names nothing. A real unit camera selects its pinned view.
    assert.equal(suggest(hass, "camera.bticino_c300x_doorbell_camera"), null);
    assert.equal(suggest(hass, "camera.gate")[0].config.entity, "camera.gate");
  }
});

test("the card uses the English stair light and French station wording", async () => {
  const { C300X_TRANSLATIONS } = await import("../../custom_components/bticino_c300x/frontend/c300x-translations.js");
  const { C300X_MEDIA_TRANSLATIONS } = await import("../../custom_components/bticino_c300x/frontend/c300x-media-translations.js");
  assert.deepEqual([
    C300X_TRANSLATIONS.en.stair_light,
    C300X_TRANSLATIONS.en.show_stair_light,
    C300X_TRANSLATIONS.fr.auto_mode,
    C300X_MEDIA_TRANSLATIONS.fr.picture_not_applied,
    C300X_MEDIA_TRANSLATIONS.fr.picture_busy,
  ], [
    "Stair light",
    "Show Stair light button",
    "Station + Home Call",
    "La station n’a pas appliqué ce réglage.",
    "La station est occupée. Réessayez.",
  ]);
});

test("inline media controls preserve card actions and give calls priority", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-media");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  const {h: hass} = pinFixture();
  card.hass = hass;
  const controls = card.shadowRoot.querySelector("c300x-media-controls");
  try {
    assert.equal(controls.configuration.enabled, true);
    assert.equal(controls.configuration.busy, false);
    assert.equal(card._titleEl.textContent, "Door");
    controls.browsing = true;
    hass.states["camera.bticino_c300x_doorbell_camera"].attributes.media_state = "ring_pending";
    hass.states["camera.bticino_c300x_doorbell_camera"].attributes.media_primary_action = "answer_ring";
    card._ensureDoorbellPreview = () => {};
    card.hass = hass;
    assert.equal(controls.configuration.busy, true);
    assert.equal(card._actionButtonEl.disabled, true, "an unidentified ring cannot be answered");
    hass.states["camera.bticino_c300x_doorbell_camera"].attributes.call_id = "0badc0de-1";
    card.hass = hass;
    assert.equal(card._actionButtonEl.disabled, false);
    assert.equal(card._actionButtonEl.title, "Answer");
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera", mode: "home_call" });
    assert.equal(controls.configuration.enabled, false);
    assert.equal(controls.deactivated, true);
    assert.equal(card._mediaEl.style.display, "none");
  } finally { card.disconnectedCallback(); }
});

test("playback volume reaches both stream clients without changing the microphone", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?inline-volume");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  let refreshes = 0;
  card._webrtc.refreshPlayback = () => { refreshes++; };
  card._transitionWebrtc = { refreshPlayback: () => { refreshes++; }, close() {} };
  const controls = card.shadowRoot.querySelector("c300x-media-controls");
  try {
    controls.listeners.get("media-volume")({ detail: { volume: 0.25, muted: true }, stopPropagation() {} });
    assert.equal(refreshes, 2);
    assert.equal(card._playbackVolume, 0.25);
    assert.equal(card._playbackMuted, true);
    assert.equal(card._micMuted, false);
  } finally { card.disconnectedCallback(); }
});

test("an audio track arriving after video makes listening controls available", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-audio-controls");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  const tracks = [];
  card._webrtc = { running: true, remoteStream: { getAudioTracks: () => tracks, getVideoTracks: () => tracks.filter((track) => track.kind === "video") }, close() {} };
  const controls = card.shadowRoot.querySelector("c300x-media-controls");
  try {
    card._updateState();
    assert.equal(controls.configuration.hasAudio, false);
    tracks.push({ kind: "audio" });
    card._scheduleUpdate();
    assert.equal(controls.configuration.hasAudio, true);
    assert.equal(controls.configuration.live, false);
    tracks.push({ kind: "video" });
    card._scheduleUpdate();
    assert.equal(controls.configuration.live, true);
  } finally { card.disconnectedCallback(); }
});

test("a pending fullscreen request is exited after card reconfiguration", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-fullscreen");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  const target = card.shadowRoot.querySelector("ha-card");
  let complete, exits = 0;
  target.requestFullscreen = () => new Promise(resolve => { complete = resolve; });
  target.ownerDocument = { exitFullscreen: async () => {
    exits++; card.shadowRoot.fullscreenElement = null;
  } };
  try {
    const pending = card._cardMedia.toggleFullscreen();
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera", mode: "home_call" });
    card.shadowRoot.fullscreenElement = target;
    complete();
    await pending;
    assert.equal(exits, 1);
    assert.equal(card.shadowRoot.fullscreenElement, null);
  } finally { card.disconnectedCallback(); }
});

test("door audio volume and mute do not carry over to the next session", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?playback-reset");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  try {
    card._playbackVolume = 0.2;
    card._playbackMuted = true;
    card._closePeer(true);
    assert.equal(card._playbackVolume, 1);
    assert.equal(card._playbackMuted, false);
  } finally { card.disconnectedCallback(); }
});

test("the picture opens the card as a window and offers full screen only there", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?window");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  const root = card.shadowRoot, frame = root.querySelector("dialog"), target = root.querySelector("ha-card");
  const controls = root.querySelector("c300x-media-controls"), video = root.querySelector("video");
  let exits = 0;
  target.requestFullscreen = async () => {};
  target.ownerDocument = { exitFullscreen: async () => { exits++; root.fullscreenElement = null; } };
  frame.open = false;
  frame.showModal = () => { frame.open = true; };
  frame.close = () => { frame.open = false; };
  const send = (element, type, event = {}) => element.listeners.get(type)?.({ type, ...event });
  try {
    card._updateState();
    assert.match(root.innerHTML, /<dialog class="window" role="none">\s*<ha-card>/);
    assert.equal(controls.configuration.expandAvailable, true);
    assert.equal(controls.configuration.expanded, false);
    assert.equal(controls.configuration.fullscreenAvailable, false);
    const focused = [];
    controls.focusControl = (name) => focused.push(name);
    send(controls, "media-expand");
    assert.equal(frame.open, true);
    assert.equal(frame.attributes.has("role"), false);
    assert.equal(frame.attributes.get("aria-label"), card._titleEl.textContent);
    assert.deepEqual(focused, ["close"]);
    assert.equal(controls.configuration.expanded, true);
    assert.equal(controls.configuration.fullscreenAvailable, true);
    assert.equal(root.querySelector("video"), video);
    send(frame, "click", { target });
    assert.equal(frame.open, true);
    send(frame, "pointerdown", { target });
    send(frame, "click", { target: frame });
    assert.equal(frame.open, true);
    root.fullscreenElement = target;
    send(frame, "pointerdown", { target: frame });
    send(frame, "click", { target: frame });
    assert.equal(frame.open, false);
    assert.equal(exits, 1);
    assert.equal(frame.attributes.get("role"), "none");
    assert.equal(frame.attributes.has("aria-label"), false);
    assert.deepEqual(focused, ["close", "expand"]);
    send(frame, "close");
    assert.deepEqual(focused, ["close", "expand"]);
    send(controls, "media-expand");
    let entered;
    target.requestFullscreen = () => new Promise((resolve) => { entered = resolve; });
    const request = card._cardMedia.toggleFullscreen();
    send(controls, "media-collapse");
    root.fullscreenElement = target;
    entered();
    await request;
    assert.equal(exits, 2);
    assert.equal(root.fullscreenElement, null);
    target.requestFullscreen = async () => {};
    assert.equal(controls.configuration.expanded, false);
    assert.equal(controls.configuration.fullscreenAvailable, false);
    send(controls, "media-expand");
    send(controls, "media-collapse");
    assert.equal(frame.open, false);
    send(controls, "media-expand");
    card.disconnectedCallback();
    assert.equal(frame.open, false);
  } finally { card.disconnectedCallback(); }
});

test("snapshot preview has an accessible timestamp without an overlay and hides with the first live picture", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?snapshot-wiring");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const hass = fakeHass();
  const attrs = hass.states["camera.bticino_c300x_doorbell_camera"].attributes;
  attrs.stream_snapshots = true;
  hass.language = "en";
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  try {
    card.hass = hass;
    assert.equal(card._snapshotEl.hidden, true);
    const updates = [];
    card._snapshots.update = (args) => updates.push(args);
    const capturedAt = 1800000000;
    card._snapshots.showPreview("blob:archive", capturedAt);
    assert.equal(card._snapshotEl.hidden, false);
    assert.equal(card._snapshotLabelEl, undefined);
    // The spoken time is written like the one in the image, in the Home Assistant time zone.
    assert.match(card._snapshotEl.attributes.get("aria-label"), /: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/);
    assert.match(card._snapshotEl.attributes.get("aria-label"), /Archived image \(not live\)/);
    assert.equal(updates.at(-1).entryId, "entry-1");
    assert.equal(updates.at(-1).attributes, attrs);
    card._webrtc = { remoteStream: {}, running: true, close() {} };
    const held = updates.length;
    card._updateState();
    assert.equal("active" in updates.at(-1), false);
    // A started stream has no picture yet: the still stays, and what Home
    // Assistant reports meanwhile does not withdraw it.
    assert.equal(card._snapshotEl.hidden, false);
    assert.equal(updates.length, held);
    assert.equal(card._cardMedia.controls.configuration.live, false);
    // The first picture of the stream replaces it.
    Object.assign(card._videoEl, { srcObject: card._webrtc.remoteStream, readyState: 2, videoWidth: 800 });
    card._videoEl.dispatch("loadeddata");
    card._updateState();
    assert.equal(card._snapshotEl.hidden, true);
    assert.ok(updates.length > held);
    card._lifecycle.activeHomeCallSession = true;
    card._updateState();
    card._webrtc.remoteStream = null;
    attrs.stream_snapshots = false;
    card._updateState();
    assert.equal(card._snapshotEl.hidden, true);
  } finally {
    card.disconnectedCallback();
  }
});

test("a Home Call from a station card's still never holds the still", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?snapshot-home-call");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const hass = fakeHass();
  const attrs = hass.states["camera.bticino_c300x_doorbell_camera"].attributes;
  attrs.stream_snapshots = true;
  hass.language = "en";
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera", mode: "auto" });
  try {
    card.hass = hass;
    const updates = [];
    card._snapshots.update = (args) => updates.push(args);
    card._snapshots.showPreview("blob:archive", 1800000000);
    assert.equal(card._snapshotEl.hidden, false);
    // The Home Call button starts an intercom call: audio only, no picture ever.
    card._lifecycle.activeHomeCallSession = true;
    card._webrtc = { remoteStream: { getVideoTracks: () => [], getAudioTracks: () => [{}] }, running: true, close() {} };
    for (const mediaState of ["home_call_ringing", "home_call_active"]) {
      attrs.media_state = mediaState;
      const before = updates.length;
      card._updateState();
      assert.equal(card._holdsStillForStart(), false, mediaState);
      assert.equal(card._snapshotEl.hidden, true, mediaState);
      assert.equal(card._cardMedia.controls.configuration.still, false, mediaState);
      // The snapshot loader learns that the camera left idle.
      assert.ok(updates.length > before, mediaState);
    }
  } finally {
    card.disconnectedCallback();
  }
});

test("reattaching an idle station card reloads its cancelled preview without starting video", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?snapshot-reattach");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h: hass} = pinFixture();
  const requests = [];
  const resolvers = [];
  hass.fetchWithAuth = (url, options) => {
    requests.push({ url, ...options });
    return new Promise((resolve) => resolvers.push(resolve));
  };
  Object.assign(hass.states["camera.bticino_c300x_doorbell_camera"].attributes, {
    stream_snapshots: true, snapshot_latest: "image", snapshot_captured_at: Date.now() / 1000,
  });
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  try {
    card.hass = hass;
    assert.equal(requests.length, 1);
    assert.equal(card._webrtc.running, false);
    card.disconnectedCallback();
    assert.equal(requests[0].signal.aborted, true);
    card.connectedCallback();
    assert.equal(requests.length, 2);
    hass.devices = Object.fromEntries(Object.entries(hass.devices).map(([id, value]) => [id, {...value, config_entry_id: "entry-2"}]));
    card.hass = hass;
    assert.equal(requests.length, 3);
    assert.equal(requests[2].url, "/api/bticino_c300x/snapshots/entry-2/latest");
    assert.equal(requests[1].signal.aborted, true);
    assert.equal(card._webrtc.running, false);
  } finally {
    card.disconnectedCallback();
    for (const resolve of resolvers) resolve({ ok: false });
    await new Promise(setImmediate);
  }
});

test("doorbell card custom element renders with fake Home Assistant state", async () => {
  const registry = installFakeDom();

  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js");

  const Card = registry.get("c300x-doorbell-call-card");
  assert.equal(typeof Card, "function");
  const card = new Card();

  card.setConfig({
    type: "custom:c300x-doorbell-call-card",
    entity: "camera.bticino_c300x_doorbell_camera",
  });
  card.hass = fakeHass();

  assert.match(card.shadowRoot.innerHTML, /<ha-card>/);
  assert.equal(card.shadowRoot.querySelector(".title").textContent, "Door");
  assert.equal(card.shadowRoot.querySelector(".row-action").disabled, false);
  assert.equal(globalThis.window.customCards.length, 1);
  assert.equal(globalThis.window.customCards[0].type, "c300x-doorbell-call-card");
  // The help link of the picker and the editor follows the model set up.
  const c100x = {
    entities: { "camera.door": { platform: "bticino_c300x", device_id: "door" } },
    devices: { station: { model: "Classe 100X" }, door: { model: "Outdoor unit", via_device_id: "station" } },
  };
  globalThis.document.querySelector = (selector) => (selector === "home-assistant" ? { hass: c100x } : null);
  assert.match(globalThis.window.customCards[0].documentationURL, /\/docs\/classe-100x\/2-use\.md#what-works$/);
  c100x.devices.station.model = "Classe 300X";
  assert.match(globalThis.window.customCards[0].documentationURL, /\/docs\/classe-300x\/2-use\.md#doorbell-card$/);
});

test("readiness warnings do not open Repairs while blockers do", async () => {
  const registry = installFakeDom();
  const paths = [];
  globalThis.history = {
    pushState(_state, _title, path) {
      paths.push(path);
    },
  };

  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?readiness-action-test");

  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({
    type: "custom:c300x-doorbell-call-card",
    entity: "camera.bticino_c300x_doorbell_camera",
  });
  const hass = fakeHass();
  const readiness = hass.states["sensor.bticino_c300x_media_readiness"];
  readiness.state = "warning";
  readiness.attributes = {
    failed_checks: [],
    forwarding_homeassistant: false,
    warnings: ["forwarding_homeassistant"],
  };
  card.hass = hass;

  const readinessElement = card.shadowRoot.querySelector(".readiness");
  assert.equal(
    card.shadowRoot.querySelector(".readiness-text").textContent,
    "Ring Call requires Home Assistant forwarding",
  );
  assert.equal(readinessElement.attributes.has("role"), false);
  assert.equal(readinessElement.attributes.has("tabindex"), false);
  // A narrow card cuts the readiness text; the tooltip carries it in full.
  assert.equal(readinessElement.title, "Ring Call requires Home Assistant forwarding");
  readinessElement.dispatch("click");
  readinessElement.listeners.get("keydown")?.({ key: "Enter", preventDefault() {} });
  assert.deepEqual(paths, []);

  readiness.state = "blocked";
  readiness.attributes.failed_checks = ["firewall"];
  card.hass = hass;
  assert.equal(card.shadowRoot.querySelector(".readiness-text").textContent, "Media blocked");
  assert.equal(readinessElement.attributes.get("role"), "button");
  assert.equal(readinessElement.attributes.get("tabindex"), "0", "the Repairs control is not in the tab order");
  readinessElement.dispatch("click");
  assert.deepEqual(paths, ["/config/repairs"]);
  const keys = [];
  for (const key of ["Enter", " ", "a"]) {
    readinessElement.listeners.get("keydown")?.({ key, preventDefault: () => keys.push(key) });
  }
  assert.deepEqual(paths, ["/config/repairs", "/config/repairs", "/config/repairs"]);
  assert.deepEqual(keys, ["Enter", " "]);
});

test("footer device buttons follow HA state, localize and dispatch existing actions", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?device-actions-test");
  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  const hass = fakeHass();
  const calls = [];
  hass.language = "de";
  hass.entities["camera.bticino_c300x_doorbell_camera"] = {
    device_id: "device-1", platform: "bticino_c300x", translation_key: "doorbell_camera",
  };
  hass.callService = async (...args) => calls.push(args);
  hass.devices.front = {config_entry_id: "entry-1", via_device_id: "device-1"};
  for (const [key, translationKey] of [["door_unlock", "door"], ["stair_light", "stair_light"]]) {
    hass.entities[`button.${key}`] = {
      device_id: translationKey === "door" ? "front" : "device-1", platform: "bticino_c300x", translation_key: translationKey,
    };
    hass.states[`button.${key}`] = { state: "unknown", attributes: {} };
  }
  hass.states["camera.bticino_c300x_doorbell_camera"].attributes.door_entity_id = "button.door_unlock";
  card.hass = hass;
  const door = card.shadowRoot.querySelector(".door-action");
  const light = card.shadowRoot.querySelector(".light-action");
  assert.equal(door.title, "Tür öffnen");
  assert.equal(light.attributes.get("aria-label"), "Treppenlicht");
  assert.equal(door.disabled, false);
  assert.equal(light.disabled, false);
  assert.equal(door.classList.contains("hidden"), false);
  assert.equal(light.classList.contains("hidden"), false);
  await door.dispatch("click");
  await light.dispatch("click");
  assert.deepEqual(calls, [
    ["button", "press", { entity_id: "button.door_unlock" }],
    ["button", "press", { entity_id: "button.stair_light" }],
  ]);
  for (const [showDoor, showLight] of [[false, true], [true, false], [false, false], [true, true]]) {
    const previousSignature = card._renderSignature();
    card.setConfig({ ...card._config, show_door_unlock: showDoor, show_stair_light: showLight });
    assert.notEqual(card._renderSignature(), previousSignature);
    assert.equal(door.classList.contains("hidden"), !showDoor);
    assert.equal(light.classList.contains("hidden"), !showLight);
    assert.equal(door.disabled, !showDoor);
    assert.equal(light.disabled, !showLight);
    assert.equal(card.shadowRoot.querySelector(".device-actions").classList.contains("hidden"), !showDoor && !showLight);
  }
  hass.states["button.door_unlock"].state = "unavailable";
  card.hass = hass;
  assert.equal(door.disabled, true);
  delete hass.states["button.stair_light"];
  card.hass = hass;
  assert.equal(light.disabled, true);
});

test("call services use the camera device owner and reject missing or ambiguous assignments", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?service-device-owner-test");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  const hass = fakeHass();
  const calls = [];
  hass.callService = async (...args) => calls.push(args);
  card.hass = hass;
  await assert.rejects(card._actions.answerDoorbellCall(), /Unavailable/);
  assert.deepEqual(calls, []);
  hass.devices = { "device-1": { config_entries: ["entry-1"], via_device_id: "router" } };
  assert.deepEqual(card._serviceData(), { device_id: "device-1" });
  // The card answers the call it shows.
  hass.states["camera.bticino_c300x_doorbell_camera"].attributes.call_id = "0badc0de-7";
  assert.deepEqual(card._callData(), { device_id: "device-1", call_id: "0badc0de-7" });
  await card._actions.answerDoorbellCall();
  assert.deepEqual(calls, [["bticino_c300x", "answer_call", { device_id: "device-1", call_id: "0badc0de-7" }]]);
  delete hass.states["camera.bticino_c300x_doorbell_camera"].attributes.call_id;
  for (const device of [undefined, { config_entries: ["entry-1", "entry-2"] }]) {
    hass.devices = { "device-1": device };
    await assert.rejects(card._actions.answerDoorbellCall(), /Camera device assignment unavailable/);
    await assert.rejects(card._actions.stopDoorbellVideo(), /Camera device assignment unavailable/);
    await assert.rejects(card._actions.stopHomeCall(), /Camera device assignment unavailable/);
    assert.equal(calls.length, 1);
  }
  hass.devices = { "device-1": { config_entry_id: "entry-1" } };
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera", entry_id: "entry-2" });
  await assert.rejects(card._actions.answerDoorbellCall(), /Camera device assignment unavailable/);
  assert.equal(calls.length, 1);
});

test("a call of another outdoor unit is answered, hung up and opened through the station", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?other-unit-call-test");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const camera = "camera.bticino_c300x_doorbell_camera";
  card.setConfig({ entity: camera });
  const hass = fakeHass();
  hass.devices = {
    station: { config_entry_id: "entry-1" },
    "unit-20": { config_entry_id: "entry-1", via_device_id: "station" },
    "unit-21": { config_entry_id: "entry-1", via_device_id: "station" },
  };
  const unitOf = { "unit-20": "20", "unit-21": "21" };
  const place = (entityId, deviceId, translationKey) => {
    hass.entities[entityId] = { device_id: deviceId, platform: "bticino_c300x", translation_key: translationKey };
    hass.states[entityId] ||= { state: "unknown", attributes: {} };
  };
  place(camera, "station", "doorbell_camera");
  place("sensor.bticino_c300x_media_readiness", "station", "media_readiness");
  place("button.front_door", "unit-20", "door");
  place("button.gate_door", "unit-21", "door");
  place("button.stair_light", "station", "stair_light");
  // Unit 21 rings: the camera names its call and its door.
  Object.assign(hass.states[camera].attributes, {
    call_id: "0badc0de-2", call_unit: "21", door_entity_id: "button.gate_door",
  });
  const calls = [];
  // As the integration resolves the target: a unit device takes only its own unit's call.
  hass.callService = async (domain, service, data) => {
    calls.push([service, data]);
    const target = data.device_id || hass.entities[data.entity_id]?.device_id;
    if (domain === "bticino_c300x" && unitOf[target] && unitOf[target] !== "21") {
      throw Object.assign(new Error("not this unit's call"), { translation_key: "call_not_current" });
    }
  };
  card.hass = hass;
  try {
    await card._actions.answerDoorbellCall();
    card._lifecycle.answeredRingKey = camera + "#0badc0de-2";
    assert.equal(await card._actions.hangupDoorbellCall({ closePeer: false }), true);
    await card.shadowRoot.querySelector(".door-action").dispatch("click");
    await card.shadowRoot.querySelector(".light-action").dispatch("click");
    await card._actions.stopDoorbellVideo(); // Do not stop a ringing or answered call.
    delete hass.states[camera].attributes.call_id;
    hass.states[camera].attributes.media_state = "ring_preview_active";
    await card._actions.stopDoorbellVideo();
    assert.equal(calls.length, 4);
    hass.states[camera].attributes.media_state = "viewing";
    await card._actions.stopDoorbellVideo();
    await card._actions.stopHomeCall();
    assert.deepEqual(calls, [
      ["answer_call", { device_id: "station", call_id: "0badc0de-2" }],
      ["hangup_call", { device_id: "station", call_id: "0badc0de-2" }],
      ["press", { entity_id: "button.gate_door" }],
      ["press", { entity_id: "button.stair_light" }],
      ["stop_doorbell_video", { device_id: "station" }],
      ["stop_home_call", { device_id: "station" }],
    ]);
  } finally { card.disconnectedCallback(); }
});

test("while the ringing unit is not known the door button is disabled and presses nothing", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?pending-unit-door-test");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const camera = "camera.bticino_c300x_doorbell_camera";
  card.setConfig({ entity: camera });
  const hass = fakeHass();
  hass.devices = {
    station: { config_entry_id: "entry-1" },
    "unit-20": { config_entry_id: "entry-1", via_device_id: "station" },
    "unit-21": { config_entry_id: "entry-1", via_device_id: "station" },
  };
  for (const [entityId, deviceId, translationKey] of [
    [camera, "station", "doorbell_camera"],
    ["button.front_door", "unit-20", "door"],
    ["button.gate_door", "unit-21", "door"],
  ]) {
    hass.entities[entityId] = { device_id: deviceId, platform: "bticino_c300x", translation_key: translationKey };
    hass.states[entityId] ||= { state: "unknown", attributes: {} };
  }
  // A ring whose caller frame has not come yet: the camera names no door.
  Object.assign(hass.states[camera].attributes, {
    call_id: "0badc0de-3", call_state: "ringing", call_unit: null, door_entity_id: null,
  });
  const calls = [];
  hass.callService = async (...args) => calls.push(args);
  card.hass = hass;
  try {
    const door = card.shadowRoot.querySelector(".door-action");
    assert.equal(door.disabled, true);
    assert.equal(door.classList.contains("hidden"), false);
    await door.dispatch("click");
    assert.deepEqual(calls, []);
    assert.equal(card._error, "");
    // The caller frame names unit 21: the button opens its door.
    hass.states["button.gate_door"].attributes.unit_id = "21";
    hass.services = {bticino_c300x: {unlock_call: {}}};
    hass.states[camera] = {
      ...hass.states[camera],
      attributes: { ...hass.states[camera].attributes, call_kind: "ring", call_attribution: "caller_frame",
        call_unit: "21", door_entity_id: "button.gate_door" },
    };
    card.hass = { ...hass };
    assert.equal(door.disabled, false);
    await door.dispatch("click");
    assert.deepEqual(calls, [["bticino_c300x", "unlock_call", {entity_id: "button.gate_door", call_id: "0badc0de-3"}]]);
  } finally { card.disconnectedCallback(); }
});

test("a removed camera does not retain old state", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?registry-cache-test");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const cameraId = "camera.bticino_c300x_doorbell_camera";
  card.setConfig({ entity: cameraId });
  const hass = fakeHass();
  card.hass = hass;
  delete hass.states[cameraId];
  hass.entities = { ...hass.entities };
  delete hass.entities[cameraId];
  hass.states["camera.other"] = { attributes: { media_state: "ring_active" }, state: "idle" };
  hass.entities["camera.other"] = { device_id: "device-2", platform: "bticino_c300x", translation_key: "doorbell_camera" };
  card.hass = hass;
  assert.equal(card._resolvedCameraEntityId(), cameraId);
  assert.equal(card._cameraEntity(), undefined);
  assert.throws(() => card._serviceData(), /Camera device assignment unavailable/);
});

test("doorbell card updates from direct camera state events without page reload", async () => {
  const registry = installFakeDom();
  const subscriptions = [];
  const connection = {
    subscribeMessage(callback, message) {
      const subscription = { callback, message, active: true };
      subscriptions.push(subscription);
      return () => {
        subscription.active = false;
      };
    },
  };
  const busyCamera = {
    attributes: {
      friendly_name: "Door",
      media_primary_action: "wait",
      media_state: "ring_active",
    },
    state: "streaming",
  };
  const idleCamera = {
    attributes: {
      friendly_name: "Door",
      media_primary_action: "start_stream",
      media_state: "idle",
    },
    state: "idle",
  };

  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?state-event-test");

  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({
    type: "custom:c300x-doorbell-call-card",
    entity: "camera.bticino_c300x_doorbell_camera",
  });
  card.hass = fakeHass({ cameraEntity: busyCamera, connection });

  await new Promise(setImmediate);
  assert.equal(subscriptions.length, 1);
  assert.deepEqual(subscriptions[0].message, {
    type: "subscribe_entities",
    entity_ids: ["camera.bticino_c300x_doorbell_camera"],
  });
  assert.equal(card.shadowRoot.querySelector(".row-action").disabled, true);

  const compact = (entity, lc) => ({ s: entity.state, a: entity.attributes, c: "ctx", lc });
  subscriptions[0].callback({ a: { "camera.bticino_c300x_doorbell_camera": compact(busyCamera, 1764324000) } });
  assert.equal(card.shadowRoot.querySelector(".row-action").disabled, true);
  subscriptions[0].callback({ a: { "camera.bticino_c300x_doorbell_camera": compact(idleCamera, 1764324001) } });

  assert.equal(card._cameraEntity().attributes.media_state, "idle");
  assert.equal(card.shadowRoot.querySelector(".row-action").disabled, false);
  card.disconnectedCallback();
  await new Promise(setImmediate);
  assert.equal(subscriptions[0].active, false);
});

test("a removed card that is configured again starts nothing until it is attached", async () => {
  const registry = installFakeDom();
  const subscriptions = [];
  const connection = {
    subscribeMessage() {
      const subscription = { active: true };
      subscriptions.push(subscription);
      return () => { subscription.active = false; };
    },
  };
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?detached-config");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass({ connection });
  await new Promise(setImmediate);
  card.isConnected = false;
  card.disconnectedCallback();
  await new Promise(setImmediate);
  assert.equal(card._disposed, true);
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass({ connection });
  await new Promise(setImmediate);
  assert.equal(subscriptions.filter((item) => item.active).length, 0, "no subscription while detached");
  assert.equal(card._locationChangeHandler ?? null, null, "no location listener while detached");
  card.isConnected = true;
  card.connectedCallback();
  await new Promise(setImmediate);
  assert.equal(subscriptions.filter((item) => item.active).length, 1, "attaching starts it again");
});

test("reconfiguration disposes media, timers and subscriptions before replacing resources", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?reconfigure-cleanup");
  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  const cleaned = [];
  card._webrtc.close = () => cleaned.push("peer");
  card._transitionWebrtc = { close: () => cleaned.push("transition") };
  card._micStream = { getTracks: () => [{ stop: () => cleaned.push("mic") }] };
  card._unsubscribeStateEvents = () => cleaned.push("subscription");
  card._ringbackTone.stop = () => cleaned.push("tone");
  card._showTemporaryNotice("old notice");
  const timer = card._noticeTimer;
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera", name: "Updated" });
  assert.deepEqual(new Set(cleaned), new Set(["peer", "transition", "mic", "subscription", "tone"]));
  assert.equal(timer._destroyed, true);
  assert.equal(card._micStream, null);
  card.disconnectedCallback();
  card.disconnectedCallback();
});

test("card disposal closes ringback contexts and reattachment recreates them", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?ringback-disposal");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const previousAudioContext = window.AudioContext;
  const contexts = [];
  window.AudioContext = class {
    constructor() {
      this.state = "running";
      this.destination = {};
      this.closes = 0;
      contexts.push(this);
    }
    createGain() {
      return { gain: { value: 0 }, connect() {}, disconnect() {} };
    }
    createOscillator() {
      return { frequency: { value: 0 }, connect() {}, disconnect() {}, start() {}, stop() {} };
    }
    close() {
      this.closes++;
      this.state = "closed";
      return Promise.resolve();
    }
  };
  try {
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
    card._syncRingbackTone(true);
    card._syncRingbackTone(false);
    assert.equal(contexts[0].closes, 0, "ordinary stop keeps the context reusable");
    card._syncRingbackTone(true);
    assert.equal(contexts.length, 1);
    card.disconnectedCallback();
    card.disconnectedCallback();
    assert.equal(contexts[0].closes, 1);
    assert.equal(card._ringbackTone._context, null);
    assert.equal(card._ringbackTone._timer, null);
    assert.deepEqual(card._ringbackTone._oscillators, []);

    card.connectedCallback();
    card._syncRingbackTone(true);
    assert.equal(contexts.length, 2);
    card.setConfig({ entity: "camera.replacement" });
    assert.equal(contexts[1].closes, 1);
    card._syncRingbackTone(true);
    assert.equal(contexts.length, 3);
    card.disconnectedCallback();
    assert.deepEqual(contexts.map((context) => context.closes), [1, 1, 1]);
  } finally {
    card.disconnectedCallback();
    if (previousAudioContext === undefined) delete window.AudioContext;
    else window.AudioContext = previousAudioContext;
  }
});

test("reconfiguration releases an old subscription resolving after the new one", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-subscription");
  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  const pending = [];
  const removed = [];
  const hass = fakeHass({ connection: {
    subscribeMessage: (callback, message) => new Promise((resolve) => pending.push({ resolve, ids: message.entity_ids })),
  } });
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = hass;
  card.setConfig({ ...card._config, name: "Updated" });
  card.hass = hass;
  await new Promise(setImmediate);
  assert.equal(pending.length, 1, "one subscription for the burst");
  card.setConfig({ entity: "camera.replacement" });
  card.hass = hass;
  await new Promise(setImmediate);
  assert.deepEqual(pending.map((item) => item.ids), [["camera.bticino_c300x_doorbell_camera"], ["camera.replacement"]]);
  pending[1].resolve(() => removed.push("new"));
  await new Promise(setImmediate);
  pending[0].resolve(() => removed.push("old"));
  await new Promise(setImmediate);
  assert.deepEqual(removed, ["old"]);
  card.disconnectedCallback();
  await new Promise(setImmediate);
  assert.deepEqual(removed, ["old", "new"]);
});

test("failed automatic preview waits for a new ring lifecycle", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?failed-preview");
  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  let starts = 0;
  card._webrtc.start = async () => { starts++; throw new Error("provider unavailable"); };
  const ringing = fakeHass({cameraEntity: {state: "idle", attributes: {
    media_state: "ring_pending", media_primary_action: "answer_ring",
  }}});
  try {
    card.hass = ringing;
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 1);
    for (let i = 0; i < 5; i++) card._updateState();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 1);
    assert.equal(card._error, "provider unavailable");
    card.hass = fakeHass();
    card.hass = ringing;
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 2);
  } finally {
    card.disconnectedCallback();
  }
});

test("failed passive answered preview waits for a new ring lifecycle", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?failed-passive-preview");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  let starts = 0;
  card._createWebrtcClient = () => ({
    close() {},
    async start() {
      starts++;
      // Bound the reproduction even if the immediate retry loop regresses.
      if (starts >= 6) await new Promise(() => {});
      throw new Error("provider unavailable");
    },
  });
  const answered = fakeHass({ cameraEntity: { state: "idle", attributes: {
    media_state: "ring_active", media_primary_action: "wait",
  } } });
  const markPreview = () => {
    card._lifecycle.ringPreviewStarted = true;
    card._lifecycle.ringPreviewActive = true;
  };
  try {
    markPreview();
    card.hass = answered;
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 1);
    for (let i = 0; i < 5; i++) card._updateState();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 1);
    assert.equal(card._error, "provider unavailable");
    card.hass = fakeHass();
    markPreview();
    card.hass = answered;
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 2);
  } finally {
    card.disconnectedCallback();
  }
});

test("stale passive preview failure cannot suppress a replacement card session", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?stale-passive-preview");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  let rejectStart;
  card._replaceDoorbellWebrtcStream = () => new Promise((_, reject) => { rejectStart = reject; });
  const pending = card._startPassiveAnsweredDoorbellPreview();
  card.setConfig({ entity: "camera.replacement" });
  try {
    rejectStart(new Error("old provider failed"));
    await pending;
    assert.equal(card._lifecycle.ringPreviewSuppressed, false);
    assert.equal(card._lifecycle.passiveAnsweredPreviewStarted, false);
    assert.equal(card._error, "");
  } finally {
    card.disconnectedCallback();
  }
});

for (const preview of [false, true]) {
  for (const cancellation of ["reconfigure", "dispose", "hangup"]) {
    for (const outcome of ["resolve", "reject"]) {
      test(`stale notification answer ${preview ? "preview" : "talkback"} ${outcome} after ${cancellation} leaves replacement untouched`, async () => {
        const registry = installFakeDom();
        await import(`../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?notification-stale-${preview}-${cancellation}-${outcome}`);
        const card = new (registry.get("c300x-doorbell-call-card"))();
        card.setConfig({ entity: "camera.old" });
        card._updateState = () => {};
        card._lifecycle.ringPreviewActive = preview;
        card._webrtc = { pc: preview ? {} : null, close() {} };
        let settle;
        const start = () => new Promise((resolve, reject) => {
          settle = () => outcome === "resolve" ? resolve(true) : reject(new Error("old provider failed"));
        });
        card._startTalkback = start;
        card._startAnsweredDoorbellStream = start;
        card._ringAnswerLaunchPending = true;
        let consumed = 0;
        card._consumeRingAnswerLaunchRequest = () => { consumed++; };
        const pending = card._startNotificationAnsweredDoorbellStream();
        if (cancellation === "reconfigure") card.setConfig({ entity: "camera.replacement" });
        else if (cancellation === "dispose") card.disconnectedCallback();
        else card._cancelPendingMediaStart();
        assert.equal(card._ringAnswerLaunchStarting, false, "cancel releases the old start synchronously");
        assert.equal(card._ringAnswerLaunchPending, false);
        assert.equal(consumed, cancellation === "hangup" ? 1 : 0, "disposal must preserve the URL for another card");
        card._lifecycle.doorbellAnswered = true;
        card._ringAnswerLaunchPending = true;
        card._ringAnswerLaunchStarting = true;
        card._ringAnswerLaunchClaimKey = "replacement-claim";
        card._error = "replacement error";
        consumed = 0;
        let renders = 0;
        card._updateState = () => { renders++; };
        try {
          settle();
          await pending;
          assert.equal(card._lifecycle.doorbellAnswered, true);
          assert.equal(card._ringAnswerLaunchPending, true);
          assert.equal(card._ringAnswerLaunchStarting, true);
          assert.equal(card._ringAnswerLaunchClaimKey, "replacement-claim");
          assert.equal(card._error, "replacement error");
          assert.equal(consumed, 0, "old completion must not consume a new URL marker");
          assert.equal(renders, 0, "old finally must not render a replacement or disposed card");
        } finally {
          card.disconnectedCallback();
        }
      });
    }
  }
}

test("notification answer transport failure releases its own start and consumes only its launch", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?notification-own-failure");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  card._updateState = () => {};
  card._prepareMicrophone = async () => {};
  let starts = 0;
  card._webrtc = {
    close() {},
    async start() { starts++; throw new Error("provider unavailable"); },
  };
  let consumed = 0;
  card._consumeRingAnswerLaunchRequest = () => { consumed++; };
  card._ringAnswerLaunchPending = true;
  card._ringAnswerLaunchClaimKey = "old-claim";
  try {
    await card._startNotificationAnsweredDoorbellStream();
    assert.equal(card._error, "provider unavailable");
    assert.equal(card._ringAnswerLaunchStarting, false);
    assert.equal(card._ringAnswerLaunchPending, false);
    assert.equal(card._ringAnswerLaunchClaimKey, "");
    assert.equal(card._lifecycle.doorbellAnswered, false);
    assert.equal(consumed, 1);
    assert.equal(starts, 1);
    assert.equal(card._shouldStartNotificationAnsweredDoorbellStream("ring_active"), false);
  } finally {
    card.disconnectedCallback();
  }
});

test("failed old transition does not clear a replacement transition video", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?stale-transition-cleanup");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  let rejectStart;
  const oldClient = {
    close() {},
    start: () => new Promise((_, reject) => { rejectStart = reject; }),
  };
  const oldTrack = { stopped: false, stop() { this.stopped = true; } };
  const oldMicrophone = { getTracks: () => [oldTrack] };
  card._micStream = oldMicrophone;
  card._createWebrtcClient = () => oldClient;
  const pending = card._replaceDoorbellWebrtcStream({ microphoneStream: oldMicrophone, onPromoted() {} });
  card.setConfig({ entity: "camera.replacement" });
  const replacementTrack = { stopped: false, stop() { this.stopped = true; } };
  const replacementMicrophone = { getTracks: () => [replacementTrack] };
  card._micStream = replacementMicrophone;
  const replacement = { close() {} };
  const stream = { id: "replacement stream" };
  card._transitionWebrtc = replacement;
  card._transitionVideoEl.srcObject = stream;
  try {
    rejectStart(new Error("old provider failed"));
    await assert.rejects(pending, /old provider failed/);
    assert.equal(card._transitionWebrtc, replacement);
    assert.equal(card._transitionVideoEl.srcObject, stream);
    assert.equal(oldTrack.stopped, true);
    assert.equal(card._micStream, replacementMicrophone);
    assert.equal(replacementTrack.stopped, false);
  } finally {
    card.disconnectedCallback();
  }
});

test("microphone permission resolving after disposal cannot restart media", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-microphone");
  const Card = registry.get("c300x-doorbell-call-card");
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  try {
    for (const reconfigure of [false, true]) {
      let release;
      let stops = 0;
      let starts = 0;
      Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
        mediaDevices: { getUserMedia: () => new Promise((resolve) => { release = resolve; }) },
      } });
      const card = new Card();
      card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
      card.hass = fakeHass();
      card._webrtc.start = async () => { starts++; };
      const starting = card._startTalkback();
      if (reconfigure) card.setConfig({ ...card._config, name: "Updated" });
      else card.disconnectedCallback();
      card._webrtc.start = async () => { starts++; };
      release({ getTracks: () => [{ stop: () => { stops++; } }], getAudioTracks: () => [] });
      assert.equal(await starting, false);
      assert.equal(starts, 0);
      assert.equal(stops, 1);
      assert.equal(card._micStream, null);
      card.disconnectedCallback();
    }
  } finally {
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  }
});

test("a muted microphone stays muted on the replacement track after reconnect", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?mute-reconnect");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const tracks = [];
  try {
    Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
      mediaDevices: { getUserMedia: async () => {
        const track = { enabled: true, stop() { this.stopped = true; } };
        tracks.push(track);
        return { getTracks: () => [track], getAudioTracks: () => [track] };
      } },
    } });
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
    card.hass = fakeHass();
    await card._prepareMicrophone();
    card._toggleMicMuted();
    assert.equal(tracks[0].enabled, false);
    card._closePeer(false);
    assert.equal(tracks[0].stopped, true);
    await card._prepareMicrophone();
    assert.equal(tracks[1].enabled, false);
    card._toggleMicMuted();
    assert.equal(tracks[1].enabled, true);
    // Hung up while muted: the next call starts with the microphone on.
    card._toggleMicMuted();
    card._closePeer(true);
    assert.equal(card._micMuted, false);
    await card._prepareMicrophone();
    assert.equal(tracks[2].enabled, true);
  } finally {
    card.disconnectedCallback();
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  }
});

test("microphone permission resolving after hangup cannot restart media", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-microphone-stop");
  const Card = registry.get("c300x-doorbell-call-card");
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  try {
    let release;
    let stops = 0;
    let starts = 0;
    Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
      mediaDevices: { getUserMedia: () => new Promise((resolve) => { release = resolve; }) },
    } });
    const card = new Card();
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
    card.hass = { ...fakeHass(), callService: async () => {} };
    card._webrtc.start = async () => { starts++; };
    const starting = card._startTalkback();
    await card._actions.hangupDoorstation();
    release({ getTracks: () => [{ stop: () => { stops++; } }], getAudioTracks: () => [] });
    assert.equal(await starting, false);
    assert.equal(starts, 0);
    assert.equal(stops, 1);
    assert.equal(card._micStream, null);
    card.disconnectedCallback();
  } finally {
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  }
});

test("parallel microphone starts are coalesced and a cancelled start cannot replace a new stream", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?replace-microphone-start");
  const Card = registry.get("c300x-doorbell-call-card");
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  try {
    const permissions = [];
    Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
      mediaDevices: { getUserMedia: () => new Promise((resolve) => { permissions.push(resolve); }) },
    } });
    const card = new Card();
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
    card.hass = fakeHass();
    const starts = [];
    card._webrtc.start = async (options) => { starts.push(options.microphoneStream); };
    const oldStart = card._startTalkback();
    assert.equal(await card._startTalkback(), false);
    assert.equal(permissions.length, 1, "repeated taps must not open another microphone");
    card._closePeer(true);
    const newStart = card._startTalkback();
    let oldStops = 0;
    let newStops = 0;
    const oldStream = { getAudioTracks: () => [], getTracks: () => [{ stop() { oldStops++; } }] };
    const newStream = { getAudioTracks: () => [], getTracks: () => [{ stop() { newStops++; } }] };
    permissions[1](newStream);
    assert.equal(await newStart, true);
    permissions[0](oldStream);
    assert.equal(await oldStart, false);
    assert.deepEqual(starts, [newStream]);
    assert.equal(card._micStream, newStream);
    assert.equal(oldStops, 1);
    assert.equal(newStops, 0);
    card.disconnectedCallback();
  } finally {
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  }
});

test("a pending ring answer cannot start media on a reconfigured camera", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-answer-reconfigure");
  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card._ensureDoorbellPreview = async () => {};
  const hass = fakeHass({ cameraEntity: { state: "idle", attributes: {
    media_primary_action: "answer_ring", media_state: "ring_pending", call_id: "0badc0de-1",
  } } });
  hass.entities["camera.second"] = { device_id: "device-2", platform: "bticino_c300x" };
  hass.devices["device-2"] = { config_entry_id: "entry-2" };
  hass.states["camera.second"] = { state: "idle", attributes: { media_state: "idle" } };
  let answer;
  const calls = [];
  hass.callService = (domain, service, data) => {
    calls.push([service, data.device_id]);
    return new Promise((resolve) => { answer = resolve; });
  };
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = hass;
  const answering = card._actions.handlePrimaryAction();
  card.setConfig({ entity: "camera.second" });
  const starts = [];
  card._startTalkback = async () => { starts.push(card._resolvedCameraEntityId()); };
  answer();
  await answering;

  assert.deepEqual(calls, [["answer_call", "device-1"]]);
  assert.deepEqual(starts, []);
  assert.equal(card._lifecycle.doorbellAnswered, false);
  card.disconnectedCallback();
});

test("replacing a ring ID without an idle update never transfers the answer or microphone", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?replacement-ring-id");
  const camera = "camera.bticino_c300x_doorbell_camera";
  for (const answered of [false, true]) {
    const card = new (registry.get("c300x-doorbell-call-card"))();
    const h = fakeHass({cameraEntity: {state: "idle", attributes: {
      media_primary_action: "answer_ring", media_state: "ring_pending", call_id: "aabbccdd-1",
    }}});
    let release;
    let starts = 0;
    card._ensureDoorbellPreview = () => {};
    card._startTalkback = async () => { starts++; return true; };
    h.callService = () => new Promise(resolve => { release = resolve; });
    card.setConfig({entity: camera});
    card.hass = h;
    try {
      const answer = card._actions.handlePrimaryAction();
      if (answered) {
        release();
        await answer;
        assert.equal(card._answeredRingHere(), true);
      }
      h.states[camera] = {...h.states[camera], attributes: {...h.states[camera].attributes, call_id: "aabbccdd-2"}};
      card.hass = h;
      release();
      await answer;
      assert.equal(starts, answered ? 1 : 0, "late answer must not start talkback on another ring");
      assert.equal(card._lifecycle.doorbellAnswered, false);
      assert.equal(card._answeredRingHere(), false);
    } finally { card.disconnectedCallback(); }
  }
});

for (const action of ["answer", "hang_up"]) {
  for (const next of [null, "aabbccdd-2"]) {
    test(`painted ${action} cannot target a ${next ? "replacement" : "missing"} ring ID`, async () => {
      const registry = installFakeDom();
      await import(`../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?guard-${action}-${next}`);
      const card = new (registry.get("c300x-doorbell-call-card"))();
      const camera = "camera.bticino_c300x_doorbell_camera";
      const attrs = {media_state: "ring_pending", media_primary_action: "answer_ring", call_id: "aabbccdd-1"};
      const h = fakeHass({cameraEntity: {state: "idle", attributes: attrs}});
      const calls = [];
      h.callService = async (_domain, service, data) => calls.push([service, data.call_id]);
      card._ensureDoorbellPreview = () => {};
      card._startTalkback = async () => true;
      card.setConfig({entity: camera});
      card.hass = h;
      try {
        if (action === "hang_up") {
          await card._actionButtonEl.dispatch("click");
          assert.deepEqual(calls.splice(0), [["answer_call", "aabbccdd-1"]]);
          Object.assign(attrs, {media_state: "ring_active", media_primary_action: "hangup"});
          card.hass = h;
        }
        assert.equal(card._doorstationView().action, action);
        attrs.call_id = next; // The camera snapshot changes before the next paint.
        await card._actionButtonEl.dispatch("click");
        if (action === "hang_up") {
          assert.equal(await card._actions.hangupDoorbellCall({closePeer: false}), false);
        }
        assert.deepEqual(calls, []);
      } finally { card.disconnectedCallback(); }
    });
  }
}

test("a pending ring hangup cannot stop or close a reconfigured camera", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-hangup-reconfigure");
  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  const hass = fakeHass();
  hass.entities["camera.second"] = { device_id: "device-2", platform: "bticino_c300x" };
  hass.devices["device-2"] = { config_entry_id: "entry-2" };
  hass.states["camera.second"] = { state: "idle", attributes: { media_state: "idle" } };
  let hangup;
  const calls = [];
  hass.callService = async (domain, service, data) => {
    calls.push([service, data.device_id || data.entity_id]);
    if (service === "hangup_call") await new Promise((resolve) => { hangup = resolve; });
  };
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = hass;
  card._lifecycle.doorbellAnswered = true;
  card._cameraEntity().attributes.call_id = "aabbccdd-1";
  card._lifecycle.answeredRingKey = card._resolvedCameraEntityId() + "#aabbccdd-1";
  const hangingUp = card._actions.hangupDoorstation();
  card.setConfig({ entity: "camera.second" });
  let closes = 0;
  card._webrtc.close = () => { closes++; };
  hangup();
  await hangingUp;

  assert.deepEqual(calls, [["hangup_call", "device-1"]]);
  assert.equal(closes, 0);
  card.disconnectedCallback();
});

test("a delayed ring hangup cannot stop a replacement session on the same camera", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?late-hangup-same-camera");
  const Card = registry.get("c300x-doorbell-call-card");
  for (const reconfigure of [false, true]) {
    const card = new Card();
    const hass = fakeHass();
    let hangup;
    const calls = [];
    hass.callService = async (domain, service) => {
      calls.push(service);
      if (service === "hangup_call") await new Promise((resolve) => { hangup = resolve; });
    };
    const config = { entity: "camera.bticino_c300x_doorbell_camera" };
    card.setConfig(config);
    card.hass = hass;
    card._lifecycle.doorbellAnswered = true;
    card._cameraEntity().attributes.call_id = "aabbccdd-1";
    card._lifecycle.answeredRingKey = card._resolvedCameraEntityId() + "#aabbccdd-1";
    const oldHangup = card._actions.hangupDoorstation();
    if (reconfigure) card.setConfig(config);
    else card._closePeer(true);
    card._webrtc.start = async () => {};
    assert.equal(await card._startTalkback({ microphone: false }), true);
    let closes = 0;
    card._webrtc.close = () => { closes++; };
    hangup();
    await oldHangup;
    assert.deepEqual(calls, ["hangup_call"]);
    assert.equal(closes, 0);
    card.disconnectedCallback();
  }
});

test("doorbell answer transition promotes when the cloud session receives video", async () => {
  const registry = installFakeDom();

  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?answer-transition-track-test");

  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({
    type: "custom:c300x-doorbell-call-card",
    entity: "camera.bticino_c300x_doorbell_camera",
  });
  card.hass = fakeHass({
    cameraEntity: {
      attributes: {
        friendly_name: "Door",
        media_primary_action: "wait",
        media_state: "ring_active",
      },
      state: "streaming",
    },
  });
  card._lifecycle.ringPreviewActive = true;

  const calls = [];
  const previous = {
    close() {
      calls.push("previous.close");
    },
  };
  card._webrtc = previous;

  let onTrack;
  let startArgs;
  let promoted = false;
  const remoteStream = {
    getVideoTracks() {
      return [{ id: "video-1", kind: "video" }];
    },
  };
  const next = {
    remoteStream,
    async start(args) {
      startArgs = args;
      onTrack();
    },
    close() {
      calls.push("next.close");
    },
    retargetMedia(element) {
      calls.push(`next.retarget:${element.selector}`);
    },
  };
  card._createWebrtcClient = (options) => {
    onTrack = options.onTrack;
    return next;
  };

  await card._replaceDoorbellWebrtcStream({
    microphoneStream: { getAudioTracks: () => [] },
    receiveAudio: true,
    onPromoted: () => {
      promoted = true;
      card._lifecycle.ringPreviewActive = false;
      card._lifecycle.doorbellAnswered = true;
    },
  });

  assert.equal(startArgs.mediaElement.selector, ".transition-video");
  assert.equal(card._webrtc, next);
  assert.equal(card._transitionWebrtc, null);
  assert.equal(card.shadowRoot.querySelector("video").srcObject, remoteStream);
  assert.equal(card.shadowRoot.querySelector(".transition-video").srcObject, null);
  assert.equal(promoted, true);
  assert.equal(card._lifecycle.ringPreviewActive, false);
  assert.equal(card._lifecycle.doorbellAnswered, true);
  assert.deepEqual(calls, ["previous.close", "next.retarget:video"]);
});

function notificationHass(options) {
  const hass = options ? fakeHass(options) : ringHass("ring_active", "hangup");
  hass.states[stationCamera].attributes.call_id = "aabbccdd-1";
  hass.states["event.front"] = {attributes: {
    camera_entity_id: stationCamera, call_id: "aabbccdd-1", press_seq: 2,
  }};
  return hass;
}

test("notification answer refuses unscoped links and a replacement call or press", async () => {
  const registry = installFakeDom();
  const previous = globalThis.location;
  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?notification-scope");
    const Card = registry.get("c300x-doorbell-call-card");
    const scoped = stationCamera + ":event.front:aabbccdd-1:2";
    for (const target of ["", stationCamera, scoped]) {
      globalThis.location = {search: "?c300x_ring_answer=" + encodeURIComponent(target)};
      const card = new Card();
      card.setConfig({entity: stationCamera});
      const calls = [];
      card._startTalkback = async () => { calls.push("microphone"); return true; };
      const hass = notificationHass();
      if (target === scoped) {
        hass.states[stationCamera].attributes.media_state = "ring_answering";
        card.hass = hass;
        assert.equal(card._ringAnswerLaunchPending, true);
        const next = notificationHass();
        next.states["event.front"].attributes.press_seq = 3;
        card.hass = next;
        assert.equal(card._ringAnswerLaunchPending, false);
        hass.states[stationCamera].attributes.call_id = "aabbccdd-2";
        hass.states[stationCamera].attributes.media_state = "ring_active";
      }
      card.hass = hass;
      await tick();
      assert.deepEqual(calls, [], target);
      card.disconnectedCallback();
    }
  } finally {
    if (previous === undefined) delete globalThis.location;
    else globalThis.location = previous;
  }
});

test("doorbell card claims Android notification answer launches", async () => {
  const registry = installFakeDom();
  const previousLocation = globalThis.location;
  const previousHistory = globalThis.history;
  let replacedUrl = "";
  globalThis.location = {
    href: "https://example.test/lovelace/c300x?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
    search: "?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
  };
  globalThis.history = {
    state: { nav: "state" },
    pushState() {},
    replaceState(_state, _title, url) {
      replacedUrl = url;
      globalThis.location.href = `https://example.test${url}`;
      globalThis.location.search = "";
    },
  };

  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?android-answer-launch-test");

    const Card = registry.get("c300x-doorbell-call-card");
    const card = new Card();
    card.setConfig({
      type: "custom:c300x-doorbell-call-card",
      entity: "camera.bticino_c300x_doorbell_camera",
    });
    card._webrtc = {
      running: false,
      close() {},
    };
    const calls = [];
    card._startTalkback = async (options) => {
      calls.push(options || {});
      card._webrtc.running = true;
      return true;
    };
    card.hass = notificationHass({
      cameraEntity: {
        attributes: {
          friendly_name: "Door",
          media_primary_action: "hangup",
          media_state: "ring_active",
        },
        state: "streaming",
      },
    });
    await Promise.resolve();

    assert.equal(card._lifecycle.doorbellAnswered, true);
    assert.deepEqual(calls, [{}]);
    assert.equal(replacedUrl, "/lovelace/c300x");

    card._webrtc.running = false;
    card._updateState();
    await Promise.resolve();
    assert.deepEqual(calls, [{}]);
  } finally {
    if (previousLocation === undefined) {
      delete globalThis.location;
    } else {
      globalThis.location = previousLocation;
    }
    globalThis.history = previousHistory;
  }
});

test("doorbell card does not answer for the pre-1.9.0 launch marker", async () => {
  const registry = installFakeDom();
  const previousLocation = globalThis.location;
  const previousHistory = globalThis.history;
  globalThis.location = {
    href: "https://example.test/lovelace/c300x?c300x_ring_answer=1",
    search: "?c300x_ring_answer=1",
  };
  globalThis.history = { state: null, pushState() {}, replaceState() {} };

  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?old-answer-launch-test");

    const Card = registry.get("c300x-doorbell-call-card");
    const card = new Card();
    card.setConfig({
      type: "custom:c300x-doorbell-call-card",
      entity: "camera.bticino_c300x_doorbell_camera",
    });
    card._webrtc = { running: false, close() {} };
    const calls = [];
    card._startTalkback = async (options) => {
      calls.push(options || {});
      return true;
    };
    card.hass = notificationHass({
      cameraEntity: {
        attributes: {
          friendly_name: "Door",
          media_primary_action: "hangup",
          media_state: "ring_active",
        },
        state: "streaming",
      },
    });
    await Promise.resolve();
    await Promise.resolve();

    assert.equal(card._ringAnswerLaunchRequest({ entity_id: "camera.bticino_c300x_doorbell_camera" }), null);
    assert.equal(card._ringAnswerLaunchPending, false);
    assert.deepEqual(calls, []);
  } finally {
    if (previousLocation === undefined) {
      delete globalThis.location;
    } else {
      globalThis.location = previousLocation;
    }
    globalThis.history = previousHistory;
  }
});

test("mounted doorbell card handles notification answer URL changes", async () => {
  const registry = installFakeDom();
  const previousLocation = globalThis.location;
  const previousHistory = globalThis.history;
  let replacedUrl = "";
  globalThis.location = {
    href: "https://example.test/lovelace/c300x",
    search: "",
  };
  globalThis.history = {
    state: {},
    pushState() {},
    replaceState(_state, _title, url) {
      replacedUrl = url;
      globalThis.location.href = `https://example.test${url}`;
      globalThis.location.search = "";
    },
  };

  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?mounted-answer-launch-test");

    const Card = registry.get("c300x-doorbell-call-card");
    const card = new Card();
    card.setConfig({
      type: "custom:c300x-doorbell-call-card",
      entity: "camera.bticino_c300x_doorbell_camera",
    });
    card.connectedCallback();
    card._webrtc = {
      running: false,
      close() {},
    };
    const calls = [];
    card._startTalkback = async (options) => {
      calls.push(options || {});
      card._webrtc.running = true;
      return true;
    };
    card.hass = notificationHass({
      cameraEntity: {
        attributes: {
          friendly_name: "Door",
          media_primary_action: "hangup",
          media_state: "ring_active",
        },
        state: "streaming",
      },
    });
    await Promise.resolve();

    assert.deepEqual(calls, []);
    assert.equal(card._lifecycle.doorbellAnswered, false);

    globalThis.location.href = "https://example.test/lovelace/c300x?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2";
    globalThis.location.search = "?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2";
    globalThis.dispatchEvent(new Event("location-changed"));
    await Promise.resolve();
    await Promise.resolve();

    assert.equal(card._lifecycle.doorbellAnswered, true);
    assert.deepEqual(calls, [{}]);
    assert.equal(replacedUrl, "/lovelace/c300x");
  } finally {
    delete globalThis.__c300xRingAnswerLaunchClaims;
    if (previousLocation === undefined) {
      delete globalThis.location;
    } else {
      globalThis.location = previousLocation;
    }
    globalThis.history = previousHistory;
  }
});

test("home-call card ignores notification answer launches for doorbell cards", async () => {
  const registry = installFakeDom();
  const previousLocation = globalThis.location;
  const previousHistory = globalThis.history;
  let replacedUrl = "";
  delete globalThis.__c300xRingAnswerLaunchClaims;
  globalThis.location = {
    href: "https://example.test/lovelace/c300x?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
    search: "?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
  };
  globalThis.history = {
    state: {},
    pushState() {},
    replaceState(_state, _title, url) {
      replacedUrl = url;
      globalThis.location.href = `https://example.test${url}`;
      globalThis.location.search = "";
    },
  };

  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?home-call-answer-launch-test");

    const Card = registry.get("c300x-doorbell-call-card");
    const cameraEntity = {
      attributes: {
        friendly_name: "Door",
        media_primary_action: "hangup",
        media_state: "ring_active",
      },
      state: "streaming",
    };
    const homeCard = new Card();
    homeCard.setConfig({
      type: "custom:c300x-doorbell-call-card",
      entity: "camera.bticino_c300x_doorbell_camera",
      mode: "home_call",
    });
    homeCard._webrtc = {
      running: false,
      close() {},
    };
    const homeCalls = [];
    homeCard._startTalkback = async () => {
      homeCalls.push("home_call");
      return true;
    };
    homeCard.hass = notificationHass({ cameraEntity });
    await Promise.resolve();

    assert.equal(homeCard._ringAnswerLaunchPending, false);
    assert.equal(homeCard._lifecycle.doorbellAnswered, false);
    assert.deepEqual(homeCalls, []);
    assert.equal(replacedUrl, "");

    const doorbellCard = new Card();
    doorbellCard.setConfig({
      type: "custom:c300x-doorbell-call-card",
      entity: "camera.bticino_c300x_doorbell_camera",
    });
    doorbellCard._webrtc = {
      running: false,
      close() {},
    };
    const doorbellCalls = [];
    doorbellCard._startTalkback = async (options) => {
      doorbellCalls.push(options || {});
      doorbellCard._webrtc.running = true;
      return true;
    };
    doorbellCard.hass = notificationHass({ cameraEntity });
    await Promise.resolve();

    assert.equal(doorbellCard._lifecycle.doorbellAnswered, true);
    assert.deepEqual(doorbellCalls, [{}]);
    assert.equal(replacedUrl, "/lovelace/c300x");
  } finally {
    delete globalThis.__c300xRingAnswerLaunchClaims;
    if (previousLocation === undefined) {
      delete globalThis.location;
    } else {
      globalThis.location = previousLocation;
    }
    globalThis.history = previousHistory;
  }
});

test("the ringback tone plays only on the card that started the Home Call", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?ringback-owner");
  const Card = registry.get("c300x-doorbell-call-card");
  const ringing = () => fakeHass({ cameraEntity: {
    attributes: { friendly_name: "Door", media_primary_action: "hangup", media_state: "home_call_ringing" },
    state: "streaming",
  } });
  const tones = (card) => {
    const seen = [];
    card._syncRingbackTone = (active) => seen.push(!!active);
    return seen;
  };

  const other = new Card();
  other.setConfig({ type: "custom:c300x-doorbell-call-card", entity: "camera.bticino_c300x_doorbell_camera" });
  const otherTones = tones(other);
  other.hass = ringing();
  assert.deepEqual([...new Set(otherTones)], [false]);

  const caller = new Card();
  caller.setConfig({ type: "custom:c300x-doorbell-call-card", entity: "camera.bticino_c300x_doorbell_camera" });
  const callerTones = tones(caller);
  caller._lifecycle.activeHomeCallSession = true;
  caller.hass = ringing();
  assert.equal(callerTones.at(-1), true);
  other.disconnectedCallback();
  caller.disconnectedCallback();
});

function answerRaceCard(Card) {
  const card = new Card();
  card.setConfig({ type: "custom:c300x-doorbell-call-card", entity: "camera.bticino_c300x_doorbell_camera" });
  card._lifecycle.ringPreviewActive = true;
  card._lifecycle.ringPreviewStarted = true;
  card._lifecycle.lastMediaState = "ring_preview_active";
  const clients = [];
  card._createWebrtcClient = ({ onTrack } = {}) => {
    const client = {
      pc: null, running: false, remoteStream: null, options: null, onTrack,
      async start(options) {
        this.options = options;
        this.running = true;
        this.pc = {};
        this.remoteStream = { getVideoTracks: () => [{}] };
      },
      close() { this.running = false; this.pc = null; this.remoteStream = null; },
      retargetMedia() {},
    };
    clients.push(client);
    return client;
  };
  card._webrtc = {
    pc: {}, running: true, remoteStream: { getVideoTracks: () => [{}] },
    close() { this.running = false; this.pc = null; },
  };
  return { card, clients };
}

function ringHass(mediaState, primaryAction, callService) {
  const hass = fakeHass({ cameraEntity: {
    attributes: { friendly_name: "Door", media_primary_action: primaryAction, media_state: mediaState, call_id: "aabbccdd-1" },
    state: "streaming",
  } });
  if (callService) hass.callService = callService;
  return hass;
}

// granted: every prompt is answered at once; otherwise each waits in prompts.
function fakeMicrophones({ granted = false } = {}) {
  const streams = [];
  const prompts = [];
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { mediaDevices: {
    getUserMedia: () => new Promise((resolve) => {
      const grant = () => {
        const tracks = [{ kind: "audio", enabled: true, stopped: false, stop() { this.stopped = true; } }];
        const stream = { getTracks: () => tracks, getAudioTracks: () => tracks };
        streams.push(stream);
        resolve(stream);
      };
      if (granted) grant(); else prompts.push(grant);
    }),
  } } });
  return { streams, prompts, restore() {
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  } };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

test("failed answered transitions release their microphone and preserve the preview", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?failed-answer-microphone");
  const Card = registry.get("c300x-doorbell-call-card");
  for (const failure of ["offer rejection", "provider closure"]) {
    const { card } = answerRaceCard(Card);
    const microphones = fakeMicrophones();
    const preview = card._webrtc;
    let onClosed;
    let closes = 0;
    card._createWebrtcClient = (callbacks) => {
      onClosed = callbacks.onClosed;
      return {
        async start() {
          if (failure === "offer rejection") throw new Error(failure);
        },
        close() { closes++; },
      };
    };
    let answering;
    try {
      card.hass = ringHass("ring_preview_active", "answer_ring", async () => {});
      answering = card._actions.handlePrimaryAction();
      await tick();
      microphones.prompts.shift()();
      await answering;
      if (failure === "provider closure") {
        assert.equal(microphones.streams[0].getTracks()[0].stopped, false);
        const transition = card._transitionWebrtc;
        onClosed(failure);
        transition.close();
      }
      assert.equal(microphones.streams[0].getTracks()[0].stopped, true, failure);
      assert.equal(card._micStream, null);
      assert.equal(card._transitionWebrtc, null);
      assert.equal(card._webrtc, preview);
      assert.equal(preview.running, true);
      assert.equal(card._lifecycle.doorbellAnswered, true);
      assert.equal(card._error, failure);
      assert.equal(closes, 1);
    } finally {
      card.disconnectedCallback();
      microphones.prompts.shift()?.();
      await answering;
      microphones.restore();
    }
  }
});

test("the ring_active state arriving before the answer result keeps the answering card answered", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?answer-button-race");
  const microphones = fakeMicrophones();
  try {
    const { card, clients } = answerRaceCard(registry.get("c300x-doorbell-call-card"));
    let answered;
    const callService = (_domain, service) => (service === "answer_call"
      ? new Promise((resolve) => { answered = resolve; }) : Promise.resolve());
    card.hass = ringHass("ring_preview_active", "answer_ring", callService);
    const action = card._actions.handlePrimaryAction();
    await tick();
    // Home Assistant pushes the new state before the service call returns.
    card.hass = ringHass("ring_active", "hangup", callService);
    await tick();
    assert.equal(clients.length, 0, "no receive-only preview while this card answers");
    answered();
    await tick();
    microphones.prompts.shift()();
    await tick();
    assert.equal(clients.length, 1);
    assert.equal(clients[0].options.microphoneStream, microphones.streams[0]);
    clients[0].onTrack();
    await action;
    await tick();
    assert.equal(card._lifecycle.doorbellAnswered, true);
    assert.equal(card._doorstationView().action, "hang_up");
    assert.equal(card._actionButtonEl.disabled, false);
    card.disconnectedCallback();
  } finally {
    microphones.restore();
  }
});

test("hiding a mounted card stops active and pending microphones", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?conditional");
  const microphones = fakeMicrophones();
  try {
    for (const pending of [false, true]) {
      const card = new (registry.get("c300x-doorbell-call-card"))();
      card.setConfig({entity: stationCamera});
      card.connectedCallback();
      card.hass = fakeHass();
      const request = card._prepareMicrophone(() => true);
      const grant = microphones.prompts.shift();
      if (!pending) { grant(); await request; assert.ok(card._micStream); }
      card.hidden = true;
      card.attributeChangedCallback();
      if (pending) { grant(); await request; }
      assert.equal(microphones.streams.at(-1).getTracks()[0].stopped, true);
      assert.equal(card._disposed, true);
      card.hidden = false;
      card.attributeChangedCallback();
      assert.equal(card._disposed, false);
      card.disconnectedCallback();
    }
  } finally { microphones.restore(); }
});

test("a notification answer opens one microphone and no receive-only preview beside it", async () => {
  const registry = installFakeDom();
  const previousLocation = globalThis.location;
  const previousHistory = globalThis.history;
  globalThis.location = {
    href: "https://example.test/lovelace/c300x?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
    search: "?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
  };
  globalThis.history = {
    state: {},
    pushState() {},
    replaceState(_state, _title, url) {
      globalThis.location.href = `https://example.test${url}`;
      globalThis.location.search = "";
    },
  };
  const microphones = fakeMicrophones();
  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?notification-answer-race");
    const { card, clients } = answerRaceCard(registry.get("c300x-doorbell-call-card"));
    const hidden = new (registry.get("c300x-doorbell-call-card"))();
    hidden.isConnected = false;
    hidden.setConfig({entity: stationCamera});
    hidden.hass = notificationHass();
    hidden.hidden = true;
    hidden.isConnected = true;
    hidden.connectedCallback();
    hidden.hass = notificationHass();
    await tick();
    assert.equal(microphones.prompts.length, 0);
    assert.ok(globalThis.location.search);
    hidden.isConnected = false;
    hidden.disconnectedCallback();
    card.hass = notificationHass();
    await tick();
    assert.equal(clients.length, 0, "no receive-only preview while the answer waits for the microphone");
    microphones.prompts.shift()();
    await tick();
    assert.equal(clients.length, 1);
    assert.equal(clients[0].options.microphoneStream, microphones.streams[0]);
    clients[0].onTrack();
    await tick();
    assert.equal(card._lifecycle.doorbellAnswered, true);
    assert.equal(microphones.prompts.length + microphones.streams.length, 1, "one microphone request");
    card.disconnectedCallback();
    assert.deepEqual(microphones.streams.map((stream) => stream.getTracks()[0].stopped), [true]);
  } finally {
    microphones.restore();
    if (previousLocation === undefined) delete globalThis.location;
    else globalThis.location = previousLocation;
    if (previousHistory === undefined) delete globalThis.history;
    else globalThis.history = previousHistory;
  }
});

test("doorbell card promotes preview after Android notification answer launches", async () => {
  const registry = installFakeDom();
  const previousLocation = globalThis.location;
  const previousHistory = globalThis.history;
  globalThis.location = {
    href: "https://example.test/lovelace/c300x?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
    search: "?c300x_ring_answer=camera.bticino_c300x_doorbell_camera%3Aevent.front%3Aaabbccdd-1%3A2",
  };
  globalThis.history = {
    state: {},
    pushState() {},
    replaceState(_state, _title, url) {
      globalThis.location.href = `https://example.test${url}`;
      globalThis.location.search = "";
    },
  };

  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?android-answer-preview-promote-test");

    const Card = registry.get("c300x-doorbell-call-card");
    const card = new Card();
    card.setConfig({
      type: "custom:c300x-doorbell-call-card",
      entity: "camera.bticino_c300x_doorbell_camera",
    });
    card._lifecycle.ringPreviewActive = true;
    card._webrtc = {
      pc: {},
      running: true,
      close() {},
    };
    const calls = [];
    card._startTalkback = async () => {
      calls.push("talkback");
    };
    card._startAnsweredDoorbellStream = async () => {
      calls.push("answered_stream");
      card._lifecycle.ringPreviewActive = false;
      card._lifecycle.doorbellAnswered = true;
    };
    card.hass = notificationHass({
      cameraEntity: {
        attributes: {
          friendly_name: "Door",
          media_primary_action: "hangup",
          media_state: "ring_active",
        },
        state: "streaming",
      },
    });
    await Promise.resolve();

    assert.equal(card._lifecycle.doorbellAnswered, true);
    assert.deepEqual(calls, ["answered_stream"]);
  } finally {
    if (previousLocation === undefined) {
      delete globalThis.location;
    } else {
      globalThis.location = previousLocation;
    }
    globalThis.history = previousHistory;
  }
});

test("doorbell card coalesces unchanged hass updates into one animation frame", async () => {
  const registry = installFakeDom();
  const frames = [];
  globalThis.requestAnimationFrame = (callback) => {
    frames.push(callback);
    return frames.length;
  };
  globalThis.cancelAnimationFrame = () => {};

  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?render-signature-test");

  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({
    type: "custom:c300x-doorbell-call-card",
    entity: "camera.bticino_c300x_doorbell_camera",
  });

  let renderCalls = 0;
  const updateState = card._updateState.bind(card);
  card._updateState = () => {
    renderCalls += 1;
    updateState();
  };

  card.hass = fakeHass();
  card.hass = fakeHass();

  assert.equal(frames.length, 1);
  assert.equal(renderCalls, 0);
  frames.shift()();
  assert.equal(renderCalls, 1);

  card.hass = fakeHass();
  assert.equal(frames.length, 1);
  frames.shift()();
  assert.equal(renderCalls, 1);

  card.hass = fakeHass({
    cameraEntity: {
      attributes: {
        friendly_name: "Door",
        media_primary_action: "wait",
        media_state: "ring_active",
      },
      state: "streaming",
    },
  });
  frames.shift()();

  assert.equal(renderCalls, 2);
});

test("media controls get connection replacements without rendering, but not after disposal", async () => {
  const registry = installFakeDom();
  const frames = [];
  globalThis.requestAnimationFrame = callback => { frames.push(callback); return frames.length; };
  globalThis.cancelAnimationFrame = () => {};
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?journal-connection");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  const configurations = [];
  card.shadowRoot.querySelector("c300x-media-controls").configure = value => configurations.push(value);
  const {h: hass} = pinFixture();
  hass.connection = {};
  card.hass = hass;
  frames.shift()();
  const signature = card._lastRenderSignature;
  let renders = 0;
  const updateState = card._updateState.bind(card);
  card._updateState = () => { renders++; updateState(); };
  const replacement = { ...hass, connection: {} };
  card.hass = replacement;
  assert.equal(configurations.at(-1).hass, replacement);
  assert.equal(configurations.at(-1).entryId, "entry-1");
  assert.equal(configurations.at(-1).enabled, true);
  frames.shift()();
  assert.equal(card._lastRenderSignature, signature);
  assert.equal(renders, 0);
  card.disconnectedCallback();
  const count = configurations.length;
  card.hass = { ...replacement, connection: {} };
  assert.equal(configurations.length, count);
});

test("primary hangup remains available while ring answer waits for microphone permission", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?primary-hangup-pending-microphone");
  const Card = registry.get("c300x-doorbell-call-card");
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const card = new Card();
  let grant;
  let acknowledge;
  let finishHangup;
  let answering;
  let hangingUp;
  let starts = 0;
  let stops = 0;
  try {
    Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
      mediaDevices: { getUserMedia: () => new Promise((resolve) => { grant = resolve; }) },
    } });
    card._ensureDoorbellPreview = async () => {};
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
    const cameraEntity = { state: "idle", attributes: {
      media_primary_action: "answer_ring", media_state: "ring_pending", call_id: "0badc0de-1",
    } };
    const hass = fakeHass({ cameraEntity });
    const calls = [];
    hass.callService = async (_domain, service) => {
      calls.push(service);
      if (service === "answer_call") {
        await new Promise((resolve) => { acknowledge = resolve; });
      }
      if (service === "hangup_call") {
        await new Promise((resolve) => { finishHangup = resolve; });
      }
    };
    card.hass = hass;
    card._webrtc.start = async () => { starts++; };

    answering = card._actions.handlePrimaryAction();
    await card._actions.handlePrimaryAction();
    assert.deepEqual(calls, ["answer_call"], "answer taps remain coalesced");
    acknowledge();
    await new Promise(setImmediate);
    assert.equal(typeof grant, "function");
    assert.equal(card._lifecycle.answeringDoorbell, true);

    cameraEntity.attributes.media_state = "ring_active";
    cameraEntity.attributes.media_primary_action = "hangup";
    card.hass = hass;
    assert.equal(card._doorstationView().action, "hang_up");
    assert.equal(card._actionButtonEl.disabled, false);
    hangingUp = card._actionButtonEl.dispatch("click");
    assert.deepEqual(calls, ["answer_call", "hangup_call"]);
    grant({ getTracks: () => [{ stop() { stops++; } }], getAudioTracks: () => [] });
    await answering;
    assert.equal(starts, 0);
    assert.equal(stops, 1);
    finishHangup();
    await hangingUp;
    assert.deepEqual(calls, ["answer_call", "hangup_call"]);
    assert.equal(card._lifecycle.answeringDoorbell, false);
  } finally {
    card.disconnectedCallback();
    acknowledge?.();
    finishHangup?.();
    grant?.({ getTracks: () => [{ stop() {} }], getAudioTracks: () => [] });
    await answering;
    await hangingUp;
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  }
});

test("Home Call cannot change the owner of a doorbell start waiting for microphone permission", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?home-call-pending-doorbell-microphone");
  const Card = registry.get("c300x-doorbell-call-card");
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  try {
    for (const ring of [false, true]) {
      const card = new Card();
      let grant;
      let starting;
      let microphoneRequests = 0;
      try {
        Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
          mediaDevices: { getUserMedia: () => {
            microphoneRequests++;
            return new Promise((resolve) => { grant = resolve; });
          } },
        } });
        card._ensureDoorbellPreview = async () => {};
        card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
        const hass = fakeHass({ cameraEntity: { state: "idle", attributes: {
          media_primary_action: ring ? "answer_ring" : "start_stream",
          media_state: ring ? "ring_pending" : "idle",
          call_id: ring ? "aabbccdd-1" : null,
        } } });
        hass.callService = async () => {};
        card.hass = hass;
        const starts = [];
        card._webrtc.start = async ({ mediaElement }) => {
          starts.push([card._webrtc._webrtcGetClientConfigCommand(), mediaElement.selector]);
        };
        starting = card._actions.handlePrimaryAction();
        await new Promise(setImmediate);
        assert.equal(typeof grant, "function");
        assert.equal(card._homeActionButtonEl.disabled, true);
        // Exercise the handler too: a stale enabled button must not change ownership.
        await card._homeActionButtonEl.dispatch("click");
        assert.equal(card._lifecycle.activeHomeCallSession, false);
        assert.equal(microphoneRequests, 1);

        grant({ getTracks: () => [{ stop() {} }], getAudioTracks: () => [] });
        await starting;
        assert.deepEqual(starts, [["camera/webrtc/get_client_config", "video"]]);
      } finally {
        card.disconnectedCallback();
        grant?.({ getTracks: () => [{ stop() {} }], getAudioTracks: () => [] });
        await starting;
      }
    }
  } finally {
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  }
});

test("Home Call hangup cancels its own pending microphone request", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?home-call-cancel-pending-microphone");
  const Card = registry.get("c300x-doorbell-call-card");
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const card = new Card();
  let grant;
  let starting;
  let starts = 0;
  let stops = 0;
  try {
    Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
      mediaDevices: { getUserMedia: () => new Promise((resolve) => { grant = resolve; }) },
    } });
    card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
    const hass = fakeHass();
    const calls = [];
    hass.callService = async (_domain, service) => { calls.push(service); };
    card.hass = hass;
    card._webrtc.start = async () => { starts++; };
    starting = card._actions.handleHomeCallAction();
    await new Promise(setImmediate);
    assert.equal(card._lifecycle.startingCall, true);
    assert.equal(card._lifecycle.activeHomeCallSession, true);
    assert.equal(card._homeActionButtonEl.disabled, false);
    await card._homeActionButtonEl.dispatch("click");
    assert.deepEqual(calls, ["stop_home_call"]);

    grant({ getTracks: () => [{ stop() { stops++; } }], getAudioTracks: () => [] });
    await starting;
    assert.equal(starts, 0);
    assert.equal(stops, 1);
    assert.equal(card._lifecycle.startingCall, false);
    assert.equal(card._lifecycle.activeHomeCallSession, false);
  } finally {
    card.disconnectedCallback();
    grant?.({ getTracks: () => [{ stop() {} }], getAudioTracks: () => [] });
    await starting;
    if (descriptor) Object.defineProperty(globalThis, "navigator", descriptor);
    else delete globalThis.navigator;
  }
});

test("a card attached again during the same ring starts the preview again", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?reattach-preview");
  const Card = registry.get("c300x-doorbell-call-card");
  const card = new Card();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  let starts = 0;
  card._startTalkback = async () => { starts++; return false; };
  const ringing = fakeHass({cameraEntity: {state: "idle", attributes: {
    media_state: "ring_pending", media_primary_action: "answer_ring",
  }}});
  try {
    card.hass = ringing;
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 1);
    // The preview is running when the element is detached.
    card._lifecycle.ringPreviewStarted = true;
    card._lifecycle.ringPreviewActive = true;
    card.disconnectedCallback();
    card.connectedCallback();
    card.hass = ringing;
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(starts, 2);
  } finally {
    card.disconnectedCallback();
  }
});

test("a card that is attached again at once keeps its call, a removed card ends it", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?reattach");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  let closed = 0;
  card._webrtc = { running: true, remoteStream: { getAudioTracks: () => [], getVideoTracks: () => [] }, close() { closed += 1; } };
  const frame = card.shadowRoot.querySelector("dialog");
  let windowClosed = 0;
  frame.open = true;
  frame.close = () => { windowClosed += 1; frame.open = false; };
  // A dashboard that rebuilds its columns detaches and attaches in one step.
  card.isConnected = false;
  card.disconnectedCallback();
  card.isConnected = true;
  card.connectedCallback();
  await Promise.resolve();
  assert.equal(closed, 0);
  assert.equal(card._disposed, false);
  assert.equal(windowClosed, 1);
  card.isConnected = false;
  card.disconnectedCallback();
  await Promise.resolve();
  assert.equal(card._disposed, true);
  assert.ok(closed >= 1);
});

test("a card moved in one DOM call keeps its call", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?move-one-call");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  card.hass = fakeHass();
  let closed = 0;
  card._webrtc = { running: true, remoteStream: { getAudioTracks: () => [], getVideoTracks: () => [] }, close() { closed += 1; } };
  // appendChild of a connected element: the callbacks run after the move,
  // so the element is already connected again when it hears of the removal.
  card.isConnected = true;
  card.disconnectedCallback();
  card.connectedCallback();
  await Promise.resolve();
  assert.equal(closed, 0);
  assert.equal(card._disposed, false);
});

test("the picture frame has the shape the browser keeps for the camera the card finds", async () => {
  const registry = installFakeDom();
  const items = new Map([
    ["c300x-picture-ratio:camera.bticino_c300x_doorbell_camera", "1.2222"],
  ]);
  globalThis.localStorage = {
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    setItem: (key, value) => items.set(key, String(value)),
  };
  try {
    await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?frame");
    const card = new (registry.get("c300x-doorbell-call-card"))();
    // Configured with the integration only: the camera is found once Home Assistant is known.
    card.setConfig({ entry_id: "entry-1" });
    assert.equal(card.style.properties.has("--c300x-picture-ratio"), false);
    card.hass = fakeHass();
    assert.equal(card.style.properties.get("--c300x-picture-ratio"), "1.2222");
    // Another camera in the editor: the old one's shape does not stay.
    card.setConfig({ entity: "camera.other" });
    assert.equal(card.style.properties.has("--c300x-picture-ratio"), false);
  } finally {
    delete globalThis.localStorage;
  }
});

test("the default card names keep the C300X words and name a C100X by its own model", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?model-names");
  const Card = registry.get("c300x-doorbell-call-card");
  const names = {
    en: ["C300X Door Station", "C300X Home Call", "C100X Door Station", "C100X Home Call"],
    de: ["C300X Türstation", "C300X Home Call", "C100X Türstation", "C100X Home Call"],
    fr: ["Station C300X", "Home Call C300X", "Station C100X", "Home Call C100X"],
    it: ["Postazione porta C300X", "C300X Home Call", "Postazione porta C100X", "C100X Home Call"],
  };
  for (const [language, expected] of Object.entries(names)) {
    const seen = [];
    for (const model of [undefined, "Classe 300X", "Classe 100X"]) {
      for (const mode of ["doorbell_call", "home_call"]) {
        const card = new Card();
        card.setConfig({ type: "custom:c300x-doorbell-call-card", entity: "camera.bticino_c300x_doorbell_camera", mode });
        const hass = { ...fakeHass(), language };
        hass.devices["device-1"] = { config_entry_id: "entry-1", ...(model ? { model } : {}) };
        card.hass = hass;
        seen.push(card._defaultName());
      }
    }
    // Unknown model and a C300X show the unchanged C300X words.
    assert.deepEqual(seen, [expected[0], expected[1], expected[0], expected[1], expected[2], expected[3]], language);
  }
});

test("the card picker names no model", async () => {
  installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?picker-name");
  const [entry] = globalThis.window.customCards;
  assert.equal(entry.name, "BTicino Doorbell Call Card");
  assert.doesNotMatch(`${entry.name} ${entry.description}`, /C[13]00X/);
});

test("the card picker keeps the array of other cards and lists ours once", async () => {
  installFakeDom();
  // Home Assistant's picker holds the first window.customCards array.
  const pickerCards = [
    { type: "mushroom-light-card", name: "Mushroom light" },
    { type: "c300x-doorbell-call-card", name: "earlier load" },
  ];
  globalThis.window.customCards = pickerCards;
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?picker-array");
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card-metadata.js?picker-array");
  globalThis.window.customCards.push({ type: "bubble-card", name: "Bubble" });
  assert.equal(globalThis.window.customCards, pickerCards);
  assert.deepEqual(pickerCards.map((card) => card.type),
    ["mushroom-light-card", "c300x-doorbell-call-card", "bubble-card"]);
  assert.equal(pickerCards[1].name, "BTicino Doorbell Call Card");
});

test("the title names the calling outdoor unit while its call rings or is answered", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?calling-unit-title");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  card.setConfig({ entity: "camera.bticino_c300x_doorbell_camera" });
  const hass = fakeHass();
  const camera = hass.states["camera.bticino_c300x_doorbell_camera"];
  Object.assign(camera.attributes, { call_id: "0badc0de-1", call_state: "ringing", call_unit_name: "Garage" });
  card.hass = hass;
  assert.equal(card._titleEl.textContent, "Door · Garage");
  hass.states["camera.bticino_c300x_doorbell_camera"] = {
    ...camera, attributes: { ...camera.attributes, call_state: "answered" },
  };
  card.hass = { ...hass };
  assert.equal(card._titleEl.textContent, "Door · Garage");
  hass.states["camera.bticino_c300x_doorbell_camera"] = {
    ...camera, attributes: { ...camera.attributes, call_state: "viewing" },
  };
  card.hass = { ...hass };
  assert.equal(card._titleEl.textContent, "Door");
  card.disconnectedCallback();
});

test("the station card reads its event history only with the option on, and again on a new event", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?event-history");
  const Card = registry.get("c300x-doorbell-call-card");
  const hass = () => {
    const h = fakeHass();
    h.devices["unit-1"] = {config_entry_id: "entry-1", via_device_id: "device-1"};
    h.entities["event.ring"] = {device_id: "device-1", platform: "bticino_c300x", translation_key: "ring"};
    h.entities["event.door"] = {device_id: "unit-1", platform: "bticino_c300x", translation_key: "door"};
    h.states["event.ring"] = {state: "2026-12-18T12:00:00.000+00:00", attributes: {event_type: "ring"}};
    h.states["event.door"] = {state: "unknown", attributes: {}};
    h.calls = [];
    h.callWS = async msg => { h.calls.push(msg); return {}; };
    return h;
  };
  const history = calls => calls.filter(msg => msg.type === "history/history_during_period");

  const off = new Card();
  const plain = hass();
  off.setConfig({});
  off.hass = plain;
  try {
    assert.deepEqual(history(plain.calls), []);
    assert.equal(off.shadowRoot.querySelector(".event-history").hidden, true);
    assert.equal(off.getGridOptions().rows, undefined);
    assert.equal(off.getCardSize(), 7);
  } finally { off.disconnectedCallback(); }

  const card = new Card();
  let h = hass();
  card.setConfig({show_event_history: true});
  assert.deepEqual(card.getGridOptions(), {columns: 12, min_columns: 6, rows: "auto"});
  card.hass = h;
  try {
    assert.equal(card.shadowRoot.querySelector(".event-history").hidden, false);
    assert.deepEqual(history(h.calls).map(msg => msg.entity_ids), [["event.door", "event.ring"]]);
    assert.equal(card.getCardSize(), 8);
    // Another hass without a new event: no second query.
    card.hass = {...h, states: {...h.states}};
    assert.equal(history(h.calls).length, 1);
    card.hass = {...h, states: {...h.states, "event.door": {state: "2026-12-18T12:05:00.000+00:00",
      attributes: {event_type: "opened"}}}};
    assert.equal(history(h.calls).length, 2);
  } finally { card.disconnectedCallback(); }
  assert.equal(card.shadowRoot.querySelector(".event-history").hidden, true);
});

test("a unit card follows only its own and its station's camera", async () => {
  const registry = installFakeDom();
  await import("../../custom_components/bticino_c300x/frontend/c300x-doorbell-call-card.js?followed-entities");
  const card = new (registry.get("c300x-doorbell-call-card"))();
  const {h} = pinFixture();
  const followed = [];
  const subscribe = h.connection.subscribeMessage;
  h.connection.subscribeMessage = async (receive, message, options) => {
    if (message.type === "subscribe_entities") followed.push(message.entity_ids);
    return subscribe(receive, message, options);
  };
  try {
    card.setConfig({entity: "camera.garten_camera"});
    card.hass = h;
    await new Promise(setImmediate);
    assert.deepEqual(followed, [[stationCamera, "camera.garten_camera"].sort()]);
  } finally { card.disconnectedCallback(); }
});
