import assert from "node:assert/strict";

// The same instant as HA writes it into state objects and into state events.
const RING = ["2026-11-24T10:00:00.123456+00:00", "2026-11-24T10:00:00.123Z"];
const NEXT_RING = "2026-11-24T10:05:00.000Z";

async function setUp(page, { reload = true } = {}) {
  if (reload) {
    await page.reload();
    await page.waitForFunction(() => !!window.lab);
  }
  await page.evaluate(() => {
    sessionStorage.clear();
    lab.card._ensureDoorbellPreview = async () => {};
    lab.offers = 0;
    const subscribe = lab.hass.connection.subscribeMessage;
    lab.hass.connection.subscribeMessage = (callback, message) => {
      if (!lab.isOffer(message)) return subscribe(callback, message);
      lab.offers++;
      lab.provider = callback;
      return subscribe(callback, message);
    };
    lab.ring = (media_state, media_primary_action, last_changed) => {
      lab.hass.states[lab.camera] = { entity_id: lab.camera, state: "streaming", last_changed,
        attributes: { friendly_name: "Door", media_state, media_primary_action, call_id: "abcd1234-1" } };
      lab.card.hass = { ...lab.hass };
      return new Promise(requestAnimationFrame);
    };
    lab.button = () => {
      const button = lab.card.shadowRoot.querySelector(".row-action");
      return { label: button.getAttribute("aria-label"), disabled: button.disabled };
    };
    lab.hangUp = { label: lab.card._label("hang_up"), disabled: false };
    lab.busy = { label: lab.card._label("busy"), disabled: true };
    lab.stored = () => sessionStorage.getItem(`c300x_answered_ring:${lab.camera}`);
  });
}

async function answer(page) {
  await page.evaluate(async (ring) => {
    await lab.ring("ring_pending", "answer_ring", ring[0]);
    await lab.card._actions.handlePrimaryAction();
    await lab.ring("ring_active", "hangup", ring[1]);
  }, RING);
  await page.waitForFunction(() => lab.card._webrtc.running && lab.card._videoEl.readyState >= 2);
}

// The fixture page starts idle, which would end the ring; mount the card on
// the reloaded page with the ring state HA would have.
async function reloadDuringRing(page, lastChanged, callId) {
  const stored = await page.evaluate(() => lab.stored());
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
  await setUp(page, { reload: false });
  return page.evaluate(async ({ stored, lastChanged, callId }) => {
    if (stored) sessionStorage.setItem(`c300x_answered_ring:${lab.camera}`, stored);
    lab.hass.states[lab.camera] = { entity_id: lab.camera, state: "streaming", last_changed: lastChanged,
      attributes: { friendly_name: "Door", media_state: "ring_active", media_primary_action: "hangup", call_id: callId } };
    lab.card = lab.mount();
    lab.card._ensureDoorbellPreview = async () => {};
    await new Promise(requestAnimationFrame);
    return { stored: lab.stored() === stored };
  }, { stored, lastChanged, callId });
}

const settle = (page) => page.evaluate(() => new Promise((done) => setTimeout(done, 300)));

export async function checkLateAudioRing(page) {
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
  await page.evaluate(() => {
    sessionStorage.clear();
    const h = lab.hass;
    h.entities = {...h.entities, "camera.front_unit": {...h.entities[lab.camera],
      device_id: "front-unit", translation_key: "unit_camera"}};
    h.states = {...h.states, "camera.front_unit": {state: "idle", attributes: {unit_id: "20"}},
      [lab.camera]: {state: "streaming", attributes: {media_state: "ring_preview_active", media_primary_action: "answer_ring",
        call_id: "abcdef01-5", call_kind: "ring", call_state: "ringing", call_attribution: "caller_frame", call_unit: "20",
        call_media_unit_confirmed: true}}};
    lab.card.hass = {...h};
  });
  await page.waitForFunction(() => lab.card._lifecycle.ringPreviewActive && lab.card._videoEl.videoWidth > 0);
  await page.evaluate(() => {
    const h = lab.hass;
    h.states = {...h.states, "camera.front_unit": {state: "idle", attributes: {unit_id: "20", video: false}}};
    lab.card.hass = {...h};
  });
  await page.waitForFunction(() => !lab.peers.size && lab.card._videoEl.hidden);
  assert.deepEqual(await page.evaluate(() => lab.calls), []);
  await page.evaluate(() => { lab.withAudio = true; lab.card._actionButtonEl.click(); });
  await page.waitForFunction(async () => {
    const card = lab.card, player = card._videoEl;
    if (!card._lifecycle.doorbellAnswered || !player.srcObject || player.paused || player.muted
      || player.srcObject.getVideoTracks().length || !player.srcObject.getAudioTracks().length) return false;
    const reports = await card._webrtc.pc.getStats();
    return [...reports.values()].some(r => r.type === "inbound-rtp" && r.kind === "audio" && r.totalAudioEnergy > 0)
      && player.currentTime > 0.1;
  });
  assert.deepEqual(await page.evaluate(() => lab.calls.map(c => [c.service, c.data.call_id])), [["answer_call", "abcdef01-5"]]);
}

async function checkUnidentifiedAudioRing(page, preview) {
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
  await page.evaluate((preview) => {
    sessionStorage.clear();
    if (!preview) lab.card._ensureDoorbellPreview = async () => {};
    const h = lab.hass;
    h.entities = {...h.entities, "camera.front_unit": {...h.entities[lab.camera],
      device_id: "front-unit", translation_key: "unit_camera"}};
    h.states = {...h.states, "camera.front_unit": {state: "idle", attributes: {unit_id: "20", video: false}},
      [lab.camera]: {state: "streaming", attributes: {media_state: preview ? "ring_preview_active" : "ring_pending",
        media_primary_action: "answer_ring", call_id: "abcdef01-6", call_kind: "ring", call_state: "ringing",
        call_attribution: "default_fallback", call_unit: "20"}}};
    lab.card.hass = {...h};
  }, preview);
  if (preview) await page.waitForFunction(() => lab.card._lifecycle.ringPreviewActive && lab.card._videoEl.videoWidth > 0);
  await page.waitForFunction(() => {
    const button = lab.card.shadowRoot.querySelector(".row-action");
    return button.checkVisibility() && !button.disabled && button.getAttribute("aria-label") === lab.card._label("answer");
  }, {timeout: 3000});
  await page.evaluate(() => {
    lab.source.captureStream = () => new MediaStream();
    lab.withAudio = true;
    lab.card._actionButtonEl.click();
  });
  await page.waitForFunction(() => lab.calls.some(c => c.service === "answer_call"));
  await page.evaluate(() => {
    const h = lab.hass, attrs = h.states[lab.camera].attributes;
    h.states = {...h.states, [lab.camera]: {state: "streaming", attributes: {...attrs, media_state: "ring_active",
      media_primary_action: "hangup", call_state: "answered"}}};
    lab.card.hass = {...h};
  });
  await page.waitForFunction(async () => {
    const c = lab.card, el = c._videoEl, pc = c._webrtc.pc;
    if (c._transitionWebrtc || !c._lifecycle.doorbellAnswered || !pc || el.paused || el.muted || el.currentTime < 0.1
      || el.srcObject?.getVideoTracks().length || !el.srcObject?.getAudioTracks().length) return false;
    const tx = pc.getTransceivers();
    return tx.some(t => t.receiver.track.kind === "video" && t.currentDirection === "inactive")
      && tx.some(t => t.currentDirection === "sendrecv" && t.sender.track === c._micStream?.getAudioTracks()[0]
        && t.sender.track?.readyState === "live")
      && [...(await pc.getStats()).values()].some(r => r.type === "inbound-rtp" && r.kind === "audio" && r.totalAudioEnergy > 0);
  }, {timeout: 8000});
  await page.waitForFunction(() => {
    const label = lab.card.shadowRoot.querySelector(".empty");
    return label.checkVisibility() && label.textContent === "Verbunden, nur Ton";
  }, {timeout: 3000});
  assert.deepEqual(await page.evaluate(() => lab.calls.map(c => [c.service, c.data.call_id])), [["answer_call", "abcdef01-6"]]);
}

export async function checkAnsweredRing(page) {
  // A dropped peer keeps the hang-up and connects once more.
  await setUp(page);
  await answer(page);
  assert.deepEqual(await page.evaluate(() => lab.button()), await page.evaluate(() => lab.hangUp));
  await page.evaluate(() => lab.provider({ type: "closed", reason: "closed" }));
  await settle(page);
  assert.deepEqual(await page.evaluate(() => lab.button()), await page.evaluate(() => lab.hangUp),
    "first drop");
  await page.waitForFunction(() => lab.offers === 2 && lab.card._webrtc.running
    && lab.card._lifecycle.doorbellAnswered);
  assert.ok(await page.evaluate(() => !!lab.stored()), "answered ring was not remembered");
  await page.evaluate(() => lab.provider({ type: "closed", reason: "closed" }));
  await settle(page);
  const afterSecondDrop = await page.evaluate(() => ({ offers: lab.offers, running: lab.card._webrtc.running,
    button: lab.button() }));
  assert.deepEqual(afterSecondDrop, { offers: 2, running: false,
    button: await page.evaluate(() => lab.hangUp) }, "second drop");
  await page.evaluate(() => { lab.calls.length = 0; lab.card.shadowRoot.querySelector(".row-action").click(); });
  await page.waitForFunction(() => lab.calls.some((call) => call.service === "hangup_call"));

  // A reload within the same ring finds the answered call again.
  await setUp(page);
  await answer(page);
  const reloaded = await reloadDuringRing(page, RING[1], "abcd1234-1");
  assert.equal(reloaded.stored, true, "answered ring not kept over the reload");
  await page.waitForFunction(() => lab.offers === 1 && lab.card._webrtc.running);
  assert.deepEqual(await page.evaluate(() => lab.button()), await page.evaluate(() => lab.hangUp));

  // The stored answer is for that ring only: the next ring answered elsewhere is busy here.
  await reloadDuringRing(page, NEXT_RING, "abcd1234-2");
  await settle(page);
  assert.deepEqual(await page.evaluate(() => ({ offers: lab.offers, button: lab.button() })),
    { offers: 0, button: await page.evaluate(() => lab.busy) }, "next ring");

  // The ring end forgets the answer.
  assert.equal(await page.evaluate(() => {
    lab.hass.states[lab.camera] = { entity_id: lab.camera, state: "idle",
      attributes: { friendly_name: "Door", media_state: "idle", media_primary_action: "start_stream" } };
    lab.card.hass = { ...lab.hass };
    return sessionStorage.getItem(`c300x_answered_ring:${lab.camera}`);
  }), null);

  // A ring another client answered stays busy and cannot be hung up here.
  await setUp(page);
  const elsewhere = await page.evaluate(async (ring) => {
    await lab.ring("ring_pending", "answer_ring", ring[0]);
    await lab.ring("ring_active", "hangup", ring[1]);
    lab.calls.length = 0;
    await lab.card._actions.handlePrimaryAction();
    return { button: lab.button(), calls: lab.calls.length, stored: lab.stored() };
  }, RING);
  assert.deepEqual(elsewhere, { button: await page.evaluate(() => lab.busy), calls: 0, stored: null });
  await checkLateAudioRing(page);
  await checkUnidentifiedAudioRing(page, true);
  await checkUnidentifiedAudioRing(page, false);
  await page.evaluate(() => sessionStorage.clear());
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
}
