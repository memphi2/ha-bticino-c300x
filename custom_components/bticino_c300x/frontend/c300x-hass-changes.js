import { C300X_PLATFORM, c300xRegistryEntryId } from "./c300x-entity-resolver.js?v=3ca5d9804039d01c";

// Home Assistant hands every card a new `hass` object for every state change
// of the whole instance, and keeps the identity of everything that did not
// change. The card reads the states of the integration's own entities (found
// by registry role, so any of them can become the camera, a lock, a unit or
// an accessory) and of the entities its configuration names, nothing else.
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;

export class C300XHassChanges {
  // The next object is processed whatever it holds: after a new
  // configuration and after the card was attached or detached.
  reset() {
    this.ids = null;
  }

  collect(hass, configs) {
    this.entities = hass?.entities;
    this.devices = hass?.devices;
    if (!this.entities || typeof this.entities !== "object") {
      // Without the registry nothing proves which states the card reads.
      this.ids = null;
      return;
    }
    const ids = new Set();
    const owners = new Set();
    for (const config of configs()) {
      if (!config) continue;
      const entry = this.entities[config.entity];
      owners.add(entry?.platform === C300X_PLATFORM ? c300xRegistryEntryId(hass, entry) : "");
      for (const value of Object.values(config || {})) {
        if (typeof value === "string" && ENTITY_ID.test(value)) ids.add(value);
      }
    }
    // Bare cards, unresolved handoffs and ambiguous devices need the full set.
    const scoped = owners.size > 0 && !owners.has("");
    for (const id in this.entities) {
      const entry = this.entities[id];
      if (entry?.platform !== C300X_PLATFORM) continue;
      const owner = c300xRegistryEntryId(hass, entry);
      if (!scoped || !owner || owners.has(owner)) ids.add(id);
    }
    this.ids = [...ids];
  }

  // False only when `hass` shows the card exactly what `previous` did.
  relevant(previous, hass, configs) {
    const forced = !this.ids;
    if (forced || this.entities !== hass?.entities || this.devices !== hass?.devices) this.collect(hass, configs);
    // The same object again is a caller's request to look again.
    if (forced || !this.ids || !previous || !hass || previous === hass) return true;
    const keys = Object.keys(hass);
    if (keys.length !== Object.keys(previous).length) return true;
    for (const key of keys) {
      if (key !== "states" && hass[key] !== previous[key]) return true;
    }
    const before = previous.states, now = hass.states;
    // Home Assistant never sends a new object that differs in nothing; one
    // that does is processed rather than trusted.
    if (before === now || !before || !now) return true;
    for (const id of this.ids) {
      if (before[id] !== now[id]) return true;
    }
    return false;
  }
}
