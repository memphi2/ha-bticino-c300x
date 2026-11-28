import {
  C300X_CAMERA_KEY, C300X_PLATFORM, c300xEntryId, c300xResolveEntity, c300xStationDeviceId,
} from "./c300x-entity-resolver.js?v=d833514a37233969";

const validUnit = id => typeof id === "string" && /^[0-9][0-9_]{0,22}$/.test(id);
const available = s => !!s && !["unknown", "unavailable"].includes(s.state);

export function fixedPinIdentity(card) {
  const hass = card._hass, config = card._config;
  const id = config?.entity;
  const e = hass?.entities?.[id];
  if (e?.translation_key !== "unit_camera" || e.platform !== C300X_PLATFORM) return "";
  const unit = card._entitySnapshot(id)?.attributes?.unit_id;
  const entry = c300xEntryId(hass, config, id);
  return entry && validUnit(unit) ? JSON.stringify([id, entry, c300xStationDeviceId(hass, id), e.device_id, unit]) : "";
}

// IDs come from HA attributes, never from names, device IDs or lock addresses.
function stationCameras(hass, config) {
  const anchor = c300xResolveEntity(hass, config, "camera", C300X_CAMERA_KEY);
  const station = c300xStationDeviceId(hass, anchor);
  const entryId = c300xEntryId(hass, config, anchor);
  if (!station || !entryId || !(config?.entity || config?.entry_id)) return null;
  const mains = [], fixed = [];
  for (const [id, e] of Object.entries(hass.entities)) {
    if (!id.startsWith("camera.") || e.platform !== C300X_PLATFORM || c300xEntryId(hass, config, id) !== entryId) continue;
    if (e.translation_key === C300X_CAMERA_KEY && e.device_id === station) mains.push(id);
    if (e.translation_key === "unit_camera" && e.device_id !== station && hass.devices?.[e.device_id]?.via_device_id === station) {
      fixed.push({id, device: e.device_id});
    }
  }
  if (mains.length !== 1 || (anchor !== mains[0] && !fixed.some(c => c.id === anchor))) return null;
  return {mediaId: mains[0], fixed, anchor};
}

export function stationMediaId(hass, config) {
  return stationCameras(hass, config)?.mediaId || "";
}

function fixedUnits(cameras, read) {
  const unitCounts = new Map(), deviceCounts = new Map();
  const units = cameras.flatMap(camera => {
    deviceCounts.set(camera.device, (deviceCounts.get(camera.device) || 0) + 1);
    const attrs = read(camera.id)?.attributes;
    const unit = attrs?.unit_id;
    if (!validUnit(unit)) return [];
    unitCounts.set(unit, (unitCounts.get(unit) || 0) + 1);
    return [{...camera, unit, name: attrs.friendly_name || camera.id}];
  });
  return units.filter(u => unitCounts.get(u.unit) === 1 && deviceCounts.get(u.device) === 1);
}

export function stationUnits(hass, config) {
  return fixedUnits(stationCameras(hass, config)?.fixed || [], id => hass.states?.[id]);
}

export function unitRoute(card, config = card._config) {
  const h = card._hass;
  const cameras = stationCameras(h, config);
  if (!cameras) return null;
  const {mediaId, fixed, anchor} = cameras;
  const entryId = c300xEntryId(h, config, mediaId);
  const units = fixedUnits(fixed, id => card._entitySnapshot(id));
  const u = units.find(unit => anchor === mediaId ? unit.unit === config.unit_id : unit.id === anchor);
  if (!u || (config.unit_id != null && u.unit !== config.unit_id)) return null;
  const media = card._entitySnapshot(mediaId);
  const attrs = media?.attributes || {};
  const state = card._entitySnapshot(u.id);
  const ready = h.connected !== false && available(media) && available(state) && !attrs.external_media_active;
  const idle = ready && attrs.media_state === "idle" && attrs.media_primary_action === "start_stream"
    && !attrs.call_id && !attrs.call_kind && !attrs.call_state;
  const exact = ready && typeof attrs.call_id === "string" && /^[a-f0-9]{8}-[0-9]{1,10}$/.test(attrs.call_id)
    && attrs.call_unit === u.unit;
  const ring = exact && attrs.call_kind === "ring" && attrs.call_attribution === "caller_frame"
    && ["ringing", "answered"].includes(attrs.call_state);
  const view = exact && attrs.call_kind === "view" && attrs.call_state === "viewing"
    && attrs.video_owner === "agent" && attrs.media_primary_action === "stop_stream";
  const related = (domain, key) => {
    const ids = Object.entries(h.entities).filter(([id, e]) => id.startsWith(domain + ".")
      && e.platform === C300X_PLATFORM && e.device_id === u.device && e.translation_key === key
      && c300xEntryId(h, config, id) === entryId && h.states[id]).map(([id]) => id);
    return ids.length === 1 ? ids[0] : "";
  };
  const ownDoor = related("button", "door");
  const door = (idle || view || ring && attrs.door_entity_id === ownDoor)
    && h.states[ownDoor]?.attributes?.unit_id === u.unit
    && (!config.door_unlock_entity || config.door_unlock_entity === ownDoor) ? ownDoor : "";
  // Native activation eligibility says nothing about source-bound reception.
  const action = ring && /^ring_/.test(attrs.media_state) ? {
    mediaId, cameraId: u.id, deviceId: u.device, unit: u.unit, callId: attrs.call_id, station: c300xStationDeviceId(h, mediaId),
    entryId,
  } : null;
  const image = ring || view ? state : h.states[related("image", "last_visitor")];
  const features = state?.attributes?.supported_features;
  const onDemand = ready && attrs.video_owner === "agent"
    && ["on_demand_starting", "on_demand_active"].includes(attrs.media_state)
    && (exact && attrs.call_kind === "view" && attrs.call_state === "viewing"
      || (!attrs.call_id && !attrs.call_kind && !attrs.call_state));
  const stream = (idle || onDemand) && h.connected !== false
    && Number.isSafeInteger(features) && features >= 0 && (features & 2) && typeof h.callWS === "function"
    ? {id: u.id, unit: u.unit, device: u.device, station: c300xStationDeviceId(h, mediaId),
      entry: entryId} : null;
  return {attrs, mediaId, fixedId: u.id, door, action, stream, title: u.name, image: image?.attributes?.entity_picture || "",
    imageState: image?.last_updated, status: idle ? "idle" : ready ? "busy" : "unavailable"};
}
