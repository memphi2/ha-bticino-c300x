import { C300X_PLATFORM, c300xStationDeviceId } from "./c300x-entity-resolver.js?v=3ca5d9804039d01c";
import { c300xLocalize } from "./c300x-translations.js?v=3ca5d9804039d01c";

// The station's last events, read from the recorder: every change of an event
// entity of the station or of one of its outdoor units is one event. Shown
// under the station card with `show_event_history`.

export const C300X_EVENT_HISTORY_LIMIT = 25;
const PERIOD_MS = 7 * 24 * 60 * 60 * 1000;
// An event entity's state is the time the event fired.
const FIRED_AT = /^\d{4}-\d{2}-\d{2}T/;

export function eventHistoryEntityIds(hass, station) {
  if (!station) return [];
  return Object.entries(hass?.entities || {}).filter(([id, entry]) => id.startsWith("event.")
    && entry?.platform === C300X_PLATFORM && entry.device_id && hass.states?.[id]
    && (entry.device_id === station || hass.devices?.[entry.device_id]?.via_device_id === station))
    .map(([id]) => id).sort();
}

// The newest events first; the recorder's compressed or full state rows, and
// the current states: the recorder writes a new event a few seconds later.
export function eventHistoryRows(history, ids, current = {}) {
  const rows = [], seen = new Set();
  for (const id of ids) {
    const states = [...(Array.isArray(history?.[id]) ? history[id] : []), current?.[id]];
    for (const item of states) {
      const value = item?.s ?? item?.state;
      const type = (item?.a ?? item?.attributes)?.event_type;
      const at = typeof value === "string" && FIRED_AT.test(value) ? Date.parse(value) : NaN;
      // An attribute change without a new event repeats the same state.
      if (!Number.isFinite(at) || typeof type !== "string" || !type || seen.has(`${id}\n${value}`)) continue;
      seen.add(`${id}\n${value}`);
      rows.push({ id, at, type });
    }
  }
  return rows.sort((a, b) => b.at - a.at || a.id.localeCompare(b.id)).slice(0, C300X_EVENT_HISTORY_LIMIT);
}

function clock(hass) {
  const options = { dateStyle: "short", timeStyle: "medium" };
  const timeZone = hass?.locale?.time_zone === "local" ? undefined : hass?.config?.time_zone;
  try {
    return new Intl.DateTimeFormat(hass?.locale?.language || hass?.language || "en", { ...options, timeZone });
  } catch {
    return new Intl.DateTimeFormat(undefined, options);
  }
}

function eventName(hass, id, type) {
  const state = hass?.states?.[id];
  try {
    const text = state && hass.formatEntityAttributeValue?.(state, "event_type", type);
    if (typeof text === "string" && text) return text;
  } catch { /* the raw event type */ }
  return type;
}

// The entity's name without the station's name in front of it.
function entityName(hass, id, station) {
  const name = hass?.states?.[id]?.attributes?.friendly_name;
  const device = hass?.devices?.[station];
  const prefix = device?.name_by_user || device?.name;
  if (typeof name !== "string" || !name) return id;
  return prefix && name.startsWith(`${prefix} `) ? name.slice(prefix.length + 1) : name;
}

// Time, event and detail of each row, as the card shows them.
export function eventHistoryLines(hass, rows, station) {
  const format = clock(hass);
  return rows.map(({ id, at, type }) => [format.format(new Date(at)), eventName(hass, id, type),
    entityName(hass, id, station), new Date(at).toISOString()]);
}

export class C300XEventHistory {
  constructor(card, element) {
    this._card = card;
    this._element = element;
    this._generation = 0;
    this._loaded = null;
    this._rows = [];
    this._drawn = null;
    // Opening the list reads the recorder again.
    element?.addEventListener?.("toggle", () => {
      if (element.open && this._loaded) this._load(this._loaded);
    });
  }

  // Only a connected station card with the option on reads the recorder.
  _target() {
    const card = this._card, hass = card._hass;
    if (!this._element || card._config?.show_event_history !== true || card._disposed || card.isConnected === false
      || card._handoff || card._sourceRole?.() !== "media" || typeof hass?.callWS !== "function") return null;
    const station = c300xStationDeviceId(hass, card._resolvedCameraEntityId());
    if (!station) return null;
    const ids = eventHistoryEntityIds(hass, station);
    return { station, ids, key: JSON.stringify([station, ids.map(id => [id, hass.states[id].state])]) };
  }

  // Changes when the list has to be read again: a new event, another entity.
  key() {
    return this._target()?.key || "";
  }

  render() {
    const target = this._target();
    if (!target) {
      this.reset();
      return;
    }
    this._element.hidden = false;
    if (target.key !== this._loaded?.key) this._load(target);
    this._draw();
  }

  reset() {
    this._generation++;
    this._loaded = null;
    this._rows = [];
    if (this._element) this._element.hidden = true;
    this._draw();
  }

  async _load(target) {
    const generation = ++this._generation;
    this._loaded = target;
    let history = null;
    if (target.ids.length) {
      try {
        history = await this._card._hass.callWS({
          type: "history/history_during_period",
          start_time: new Date(Date.now() - PERIOD_MS).toISOString(),
          entity_ids: target.ids,
          minimal_response: false,
          no_attributes: false,
          significant_changes_only: false,
        });
      } catch { history = null; }
    }
    if (generation !== this._generation) return;
    this._rows = eventHistoryRows(history, target.ids, this._card._hass?.states);
    this._draw();
  }

  _draw() {
    const element = this._element, hass = this._card._hass;
    const summary = element?.querySelector?.("summary"), list = element?.querySelector?.("ol");
    if (!summary || !list) return;
    const lines = this._loaded ? eventHistoryLines(hass, this._rows, this._loaded.station) : [];
    const title = `${c300xLocalize(hass, "event_history")} (${lines.length})`;
    const drawn = JSON.stringify([title, lines]);
    if (drawn === this._drawn) return;
    this._drawn = drawn;
    summary.textContent = title;
    list.replaceChildren(...lines.map(([time, event, detail, iso]) => {
      const item = document.createElement("li");
      const fields = [document.createElement("time"), document.createElement("span"), document.createElement("small")];
      fields[0].setAttribute("datetime", iso);
      [time, event, detail].forEach((text, index) => { fields[index].textContent = text; });
      item.append(...fields);
      return item;
    }));
  }
}
