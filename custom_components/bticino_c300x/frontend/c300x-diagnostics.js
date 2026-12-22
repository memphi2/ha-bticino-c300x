import { c300xEntryId, c300xRegistryEntityMatches } from "./c300x-entity-resolver.js?v=3ca5d9804039d01c";
import { c300xLanguage, c300xLocalize } from "./c300x-translations.js?v=3ca5d9804039d01c";

export function diagnosticsTitle(hass) {
  return ({
    de: "Sitzungsdiagnose", es: "Diagnóstico de sesión",
    fr: "Diagnostic de session", it: "Diagnostica sessione",
  })[c300xLanguage(hass)] || "Session diagnostics";
}

function sensorChoice(hass, value) {
  const row = hass?.entities?.[value];
  if (!c300xRegistryEntityMatches(value, row, "sensor", "active_session")) return null;
  const entry = c300xEntryId(hass, {}, value);
  const device = hass.devices?.[row.device_id];
  const label = device?.name_by_user || device?.name || hass.states?.[value]?.attributes?.friendly_name || value;
  return entry ? {value, entry, label, device: row.device_id} : null;
}

export function sessionSensors(hass) {
  return Object.keys(hass?.entities || {}).map(id => sensorChoice(hass, id)).filter(Boolean);
}

export function sessionTarget(hass, config) {
  const choices = config.entity ? [sensorChoice(hass, config.entity)] : sessionSensors(hass);
  const matches = choices.filter(s => s && (!config.entry_id || s.entry === config.entry_id)
    && (!config.device_id || s.device === config.device_id));
  return matches.length === 1 ? matches[0] : null;
}

export function renderDiagnostics(panel, hass, config) {
  const target = sessionTarget(hass, config);
  const sensor = target && hass.states?.[target.value];
  // Station state can change independently of the observed media session.
  const stationId = target && Object.keys(hass.entities).find(id =>
    c300xRegistryEntityMatches(id, hass.entities[id], "sensor", "station_call_state")
    && hass.entities[id].device_id === target.device && c300xEntryId(hass, {}, id) === target.entry);
  const station = stationId && hass.states?.[stationId];
  const title = config.name || config.title || [target?.label, diagnosticsTitle(hass)].filter(Boolean).join(" · ");
  const signature = [sensor, station, title, hass?.locale, hass?.language, hass?.localize, hass?.config?.time_zone];
  if (panel.signature?.every((v, i) => v === signature[i])) return;
  panel.signature = signature;
  panel.replaceChildren();
  const add = (tag, text, parent = panel) => {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  };
  add("h2", title);
  if (!sensor || sensor.state === "unavailable") {
    add("span", c300xLocalize(hass, "unavailable"));
    return;
  }
  const label = key => hass.formatEntityAttributeName?.(sensor, key) || key.replaceAll("_", " ");
  const state = kind => hass.formatEntityState?.(sensor, kind) || kind;
  const attrs = sensor.attributes || {};
  const shared = ["phase", "unit", "answered_by", "started_at", "answered_at", "call_id"];
  const rows = (data, keys) => {
    const list = add("dl", "");
    for (const key of keys) {
      const value = data[key];
      if (value == null || value === "" || typeof value === "object") continue;
      let shown = hass.formatEntityAttributeValue?.(sensor, key, value) ?? value;
      if (key === "duration_seconds") shown = value + " s";
      if (key.endsWith("_at") && Number.isFinite(Date.parse(value))) {
        shown = new Date(value).toLocaleString(hass.language, {
          timeZone: hass.locale?.time_zone === "server" ? hass.config?.time_zone : undefined,
        });
      }
      add("dt", label(key), list);
      add("dd", String(shown), list);
    }
  };
  add("strong", state(sensor.state));
  rows(attrs, shared);
  if (station && station.state !== "unavailable") {
    const value = hass.formatEntityState?.(station, station.state) || station.state;
    const code = station.attributes?.code;
    add("span", (station.attributes?.friendly_name || stationId) + ": " + value
      + (code == null ? "" : " (" + code + ")"));
  }
  const previous = attrs.previous_session;
  if (previous?.kind) {
    add("h3", label("previous_session") + " · " + state(previous.kind));
    rows(previous, [...shared, "ended_at", "duration_seconds", "end_reason"]);
  }
}
