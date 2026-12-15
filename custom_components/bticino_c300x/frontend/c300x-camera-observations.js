// HA timestamps carry microseconds. Millisecond rounding can reverse a call transition.
function stamp(iso) {
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? ms * 1000 + Number((iso.match(/\.(\d+)/)?.[1] || "").padEnd(6, "0").slice(3, 6)) : 0;
}

export class CameraObservations {
  events = new Map();

  keep(ids) {
    for (const id of this.events.keys()) if (!ids.includes(id)) this.events.delete(id);
  }

  record(id, event) {
    const state = event.data.new_state || null;
    const at = stamp(state?.last_updated || event.time_fired || "");
    const old = this.events.get(id);
    if (!old || !at || !old.at || at >= old.at) this.events.set(id, {state, at});
  }

  read(hass, id) {
    const fromHass = hass?.states?.[id];
    const e = this.events.get(id);
    if (!e) return fromHass;
    if (!fromHass && e.state) {
      this.events.set(id, {state: null, at: e.at});
      return null;
    }
    // Keep deletion tombstones too. An unrelated hass update can still carry
    // the previous state's door, even across a call handoff on the same card.
    const at = stamp(fromHass?.last_updated || "");
    if (e.at && at > e.at) {
      this.events.set(id, {state: fromHass, at});
      return fromHass;
    }
    return e.state;
  }
}
