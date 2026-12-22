import assert from "node:assert/strict";
import test from "node:test";

import {
  C100X_DOCUMENTATION_URL,
  C300X_CAMERA_KEY,
  C300X_DEFAULT_CONFIG,
  C300X_DOCUMENTATION_URL,
  C300X_MEDIA_READINESS_KEY,
  C300X_PLATFORM,
  c300xActionChoices,
  c300xDeviceActionEntity,
  c300xDeviceModel,
  c300xDocumentationUrl,
  c300xDocumentationUrlOfPage,
  c300xEntryId,
  c300xFirstEntity,
  c300xRelatedEntity,
  c300xResolveEntity,
} from "../../custom_components/bticino_c300x/frontend/c300x-entity-resolver.js";

// A select of the same device, to cover a domain other than sensor and button.
const FORWARDING_KEY = "smartphone_forwarding_mode";
// The 2.x entity ids: a name, never a role.
const OLD_CAMERA_OBJECT_ID = "bticino_c300x_doorbell_camera";
const OLD_READINESS_OBJECT_ID = "bticino_c300x_media_readiness";

test("two stations behind one router cannot select or press each other's controls", () => {
  const h = displayHass({config_entry_id: "front-entry", via_device_id: "router"});
  h.devices.other.via_device_id = "router";
  h.devices.router = {config_entry_id: "network"};
  const config = {entity: "camera.front_doorbell_camera"};
  const register = (id, device_id, translation_key, attrs = {}) => {
    h.entities[id] = {platform: C300X_PLATFORM, device_id, translation_key};
    h.states[id] = {attributes: attrs};
  };
  for (const device of ["front", "other", "front-unit", "router"]) {
    register("button.lock_" + device, device, undefined, {activation_id: "1", activation_type: "lock"});
    register("sensor.readiness_" + device, device, C300X_MEDIA_READINESS_KEY);
  }
  assert.deepEqual(c300xActionChoices(h, config, "stair_light"), ["button.front_stair_light"]);
  assert.deepEqual(c300xActionChoices(h, config, "door_unlock"), ["button.front_door", "button.lock_front"]);
  assert.equal(c300xDeviceActionEntity(h, config, "stair_light"), "button.front_stair_light");
  assert.equal(c300xDeviceActionEntity(h, config, "door_unlock"), "button.front_door");
  for (const device of ["other", "router", "front-unit", "front"]) {
    const resolve = key => c300xDeviceActionEntity(h, {...config, door_unlock_entity: "button.lock_" + device}, key);
    assert.equal(resolve("door_unlock"), device === "front" ? "button.lock_front" : "");
    assert.equal(c300xRelatedEntity(h, {...config, media_readiness_entity: "sensor.readiness_" + device},
      "sensor", C300X_MEDIA_READINESS_KEY, "media_readiness_entity"), device === "front" ? "sensor.readiness_front" : undefined);
  }
  assert.equal(c300xDeviceActionEntity(h, {...config, stair_light_entity: "button.other_stair_light"}, "stair_light"), "");
  assert.equal(c300xDeviceActionEntity(h, {...config, door_unlock_entity: "button.other_door"}, "door_unlock"), "");
  delete h.entities[config.entity].device_id;
  h.entities[config.entity].config_entry_id = "front-entry";
  assert.equal(c300xDeviceActionEntity(h, config, "stair_light"), "", "an entry ID alone cannot authorize a button");
});

test("an explicit entity owner takes precedence over a shared device owner", () => {
  const h = displayHass({config_entry_id: "network", via_device_id: "router"});
  const config = {entity: "camera.front_doorbell_camera", entry_id: "front-entry"};
  for (const id of [config.entity, "button.front_stair_light", "button.front_door"]) h.entities[id].config_entry_id = "front-entry";
  assert.equal(c300xEntryId(h, config, config.entity), "front-entry");
  assert.equal(c300xDeviceActionEntity(h, config, "stair_light"), "button.front_stair_light");
  h.entities["button.front_stair_light"].config_entry_id = "other-entry";
  h.entities["button.front_door"].config_entry_id = "other-entry";
  assert.equal(c300xDeviceActionEntity(h, {...config, stair_light_entity: "button.front_stair_light"}, "stair_light"), "");
  assert.equal(c300xDeviceActionEntity(h, config, "door_unlock"), "");
});

test("configured readiness sensor cannot reference another station or a different domain", () => {
  const h = displayHass({config_entry_id: "front-entry"});
  for (const device of ["front", "other"]) {
    h.entities["sensor.readiness_" + device] = {device_id: device, platform: C300X_PLATFORM, translation_key: C300X_MEDIA_READINESS_KEY};
    h.states["sensor.readiness_" + device] = {state: "unknown"};
  }
  const resolve = target => c300xRelatedEntity(h, {entity: "camera.front_doorbell_camera", media_readiness_entity: target},
    "sensor", C300X_MEDIA_READINESS_KEY, "media_readiness_entity");
  assert.equal(resolve("sensor.readiness_other"), undefined);
  assert.equal(resolve("button.front_door"), undefined);
  assert.equal(resolve("sensor.readiness_front"), "sensor.readiness_front");
  delete h.states["sensor.readiness_front"];
  assert.equal(resolve("sensor.readiness_front"), undefined);
});

test("explicit named actions validate station, domain and hardware role on each dispatch", () => {
  const h = displayHass({ config_entry_id: "front-entry" });
  const config = {entity: "camera.front_doorbell_camera", stair_light_entity: "button.yard", door_unlock_entity: "button.gate"};
  for (const [id, type] of [["button.yard", "stair_light"], ["button.gate", "lock"]]) {
    h.entities[id] = {device_id: "front", platform: C300X_PLATFORM};
    h.states[id] = {attributes: {activation_id: id, activation_type: type}};
  }
  assert.equal(c300xDeviceActionEntity(h, config, "stair_light"), "button.yard");
  assert.equal(c300xDeviceActionEntity(h, config, "door_unlock"), "button.gate");
  for (const id of ["button.yard", "button.missing", "button.other_door", "camera.front_doorbell_camera"]) {
    assert.equal(c300xDeviceActionEntity(h, {...config, door_unlock_entity: id}, "door_unlock"), "");
  }
  h.states[config.entity].attributes.door_entity_id = "button.front_stair_light";
  assert.equal(c300xDeviceActionEntity(h, {entity: config.entity}, "door_unlock"), "");
});

test("only exact same-station accessory buttons remain explicit choices after reassignment", () => {
  const h = displayHass({config_entry_id: "front-entry", identifiers: [[C300X_PLATFORM, "front-id"]]});
  h.devices.other.identifiers = [[C300X_PLATFORM, "other-id"]];
  const config = {entity: "camera.front_doorbell_camera"};
  const add = (id, kind, station, owner, identifier, attrs = {}) => {
    h.devices[id] = {via_device_id: station, config_entry_id: owner, identifiers: [[C300X_PLATFORM, identifier]]};
    h.entities["button." + id] = {platform: C300X_PLATFORM, device_id: id};
    h.states["button." + id] = {state: "unknown", attributes: {
      activation_id: id, activation_type: kind, source: "station", address: "21#2", unit: null, ...attrs,
    }};
  };
  for (const [key, kind] of [["door_unlock", "lock"], ["stair_light", "stair_light"]]) {
    const id = "button." + kind;
    const identity = "front-id:accessory:" + kind + ":21#2";
    add(kind, kind, "front", "front-entry", identity);
    add("foreign_" + kind, kind, "other", "other-entry", "other-id:accessory:" + kind + ":21#2");
    add("cross_entry_" + kind, kind, "front", "other-entry", identity);
    add("wrong_device_owner_" + kind, kind, "front", "other-entry", identity);
    h.entities["button.wrong_device_owner_" + kind].config_entry_id = "front-entry";
    add("other_station_id_" + kind, kind, "front", "front-entry", "other-id:accessory:" + kind + ":21#2");
    add("other_kind_" + kind, kind, "front", "front-entry", "front-id:accessory:actuator:21#2");
    add("wrong_role_" + kind, kind, "front", "front-entry", identity);
    h.entities["button.wrong_role_" + kind].translation_key = "reboot";
    add("other_address_" + kind, kind, "front", "front-entry", "front-id:accessory:" + kind + ":21");
    add("unit_" + kind, kind, "front", "front-entry", "front-id:unit:21_2");
    add("manual_" + kind, kind, "front", "front-entry", identity, {source: "config"});
    add("unit_bound_" + kind, kind, "front", "front-entry", identity, {unit: "21_2"});
    const standard = key === "door_unlock" ? "button.front_door" : "button.front_stair_light";
    assert.deepEqual(c300xActionChoices(h, config, key), [standard, id].sort());
    assert.equal(c300xDeviceActionEntity(h, config, key), standard);
    for (const name of Object.keys(h.entities).filter(name => name.endsWith("_" + kind))) {
      if (name === standard) continue;
      assert.equal(c300xDeviceActionEntity(h, {...config, [key + "_entity"]: name}, key), "");
    }
    assert.equal(c300xDeviceActionEntity(h, {...config, [key + "_entity"]: id}, key), id);
    h.entities[id].config_entry_id = "another-entry";
    assert.equal(c300xDeviceActionEntity(h, {...config, [key + "_entity"]: id}, key), "");
    delete h.entities[id].config_entry_id;
    delete h.devices[kind].identifiers;
    assert.equal(c300xDeviceActionEntity(h, {...config, [key + "_entity"]: id}, key), "");
    h.devices[kind].identifiers = [[C300X_PLATFORM, identity]];
  }
  const attrs = h.states[config.entity].attributes;
  attrs.call_id = "0badc0de-7";
  assert.equal(c300xDeviceActionEntity(h, {...config, door_unlock_entity: "button.lock"}, "door_unlock"), "");
  attrs.door_entity_id = "button.lock";
  assert.equal(c300xDeviceActionEntity(h, config, "door_unlock"), "");
  assert.equal(c300xDeviceActionEntity(h, {...config, door_unlock_entity: "button.lock"}, "door_unlock"), "");
  h.entities["button.lock"].translation_key = "door";
  delete h.states["button.lock"].attributes.activation_id;
  assert.equal(c300xDeviceActionEntity(h, config, "door_unlock"), "");
});

function hass({
  states = {},
  entities = {},
  devices = {},
} = {}) {
  return { states, entities, devices };
}

function registryEntry({
  configEntryId = "entry-1",
  platform = C300X_PLATFORM,
  translationKey = "doorbell_camera",
  uniqueId = "device_doorbell_camera",
} = {}) {
  return {
    config_entry_id: configEntryId,
    platform,
    translation_key: translationKey,
    unique_id: uniqueId,
  };
}

test("default config stays minimal and auto mode based", () => {
  assert.deepEqual(C300X_DEFAULT_CONFIG, {
    mode: "auto",
    ringback_tone: true,
    ringback_volume: 12,
  });
});

test("physical actions stay on the selected station and open the door the camera names", () => {
  const state = hass({
    entities: {
      "camera.front": {...registryEntry({ configEntryId: "entry-2" }), device_id: "station"},
      "button.bticino_c300x_stair_light": registryEntry({ configEntryId: "entry-2", translationKey: "reboot" }),
      "button.wrong_door": registryEntry({ translationKey: "door" }),
      "button.front_door": {...registryEntry({ configEntryId: "entry-2", translationKey: "door" }), device_id: "unit"},
      "button.front_light": {...registryEntry({ configEntryId: "entry-2", translationKey: "stair_light" }), device_id: "station"},
    },
    states: {
      "camera.front": { attributes: { door_entity_id: "button.front_door" } },
      "button.bticino_c300x_stair_light": {},
      "button.wrong_door": {},
      "button.front_door": {},
      "button.front_light": {},
    },
  });
  state.devices.unit = {via_device_id: "station", config_entry_id: "entry-2"};
  const config = { entity: "camera.front" };
  assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "button.front_door");
  assert.equal(c300xDeviceActionEntity(state, config, "stair_light"), "button.front_light");
  assert.equal(c300xDeviceActionEntity(state, { ...config, entry_id: "entry-1" }, "door_unlock"), "");
  assert.equal(c300xDeviceActionEntity(state, { entity: "camera.missing" }, "door_unlock"), "");
  assert.equal(c300xDeviceActionEntity(state, config, "reboot"), "");
  // A door of another station is never opened, whatever the camera says.
  state.states["camera.front"].attributes.door_entity_id = "button.wrong_door";
  assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "");
  state.states["camera.front"].attributes.door_entity_id = "button.front_door";
  delete state.states["button.front_door"];
  assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "");
  delete state.entities["camera.front"];
  assert.equal(c300xDeviceActionEntity(state, config, "stair_light"), "");
});

test("physical actions find station buttons and other units' doors through the outdoor unit devices", () => {
  const state = hass({
    entities: {
      "camera.front": { platform: C300X_PLATFORM, device_id: "station", translation_key: "doorbell_camera" },
      "button.other": { platform: C300X_PLATFORM, device_id: "other", translation_key: "door" },
      "button.gate": { platform: C300X_PLATFORM, device_id: "unit21", translation_key: "door" },
      "button.light": { platform: C300X_PLATFORM, device_id: "station", translation_key: "stair_light" },
    },
    states: {
      "camera.front": { attributes: { door_entity_id: "button.gate" } },
      "button.other": {},
      "button.gate": {},
      "button.light": {},
    },
    devices: {
      station: { config_entries: ["entry-1"] },
      unit21: { config_entries: ["entry-1"], via_device_id: "station" },
      other: { config_entries: ["entry-2"] },
    },
  });
  const config = { entity: "camera.front" };
  assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "button.gate");
  assert.equal(c300xDeviceActionEntity(state, config, "stair_light"), "button.light");
  assert.equal(c300xDeviceActionEntity(state, { ...config, entry_id: "entry-1" }, "door_unlock"), "button.gate");
  assert.equal(c300xDeviceActionEntity(state, { ...config, entry_id: "entry-2" }, "door_unlock"), "");
  state.entities["button.gate"].device_id = "station";
  assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "", "the indoor device is not an outdoor door");
  state.states["camera.front"].attributes.door_entity_id = "button.other";
  assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "");
  delete state.entities["button.light"].device_id;
  assert.equal(c300xDeviceActionEntity(state, config, "stair_light"), "");
});

test("the camera comes from the registry role only, never from an entity id", () => {
  const state = hass({
    states: {
      [`camera.${OLD_CAMERA_OBJECT_ID}`]: {},
      [`camera.${OLD_CAMERA_OBJECT_ID}_entry2`]: {},
      "camera.unit": {},
    },
    entities: {
      // A registry entry without the camera role, under the 2.x name.
      [`camera.${OLD_CAMERA_OBJECT_ID}_entry2`]: { platform: C300X_PLATFORM, device_id: "station" },
    },
  });
  assert.equal(c300xFirstEntity(state, "camera", C300X_CAMERA_KEY), undefined);
  assert.equal(c300xResolveEntity(state, {}, "camera", C300X_CAMERA_KEY), "");
  state.entities["camera.unit"] = { platform: C300X_PLATFORM, device_id: "station", translation_key: "doorbell_camera" };
  assert.equal(c300xResolveEntity(state, {}, "camera", C300X_CAMERA_KEY), "camera.unit");
});

test("a bare card never chooses between registered station cameras", () => {
  const front = ["camera.front", registryEntry({configEntryId: "front"})];
  const rear = ["camera.rear", registryEntry({configEntryId: "rear"})];
  for (const entities of [Object.fromEntries([front, rear]), Object.fromEntries([rear, front])]) {
    const state = hass({ entities, states: {"camera.front": {state: "idle"}} });
    for (const rearState of [{state: "idle"}, {state: "unavailable"}, undefined]) {
      state.states["camera.rear"] = rearState;
      assert.equal(c300xResolveEntity(state, {}, "camera", C300X_CAMERA_KEY), "");
      assert.equal(c300xResolveEntity(state, {entry_id: "front"}, "camera", C300X_CAMERA_KEY), "camera.front");
      assert.equal(c300xResolveEntity(state, {entity: "camera.rear"}, "camera", C300X_CAMERA_KEY), "camera.rear");
    }
  }
});

test("first entity prefers registry matches for the requested config entry", () => {
  const state = hass({
    states: {
      [`camera.${OLD_CAMERA_OBJECT_ID}`]: {},
      "camera.custom_door": {},
      [`sensor.${OLD_READINESS_OBJECT_ID}`]: {},
    },
    entities: {
      [`camera.${OLD_CAMERA_OBJECT_ID}`]: registryEntry({ configEntryId: "entry-1" }),
      "camera.custom_door": registryEntry({
        configEntryId: "entry-2",
        translationKey: "doorbell_camera",
        uniqueId: "custom_doorbell_camera",
      }),
      [`sensor.${OLD_READINESS_OBJECT_ID}`]: registryEntry({
        configEntryId: "entry-1",
        translationKey: "media_readiness",
        uniqueId: "device_media_readiness",
      }),
    },
  });

  assert.equal(
    c300xFirstEntity(state, "camera", C300X_CAMERA_KEY, "entry-2"),
    "camera.custom_door",
  );
  assert.equal(
    c300xFirstEntity(state, "camera", C300X_CAMERA_KEY, "missing-entry"),
    undefined,
  );
});

test("missing camera state does not resolve an ambiguous registry even within an entry", () => {
  const state = hass({
    states: {
      [`camera.${OLD_CAMERA_OBJECT_ID}_visible`]: {},
    },
    entities: {
      "camera.hidden": registryEntry({
        configEntryId: "entry-1",
        translationKey: "doorbell_camera",
      }),
      [`camera.${OLD_CAMERA_OBJECT_ID}_visible`]: registryEntry({
        configEntryId: "entry-1",
        translationKey: "doorbell_camera",
      }),
    },
  });

  assert.equal(c300xFirstEntity(state, "camera", C300X_CAMERA_KEY, "entry-1"), undefined);
  delete state.entities["camera.hidden"];
  assert.equal(
    c300xFirstEntity(state, "camera", C300X_CAMERA_KEY, "entry-1"),
    `camera.${OLD_CAMERA_OBJECT_ID}_visible`,
  );
});

test("configured camera never falls back to another camera when missing", () => {
  const state = hass({
    states: {
      "camera.configured": {},
      "camera.fallback": {},
    },
    entities: {
      "camera.fallback": registryEntry({ configEntryId: "entry-1" }),
    },
  });

  assert.equal(
    c300xResolveEntity(
      state,
      { entity: "camera.configured", entry_id: "entry-1" },
      "camera",
      C300X_CAMERA_KEY,
    ),
    "",
  );
  assert.equal(
    c300xResolveEntity(
      state,
      { entity: "camera.missing", entry_id: "entry-1" },
      "camera",
      C300X_CAMERA_KEY,
    ),
    "",
  );
});

test("related media readiness follows the selected camera config entry", () => {
  const state = hass({
    states: {
      [`camera.${OLD_CAMERA_OBJECT_ID}`]: {},
      "sensor.readiness_one": {},
      "sensor.readiness_two": {},
    },
    entities: {
      [`camera.${OLD_CAMERA_OBJECT_ID}`]: registryEntry({ configEntryId: "entry-2" }),
      "sensor.readiness_one": registryEntry({
        configEntryId: "entry-1",
        translationKey: "media_readiness",
        uniqueId: "one_media_readiness",
      }),
      "sensor.readiness_two": registryEntry({
        configEntryId: "entry-2",
        translationKey: "media_readiness",
        uniqueId: "two_media_readiness",
      }),
    },
  });

  assert.equal(
    c300xEntryId(state, {}, `camera.${OLD_CAMERA_OBJECT_ID}`),
    "entry-2",
  );
  assert.equal(
    c300xRelatedEntity(
      state,
      { entity: `camera.${OLD_CAMERA_OBJECT_ID}` },
      "sensor",
      C300X_MEDIA_READINESS_KEY,
      "media_readiness_entity",
    ),
    "sensor.readiness_two",
  );
});

test("configured related entity wins when it exists", () => {
  const state = displayHass({ config_entry_id: "front-entry" });
  state.entities["sensor.manual_readiness"] = { ...state.entities["sensor.front_media_readiness"] };
  state.states["sensor.manual_readiness"] = {};

  assert.equal(
    c300xRelatedEntity(
      state,
      { entity: "camera.front_doorbell_camera", media_readiness_entity: "sensor.manual_readiness" },
      "sensor",
      C300X_MEDIA_READINESS_KEY,
      "media_readiness_entity",
    ),
    "sensor.manual_readiness",
  );
});

function displayHass(device) {
  const entities = {};
  const states = {};
  const devices = { front: device, other: { config_entry_id: "other-entry" } };
  for (const id of ["other", "front"]) {
    devices[`${id}-unit`] = {...devices[id], via_device_id: id};
    for (const [domain, key] of [
      ["camera", "doorbell_camera"], ["sensor", "media_readiness"],
      ["select", "smartphone_forwarding_mode"], ["button", "door"], ["button", "stair_light"],
    ]) {
      const entityId = `${domain}.${id}_${key}`;
      entities[entityId] = { platform: C300X_PLATFORM, device_id: key === "door" ? `${id}-unit` : id, translation_key: key };
      states[entityId] = { attributes: domain === "camera" ? { door_entity_id: `button.${id}_door` } : {} };
    }
  }
  return hass({ entities, states, devices });
}

for (const [name, device] of [
  ["current", { config_entry_id: "front-entry" }],
  ["legacy", { config_entries: ["front-entry"] }],
  ["current with obsolete legacy owners", { config_entry_id: "front-entry", config_entries: ["other-entry"] }],
]) {
  test(`display registry resolves renamed camera, sensors, controls and service owner (${name})`, () => {
    const state = displayHass(device);
    const config = { entity: "camera.front_doorbell_camera", entry_id: "front-entry" };
    assert.equal(c300xFirstEntity(state, "camera", C300X_CAMERA_KEY, "front-entry"), config.entity);
    assert.equal(c300xEntryId(state, config, config.entity), "front-entry");
    assert.equal(c300xRelatedEntity(state, config, "sensor", C300X_MEDIA_READINESS_KEY), "sensor.front_media_readiness");
    assert.equal(c300xRelatedEntity(state, config, "select", FORWARDING_KEY), "select.front_smartphone_forwarding_mode");
    assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "button.front_door");
    assert.equal(c300xDeviceActionEntity(state, config, "stair_light"), "button.front_stair_light");

    const wrong = { ...config, entry_id: "other-entry" };
    assert.equal(c300xEntryId(state, wrong, config.entity), "");
    assert.equal(c300xRelatedEntity(state, wrong, "sensor", C300X_MEDIA_READINESS_KEY), undefined);
    assert.equal(c300xDeviceActionEntity(state, wrong, "door_unlock"), "");
  });
}

test("same-device lookups do not need an owner but service routing requires an unambiguous owner", () => {
  for (const device of [undefined, {}, { config_entries: [] }, { config_entries: ["front-entry", "other-entry"] }]) {
    const state = displayHass(device);
    const config = { entity: "camera.front_doorbell_camera" };
    assert.equal(c300xEntryId(state, config, config.entity), "");
    assert.equal(c300xRelatedEntity(state, config, "select", FORWARDING_KEY), "select.front_smartphone_forwarding_mode");
    assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "button.front_door");
    assert.equal(c300xDeviceActionEntity(state, { ...config, entry_id: "front-entry" }, "door_unlock"), "");
  }
});

test("missing related entities never resolve to another device, even with the same owner", () => {
  const state = displayHass({ config_entry_id: "front-entry" });
  state.devices.other.config_entry_id = "front-entry";
  const config = { entity: "camera.front_doorbell_camera" };
  delete state.states["sensor.front_media_readiness"];
  delete state.states["select.front_smartphone_forwarding_mode"];
  delete state.states["button.front_door"];
  assert.equal(c300xRelatedEntity(state, config, "sensor", C300X_MEDIA_READINESS_KEY), undefined);
  assert.equal(c300xRelatedEntity(state, config, "select", FORWARDING_KEY), undefined);
  assert.equal(c300xDeviceActionEntity(state, config, "door_unlock"), "");
  assert.equal(c300xResolveEntity(state, { entry_id: "missing" }, "camera", C300X_CAMERA_KEY), "");
  delete state.entities[config.entity];
  assert.equal(c300xRelatedEntity(state, config, "sensor", C300X_MEDIA_READINESS_KEY), undefined);
  assert.equal(c300xEntryId(state, config, config.entity), "");
});

test("a missing manual related entity and conflicting registry roles never trigger name guessing", () => {
  const state = displayHass({ config_entry_id: "front-entry" });
  const config = { entity: "camera.front_doorbell_camera", media_readiness_entity: "sensor.removed" };
  assert.equal(c300xRelatedEntity(state, config, "sensor", C300X_MEDIA_READINESS_KEY, "media_readiness_entity"), undefined);
  const misleading = `sensor.${OLD_READINESS_OBJECT_ID}`;
  state.entities[misleading] = { platform: C300X_PLATFORM, device_id: "front", translation_key: "other" };
  state.states[misleading] = {};
  delete state.states["sensor.front_media_readiness"];
  delete state.states["sensor.other_media_readiness"];
  assert.equal(c300xFirstEntity(state, "sensor", C300X_MEDIA_READINESS_KEY), undefined);
});

function stations(...models) {
  const entities = {}, devices = {};
  models.forEach((model, index) => {
    devices[`device-${index}`] = { model };
    entities[`camera.door_${index}`] = { platform: C300X_PLATFORM, device_id: `device-${index}` };
  });
  // A device of another integration never decides the page.
  devices.other = { model: "Classe 100X" };
  entities["camera.other"] = { platform: "other", device_id: "other" };
  return hass({ entities, devices });
}

test("the documentation link opens the page of the model set up", () => {
  assert.match(C100X_DOCUMENTATION_URL, /\/docs\/classe-100x\/2-use\.md#what-works$/);
  assert.match(C300X_DOCUMENTATION_URL, /\/docs\/classe-300x\/2-use\.md#doorbell-card$/);
  assert.equal(c300xDocumentationUrl(stations("Classe 100X")), C100X_DOCUMENTATION_URL);
  assert.equal(c300xDocumentationUrl(stations("Classe 100X", "Classe 100X")), C100X_DOCUMENTATION_URL);
  assert.equal(c300xDocumentationUrl(stations("Classe 300X")), C300X_DOCUMENTATION_URL);
  // Both models, or none: the Classe 300X page, which describes the card in full.
  assert.equal(c300xDocumentationUrl(stations("Classe 300X", "Classe 100X")), C300X_DOCUMENTATION_URL);
  assert.equal(c300xDocumentationUrl(stations()), C300X_DOCUMENTATION_URL);
  assert.equal(c300xDocumentationUrl(undefined), C300X_DOCUMENTATION_URL);
});

test("outdoor unit devices count as their station for the documentation link", () => {
  const state = stations("Classe 100X");
  state.devices.unit = { model: "Outdoor unit", via_device_id: "device-0" };
  state.entities["lock.door_unit"] = { platform: C300X_PLATFORM, device_id: "unit" };
  assert.equal(c300xDocumentationUrl(state), C100X_DOCUMENTATION_URL);
});

test("inventory accessories do not change a C100X-only installation's documentation link", () => {
  const h = stations("Classe 100X");
  h.devices["device-0"].via_device_id = "router";
  h.devices.router = {model: "Router"};
  h.devices.cam = {model: "TVCC (Bus 21#2)", via_device_id: "device-0"};
  h.entities["camera.yard"] = {platform: C300X_PLATFORM, device_id: "cam"};
  assert.equal(c300xDocumentationUrl(h), C100X_DOCUMENTATION_URL);
  assert.equal(c300xDeviceModel(h, "camera.yard"), "C100X");
});

test("an outdoor unit's entity has its station's model", () => {
  const state = stations("Classe 100X");
  state.devices["device-0"].via_device_id = "router";
  state.devices.router = {model: "Router"};
  state.devices.unit = { model: "Outdoor unit", via_device_id: "device-0" };
  state.entities["camera.unit"] = { platform: C300X_PLATFORM, device_id: "unit" };
  assert.equal(c300xDeviceModel(state, "camera.unit"), "C100X");
  assert.equal(c300xDeviceModel(state, "camera.door_0"), "C100X");
  assert.equal(c300xDocumentationUrl(state), C100X_DOCUMENTATION_URL);
  state.devices["device-0"].model = "Classe 300X";
  assert.equal(c300xDeviceModel(state, "camera.unit"), "C300X");
  assert.equal(c300xDeviceModel(state, "camera.unknown"), "C300X");
});

test("the card registration reads the stations of the Home Assistant page", (t) => {
  const previous = globalThis.document;
  t.after(() => {
    globalThis.document = previous;
  });
  globalThis.document = { querySelector: (selector) => (selector === "home-assistant" ? { hass: stations("Classe 100X") } : null) };
  assert.equal(c300xDocumentationUrlOfPage(), C100X_DOCUMENTATION_URL);
  globalThis.document = undefined;
  assert.equal(c300xDocumentationUrlOfPage(), C300X_DOCUMENTATION_URL);
});
