import assert from "node:assert/strict";
import test from "node:test";

import {
  C300X_CAMERA_KEY,
  c300xDeviceActionEntity,
  c300xEntryId,
  c300xResolveEntity,
} from "../../custom_components/bticino_c300x/frontend/c300x-entity-resolver.js";

function installCustomElementStubs() {
  const definitions = new Map();
  globalThis.HTMLElement = class {};
  globalThis.CustomEvent = class {
    constructor(type, init = {}) {
      this.type = type;
      this.detail = init.detail;
      this.bubbles = init.bubbles;
      this.composed = init.composed;
    }
  };
  globalThis.customElements = {
    define(name, constructor) {
      definitions.set(name, constructor);
    },
    get(name) {
      return definitions.get(name);
    },
  };
  return definitions;
}

let importCounter = 0;

async function importEditorModule() {
  importCounter += 1;
  return import(
    `../../custom_components/bticino_c300x/frontend/c300x-card-editor.js?test=${importCounter}`
  );
}

test("card editor module registers the same custom element tag", async () => {
  const definitions = installCustomElementStubs();

  const module = await importEditorModule();

  assert.equal(module.C300X_CARD_EDITOR_TAG, "c300x-doorbell-call-card-editor");
  assert.equal(
    definitions.get("c300x-doorbell-call-card-editor"),
    module.C300XDoorbellCallCardEditor,
  );
});

test("card editor stub config takes the doorbell camera from the registry", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const config = module.c300xDoorbellCardStubConfig({
    states: { "camera.kitchen": {} },
    entities: {
      "camera.kitchen": { platform: "bticino_c300x", translation_key: "doorbell_camera", device_id: "station" },
    },
  });

  assert.deepEqual(config, {
    entity: "camera.kitchen",
    mode: "auto",
    ringback_tone: true,
    ringback_volume: 12,
  });
});

test("card editor requires a station choice and never prefills an ambiguous stub", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { editor, form, change, events } = createEditor(module);
  const entry = {platform: "bticino_c300x", translation_key: "doorbell_camera"};
  editor.hass = {language: "en", states: {"camera.front": {state: "idle"}}, entities: {"camera.front": entry}};
  assert.equal(module.c300xDoorbellCardStubConfig(editor._hass, ["light.other"]).entity, "camera.front");
  assert.equal(form.data.entity, "camera.front");
  assert.equal(form.schema.find(field => field.name === "entity").required, false);
  for (const entries of [["camera.front", "camera.rear"], ["camera.rear", "camera.front"]]) {
    const hass = {language: "en", states: {"camera.front": {state: "idle"}},
      entities: Object.fromEntries(entries.map(id => [id, entry]))};
    for (const rearState of [{state: "unavailable"}, undefined]) {
      hass.states["camera.rear"] = rearState;
      assert.equal(module.c300xDoorbellCardStubConfig(hass).entity, "");
      assert.equal(module.c300xDoorbellCardStubConfig(hass, entries).entity, "");
      assert.equal(module.c300xDoorbellCardStubConfig(hass, "camera.rear").entity, "camera.rear");
      hass.entities["camera.outdoor"] = {...entry, translation_key: "unit_camera"};
      hass.entities["camera.other"] = {...entry, platform: "other"};
      editor.hass = hass;
      assert.deepEqual(form.schema.find(field => field.name === "entity").selector.entity.include_entities, entries);
      assert.equal(form.data.entity, "");
      assert.equal(form.schema.find(field => field.name === "entity").required, true);
    }
  }
  change({...form.data, entity: "camera.front"});
  assert.equal(events.at(-1).detail.config.entity, "camera.front");
});

test("card editor stub config never guesses a camera from its entity id", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  // Neither a 2.x entity id in the states nor the bare name without any
  // entity names the station's camera.
  for (const states of [{ "camera.bticino_c300x_doorbell_camera": {} }, {}]) {
    assert.equal(module.c300xDoorbellCardStubConfig({ states, entities: {} }).entity, "");
  }
});

function createEditor(module, config = {}, language = "en") {
  const events = [];
  const listeners = new Map();
  const form = { addEventListener: (name, handler) => listeners.set(name, handler) };
  const editor = new module.C300XDoorbellCallCardEditor();
  editor.attachShadow = () => (editor.shadowRoot = { querySelector: () => form });
  editor.dispatchEvent = (event) => events.push(event);
  editor.hass = { language, states: {} };
  editor.setConfig(config);
  return { editor, form, events, change: (value) => listeners.get("value-changed")({ detail: { value } }) };
}

test("media history defaults on and editor preserves an explicit opt-out", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { editor, form, change } = createEditor(module);
  assert.equal(form.data.show_media_history, true);
  assert.deepEqual(form.schema.find((field) => field.name === "show_media_history").selector, { boolean: {} });
  change({ ...form.data, show_media_history: false });
  assert.equal(editor._config.show_media_history, false);
  change({ ...editor._config, name: "Front door" });
  assert.equal(editor._config.show_media_history, false);
  change({ ...editor._config, show_media_history: true });
  assert.equal(editor._config.show_media_history, undefined);
});

test("editor exposes independent default-on device action switches in every mode", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  for (const mode of ["auto", "doorbell_call", "home_call"]) {
    const { editor, form, events, change } = createEditor(module, { mode });
    for (const key of ["show_door_unlock", "show_stair_light"]) {
      assert.equal(form.data[key], true);
      assert.deepEqual(form.schema.find((field) => field.name === key).selector, { boolean: {} });
    }
    for (const [showDoor, showLight] of [[false, true], [true, false], [false, false], [true, true]]) {
      change({ ...form.data, show_door_unlock: showDoor, show_stair_light: showLight });
      const event = events.at(-1);
      assert.equal(event.type, "config-changed");
      assert.equal(event.bubbles, true);
      assert.equal(event.composed, true);
      assert.equal(event.detail.config.show_door_unlock, showDoor ? undefined : false);
      assert.equal(event.detail.config.show_stair_light, showLight ? undefined : false);
      assert.equal(event.detail.config.show_media_readiness, undefined);
      editor.setConfig(event.detail.config);
      assert.equal(form.data.show_door_unlock, showDoor);
      assert.equal(form.data.show_stair_light, showLight);
    }
  }
});

test("editor preserves hidden readiness and device buttons when changing other options", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { form, events, change } = createEditor(module, {
    show_media_readiness: false, show_door_unlock: false, show_stair_light: false,
  });
  change({ ...form.data, name: "Side door", mode: "doorbell_call" });
  const config = events.at(-1).detail.config;
  assert.equal(config.name, "Side door");
  assert.equal(config.show_media_readiness, false);
  assert.equal(config.show_door_unlock, false);
  assert.equal(config.show_stair_light, false);
});

test("device action visibility labels are translated in every supported language", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  for (const language of ["en", "de", "fr", "it", "es"]) {
    const { form } = createEditor(module, {}, language);
    for (const key of ["show_door_unlock", "show_stair_light"]) {
      assert.notEqual(form.computeLabel({ name: key }), key);
    }
  }
});

test("editor does not write its default entity into a card that names its device by entry_id", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const events = [];
  const listeners = new Map();
  const form = { addEventListener: (name, handler) => listeners.set(name, handler) };
  const editor = new module.C300XDoorbellCallCardEditor();
  editor.attachShadow = () => (editor.shadowRoot = { querySelector: () => form });
  editor.dispatchEvent = (event) => events.push(event);
  editor.hass = { language: "en", states: { "camera.bticino_c300x_doorbell_camera_a": {} } };
  editor.setConfig({ type: "custom:c300x-doorbell-call-card", entry_id: "entry-b" });

  // The form sends back everything it shows, including the default entity.
  listeners.get("value-changed")({ detail: { value: { ...form.data, show_door_unlock: false } } });

  const saved = events.at(-1).detail.config;
  assert.equal(saved.entry_id, "entry-b");
  assert.equal("entity" in saved, false);
  assert.equal(saved.show_door_unlock, false);

  // An entity the user picks is written.
  listeners.get("value-changed")({ detail: { value: { ...saved, entity: "camera.other" } } });
  assert.equal(events.at(-1).detail.config.entity, "camera.other");
  assert.equal(events.at(-1).detail.config.entry_id, undefined);
});

function threeCameraHass() {
  const hass = { language: "en", states: {}, entities: {}, devices: {} };
  for (const id of ["a", "b", "c"]) {
    hass.devices[id] = { config_entry_id: `entry-${id}` };
    hass.devices[`${id}-unit`] = {...hass.devices[id], via_device_id: id};
    hass.states[`camera.${id}`] = { attributes: { door_entity_id: `button.${id}_door_unlock` } };
    hass.entities[`camera.${id}`] = {
      platform: "bticino_c300x", translation_key: "doorbell_camera", device_id: id,
    };
    for (const key of ["door_unlock", "stair_light"]) {
      hass.states[`button.${id}_${key}`] = { attributes: {} };
      hass.entities[`button.${id}_${key}`] = {
        platform: "bticino_c300x", translation_key: key === "door_unlock" ? "door" : key,
        device_id: key === "door_unlock" ? `${id}-unit` : id,
      };
    }
  }
  return hass;
}

test("diagnostics binds the selected sensor owner", async () => {
  installCustomElementStubs();
  const {editor, form, change, events} = createEditor(await importEditorModule(), {entity:"camera.a"});
  const h = threeCameraHass();
  for (const id of ["a","b"]) h.entities["sensor." + id] = {
    platform:"bticino_c300x", translation_key:"active_session", device_id:id};
  editor.hass = h;
  change({...form.data,card_type:"diagnostics"});
  assert.deepEqual(form.schema.map(f => f.name), ["card_type","entity","name"]);
  assert.equal(form.data.entity, "sensor.a");
  assert.equal(form.schema[1].selector.select.options.length, 2);
  change({...form.data,entity:"sensor.b",name:"Session"});
  assert.equal(events.at(-1).detail.config.entry_id, "entry-b");
  assert.equal(form.data.entity, "sensor.b");
  change({...form.data,card_type:"station"});
  assert.equal(events.at(-1).detail.config.entry_id, "entry-b");
  assert.equal(events.at(-1).detail.config.entity, undefined);
});

test("the station card type identifies the indoor monitor in every editor language", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  for (const [lang,label] of Object.entries({en:"Station (indoor monitor)",de:"Station (Monitor im Haus)",
    fr:"Poste (moniteur intérieur)",it:"Postazione (monitor interno)",es:"Estación (monitor interior)"})) {
    const {form} = createEditor(module,{},lang);
    assert.equal(form.schema.find(f => f.name === "card_type").selector.select.options.find(o => o.value === "station").label,label);
  }
});

test("equipment editors pick a device by role, address and station, never a presumed camera", async () => {
  installCustomElementStubs();
  const {editor,form,change,events} = createEditor(await importEditorModule());
  const h = threeCameraHass();
  const row = (parent, address) => {
    const station = "c300x-" + parent, id = "sensor." + parent + address, child = parent + address;
    Object.assign(h.devices[parent], {identifiers:[["bticino_c300x",station]],name:"Station "+parent});
    h.devices[child] = {config_entries:["entry-"+parent], via_device_id:parent, name:"Same name",
      identifiers:[["bticino_c300x",station+":accessory:external_intercom:"+address]]};
    h.entities[id] = {entity_id:id,device_id:child,platform:"bticino_c300x",config_entry_id:"entry-"+parent,
      translation_key:"bus_address",unique_id:station+"_accessory_external_intercom_"+address+"_bus_address"};
    h.states[id] = {state:address,attributes:{}};
  };
  row("a","13"); row("a","14"); row("b","13"); editor.hass = h;
  const field = name => form.schema.find(f => f.name === name);
  assert.deepEqual(field("card_type").selector.select.options.map(o=>o.value), ["station","outdoor_unit","audio_unit","camera","intercom","actuator","diagnostics"]);
  assert.deepEqual(field("mode").selector.select.options.map(o=>o.value), ["auto","doorbell_call","home_call"]);
  change({...form.data,card_type:"intercom"});
  assert.equal(field("entity"), undefined); assert.equal(field("mode"), undefined);
  assert.equal(form.data.device_id, "");
  assert.deepEqual(field("device_id").selector.select.options.map(o=>o.label),
    ["Same name / 13 / Station a","Same name / 13 / Station b","Same name / 14 / Station a"]);
  change({...form.data,device_id:"b13"});
  assert.deepEqual(Object.fromEntries(Object.entries(events.at(-1).detail.config).filter(([,v])=>v!==undefined)),
    {card_type:"intercom",device_id:"b13",entity:"sensor.b13",entry_id:"entry-b"});
  editor.setConfig({card_type:"intercom",entity:"sensor.a13",entry_id:"entry-a"});
  assert.equal(form.data.device_id,"a13");
  assert.equal(field("device_id").selector.select.options.length,3);
  change({...form.data,card_type:"camera"});
  assert.equal(field("device_id").selector.select.options.length,0);
  assert.equal(field("entity"),undefined);
  assert.equal(form.data.device_id,"");
  change({...form.data,card_type:"station"});
  assert.equal(field("entity").selector.entity.domain,"camera");
  assert.equal(field("mode").selector.select.options.length,3);
});

test("a card bound to one station can pick another station's device and moves to that station", async () => {
  // Owner's two-station test (2026-12-05): a card on station B's Intern 0 could never pick station A's Intern 8.
  installCustomElementStubs();
  const h = threeCameraHass();
  for (const [parent, address, name] of [["a","8","Intern 8"],["b","0","Intern 0"]]) {
    const station = "c300x-" + parent, id = "sensor." + parent + address, child = parent + address;
    Object.assign(h.devices[parent], {identifiers:[["bticino_c300x",station]],name:"Station "+parent.toUpperCase()});
    h.devices[child] = {config_entries:["entry-"+parent], via_device_id:parent, name,
      identifiers:[["bticino_c300x",station+":accessory:external_intercom:"+address]]};
    h.entities[id] = {entity_id:id,device_id:child,platform:"bticino_c300x",config_entry_id:"entry-"+parent,
      translation_key:"bus_address",unique_id:station+"_accessory_external_intercom_"+address+"_bus_address"};
    h.states[id] = {state:address,attributes:{}};
  }
  const saved = {card_type:"intercom",device_id:"b0",entity:"sensor.b0",entry_id:"entry-b"};
  const {editor,form,change,events} = createEditor(await importEditorModule(), saved);
  editor.hass = h;
  const field = name => form.schema.find(f => f.name === name);
  assert.equal(form.data.device_id, "b0");
  assert.deepEqual(field("device_id").selector.select.options,
    [{value:"b0",label:"Intern 0 / 0 / Station B"},{value:"a8",label:"Intern 8 / 8 / Station A"}]);
  change({...form.data,device_id:"a8"});
  const config = events.at(-1).detail.config;
  assert.deepEqual([config.card_type,config.device_id,config.entity,config.entry_id],
    ["intercom","a8","sensor.a8","entry-a"]);
  assert.equal(form.data.device_id, "a8");
  // A new card type keeps the station the card now belongs to.
  change({...form.data,card_type:"camera"});
  assert.equal(events.at(-1).detail.config.entry_id, "entry-a");
});

test("the editor offers an outdoor unit without a camera as its own card type in every language", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const labels = {en: "Outdoor entrance without camera (audio only)", de: "Außenstelle ohne Kamera (nur Ton)",
    fr: "Platine de rue sans caméra (audio seul)", it: "Posto esterno senza telecamera (solo audio)",
    es: "Placa exterior sin cámara (solo audio)"};
  for (const [language, label] of Object.entries(labels)) {
    const {form} = createEditor(module, {}, language);
    const options = form.schema.find(f => f.name === "card_type").selector.select.options;
    assert.equal(options.find(o => o.value === "audio_unit")?.label, label);
  }
  // Its picker lists the station's outdoor units, like the outdoor unit type.
  const {editor, form, change, events} = createEditor(module, {entity: "camera.a"});
  const h = threeCameraHass();
  Object.assign(h.devices.a, {identifiers: [["bticino_c300x", "c300x-a"]], name: "Station a"});
  for (const [name, unit] of [["front", "20"], ["side", "21"]]) {
    const id = "camera." + name;
    h.devices[name] = {config_entry_id: "entry-a", via_device_id: "a", name: name === "front" ? "Front" : "Side",
      identifiers: [["bticino_c300x", "c300x-a:unit:" + unit]]};
    h.entities[id] = {entity_id: id, platform: "bticino_c300x", translation_key: "unit_camera", device_id: name,
      config_entry_id: "entry-a", unique_id: "c300x-a_unit_" + unit + "_camera"};
    h.states[id] = {state: "idle", attributes: {unit_id: unit}};
  }
  editor.hass = h;
  change({...form.data, show_door_unlock: false, ringback_tone: false, card_type: "outdoor_unit"});
  change({...form.data, device_id: "front"});
  change({...form.data, show_media_history: false});
  assert.equal(events.at(-1).detail.config.show_media_history, false);
  // Switching the type drops what does not apply, as for the other types.
  change({...form.data, card_type: "audio_unit"});
  assert.deepEqual(events.at(-1).detail.config, {type: undefined, card_type: "audio_unit", entry_id: "entry-a"});
  const names = () => form.schema.map(f => f.name);
  assert.deepEqual(names(), ["card_type", "device_id", "show_door_unlock"], "no picture options, no mode");
  assert.deepEqual(form.schema[1].selector.select.options.map(o => [o.value, o.label]),
    [["front", "Front / Station a"], ["side", "Side / Station a"]]);
  change({...form.data, device_id: "side"});
  assert.deepEqual(events.at(-1).detail.config, {type: undefined, card_type: "audio_unit", entry_id: "entry-a",
    device_id: "side", entity: "camera.side"});
  change({...form.data, show_door_unlock: false});
  assert.equal(events.at(-1).detail.config.show_door_unlock, false);
  change({...form.data, card_type: "station"});
  assert.deepEqual(events.at(-1).detail.config, {type: undefined, card_type: "station", entry_id: "entry-a", mode: "auto"});
});

test("unit camera editor offers its named station light, not arbitrary or foreign buttons", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const {editor, form} = createEditor(module, {entity: "camera.side"});
  const h = threeCameraHass();
  h.devices.side = {via_device_id: "a", config_entry_id: "entry-a"};
  h.entities["camera.side"] = {platform: "bticino_c300x", translation_key: "unit_camera", device_id: "side"};
  h.states["camera.side"] = {state: "idle", attributes: {unit_id: "21"}};
  delete h.entities["button.a_stair_light"];
  h.entities["button.yard"] = {platform: "bticino_c300x", device_id: "a"};
  h.states["button.yard"] = {attributes: {activation_type: "stair_light", activation_id: "light-2", friendly_name: "Courtyard"}};
  editor.hass = h;
  const options = () => form.schema.find(f => f.name === "stair_light_entity")?.selector.select.options;
  assert.deepEqual(options(), [{value: "button.yard", label: "Courtyard"}]);
  h.states["button.yard"].attributes.friendly_name = "Terrace";
  editor.hass = h;
  assert.equal(options()[0].label, "Terrace");
  editor.setConfig({entity: "camera.side", stair_light_entity: "button.yard"});
  delete h.states["button.yard"];
  editor.hass = h;
  assert.deepEqual(options(), []);
});

test("entrance picker waits for a station choice and then only lists its own units", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const {editor, form, change, events} = createEditor(module, {});
  const h = threeCameraHass();
  h.devices.front = {via_device_id: "a", config_entry_id: "entry-a"};
  h.devices.side = {...h.devices.front};
  h.states["camera.a"].attributes.default_unit = "20";
  h.entities["camera.front"] = {platform: "bticino_c300x", translation_key: "unit_camera", device_id: "front"};
  h.states["camera.front"] = {attributes: {unit_id: "20", friendly_name: "Front"}};
  h.entities["camera.side"] = {platform: "bticino_c300x", translation_key: "unit_camera", device_id: "side"};
  h.states["camera.side"] = {attributes: {unit_id: "21", friendly_name: "Side"}};
  h.devices.foreign = {via_device_id: "b", config_entry_id: "entry-b"};
  h.entities["camera.foreign"] = {...h.entities["camera.side"], device_id: "foreign"};
  h.states["camera.foreign"] = {attributes: {unit_id: "21", friendly_name: "Not ours"}};
  editor.hass = h;
  assert.equal(form.schema.some(f => f.name === "unit_id"), false);
  change({...form.data, entity: "camera.a"});
  const options = () => form.schema.find(f => f.name === "unit_id")?.selector.select.options;
  assert.deepEqual(options(), [{value: "20", label: "Front"}, {value: "21", label: "Side"}]);
  h.entities["camera.duplicate"] = {...h.entities["camera.side"]};
  h.states["camera.duplicate"] = {...h.states["camera.side"]};
  editor.hass = h;
  assert.deepEqual(options(), [{value: "20", label: "Front"}], "only the unambiguous entrance can be selected");
  delete h.entities["camera.duplicate"];
  editor.hass = h;
  change({...form.data, unit_id: "21"});
  const pinned = events.at(-1).detail.config;
  assert.equal(pinned.entity, "camera.a");
  assert.equal(pinned.entry_id, "entry-a");
  editor.setConfig(pinned);
  assert.equal(form.schema.some(f => f.name === "ringback_tone"), false);
  assert.equal(form.schema.some(f => f.name === "entity"), false);
  change({...form.data, card_type: "station"});
  assert.equal(events.at(-1).detail.config.unit_id, undefined);
});

test("entry-only editor displays B and preserves inference on unrelated edits", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { editor, form, events, change } = createEditor(module, { entry_id: "entry-b" });
  editor.hass = threeCameraHass();
  assert.equal(form.data.entity, "camera.b");
  for (const update of [{ name: "Back door" }, { show_door_unlock: false }, { mode: "doorbell_call" }]) {
    change({ ...form.data, ...update });
    const saved = events.at(-1).detail.config;
    assert.equal(saved.entry_id, "entry-b");
    assert.equal("entity" in saved, false);
    editor.setConfig(saved);
    assert.equal(form.data.entity, "camera.b");
  }
});

test("choosing A or C updates the owner and routes actions only to that camera", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  for (const selected of ["a", "c"]) {
    const { editor, form, events, change } = createEditor(module, { entry_id: "entry-b" });
    const hass = threeCameraHass();
    editor.hass = hass;
    change({ ...form.data, entity: `camera.${selected}` });
    const saved = events.at(-1).detail.config;
    assert.equal(saved.entity, `camera.${selected}`);
    assert.equal(saved.entry_id, `entry-${selected}`);
    assert.equal(c300xResolveEntity(hass, saved, "camera", C300X_CAMERA_KEY), saved.entity);
    assert.equal(c300xEntryId(hass, saved, saved.entity), saved.entry_id);
    for (const key of ["door_unlock", "stair_light"]) {
      assert.equal(c300xDeviceActionEntity(hass, saved, key), `button.${selected}_${key}`);
    }
    // Another form edit before HA calls setConfig must not restore entry B.
    change({ ...form.data, name: "Selected camera" });
    assert.equal(events.at(-1).detail.config.entry_id, `entry-${selected}`);
    assert.equal(events.at(-1).detail.config.entity, `camera.${selected}`);
  }
});

test("registry arrival resolves the displayed camera without changing saved config", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { editor, form, events, change } = createEditor(module, { entry_id: "entry-b" });
  assert.equal(form.data.entity, "");
  assert.equal(events.length, 0);
  editor.hass = threeCameraHass();
  assert.equal(form.data.entity, "camera.b");
  assert.equal(events.length, 0);
  change({ ...form.data, show_stair_light: false });
  assert.equal(events.at(-1).detail.config.entity, undefined);
  assert.equal(events.at(-1).detail.config.entry_id, "entry-b");
});

test("changing an explicitly configured camera also replaces its old entry owner", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { editor, form, events, change } = createEditor(module, { entity: "camera.b", entry_id: "entry-b" });
  editor.hass = threeCameraHass();
  change({ ...form.data, entity: "camera.c" });
  assert.equal(events.at(-1).detail.config.entry_id, "entry-c");
  change({ ...form.data, entity: "camera.b" });
  assert.equal(events.at(-1).detail.config.entry_id, "entry-b");
});

// A shadow root that, like the browser, builds a new ha-form for every innerHTML.
function createRebuildingEditor(module, config = {}) {
  const forms = [];
  const editor = new module.C300XDoorbellCallCardEditor();
  editor.attachShadow = () => (editor.shadowRoot = {
    set innerHTML(_html) {
      const listeners = new Map();
      forms.push({ listeners, addEventListener: (name, handler) => listeners.set(name, handler) });
    },
    querySelector: () => forms.at(-1),
  });
  editor.dispatchEvent = (event) => {
    // hui-element-editor answers every config-changed with setConfig.
    if (event.type === "config-changed") editor.setConfig(event.detail.config);
  };
  editor.hass = { language: "en", states: {} };
  editor.setConfig(config);
  const change = (value) => forms.at(-1).listeners.get("value-changed")({ detail: { value } });
  return { editor, forms, change };
}

test("editing keeps the one ha-form and changes its schema in place", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { editor, forms, change } = createRebuildingEditor(module);
  const form = forms[0];
  for (const name of ["F", "Fr", "Fro", "Front"]) {
    change({ ...form.data, name });
  }
  change({ ...form.data, show_door_unlock: false });
  assert.equal(forms.length, 1, "ha-form was built again");
  assert.equal(form.data.name, "Front");
  assert.equal(form.data.show_door_unlock, false);
  assert.ok(form.schema.some((field) => field.name === "ringback_tone"));

  change({ ...form.data, mode: "doorbell_call" });
  assert.equal(forms.length, 1);
  assert.equal(form.schema.some((field) => field.name === "ringback_tone"), false);

  const english = form.schema[0].selector.select.options[0].label;
  editor.hass = { language: "de", states: {} };
  assert.equal(forms.length, 1);
  assert.notEqual(form.schema[0].selector.select.options[0].label, english);
  const hass = { language: "de", states: {} };
  const schema = form.schema;
  editor.hass = hass;
  assert.equal(form.hass, hass);
  assert.equal(form.schema, schema, "an unchanged language rebuilt the schema");
});

test("editor takes quick replies as a list of sentences and saves none as no option", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { editor, form, events, change } = createEditor(module);
  assert.deepEqual(form.schema.find((field) => field.name === "quick_replies").selector, { text: { multiple: true } });
  assert.equal(form.data.quick_replies, undefined);
  change({ ...form.data, quick_replies: ["Please wait."] });
  assert.deepEqual(events.at(-1).detail.config.quick_replies, ["Please wait."]);
  // A row just added, or emptied to type it again, stays in the form.
  change({ ...form.data, quick_replies: ["Please wait.", ""] });
  editor.setConfig(editor._config); // The dashboard hands the change back.
  assert.deepEqual(form.data.quick_replies, ["Please wait.", ""]);
  change({ ...form.data, quick_replies: ["", "Later."] });
  editor.setConfig(editor._config); // The dashboard hands the change back.
  assert.deepEqual(form.data.quick_replies, ["", "Later."]);
  change({ ...editor._config, name: "Front door" });
  assert.deepEqual(editor._config.quick_replies, ["", "Later."]);
  change({ ...editor._config, quick_replies: [] });
  assert.equal("quick_replies" in editor._config, false);
  for (const language of ["en", "de", "fr", "it", "es"]) {
    const { C300X_TRANSLATIONS } = await import("../../custom_components/bticino_c300x/frontend/c300x-translations.js");
    for (const key of ["quick_replies", "reply_sending", "reply_sent", "reply_call_ended"]) {
      assert.ok(C300X_TRANSLATIONS[language][key], `${language}.${key}`);
      if (language !== "en") assert.notEqual(C300X_TRANSLATIONS[language][key], C300X_TRANSLATIONS.en[key]);
    }
  }
});

test("the equipment cards have no quick replies", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  const { form } = createEditor(module, { card_type: "outdoor_unit" });
  assert.equal(form.schema.some((field) => field.name === "quick_replies"), false);
});

test("the station event history is off by default and only an opt-in is saved", async () => {
  installCustomElementStubs();
  const module = await importEditorModule();
  for (const mode of ["auto", "doorbell_call", "home_call"]) {
    const { editor, form, events, change } = createEditor(module, { mode });
    assert.equal(form.data.show_event_history, false);
    assert.deepEqual(form.schema.find((field) => field.name === "show_event_history").selector, { boolean: {} });
    change({ ...form.data, show_event_history: true });
    assert.equal(events.at(-1).detail.config.show_event_history, true);
    editor.setConfig(editor._config);
    assert.equal(form.data.show_event_history, true);
    change({ ...form.data, name: "Front door" });
    assert.equal(editor._config.show_event_history, true);
    change({ ...form.data, show_event_history: false });
    assert.equal("show_event_history" in events.at(-1).detail.config, false);
  }
  // The outdoor unit and equipment editors have no station history.
  for (const card_type of ["outdoor_unit", "audio_unit", "camera", "intercom", "actuator"]) {
    const { form } = createEditor(module, { card_type });
    assert.equal(form.schema.some((field) => field.name === "show_event_history"), false, card_type);
  }
  const { C300X_TRANSLATIONS } = await import("../../custom_components/bticino_c300x/frontend/c300x-translations.js");
  for (const language of ["en", "de", "fr", "it", "es"]) {
    for (const key of ["show_event_history", "event_history"]) {
      assert.ok(C300X_TRANSLATIONS[language][key], `${language}.${key}`);
      if (language !== "en") assert.notEqual(C300X_TRANSLATIONS[language][key], C300X_TRANSLATIONS.en[key]);
    }
  }
  assert.equal(C300X_TRANSLATIONS.de.show_event_history, "Ereignisverlauf der Station anzeigen");
});
