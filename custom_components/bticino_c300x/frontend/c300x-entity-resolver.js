export const C300X_CARD_TAG = "c300x-doorbell-call-card";
export const C300X_CARD_TYPE = `custom:${C300X_CARD_TAG}`;
export const C300X_PLATFORM = "bticino_c300x";
// Entities are found by their registry role (platform and translation key)
// and their device, never by an entity id.
export const C300X_CAMERA_KEY = "doorbell_camera";
export const C300X_MEDIA_READINESS_KEY = "media_readiness";
export const C300X_STOP_VIDEO_KEY = "stop_doorbell_video";
export const C300X_DOCUMENTATION_URL = "https://github.com/memphi2/ha-bticino-c300x/blob/main/docs/classe-300x/2-use.md#doorbell-card";
export const C100X_DOCUMENTATION_URL = "https://github.com/memphi2/ha-bticino-c300x/blob/main/docs/classe-100x/2-use.md#what-works";
export const C300X_DEFAULT_CONFIG = {
  mode: "auto",
  ringback_tone: true,
  ringback_volume: 12,
};

function c300xStateExists(hass, entityId) {
  return !hass?.states || !!hass.states[entityId];
}

function c300xRegistryEntryId(hass, registryEntry) {
  const device = hass?.devices?.[registryEntry?.device_id];
  // Current HA exposes a single owner; older display registries only list owners.
  return device?.config_entry_id || registryEntry?.config_entry_id
    || (device?.config_entries?.length === 1 ? device.config_entries[0] : "")
    || "";
}

// Outdoor unit devices hang below their station: compare the stations.
function c300xStationDevice(hass, deviceId) {
  return hass?.devices?.[deviceId]?.via_device_id || deviceId;
}

// A station target means the current call's unit; a unit device names that unit only.
export function c300xStationDeviceId(hass, entityId) {
  const deviceId = hass?.entities?.[entityId]?.device_id;
  return deviceId ? c300xStationDevice(hass, deviceId) : "";
}

function c300xSameDevice(hass, camera, candidate) {
  if (camera?.device_id) {
    return !!candidate?.device_id
      && c300xStationDevice(hass, candidate.device_id) === c300xStationDevice(hass, camera.device_id);
  }
  const entryId = c300xRegistryEntryId(hass, camera);
  return !!entryId && c300xRegistryEntryId(hass, candidate) === entryId;
}

export function c300xRegistryEntityMatches(entityId, registryEntry, domain, translationKey) {
  return entityId.split(".")[0] === domain
    && registryEntry?.platform === C300X_PLATFORM
    && registryEntry?.translation_key === translationKey;
}

function c300xMatchingEntityIds(hass, domain, translationKey, entryId) {
  return Object.entries(hass?.entities || {}).filter(([entityId, entry]) => (
    (!entryId || c300xRegistryEntryId(hass, entry) === entryId)
    && c300xRegistryEntityMatches(entityId, entry, domain, translationKey)
  )).map(([entityId]) => entityId);
}

export function c300xFirstEntity(hass, domain, translationKey, entryId = "") {
  const ids = c300xMatchingEntityIds(hass, domain, translationKey, entryId);
  // Count registered station cameras before checking their states. An offline
  // station must not make a bare card silently bind to a different station.
  if (domain === "camera" && translationKey === C300X_CAMERA_KEY && ids.length !== 1) return undefined;
  return ids.find(id => c300xStateExists(hass, id));
}

export function c300xNeedsStationChoice(hass, config) {
  return !config?.entity && config?.source_id == null
    && c300xMatchingEntityIds(hass, "camera", C300X_CAMERA_KEY, config?.entry_id).length > 1;
}

export function c300xResolveEntity(hass, config, domain, translationKey) {
  return config?.entity
    || c300xFirstEntity(hass, domain, translationKey, config?.entry_id || "")
    || "";
}

export function c300xCameraRole(hass, config) {
  // A native named source is not the station camera. No shared RTSP fallback.
  if (config?.source_id != null) return "native";
  const id = c300xResolveEntity(hass, config, "camera", C300X_CAMERA_KEY);
  const entry = hass?.entities?.[id];
  if (!id.startsWith("camera.") || !entry || (config?.entry_id && !c300xEntryId(hass, config, id))) return "missing";
  if (entry.platform !== C300X_PLATFORM) return config?.entity === id && config?.unit_id == null ? "independent" : "missing";
  if (entry.translation_key === C300X_CAMERA_KEY) return config?.unit_id == null ? "media" : "unit";
  return entry.translation_key === "unit_camera" ? "unit" : "missing";
}

export function c300xRelatedEntity(hass, config, domain, translationKey, configKey) {
  const configured = config?.[configKey];
  if (configured && domain !== "button") {
    return configured;
  }

  const cameraEntityId = c300xResolveEntity(hass, config, "camera", C300X_CAMERA_KEY);
  const camera = hass?.entities?.[cameraEntityId];
  if (camera?.platform !== C300X_PLATFORM
    || (config?.entry_id && !c300xEntryId(hass, config, cameraEntityId))) {
    return undefined;
  }
  return (configured ? [configured] : Object.keys(hass?.entities || {})).find((entityId) => (
    c300xStateExists(hass, entityId)
    && c300xSameDevice(hass, camera, hass.entities[entityId])
    && c300xRegistryEntityMatches(entityId, hass.entities[entityId], domain, translationKey)
  ));
}

// The device page names a C100X "Classe 100X"; every other device keeps the C300X texts.
// An outdoor unit's entity takes its station's model.
export function c300xDeviceModel(hass, entityId) {
  return hass?.devices?.[c300xStationDeviceId(hass, entityId)]?.model === "Classe 100X" ? "C100X" : "C300X";
}

// One card serves both models. Home Assistant reads its documentation link in
// the card picker and editor, without a card at hand: the link follows the
// stations set up, the Classe 300X page when there are both or none. Outdoor
// unit devices count as their station.
export function c300xDocumentationUrl(hass) {
  const models = new Set(Object.values(hass?.entities || {})
    .filter((entry) => entry?.platform === C300X_PLATFORM && entry.device_id)
    .map((entry) => hass?.devices?.[c300xStationDevice(hass, entry.device_id)]?.model));
  return models.size === 1 && models.has("Classe 100X") ? C100X_DOCUMENTATION_URL : C300X_DOCUMENTATION_URL;
}

// The Home Assistant frontend's own state, which the card registration can read.
export function c300xDocumentationUrlOfPage() {
  return c300xDocumentationUrl(globalThis.document?.querySelector?.("home-assistant")?.hass);
}

export function c300xEntryId(hass, config, entityId) {
  const registryEntry = hass?.entities?.[entityId || config?.entity];
  if (registryEntry?.platform !== C300X_PLATFORM) {
    return "";
  }
  const entryId = c300xRegistryEntryId(hass, registryEntry);
  return config?.entry_id && config.entry_id !== entryId ? "" : entryId;
}

function actionMatches(hass, camera, id, key) {
  const entry = hass?.entities?.[id];
  const state = hass?.states?.[id];
  if (!state || !id?.startsWith("button.") || entry?.platform !== C300X_PLATFORM
    || !c300xSameDevice(hass, camera, entry)) return false;
  if (key === "door_unlock" && entry.translation_key === "door") {
    const parent = hass.devices?.[entry.device_id]?.via_device_id;
    return !!parent && parent !== entry.device_id && parent === c300xStationDevice(hass, camera.device_id);
  }
  if (key === "stair_light" && entry.translation_key === "stair_light") return true;
  return !!state.attributes?.activation_id
    && state.attributes.activation_type === (key === "door_unlock" ? "lock" : "stair_light");
}

export function c300xActionChoices(hass, config, key) {
  const id = c300xResolveEntity(hass, config, "camera", C300X_CAMERA_KEY);
  const camera = hass?.entities?.[id];
  const stationCamera = c300xRegistryEntityMatches(id, camera, "camera", C300X_CAMERA_KEY);
  const unitLight = key === "stair_light" && c300xRegistryEntityMatches(id, camera, "camera", "unit_camera");
  if (!(stationCamera || unitLight)
    || (config?.entry_id && !c300xEntryId(hass, config, id))) return [];
  return Object.keys(hass.entities).filter(candidate => actionMatches(hass, camera, candidate, key)).sort();
}

export function c300xDeviceActionEntity(hass, config, key, snapshot) {
  if (!config || !["door_unlock", "stair_light"].includes(key)) {
    return "";
  }
  const camera = c300xResolveEntity(hass, config, "camera", C300X_CAMERA_KEY);
  const cameraRegistry = hass?.entities?.[camera];
  const entryId = c300xEntryId(hass, config, camera);
  // HA's display registry exposes device_id, not config_entry_id or unique_id.
  // Physical actions must never fall back to a different device.
  if (!c300xRegistryEntityMatches(camera, cameraRegistry, "camera", C300X_CAMERA_KEY)
    || (config.entry_id && !entryId)) {
    return "";
  }
  const state = snapshot === undefined ? hass.states?.[camera] : snapshot;
  if (!state || ["unknown", "unavailable"].includes(state.state)) return "";
  const attrs = state.attributes;
  const explicit = config[`${key}_entity`];
  if (explicit) {
    // An explicitly named idle lock does not replace a different caller's lock.
    if (key === "door_unlock" && (attrs?.call_id || attrs?.media_state?.startsWith("ring_"))
      && explicit !== attrs?.door_entity_id) return "";
    return actionMatches(hass, cameraRegistry, explicit, key) ? explicit : "";
  }
  if (key === "door_unlock") {
    // The camera names the door of the calling outdoor unit, else of the default one.
    const door = attrs?.door_entity_id;
    return hass.entities?.[door]?.translation_key === "door"
      && actionMatches(hass, cameraRegistry, door, key) ? door : "";
  }
  return Object.keys(hass?.entities || {}).find((entityId) => {
    const entry = hass.entities[entityId];
    return !!hass?.states?.[entityId]
      && entityId.startsWith("button.")
      && entry.platform === C300X_PLATFORM
      && c300xSameDevice(hass, cameraRegistry, entry)
      && entry.translation_key === key;
  }) || "";
}
