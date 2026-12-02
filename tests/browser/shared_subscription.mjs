import assert from "node:assert/strict";

// Three cards on one dashboard: one state_changed subscription on the
// connection, every card still gets its events, the last card releases it.
export async function checkSharedSubscription(page) {
  await page.reload();
  await page.waitForFunction(() => window.lab?.listeners.size);
  const result = await page.evaluate(async () => {
    const frame = () => new Promise(requestAnimationFrame);
    const settle = async () => { await new Promise((done) => setTimeout(done)); await frame(); await frame(); };
    let subscriptions = 0;
    const subscribeEvents = lab.hass.connection.subscribeEvents;
    const count = (connection) => ({ ...connection, subscribeEvents: (...args) => { subscriptions++; return subscribeEvents(...args); } });
    lab.card.remove();
    await settle();
    const steps = { afterRemove: lab.listeners.size };
    let hass = { ...lab.hass, connection: count(lab.hass.connection), states: { ...lab.hass.states } };
    const cards = [0, 1, 2].map(() => {
      const card = document.createElement("c300x-doorbell-call-card");
      card._ensureDoorbellPreview = async () => {};
      card.setConfig({ entity: lab.camera, mode: "doorstation", ringback_tone: false });
      card.hass = hass;
      document.body.append(card);
      return card;
    });
    await settle();
    steps.threeCards = { subscriptions, listeners: lab.listeners.size };
    // The event comes before the hass update, as in Home Assistant.
    const ringing = { entity_id: lab.camera, state: "streaming", attributes: { friendly_name: "Synthetic door",
      media_state: "ring_pending", media_primary_action: "answer_ring", call_id: "abcd1234-1",
      call_state: "ringing", call_unit_name: "Garage" } };
    for (const notify of [...lab.listeners]) notify({ data: { entity_id: lab.camera, new_state: ringing } });
    await settle();
    steps.titles = cards.map((card) => card.shadowRoot.querySelector(".title").textContent);
    cards[0].remove();
    cards[1].remove();
    await settle();
    steps.oneCard = { subscriptions, listeners: lab.listeners.size };
    const idle = { ...ringing, state: "idle", attributes: { friendly_name: "Synthetic door", media_state: "idle",
      media_primary_action: "start_stream" } };
    for (const notify of [...lab.listeners]) notify({ data: { entity_id: lab.camera, new_state: idle } });
    await settle();
    steps.afterEnd = cards.map((card) => card.shadowRoot.querySelector(".title").textContent);
    // A new connection object (Home Assistant reconnected with a new one).
    const fresh = new Set();
    let freshSubscriptions = 0;
    hass = { ...hass, connection: { ...lab.hass.connection, subscribeEvents: async (callback) => {
      freshSubscriptions++; fresh.add(callback); return () => fresh.delete(callback); } } };
    document.body.append(cards[1]);
    cards[1].hass = hass;
    cards[2].hass = hass;
    await settle();
    steps.newConnection = { old: lab.listeners.size, fresh: fresh.size, freshSubscriptions };
    cards[1].remove();
    cards[2].remove();
    await settle();
    steps.noCard = { old: lab.listeners.size, fresh: fresh.size };
    lab.card = lab.mount();
    await settle();
    steps.remounted = lab.listeners.size;
    return steps;
  });
  assert.deepEqual(result, {
    afterRemove: 0,
    threeCards: { subscriptions: 1, listeners: 1 },
    titles: Array(3).fill("Synthetic door · Garage"),
    oneCard: { subscriptions: 1, listeners: 1 },
    // Detached cards are not updated; the remaining one is.
    afterEnd: ["Synthetic door · Garage", "Synthetic door · Garage", "Synthetic door"],
    newConnection: { old: 0, fresh: 1, freshSubscriptions: 1 },
    noCard: { old: 0, fresh: 0 },
    remounted: 1,
  });
  return result.threeCards.subscriptions;
}
