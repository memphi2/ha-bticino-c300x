import {
  C300X_CAMERA_KEY, C300X_PLATFORM, c300xEntryId, c300xNamedCameraId, c300xResolveEntity, c300xStationDeviceId,
} from "./c300x-entity-resolver.js?v=76993ac84eb08fd6";
import { c300xIsRingPreviewAvailable } from "./c300x-state-model.js?v=76993ac84eb08fd6";

const validUnit = id => typeof id === "string" && id.length <= 23 && /^[0-9]+(?:_[0-9]+)*$/.test(id);
const available = s => !!s && !["unknown", "unavailable"].includes(s.state);
const validCall = id => typeof id === "string" && /^[a-f0-9]{8}-[0-9]{1,10}$/.test(id);
// The one place that decides an outdoor unit has no camera: Home Assistant
// learned it (its camera says video: false), or the card shows it as an outdoor
// unit without a camera (card type audio_unit). config: that unit card's own.
const audioCard = config => config?.card_type === "audio_unit";
const noCamera = (state, config) => state?.attributes?.video === false || audioCard(config);
const idleViewEcho = a => a.media_state === "idle" && a.media_primary_action === "start_stream"
  && a.video_owner === "idle" && a.call_kind === "view" && a.call_state === "viewing"
  && a.call_attribution === "caller_frame" && validCall(a.call_id) && validUnit(a.call_unit);

export function fixedPinIdentity(card) {
  const hass = card._hass, config = card._config;
  const id = config?.entity;
  const e = hass?.entities?.[id];
  const name = c300xNamedCameraId(hass, config);
  if (name) return JSON.stringify([id, c300xEntryId(hass, config, id), e.device_id, "named", name]);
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

export function stationPosterAllowed(card, role) {
  const entity = card._cameraEntity();
  if (role !== "media" || card._isHomeCallMode() || card._hass?.connected === false || !available(entity)) return false;
  const a = entity.attributes || {};
  return a.media_state === "idle" && !a.external_media_active
    && (idleViewEcho(a) || (!a.call_id && !a.call_kind && !a.call_state && !a.call_unit && !a.call_attribution));
}

export function archiveScope(card, role, route) {
  const h = card._hass, config = card._config;
  if (!h || h.connected === false || !card._entryId() || card._isHomeCallMode()) return null;
  const entity = card._cameraEntity();
  if (!available(entity)) return null;
  if (role === "unit") {
    // A card of a unit without a camera has no pictures to show or browse.
    return route && !audioCard(config) && available(card._entitySnapshot(route.fixedId)) ? {unit_id: route.unit} : null;
  }
  if (role !== "media") return null;
  const a = entity.attributes || {};
  const exact = validCall(a.call_id)
    && a.call_attribution === "caller_frame"
    && (a.call_kind === "ring" && ["ringing", "answered"].includes(a.call_state)
      || a.call_kind === "view" && a.call_state === "viewing");
  const idle = stationPosterAllowed(card, role);
  const unit = exact ? a.call_unit : idle ? a.default_unit : null;
  if (!validUnit(unit)) return null;
  const cameras = stationCameras(h, {...config, entity: card._resolvedCameraEntityId()});
  const match = cameras && fixedUnits(cameras.fixed, id => card._entitySnapshot(id)).find(u => u.unit === unit);
  return match ? {unit_id: unit} : null;
}

const onDemandRunning = a => a.video_owner === "agent" && ["on_demand_starting", "on_demand_active"].includes(a.media_state);

// A start beside a view someone else started joins it and only listens:
// the card asks for no microphone. role: the card's source role. Only the
// agent's own word on the running view counts (view_unit), never a guess
// from the call or the default unit: a start of another view takes it over.
export function joinsRunningView(card, role) {
  if (role === "unit") {
    const route = unitRoute(card);
    return !!route && onDemandRunning(route.attrs) && validUnit(route.attrs.view_unit)
      && route.attrs.view_unit === route.unit;
  }
  // A station path joins a fixed view only when the agent says its start
  // would (the default unit's view); a camera's or another unit's it ends.
  const a = card._cameraEntity()?.attributes || {};
  return onDemandRunning(a) && a.view_station_joins === true;
}

// The start's own outcome, once Home Assistant has it from the activation:
// a station start that joined a fixed view only listens, whatever the facts
// read before the start said. view_joined holds while that view runs.
export function joinedAfterStart(card) {
  const a = card._cameraEntity()?.attributes || {};
  return card._sourceRole() === "media" && !!card._webrtc?.running && onDemandRunning(a) && a.view_joined === true;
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
  const exact = ready && validCall(attrs.call_id)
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
  const features = state?.attributes?.supported_features;
  const onDemand = ready && attrs.video_owner === "agent"
    && ["on_demand_starting", "on_demand_active"].includes(attrs.media_state)
    && (exact && attrs.call_kind === "view" && attrs.call_state === "viewing"
      || (!attrs.call_id && !attrs.call_kind && !attrs.call_state));
  // The bus view can arrive before the station's bridge reports this RTSP
  // session active. Keep only the already-open exact player across that gap.
  const viewEcho = card._unitPlayer && exact && idleViewEcho(attrs);
  const stream = (idle || onDemand || viewEcho) && h.connected !== false
    && Number.isSafeInteger(features) && features >= 0 && (features & 2) && typeof h.callWS === "function"
    ? {id: u.id, unit: u.unit, device: u.device, station: c300xStationDeviceId(h, mediaId),
      entry: entryId} : null;
  const audioOnly = noCamera(state, config);
  // A unit without a camera has no picture to preview.
  const ringPreview = action && attrs.call_state === "ringing" && state.attributes?.ring_preview_call_id === attrs.call_id
    && !audioOnly
    && c300xIsRingPreviewAvailable(media) && typeof h.callWS === "function"
    ? {id: u.id, unit: u.unit, device: u.device, station: action.station, entry: entryId, callId: attrs.call_id} : null;
  const otherRing = ready && attrs.call_kind === "ring" && attrs.call_attribution === "caller_frame"
    && validUnit(attrs.call_unit) && attrs.call_unit !== u.unit;
  return {attrs, mediaId, fixedId: u.id, unit: u.unit, door, action, stream, ringPreview, title: u.name, audioOnly,
    status: idle || otherRing ? "idle" : ready ? "busy" : "unavailable"};
}

// Whether the unit of camera id has no camera, for this card: an audio unit
// card says so for its own unit, also while it answers that unit's ring as
// the station; elsewhere only what Home Assistant learned counts.
export function unitAudioOnly(card, id) {
  const handoff = card._handoff;
  if (handoff) return noCamera(card._entitySnapshot(id), handoff.route.cameraId === id ? handoff.original : null);
  const route = card._sourceRole() === "unit" ? card._unitRoute() : null;
  return route?.fixedId === id ? route.audioOnly : noCamera(card._entitySnapshot(id), null);
}

// The station camera's current ring or view is of an outdoor unit without a
// camera (unitAudioOnly).
export function callUnitAudioOnly(card) {
  const a = card._cameraEntity()?.attributes || {};
  // The legacy caller/action target may be the first of several entrances.
  if (a.call_media_unit_confirmed !== true || a.call_attribution !== "caller_frame" || !validCall(a.call_id)
    || !validUnit(a.call_unit) || !["ringing", "answered", "viewing"].includes(a.call_state)) {
    return false;
  }
  const cameras = stationCameras(card._hass, {...card._config, entity: card._resolvedCameraEntityId()});
  const unit = cameras && fixedUnits(cameras.fixed, id => card._entitySnapshot(id)).find(u => u.unit === a.call_unit);
  return !!unit && unitAudioOnly(card, unit.id);
}
