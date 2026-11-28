import {
  C300X_CAMERA_KEY, C300X_PLATFORM, c300xEntryId, c300xResolveEntity, c300xStationDeviceId,
} from "./c300x-entity-resolver.js?v=990b34e7df222b1d";

const validUnit = id => typeof id === "string" && /^[0-9][0-9_]{0,22}$/.test(id);
const available = s => !!s && !["unknown", "unavailable"].includes(s.state);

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

export function unitRoute(card) {
  const h = card._hass;
  const config = card._config;
  const units = stationUnits(h, config, id => card._entitySnapshot(id));
  const mains = units.filter(u => u.main);
  const anchor = units.find(u => u.id === card._resolvedCameraEntityId());
  if (mains.length !== 1 || !anchor || (!anchor.main && config.unit_id != null && config.unit_id !== anchor.unit)) return null;
  const matches = units.filter(u => u.unit === (config.unit_id ?? anchor.unit));
  if (matches.length !== 1 || units.filter(u => u.device === matches[0].device).length !== 1) return null;
  const u = matches[0];
  const mediaId = mains[0].id;
  const media = card._entitySnapshot(mediaId);
  const attrs = media?.attributes || {};
  const state = card._entitySnapshot(u.id);
  const ready = available(media) && available(state) && !attrs.external_media_active;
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
    mediaId, unit: u.unit, callId: attrs.call_id, station: c300xStationDeviceId(h, mediaId),
    entryId: c300xEntryId(h, config, mediaId),
  } : null;
  // The default media camera follows any caller; it is not a unit-specific still.
  const image = !u.main && (ring || view) ? state : h.states[related("image", "last_visitor")];
  return {attrs, mediaId, door, action, title: u.name, image: image?.attributes?.entity_picture || "",
    imageState: image?.last_updated, status: image?.attributes?.entity_picture
      ? (!u.main && (ring || view) ? "camera_still" : "last_image") : idle ? "idle" : "unavailable"};
}
