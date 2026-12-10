import assert from "node:assert/strict";

const SENTENCES = ["Bitte warten, ich komme.", "Bitte das Paket vor die Tür legen, danke."];

// A ring at the station card with quick replies: the sentences are buttons
// under the picture, a tap calls reply_to_call for the ringing call, and the
// footer says what happens.
export async function checkQuickReplies(page, artifacts) {
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
  await page.setViewport({ width: 420, height: 700 });
  const idle = await page.evaluate(async (sentences) => {
    sessionStorage.clear();
    lab.hass.services = { bticino_c300x: { reply_to_call: {} } };
    lab.replies = [];
    lab.hass.callService = (domain, service, data, target, notify, response) => {
      if (service !== "reply_to_call") { lab.calls.push({ domain, service, data }); return Promise.resolve(); }
      return new Promise((resolve, reject) => lab.replies.push({ data, notify, response, resolve, reject }));
    };
    lab.card = lab.mount({ quick_replies: sentences });
    lab.card._ensureDoorbellPreview = async () => {};
    lab.row = () => lab.card.shadowRoot.querySelector(".quick-replies");
    lab.footer = () => {
      const line = lab.card.shadowRoot.querySelector(".secondary");
      return [line.textContent, line.classList.contains("error"), line.classList.contains("notice")];
    };
    lab.ringState = (call_state, call_id, media_state, action) => {
      lab.hass.states = { ...lab.hass.states, [lab.camera]: { state: "streaming", attributes: {
        friendly_name: "Synthetic door", media_state, media_primary_action: action, call_id, call_kind: "ring", call_state,
        quick_reply_supported: lab.replySupported !== false,
      } } };
      lab.card.hass = { ...lab.hass };
      return new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    };
    await new Promise(requestAnimationFrame);
    return lab.row().checkVisibility();
  }, SENTENCES);
  assert.equal(idle, false, "no ring: no reply buttons");

  const ringing = await page.evaluate(async () => {
    await lab.ringState("ringing", "abcdef01-7", "ring_pending", "answer_ring");
    const card = lab.card.shadowRoot.querySelector("ha-card").getBoundingClientRect();
    const media = lab.card.shadowRoot.querySelector(".media").getBoundingClientRect();
    const body = lab.card.shadowRoot.querySelector(".body").getBoundingClientRect();
    const buttons = [...lab.row().querySelectorAll("button")];
    return {
      texts: buttons.map((button) => button.textContent),
      inside: buttons.every((button) => {
        const box = button.getBoundingClientRect();
        return button.checkVisibility() && box.left >= card.left && box.right <= card.right + 0.5
          && box.top >= media.bottom && box.bottom <= body.top + 0.5 && box.height >= 32;
      }),
      enabled: buttons.every((button) => !button.disabled),
      answer: lab.card.shadowRoot.querySelector(".row-action").getAttribute("aria-label") === lab.card._label("answer"),
    };
  });
  assert.deepEqual(ringing, { texts: SENTENCES, inside: true, enabled: true, answer: true });
  await page.screenshot({ path: `${artifacts}/quick-replies-ringing.png` });

  // Tap: the action gets the call that rings and the sentence; the footer says it is being said.
  const sending = await page.evaluate(async () => {
    lab.row().querySelectorAll("button")[1].click();
    await new Promise(requestAnimationFrame);
    lab.row().querySelectorAll("button")[0].click();
    const { data, notify, response } = lab.replies[0];
    return { count: lab.replies.length, data, notify, response, footer: lab.footer(),
      disabled: [...lab.row().querySelectorAll("button")].every((button) => button.disabled) };
  });
  assert.deepEqual(sending, {
    count: 1, data: { device_id: "device-one", call_id: "abcdef01-7", message: SENTENCES[1] },
    notify: false, response: true, footer: ["Antwort wird dem Besucher gesagt…", false, true], disabled: true,
  });

  // Home Assistant answered the call to speak: the buttons go, the notice stays; then the call ends.
  const said = await page.evaluate(async () => {
    await lab.ringState("answered", "abcdef01-7", "ring_active", "hangup");
    const during = [lab.row().checkVisibility(), lab.footer()[0]];
    lab.replies[0].resolve({ response: { call_id: "abcdef01-7", played: true, duration: 2.4 } });
    await new Promise((done) => setTimeout(done, 50));
    return { during, footer: lab.footer(), calls: lab.calls.map((call) => call.service) };
  });
  assert.deepEqual(said, {
    during: [false, "Antwort wird dem Besucher gesagt…"], footer: ["Antwort gesagt", false, true], calls: [],
  });

  // A refused reply shows the action's own translated error and leaves the ring answerable.
  const refused = await page.evaluate(async () => {
    await lab.ringState("ringing", "abcdef01-8", "ring_pending", "answer_ring");
    lab.row().querySelectorAll("button")[0].click();
    await new Promise(requestAnimationFrame);
    lab.replies[1].reject({ message: "Die Sprachausgabe steht nicht bereit.", translation_key: "reply_speech_unavailable" });
    await new Promise((done) => setTimeout(done, 50));
    return { call: lab.replies[1].data.call_id, footer: lab.footer(),
      enabled: [...lab.row().querySelectorAll("button")].every((button) => !button.disabled && button.checkVisibility()) };
  });
  assert.deepEqual(refused, {
    call: "abcdef01-8", footer: ["Die Sprachausgabe steht nicht bereit.", true, false], enabled: true,
  });

  // A narrow card keeps every sentence inside: long ones are cut, the tooltip has them.
  await page.setViewport({ width: 260, height: 700 });
  const narrow = await page.evaluate(async () => {
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    const card = lab.card.shadowRoot.querySelector("ha-card").getBoundingClientRect();
    return [...lab.row().querySelectorAll("button")].map((button) => {
      const box = button.getBoundingClientRect();
      return [box.left >= card.left && box.right <= card.right + 0.5, button.title === button.textContent];
    });
  });
  assert.deepEqual(narrow, [[true, true], [true, true]]);
  await page.screenshot({ path: `${artifacts}/quick-replies-narrow.png` });

  // Without the option the ringing card has no row.
  const plain = await page.evaluate(async () => {
    lab.card = lab.mount();
    lab.card._ensureDoorbellPreview = async () => {};
    lab.card.hass = { ...lab.hass };
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    return lab.row().checkVisibility();
  });
  assert.equal(plain, false);

  // A station Home Assistant cannot speak to (its codec cannot be encoded) shows no buttons for a ring.
  const unsupported = await page.evaluate(async (sentences) => {
    lab.card = lab.mount({ quick_replies: sentences });
    lab.card._ensureDoorbellPreview = async () => {};
    lab.replySupported = false;
    await lab.ringState("ringing", "abcdef01-9", "ring_pending", "answer_ring");
    const hidden = !lab.row().checkVisibility() && !lab.row().querySelector("button");
    lab.replySupported = true;
    await lab.ringState("ringing", "abcdef01-9", "ring_pending", "answer_ring");
    return [hidden, lab.row().querySelectorAll("button").length];
  }, SENTENCES);
  assert.deepEqual(unsupported, [true, 2]);
  await page.setViewport({ width: 800, height: 600 });
  await page.evaluate(() => sessionStorage.clear());
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
}
