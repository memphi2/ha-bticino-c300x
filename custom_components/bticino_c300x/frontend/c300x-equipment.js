import { C300X_UNIT_CARD_TYPES } from "./c300x-entity-resolver.js?v=4cca4f744bcbe9f1";
import { callablePeer } from "./c300x-intercom.js?v=4cca4f744bcbe9f1";

// Resolve only HA registry identities. An address, entity name or icon alone
// is never a capability, and an indoor device is not an accessory fallback.
const DOMAIN = "bticino_c300x";
const roles = {camera: ["tvcc", "vde_camera"], intercom: ["internal_intercom", "external_intercom", "switchboard"],
  actuator: ["actuator"], outdoor_unit: ["unit"], audio_unit: ["unit"]};
const addressOK = a => typeof a === "string" && a.length <= 23 && /^[0-9]+(?:#[0-9]+)*$/.test(a);
const available = state => state && !["unknown","unavailable"].includes(state.state);
const owns = (d, entry) => !!entry && (d?.config_entry_id ? d.config_entry_id === entry : d?.config_entries?.includes(entry));
const identifier = d => {
  const ids = Array.isArray(d?.identifiers) && d.identifiers.filter(i => Array.isArray(i) && i[0] === DOMAIN);
  return ids?.length === 1 && typeof ids[0][1] === "string" ? ids[0][1] : "";
};
const stationOK = s => /^[a-z0-9][a-z0-9._:-]{0,63}$/.test(s) && !s.includes(":accessory:") && !s.includes(":unit:");
const targetType = (id, entry) => entry?.platform !== DOMAIN || entry.disabled_by ? "" :
  id.startsWith("sensor.") && entry.translation_key === "bus_address" ? "sensor" :
  id.startsWith("camera.") && !entry.translation_key ? "camera" :
  id.startsWith("camera.") && entry.translation_key === "unit_camera" ? "unit" :
  id.startsWith("button.") ? "button" : "";

// HA's compact registry omits unique_id. Read full entries once per registry
// identity, in bounded batches; an absent/failed reply grants nothing.
export class EquipmentRegistry {
  prepare(hass, ids, notify) {
    const principal = JSON.stringify([hass?.user?.id, hass?.user?.is_admin, hass?.user?.is_owner]);
    if (this.connection !== hass?.connection || this.auth !== hass?.auth || this.principal !== principal) {
      this.rows = new Map(); this.connection = hass?.connection; this.auth = hass?.auth; this.principal = principal;
    }
    const rows = this.rows, needed = [];
    for (const id of ids) {
      const entry = hass?.entities?.[id];
      if (!entry || entry.unique_id != null || rows.get(id)?.entry === entry) continue;
      const row = {id, entry, full: null};
      rows.set(id, row); needed.push(row);
    }
    if (!needed.length || typeof hass?.callWS !== "function") return;
    for (let i = 0; i < needed.length; i += 64) {
      const batch = needed.slice(i, i + 64);
      Promise.resolve().then(() => hass.callWS({type:"config/entity_registry/get_entries", entity_ids:batch.map(r => r.id)}))
        .then(result => {
          if (this.rows !== rows) return;
          let changed = false;
          for (const row of batch) if (rows.get(row.id) === row && result?.[row.id]) {
            const {entity_id, config_entry_id, device_id, platform, translation_key, unique_id, disabled_by} = result[row.id];
            row.full = {entity_id, config_entry_id, device_id, platform, translation_key, unique_id, disabled_by};
            changed = true;
          }
          if (changed) notify();
        }).catch(() => {});
    }
  }
  read(h, id) {
    const display = h?.entities?.[id], saved = this.rows?.get(id);
    const full = display?.unique_id != null ? display : saved?.entry === display ? saved?.full : null;
    return full && full.entity_id === id && !full.disabled_by && full.device_id === display?.device_id
      && full.platform === DOMAIN && display.platform === DOMAIN && !display.disabled_by
      && (full.translation_key || "") === (display.translation_key || "")
      && (!display.config_entry_id || display.config_entry_id === full.config_entry_id) ? full : null;
  }
}

function descriptor(h, id, registry, read) {
  const e = registry.read(h, id), type = targetType(id, e), state = read(id);
  if (!type || (!state && type !== "camera") || state?.attributes?.restored || !e.device_id || !e.config_entry_id) return null;
  const device = h.devices?.[e.device_id], value = identifier(device), entry = e.config_entry_id;
  if (!value || device.disabled_by || !owns(device, entry)) return null;
  const stationDevice = stationOK(value) ? e.device_id : device.via_device_id;
  const parent = h.devices[stationDevice], station = identifier(parent);
  if (!stationOK(station) || !owns(parent, entry) || parent.disabled_by) return null;
  const child = stationDevice !== e.device_id;
  const prefix = station + ":accessory:", attrs = state?.attributes || {};
  let kind, address, unit, source;
  if (type === "unit") {
    unit = attrs.unit_id;
    if (typeof unit !== "string" || !addressOK(unit.replaceAll("_","#")) || value !== station + ":unit:" + unit
      || !child || e.unique_id !== station + "_unit_" + unit + "_camera") return null;
    kind = "unit"; address = addressOK(attrs.bus_address) ? attrs.bus_address : "";
  } else {
    if (child) {
      if (!value.startsWith(prefix)) return null;
      const pieces = value.slice(prefix.length).split(":");
      if (pieces.length !== 2 || !addressOK(pieces[1])) return null;
      [kind, address] = pieces;
    }
    if (type === "sensor") {
      if (!child || state.state !== address || e.unique_id !== station + "_accessory_" + kind + "_" + address + "_bus_address") return null;
    } else if (type === "camera") {
      kind = child ? kind : attrs.source_type;
      if (!roles.camera.includes(kind)) return null;
      if (!child) {
        if (typeof attrs.source_id !== "string" || !attrs.source_id.startsWith(kind + "_")) return null;
        address = attrs.source_id.slice(kind.length + 1).replaceAll("_", "#");
      }
      source = kind + "_" + address.replaceAll("#","_");
      if (!addressOK(address) || e.unique_id !== station + "_camera_" + source
        || ((available(state) || attrs.source_id != null) && source !== attrs.source_id)
        || ((available(state) || attrs.source_type != null) && kind !== attrs.source_type)) return null;
    } else if (e.translation_key === "intercom_call") {
      // The station calls this indoor unit, internal or external: its own Call button.
      if (!child || !callablePeer(address, kind)
        || e.unique_id !== station + "_accessory_" + kind + "_" + address + "_call") return null;
    } else {
      const aid = "station_actuator_" + address?.replaceAll("#","_");
      if (!child || kind !== "actuator" || attrs.activation_type !== kind || attrs.address !== address
        || attrs.unit !== null || attrs.source !== "station" || attrs.activation_id !== aid
        || e.unique_id !== station + "_device_activation_" + aid) return null;
    }
  }
  return {id, type, entry, stationDevice, device: e.device_id, child, kind, address, unit, source,
    name: (type === "camera" ? attrs.friendly_name : device.name_by_user || device.name) || id,
    stationName: parent.name_by_user || parent.name || station, station, uid: e.unique_id};
}

export function equipmentIds(h, type, config = {}) {
  if (!Object.hasOwn(roles, type)) return [];
  const origin = config.entity && h?.entities?.[config.entity]?.device_id;
  return Object.keys(h?.entities || {}).filter(id => {
    const e = h.entities[id], t = targetType(id, e);
    if (!t || (config.entity && (!origin || e.device_id !== origin))) return false;
    const device = h.devices?.[e.device_id], value = identifier(device);
    if (!value || (config.entry_id && !owns(device, config.entry_id))) return false;
    const unit = C300X_UNIT_CARD_TYPES.includes(type);
    if (!config.entity && !(unit ? value.includes(":unit:")
      : roles[type]?.some(kind => value.includes(":accessory:" + kind + ":")))) return false;
    return unit ? t === "unit" : t === "sensor"
      || type === "camera" && t === "camera" || ["actuator","intercom"].includes(type) && t === "button";
  });
}

export function equipmentChoices(h, type, registry) {
  const devices = new Map();
  for (const id of equipmentIds(h, type)) {
    const d = descriptor(h, id, registry, i => h.states?.[i]);
    if (!d?.child || !roles[type]?.includes(d.kind)
      || (type === "intercom" && d.type === "button")) continue;
    const key = d.device, list = devices.get(key) || []; list.push(d); devices.set(key, list);
  }
  return [...devices.values()].flatMap(list => {
    const anchors = list.some(d => d.type === "sensor") ? list.filter(d => d.type === "sensor") : list;
    if (anchors.length !== 1) return [];
    const d = anchors[0];
    const device = h.devices[d.device];
    return [{value:d.device, entity:d.id, entry:d.entry,
      label:[device.name_by_user || device.name || d.name,d.address,d.stationName].filter(Boolean).join(" / ")}];
  }).sort((a,b) => a.label.localeCompare(b.label) || a.value.localeCompare(b.value));
}

export function equipmentRoute(card, cfg = card._config) {
  const h = card._hass, type = cfg?.card_type || "camera";
  if (!h || h.connected === false || !Object.hasOwn(roles,type) || typeof cfg.entity !== "string" || !cfg.entity) return null;
  const anchor = h.entities?.[cfg.entity];
  if (!anchor || (cfg.entry_id && ((anchor.config_entry_id && anchor.config_entry_id !== cfg.entry_id)
    || !owns(h.devices?.[anchor.device_id], cfg.entry_id)))) return null;
  const ids = equipmentIds(h, type, cfg), read = id => card._entitySnapshot(id);
  const events = type === "intercom" ? stationIntercomIds(h, h.entities[cfg.entity]?.device_id) : [];
  const registry = card._equipmentRegistry ||= new EquipmentRegistry();
  registry.prepare(h, [...ids, ...events], () => {
    if (!card._disposed && card._equipmentRegistry === registry) card.hass = card._hass;
  });
  const d = descriptor(h, cfg.entity, registry, read);
  if (!d || !roles[type].includes(d.kind) || (cfg.entry_id && d.entry !== cfg.entry_id)
    || (cfg.unit_id != null && cfg.unit_id !== d.unit)
    || (cfg.device_id && d.device !== cfg.device_id) || (cfg.source_id != null && d.source !== cfg.source_id)) return null;
  if (d.type === "camera" && !available(read(d.id))) {
    const sensors = ids.filter(id => id.startsWith("sensor.")).map(id => descriptor(h,id,registry,read))
      .filter(s => s && s.entry === d.entry && s.device === d.device && s.kind === d.kind && s.address === d.address);
    if (sensors.length !== 1) return null;
    d.name = sensors[0].name;
  }
  const identity = JSON.stringify([d.entry,d.stationDevice,d.device,d.uid]);
  if (card._equipmentIdentity && identity !== card._equipmentIdentity) return null;
  card._equipmentIdentity = identity;
  const kind = type === "camera" ? "camera" : ["actuator","intercom"].includes(type) ? "button" : "";
  const candidates = ids.filter(id => {
    const e = h.entities[id], a = read(id)?.attributes;
    return targetType(id, e) === kind && (kind === "camera" ? a?.source_id === d.kind + "_" + d.address.replaceAll("#","_")
      : type === "intercom" ? e.translation_key === "intercom_call"
      : a?.activation_type === d.kind && a?.address === d.address);
  });
  const member = candidates.length === 1 && descriptor(h, candidates[0], registry, read);
  const match = member && member.entry === d.entry && member.device === d.device && member.kind === d.kind && member.address === d.address;
  const s = match && read(member.id), features = s?.attributes?.supported_features;
  const stream = type === "camera" && match && available(s) && Number.isSafeInteger(features) && features >= 0
    && (features & 2) && typeof h.callWS === "function" ? {id:member.id, source:member.source, device:d.device,
      station:d.stationDevice, entry:d.entry} : null;
  const button = ["actuator","intercom"].includes(type) && match && s && s.state !== "unavailable"
    && typeof h.callService === "function" && typeof h.callWS === "function" ? member.id : "";
  // The intercom unit the station can call: its Call button, the station's
  // Intercom call event, whose peer is this unit's bus address, the station's
  // call state, and the station's Hang up button, usable while the agent is.
  const hangup = type === "intercom" && stationMember(h, d, registry, events, "button.", "intercom_hangup");
  const intercom = type === "intercom" && callablePeer(d.address, d.kind)
    ? {event: stationMember(h, d, registry, events, "event.", "intercom_call"), call: match ? member.id : "",
      callState: stationMember(h, d, registry, events, "sensor.", "station_call_state"),
      hangup: hangup && read(hangup) && typeof h.callService === "function" && typeof h.callWS === "function" ? hangup : "",
      hangupReady: !!hangup && read(hangup)?.state !== "unavailable"} : null;
  return {...d, identity, stream, button, intercom, memberId:match ? member.id : "",
    scope:stream ? {source_id:member.source} : null};
}

// The station's Intercom call event, Hang up button and call state, on the station device.
function stationIntercomIds(h, device) {
  const station = h?.devices?.[device]?.via_device_id || device;
  return Object.keys(h?.entities || {}).filter(id => {
    const e = h.entities[id];
    return e?.platform === DOMAIN && e.device_id === station
      && (id.startsWith("event.") && e.translation_key === "intercom_call"
        || id.startsWith("button.") && e.translation_key === "intercom_hangup"
        || id.startsWith("sensor.") && e.translation_key === "station_call_state");
  });
}

function stationMember(h, d, registry, ids, prefix, key) {
  const found = ids.filter(id => {
    const e = registry.read(h, id);
    return id.startsWith(prefix) && e && e.translation_key === key && e.device_id === d.stationDevice
      && e.config_entry_id === d.entry && e.unique_id === d.station + "_" + key;
  });
  return found.length === 1 ? found[0] : "";
}

// button.press takes an entity ID, not an expected UID. Recheck the two
// registry bindings on the user's click, then recheck the rendered target.
// The station's Hang up button is on the station device, not the target's.
export async function confirmEquipmentButton(card, route, button = route.button) {
  const h = card._hass, generation = card._resourceGeneration;
  const connection = h.connection, auth = h.auth, user = h.user?.id;
  const hangup = button !== route.button, ids = [...new Set([route.id, button])];
  const expected = ids.map(id => card._equipmentRegistry.read(h,id)?.unique_id);
  let timer;
  try {
    const full = await Promise.race([h.callWS({type:"config/entity_registry/get_entries", entity_ids:ids}),
      new Promise(resolve => {timer = setTimeout(() => resolve(null), 5000);})]);
    if (card._disposed || card._resourceGeneration !== generation || card._hass?.connection !== connection
      || card._hass?.auth !== auth || card._hass?.user?.id !== user || !full) return false;
    const now = card._equipmentRoute();
    return now?.identity === route.identity && (hangup ? now.intercom?.hangup === button : now.button === route.button)
      && ids.every((id,i) => {
        const e = full[id];
        return expected[i] && e?.unique_id === expected[i] && e.entity_id === id && !e.disabled_by && e.platform === DOMAIN
          && e.device_id === (hangup && id === button ? route.stationDevice : route.device) && e.config_entry_id === route.entry;
      });
  } finally { clearTimeout(timer); }
}
