// One `subscribe_entities` subscription per Home Assistant connection, shared
// by every card on the page and limited to the entities those cards follow.
// Home Assistant sends compact diffs; the hub turns them back into the
// `state_changed` shape ({time_fired, data: {entity_id, new_state, old_state}})
// the cards read. The connection renews the subscription after a reconnect; a
// new connection object gets its own.
const hubs = new WeakMap();
// Home Assistant's entity id: one id it would refuse ends the whole subscription.
const ENTITY_ID = /^(?!.+__)(?!_)[\da-z_]+(?<!_)\.(?!_)[\da-z_]+(?<!_)$/;

function entityIds(values) {
  return new Set((values || [])
    .map((value) => (typeof value === "string" ? value.trim().toLowerCase() : ""))
    .filter((value) => ENTITY_ID.test(value)));
}

// Compact timestamps are float seconds. Keep the microseconds: a call
// transition can happen within one millisecond.
function iso(seconds) {
  const micros = Math.round(seconds * 1e6);
  return new Date(Math.floor(micros / 1000)).toISOString()
    .replace("Z", `${String(micros % 1000).padStart(3, "0")}Z`);
}

function expand(entityId, compact) {
  const changed = iso(compact.lc);
  return {
    entity_id: entityId,
    state: compact.s,
    attributes: compact.a || {},
    context: typeof compact.c === "string" ? {id: compact.c, parent_id: null, user_id: null} : compact.c,
    last_changed: changed,
    last_updated: compact.lu ? iso(compact.lu) : changed,
  };
}

function patch(state, diff) {
  const next = {...state};
  const add = diff["+"] || {};
  const remove = diff["-"] || {};
  if (add.s !== undefined) next.state = add.s;
  if (add.c) next.context = typeof add.c === "string" ? {...state.context, id: add.c} : {...state.context, ...add.c};
  if (add.lc) next.last_changed = next.last_updated = iso(add.lc);
  else if (add.lu) next.last_updated = iso(add.lu);
  if (add.a || remove.a) {
    next.attributes = {...state.attributes, ...add.a};
    for (const key of remove.a || []) delete next.attributes[key];
  }
  return next;
}

function release(unsubscribe) {
  if (typeof unsubscribe !== "function") return;
  try {
    Promise.resolve(unsubscribe()).catch(() => {});
  } catch {
    // The connection is gone; nothing is left to release.
  }
}

function receive(hub, sub, message) {
  const events = [];
  const emit = (entityId, state, timeFired) => {
    events.push({time_fired: timeFired, data: {entity_id: entityId, new_state: state, old_state: hub.states.get(entityId) || null}});
    hub.states.set(entityId, state);
  };
  for (const [entityId, compact] of Object.entries(message?.a || {})) {
    const state = expand(entityId, compact);
    const known = hub.states.get(entityId);
    // The first message is the snapshot: it reports no change for an entity
    // seen for the first time, nor for one a renewed subscription repeats.
    if (known === undefined && !sub.primed) hub.states.set(entityId, state);
    else if (known?.last_updated !== state.last_updated) emit(entityId, state, state.last_updated);
  }
  if (!sub.primed) {
    sub.primed = true;
    for (const entityId of sub.ids) {
      const known = hub.states.get(entityId);
      if (known && !message?.a?.[entityId]) emit(entityId, null, known.last_updated);
    }
  }
  for (const [entityId, diff] of Object.entries(message?.c || {})) {
    const known = hub.states.get(entityId);
    if (known) {
      const state = patch(known, diff);
      emit(entityId, state, state.last_updated);
    }
  }
  for (const entityId of message?.r || []) {
    const known = hub.states.get(entityId);
    if (known) emit(entityId, null, known.last_updated);
  }
  for (const event of events) {
    for (const [listener, ids] of [...hub.listeners]) {
      if (!hub.listeners.has(listener) || !ids.has(event.data.entity_id)) continue;
      // One failing card must not keep the event from the others.
      try { listener(event); } catch (err) { console.error("C300X state event handler failed", err); }
    }
  }
}

function open(connection, hub, ids) {
  const sub = {ids, primed: false, unsubscribe: null, dropped: false};
  hub.sub = sub;
  for (const entityId of [...hub.states.keys()]) if (!ids.includes(entityId)) hub.states.delete(entityId);
  let subscribed;
  try {
    subscribed = Promise.resolve(connection.subscribeMessage(
      (message) => { if (hub.sub === sub) receive(hub, sub, message); },
      {type: "subscribe_entities", entity_ids: ids},
    ));
  } catch (err) {
    hub.sub = null;
    console.warn("C300X state subscription failed", err);
    return;
  }
  subscribed.then((unsubscribe) => {
    if (sub.dropped) release(unsubscribe);
    else sub.unsubscribe = unsubscribe;
  }).catch((err) => {
    // The next change of the followed entities tries again.
    if (hub.sub === sub) hub.sub = null;
    console.warn("C300X state subscription failed", err);
  });
}

function close(hub) {
  const sub = hub.sub;
  hub.sub = null;
  if (!sub) return;
  sub.dropped = true;
  release(sub.unsubscribe);
}

// While the connection is down a renewal would only fail, and the running
// subscription is renewed by the connection itself: wait for it to be ready.
function waitForReady(connection, hub) {
  if (hub.waiting || typeof connection.addEventListener !== "function") return;
  hub.waiting = true;
  const ready = () => {
    connection.removeEventListener?.("ready", ready);
    hub.waiting = false;
    schedule(connection, hub);
  };
  connection.addEventListener("ready", ready);
}

// Cards attach, detach and change their entities in bursts: one renewal per
// burst keeps it to one subscription command.
function sync(connection, hub) {
  hub.queued = false;
  if (connection.connected === false) {
    waitForReady(connection, hub);
    return;
  }
  const ids = [...new Set([...hub.listeners.values()].flatMap((set) => [...set]))].sort();
  const key = ids.join(" ");
  if (hub.sub && key === hub.key) return;
  close(hub);
  hub.key = key;
  // An empty `entity_ids` would subscribe to every entity.
  if (!ids.length) {
    hub.states.clear();
    if (hubs.get(connection) === hub) hubs.delete(connection);
    return;
  }
  open(connection, hub, ids);
}

function schedule(connection, hub) {
  if (hub.queued) return;
  hub.queued = true;
  queueMicrotask(() => sync(connection, hub));
}

// Follows the entity ids `followed` on `connection` for `listener`. Returns the function
// that releases it; the subscription ends with the last listener.
export function c300xSubscribeStateChanged(connection, followed, listener) {
  let hub = hubs.get(connection);
  if (!hub) {
    hub = {listeners: new Map(), states: new Map(), sub: null, key: "", queued: false, waiting: false};
    hubs.set(connection, hub);
  }
  hub.listeners.set(listener, entityIds(followed));
  schedule(connection, hub);
  return () => {
    if (hub.listeners.delete(listener)) schedule(connection, hub);
  };
}
