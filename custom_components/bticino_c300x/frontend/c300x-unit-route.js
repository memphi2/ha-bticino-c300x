import {
  C300X_CAMERA_KEY, C300X_PLATFORM, c300xEntryId, c300xResolveEntity, c300xStationDeviceId,
} from "./c300x-entity-resolver.js?v=269c7785241c4b8b";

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
  if (!station || !entryId || !(config?.entity || config?.entry_id)) return [];
  return Object.entries(hass.entities).flatMap(([id, e]) => {
    if (!id.startsWith("camera.") || e.platform !== C300X_PLATFORM
      || ![C300X_CAMERA_KEY, "unit_camera"].includes(e.translation_key)
      || hass.devices?.[e.device_id]?.via_device_id !== station
      || c300xEntryId(hass, config, id) !== entryId) return [];
    return [{id, device: e.device_id, main: e.translation_key === C300X_CAMERA_KEY}];
  });
}

export function stationMediaId(hass, config) {
  const mains = stationCameras(hass, config).filter(u => u.main);
  return mains.length === 1 ? mains[0].id : "";
}

export function stationUnits(hass, config, read = id => hass.states?.[id]) {
  return stationCameras(hass, config).flatMap(camera => {
    const attrs = read(camera.id)?.attributes;
    const unit = camera.main ? attrs?.default_unit : attrs?.unit_id;
    return validUnit(unit) ? [{...camera, unit, name: attrs.friendly_name || camera.id}] : [];
  });
}

export function unitRoute(card, config = card._config) {
  const h = card._hass;
  const units = stationUnits(h, config, id => card._entitySnapshot(id));
  const mains = units.filter(u => u.main);
  const anchor = units.find(u => u.id === c300xResolveEntity(h, config, "camera", C300X_CAMERA_KEY));
  if (mains.length !== 1 || !anchor || (!anchor.main && config.unit_id != null && config.unit_id !== anchor.unit)) return null;
  const matches = units.filter(u => u.unit === (config.unit_id ?? anchor.unit));
  // A default entrance may have both a station-following and a fixed camera.
  const fixed = matches.filter(u => !u.main);
  const u = fixed[0] || matches[0];
  if (!u || fixed.length > 1 || matches.some(m => m.device !== u.device)
    || units.some(m => m.device === u.device && m.unit !== u.unit)) return null;
  const mediaId = mains[0].id;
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
      && h.states[id]).map(([id]) => id);
    return ids.length === 1 ? ids[0] : "";
  };
  const ownDoor = related("button", "door");
  const door = (idle || view || ring && attrs.door_entity_id === ownDoor)
    && h.states[ownDoor]?.attributes?.unit_id === u.unit
    && (!config.door_unlock_entity || config.door_unlock_entity === ownDoor) ? ownDoor : "";
  // Native activation eligibility says nothing about source-bound reception.
  const action = ring && /^ring_/.test(attrs.media_state) ? {
    mediaId, cameraId: u.id, deviceId: u.device, unit: u.unit, callId: attrs.call_id, station: c300xStationDeviceId(h, mediaId),
    entryId: c300xEntryId(h, config, mediaId),
  } : null;
  // The default media camera follows any caller; it is not a unit-specific still.
  const image = !u.main && (ring || view) ? state : h.states[related("image", "last_visitor")];
  const features = state?.attributes?.supported_features;
  const onDemand = ready && attrs.video_owner === "agent"
    && ["on_demand_starting", "on_demand_active"].includes(attrs.media_state)
    && (exact && attrs.call_kind === "view" && attrs.call_state === "viewing"
      || (!attrs.call_id && !attrs.call_kind && !attrs.call_state));
  const stream = !u.main && (idle || onDemand) && h.connected !== false
    && Number.isSafeInteger(features) && features >= 0 && (features & 2) && typeof h.callWS === "function"
    ? {id: u.id, unit: u.unit, device: u.device, station: c300xStationDeviceId(h, mediaId),
      entry: c300xEntryId(h, config, mediaId)} : null;
  return {attrs, mediaId, fixedId: !u.main && u.id, door, action, stream, title: u.name, image: image?.attributes?.entity_picture || "",
    imageState: image?.last_updated, status: idle ? "idle" : ready ? "busy" : "unavailable"};
}
