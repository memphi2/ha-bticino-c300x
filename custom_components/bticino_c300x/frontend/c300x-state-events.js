// One `state_changed` subscription per Home Assistant connection, shared by
// every card on the page. Each card filters the events for its own entities.
// Home Assistant's connection renews the subscription after a reconnect; a
// new connection object gets its own.
const hubs = new WeakMap();

function open(connection, hub) {
  const deliver = (event) => {
    for (const listener of [...hub.listeners]) {
      // Each card had its own subscription before: one failing card must not
      // keep the event from the others.
      try { listener(event); } catch (err) { console.error("C300X state event handler failed", err); }
    }
  };
  let subscribed;
  try {
    subscribed = Promise.resolve(connection.subscribeEvents(deliver, "state_changed"));
  } catch (err) {
    console.warn("C300X state subscription failed", err);
    return;
  }
  hub.opening = subscribed;
  subscribed.then((unsubscribe) => {
    if (hub.opening !== subscribed) return;
    hub.opening = null;
    if (hub.listeners.size) hub.unsubscribe = unsubscribe;
    else if (typeof unsubscribe === "function") unsubscribe();
  }).catch((err) => {
    // The next card that subscribes on this connection tries again.
    if (hub.opening === subscribed) hub.opening = null;
    console.warn("C300X state subscription failed", err);
  });
}

// Returns the function that releases this listener. The subscription ends
// with the last listener of the connection.
export function c300xSubscribeStateChanged(connection, listener) {
  let hub = hubs.get(connection);
  if (!hub) {
    hub = { listeners: new Set(), opening: null, unsubscribe: null };
    hubs.set(connection, hub);
  }
  hub.listeners.add(listener);
  if (!hub.opening && !hub.unsubscribe) open(connection, hub);
  return () => {
    if (!hub.listeners.delete(listener) || hub.listeners.size) return;
    if (hubs.get(connection) === hub) hubs.delete(connection);
    const unsubscribe = hub.unsubscribe;
    hub.unsubscribe = null;
    if (typeof unsubscribe === "function") unsubscribe();
  };
}
