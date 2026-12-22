import assert from "node:assert/strict";

// Home Assistant gives the card a new `hass` for every state change of the
// instance and keeps the identity of what did not change. The card must do
// nothing for a change it does not read and everything for one it does.
export async function checkHassUpdates(page) {
  await page.reload();
  await page.waitForFunction(() => window.lab?.listeners.size);
  await page.evaluate(() => {
    // No preview stream: this check is about what the card shows.
    lab.quiet = (card) => { card._ensureDoorbellPreview = async () => {}; return card; };
    lab.now = { ...lab.hass, states: { ...lab.hass.states } };
    for (let index = 0; index < 50; index++) {
      lab.now.entities[`sensor.other_${index}`] = { device_id: "elsewhere", platform: "other" };
      lab.now.states[`sensor.other_${index}`] = { state: "0", attributes: {} };
    }
    lab.now.entities["sensor.next_station"] = { platform: "bticino_c300x", config_entry_id: "entry-two" };
    // As Home Assistant does it: a new hass with new objects for what changed,
    // the rest kept, and the state subscription reports the change. (These
    // states carry no timestamps, so the subscription comes second here.)
    lab.push = (states = {}, top = {}) => {
      const next = { ...lab.now, ...top, states: { ...lab.now.states } };
      for (const [id, state] of Object.entries(states)) {
        if (state) next.states[id] = state;
        else delete next.states[id];
      }
      lab.now = next;
      lab.card.hass = next;
      for (const [id, state] of Object.entries(states)) {
        for (const notify of [...next.connection.sink]) notify({ data: { entity_id: id, new_state: state || null } });
      }
    };
    lab.counted = async (run) => {
      const card = lab.card;
      const counts = { signature: 0, resolve: 0, render: 0, writes: 0 };
      const names = { signature: "_renderSignature", resolve: "_resolvedCameraEntityId", render: "_updateState" };
      for (const [key, name] of Object.entries(names)) {
        card[name] = function (...args) { counts[key]++; return Object.getPrototypeOf(card)[name].apply(card, args); };
      }
      const observer = new MutationObserver((records) => { counts.writes += records.length; });
      observer.observe(card.shadowRoot, { attributes: true, childList: true, characterData: true, subtree: true });
      try {
        await run();
        await new Promise(requestAnimationFrame);
        await new Promise(requestAnimationFrame);
        counts.writes += observer.takeRecords().length;
      } finally {
        observer.disconnect();
        for (const name of Object.values(names)) delete card[name];
      }
      return counts;
    };
    lab.shown = () => {
      const root = lab.card.shadowRoot;
      const action = root.querySelector(".row-action");
      const door = root.querySelector(".door-action");
      return { title: root.querySelector(".title").textContent, secondary: root.querySelector(".secondary").textContent,
        action: action.getAttribute("aria-label"), actionDisabled: action.disabled, doorDisabled: door.disabled,
        doorLabel: door.getAttribute("aria-label"), empty: root.querySelector(".empty").textContent };
    };
    lab.settled = async () => { await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame); return lab.shown(); };
    lab.cameraState = (attributes = {}, state = "idle") => ({ entity_id: lab.camera, state, attributes: {
      friendly_name: "Synthetic door", media_state: "idle", media_primary_action: "start_stream",
      door_entity_id: "button.synthetic_door", ...attributes } });
    lab.other = (index, value) => ({ [`sensor.other_${index}`]: { state: String(value), attributes: {} } });
    lab.card = lab.quiet(lab.mount());
    lab.card.hass = lab.now;
  });
  const settled = () => page.evaluate(() => lab.settled());
  const idle = await settled();
  assert.equal(idle.title, "Synthetic door");
  assert.equal(idle.doorDisabled, false);

  // Fifty state changes of other entities: no work at all, no frame, no write.
  const unrelated = await page.evaluate(() => lab.counted(() => {
    for (let index = 0; index < 50; index++) lab.push(lab.other(index, index + 1));
  }));
  assert.deepEqual(unrelated, { signature: 0, resolve: 0, render: 0, writes: 0 }, "unrelated state changes");
  assert.equal(await page.evaluate(() => lab.card._hass === lab.now), true, "the card still holds the newest hass");

  const otherStation = await page.evaluate(() => lab.counted(() => {
    lab.push({ "sensor.next_station": { state: "new", attributes: {} } });
  }));
  assert.deepEqual(otherStation, unrelated, "another station must not wake this card");

  // Ring start, answer and end.
  const label = (key) => page.evaluate((key) => lab.card._label(key), key);
  const ringing = await page.evaluate(() => lab.counted(() => lab.push({ [lab.camera]: lab.cameraState({
    media_state: "ring_pending", media_primary_action: "answer_ring", call_id: "abcd1234-1",
    call_state: "ringing", call_unit_name: "Garage" }, "streaming") })));
  assert.ok(ringing.render > 0 && ringing.writes > 0, "a ring renders");
  let shown = await settled();
  assert.equal(shown.title, "Synthetic door · Garage");
  assert.equal(shown.action, await label("answer"));
  assert.equal(shown.actionDisabled, false);
  await page.evaluate(() => lab.push({ [lab.camera]: lab.cameraState({
    media_state: "ring_active", media_primary_action: "hangup", call_id: "abcd1234-1",
    call_state: "answered", call_unit_name: "Garage", external_media_active: true }, "streaming") }));
  shown = await settled();
  assert.equal(shown.title, "Synthetic door · Garage");
  assert.notEqual(shown.action, await label("answer"), "an answered ring is no longer answerable");
  await page.evaluate(() => lab.push({ [lab.camera]: lab.cameraState() }));
  assert.deepEqual(await settled(), idle, "ring end");

  // Lock state and availability.
  await page.evaluate(() => lab.push({ "button.synthetic_door": { state: "unavailable", attributes: { unit_id: "20" } } }));
  assert.equal((await settled()).doorDisabled, true, "unavailable lock");
  await page.evaluate(() => lab.push({ "button.synthetic_door": { state: "unknown", attributes: { unit_id: "20", lock_name: "Gate" } } }));
  shown = await settled();
  assert.deepEqual([shown.doorDisabled, shown.doorLabel], [false, "Gate"], "lock back, with its new name");
  await page.evaluate(() => lab.push({ [lab.camera]: lab.cameraState({}, "unavailable") }));
  assert.equal((await settled()).actionDisabled, true, "unavailable camera");
  await page.evaluate(() => lab.push({ [lab.camera]: null }));
  assert.equal((await settled()).actionDisabled, true, "removed camera");
  await page.evaluate(() => lab.push({ [lab.camera]: lab.cameraState({ friendly_name: "Front gate" }) }));
  shown = await settled();
  assert.deepEqual([shown.title, shown.actionDisabled], ["Front gate", false], "camera back, renamed");

  // A renamed entity id: the registry is a new object, the saved id is gone.
  await page.evaluate(() => {
    lab.registry = lab.now.entities;
    const { [lab.camera]: entry, ...rest } = lab.registry;
    lab.push({ [lab.camera]: null, "camera.renamed": lab.cameraState() }, { entities: { ...rest, "camera.renamed": entry } });
  });
  shown = await settled();
  assert.equal(shown.secondary, await label("unavailable"), "the old id no longer resolves");
  await page.evaluate(() => lab.push({ "camera.renamed": null, [lab.camera]: lab.cameraState() }, { entities: lab.registry }));
  assert.deepEqual(await settled(), { ...idle, doorLabel: "Gate" }, "registry restored");

  // Dashboard language, and any other top-level key.
  await page.evaluate(() => lab.push({}, { language: "en" }));
  shown = await settled();
  assert.notEqual(shown.empty, idle.empty);
  assert.equal(shown.empty, await label("no_active_door_call"));
  await page.evaluate(() => lab.push({}, { language: "de" }));
  assert.equal((await settled()).empty, idle.empty);
  for (const top of [{ themes: { darkMode: true } }, { locale: { language: "de" } }, { user: { id: "u" } },
    { config: { time_zone: "Europe/Rome" } }, { services: {} }, { devices: { ...(await page.evaluate(() => lab.now.devices)) } },
    { connected: true }, { selectedTheme: null }]) {
    const counts = await page.evaluate((top) => lab.counted(() => lab.push({}, top)), top);
    assert.ok(counts.signature > 0, `top-level ${Object.keys(top)[0]} is looked at`);
  }

  // A new connection: the state subscription moves to it.
  const moved = await page.evaluate(async () => {
    const before = lab.listeners.size;
    const fresh = new Set();
    lab.push({}, { connection: lab.connectionWith(fresh) });
    await lab.settled();
    return { before, old: lab.listeners.size, fresh: fresh.size };
  });
  assert.deepEqual(moved, { before: 1, old: 0, fresh: 1 });

  // An entity the registry gains later is followed from then on.
  const readiness = "sensor.synthetic_readiness";
  await page.evaluate((readiness) => lab.push({ [readiness]: { state: "ready", attributes: {} } }, { entities: { ...lab.now.entities,
    [readiness]: { device_id: "device-one", platform: "bticino_c300x", translation_key: "media_readiness" } } }), readiness);
  await settled();
  const readinessClass = () => page.evaluate(() => [...lab.card.shadowRoot.querySelector(".readiness").classList].sort().join(" "));
  assert.match(await readinessClass(), /\bready\b/);
  await page.evaluate((readiness) => lab.push({ [readiness]: { state: "blocked", attributes: {} } }), readiness);
  await settled();
  assert.match(await readinessClass(), /\bblocked\b/);

  // The set follows the configuration: a camera of another integration.
  await page.evaluate(() => {
    lab.push({ "camera.foreign": { state: "idle", attributes: { friendly_name: "Foreign" } } },
      { entities: { ...lab.now.entities, "camera.foreign": { device_id: "elsewhere", platform: "other" } } });
    lab.card = lab.quiet(lab.mount({ entity: "camera.foreign" }));
    lab.card.hass = lab.now;
  });
  assert.equal((await settled()).title, "Foreign");
  await page.evaluate(() => lab.push({ "camera.foreign": { state: "idle", attributes: { friendly_name: "Foreign two" } } }));
  assert.equal((await settled()).title, "Foreign two");
  assert.deepEqual(await page.evaluate(() => lab.counted(() => lab.push(lab.other(1, "again")))),
    { signature: 0, resolve: 0, render: 0, writes: 0 }, "unrelated change on a foreign camera card");
  // Back on the station camera the foreign one is no longer read.
  // (The first object after a new configuration is always looked at.)
  await page.evaluate(() => {
    lab.card.setConfig({ entity: lab.camera, mode: "doorstation", ringback_tone: false });
    lab.push(lab.other(3, "after config"));
    return lab.settled();
  });
  assert.deepEqual(await page.evaluate(() => lab.counted(() => lab.push({ "camera.foreign": { state: "idle", attributes: {} } }))),
    { signature: 0, resolve: 0, render: 0, writes: 0 }, "a camera the configuration dropped");

  // An outdoor unit's card reads its station's camera too.
  await page.evaluate(() => {
    lab.push({ "camera.front_unit": { state: "idle", attributes: { unit_id: "20", friendly_name: "Front", supported_features: 2 } },
      [lab.camera]: lab.cameraState() },
    { entities: { ...lab.now.entities, "camera.front_unit": { device_id: "front-unit", platform: "bticino_c300x", translation_key: "unit_camera" } } });
    lab.card = lab.quiet(lab.mount({ entity: "camera.front_unit" }));
    lab.card.hass = lab.now;
  });
  const unitIdle = await settled();
  assert.equal(unitIdle.title, "Front");
  assert.deepEqual(await page.evaluate(() => lab.counted(() => {
    for (let index = 0; index < 50; index++) lab.push(lab.other(index, `unit ${index}`));
  })), { signature: 0, resolve: 0, render: 0, writes: 0 }, "unrelated state changes on an outdoor unit card");
  await page.evaluate(() => lab.push({ [lab.camera]: lab.cameraState({}, "unavailable") }));
  shown = await settled();
  assert.notDeepEqual(shown, unitIdle, "the station camera's state reaches the unit card");
  assert.equal(shown.secondary, await label("unavailable"));
  await page.evaluate(() => lab.push({ [lab.camera]: lab.cameraState() }));
  assert.deepEqual(await settled(), unitIdle);

  // A card that was detached looks at the next object whatever it holds.
  const reattached = await page.evaluate(async () => {
    const mount = lab.card.parentElement;
    lab.card.remove();
    await new Promise((done) => setTimeout(done));
    mount.append(lab.card);
    return lab.counted(() => lab.push(lab.other(2, "after attach")));
  });
  assert.ok(reattached.signature > 0, "first update after attaching");
  await page.evaluate(() => { lab.card = lab.mount(); });
}
