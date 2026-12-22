import assert from "node:assert/strict";

// The station card's event list: read from the recorder, folded under the
// footer, opened by a tap; without the option there is no list and no query.
export async function checkEventHistory(page, artifacts) {
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
  await page.setViewport({ width: 420, height: 900 });
  const folded = await page.evaluate(async () => {
    const at = (minutes) => new Date(Date.UTC(2026, 11, 18, 12, minutes)).toISOString();
    const entity = (device_id, translation_key) => ({ device_id, platform: "bticino_c300x", translation_key });
    lab.hass.entities = { ...lab.hass.entities, "event.synthetic_ring": entity("device-one", "ring"),
      "event.synthetic_front_door": entity("front-unit", "door") };
    lab.hass.devices["device-one"].name = "Synthetic";
    lab.hass.states = { ...lab.hass.states,
      "event.synthetic_ring": { state: at(5), attributes: { friendly_name: "Synthetic Station ring", event_type: "ring" } },
      "event.synthetic_front_door": { state: at(3), attributes: { friendly_name: "Front gate Door", event_type: "opened" } } };
    lab.hass.formatEntityAttributeValue = (state, attribute, value) => ({ ring: "Klingeln", opened: "Geöffnet" })[value];
    lab.historyQueries = [];
    const callWS = lab.hass.callWS;
    lab.hass.callWS = async (message) => {
      if (message.type !== "history/history_during_period") return callWS(message);
      lab.historyQueries.push(message);
      return {
        "event.synthetic_ring": [{ s: at(1), a: { event_type: "ring" } }, { s: at(5), a: { event_type: "ring" } }],
        "event.synthetic_front_door": [{ s: at(3), a: { event_type: "opened" } }],
      };
    };
    lab.card = lab.mount({ show_event_history: true });
    lab.card._ensureDoorbellPreview = async () => {};
    lab.details = () => lab.card.shadowRoot.querySelector(".event-history");
    await new Promise((done) => setTimeout(done, 50));
    const details = lab.details();
    return { visible: details.checkVisibility(), open: details.open, summary: details.querySelector("summary").textContent,
      queries: lab.historyQueries.map((message) => message.entity_ids) };
  });
  assert.deepEqual(folded, { visible: true, open: false, summary: "Ereignisse (3)",
    queries: [["event.synthetic_front_door", "event.synthetic_ring"]] });

  // A tap on the summary opens the list and reads the recorder again.
  await page.evaluate(() => lab.details().querySelector("summary").click());
  const opened = await page.evaluate(async () => {
    await new Promise((done) => setTimeout(done, 50));
    const card = lab.card.shadowRoot.querySelector("ha-card").getBoundingClientRect();
    const body = lab.card.shadowRoot.querySelector(".body").getBoundingClientRect();
    const items = [...lab.details().querySelectorAll("li")];
    return {
      open: lab.details().open, queries: lab.historyQueries.length,
      rows: items.map((item) => [...item.children].slice(1).map((field) => field.textContent)),
      inside: items.every((item) => {
        const box = item.getBoundingClientRect();
        return item.checkVisibility() && box.top >= body.bottom && box.bottom <= card.bottom + 0.5
          && box.left >= card.left && box.right <= card.right + 0.5;
      }),
      times: items.every((item) => item.querySelector("time").textContent.length > 0),
    };
  });
  assert.deepEqual(opened, { open: true, queries: 2, inside: true, times: true,
    rows: [["Klingeln", "Station ring"], ["Geöffnet", "Front gate Door"], ["Klingeln", "Station ring"]] });
  await page.screenshot({ path: `${artifacts}/event-history-open.png` });

  // Without the option: no list, no query.
  const plain = await page.evaluate(async () => {
    lab.historyQueries = [];
    lab.card = lab.mount();
    lab.card._ensureDoorbellPreview = async () => {};
    await new Promise((done) => setTimeout(done, 50));
    return [lab.details().checkVisibility(), lab.historyQueries.length];
  });
  assert.deepEqual(plain, [false, 0]);
  await page.setViewport({ width: 800, height: 600 });
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
}
