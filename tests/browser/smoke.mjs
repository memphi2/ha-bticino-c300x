import assert from "node:assert/strict";
import { createServer } from "node:http";
import { readFile, mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { resolve, dirname, sep } from "node:path";
import puppeteer from "puppeteer-core";
import { checkSnapshotLayout } from "./snapshot_layout.mjs";
import { checkEquipment } from "./equipment.mjs";
import { checkFixedWebRTC } from "./fixed_webrtc.mjs";
import { checkC100xControls } from "./c100x_controls.mjs";
import { checkMatchingPictureLayout } from "./matching_picture_layout.mjs";
import { checkMediaAvailability } from "./media_availability.mjs";
import { checkPendingMicrophone } from "./pending_microphone.mjs";
import { checkRingEndStart } from "./ring_end_start.mjs";
import { checkAnsweredRing } from "./answered_ring.mjs";
import { checkEditorFocus } from "./editor_focus.mjs";
import { checkReadinessKeyboard } from "./readiness_keyboard.mjs";
import { checkBlockedSound } from "./blocked_sound.mjs";
import { checkPictureControls } from "./picture_controls.mjs";
import { checkPictureUnits } from "./picture_units.mjs";
import { checkSteadyStreamStart } from "./steady_stream_start.mjs";
import { checkPictureShapeStart } from "./picture_shape_start.mjs";
import { checkModuleLoad } from "./module_load.mjs";
import { checkHassUpdates } from "./hass_updates.mjs";
import { checkSharedSubscription } from "./shared_subscription.mjs";
import { checkStillUntilLive } from "./still_until_live.mjs";
import { checkMicrophoneParallel } from "./microphone_parallel.mjs";
import { checkQuickReplies } from "./quick_replies.mjs";
import { checkEventHistory } from "./event_history.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const frontend = resolve(here, "../../custom_components/bticino_c300x/frontend");
const artifacts = resolve(here, "../../.artifacts/browser");
const server = createServer(async (request, response) => {
  const pathname = new URL(request.url, "http://127.0.0.1").pathname;
  if (pathname === "/favicon.ico") { response.writeHead(204).end(); return; }
  if (pathname === "/blank.html") {
    response.setHeader("Content-Type", "text/html");
    response.end("<!doctype html><title>Blank</title><body></body>");
    return;
  }
  let path;
  if (pathname === "/") path = resolve(here, "fixture.html");
  else if (pathname === "/fixture.mjs") path = resolve(here, "fixture.mjs");
  else if (pathname.startsWith("/frontend/")) {
    path = resolve(frontend, pathname.slice(10));
    if (!path.startsWith(frontend + sep) || !path.endsWith(".js")) path = null;
  }
  if (!path) { response.writeHead(404).end(); return; }
  try {
    response.setHeader("Content-Type", path.endsWith("html") ? "text/html" : "text/javascript");
    response.end(await readFile(path));
  } catch { response.writeHead(404).end(); }
});
await new Promise((done) => server.listen(0, "127.0.0.1", done));
const origin = `http://127.0.0.1:${server.address().port}`;
let browser;
try {
  browser = await puppeteer.launch({
    executablePath: process.env.CHROME_BIN || "/usr/bin/google-chrome", headless: true,
    args: ["--disable-background-networking", "--autoplay-policy=no-user-gesture-required",
      "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
      ...(process.env.CI ? ["--no-sandbox"] : [])],
  });
  const moduleLoad = await checkModuleLoad(browser, frontend);
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
  await page.setRequestInterception(true);
  page.on("request", (request) => {
    if (new URL(request.url()).origin === origin) request.continue();
    else { errors.push("Non-loopback request blocked"); request.abort(); }
  });
  await mkdir(artifacts, { recursive: true });
  await page.goto(origin);
  await page.waitForFunction(() => !!window.lab);
  const stationChoice = await page.evaluate(async () => {
    const card = document.createElement("c300x-doorbell-call-card");
    card.setConfig({ringback_tone: false});
    const second = "camera.offline_station";
    const entries = [[lab.camera, lab.hass.entities[lab.camera]], [second, {
      device_id: "offline-station", platform: "bticino_c300x", translation_key: "doorbell_camera",
    }]];
    document.body.append(card);
    const snapshots = [];
    try {
      for (const entities of [Object.fromEntries(entries), Object.fromEntries([...entries].reverse())]) {
        for (const offlineState of [{state: "unavailable", attributes: {}}, undefined]) {
          card.hass = {...lab.hass, language: "en", entities, states: {...lab.hass.states, [second]: offlineState}};
          await new Promise(requestAnimationFrame);
          snapshots.push({
            message: card.shadowRoot.querySelector(".secondary").textContent,
            doorDisabled: card.shadowRoot.querySelector(".door-action").disabled,
            mediaDisabled: card.shadowRoot.querySelector(".row-action").disabled,
          });
        }
      }
      return snapshots;
    } finally { card.remove(); }
  });
  assert.deepEqual(stationChoice, Array.from({length: 4}, () => ({
    message: "Choose a station camera in the card editor.", doorDisabled: true, mediaDisabled: true,
  })));
  await checkMediaAvailability(page, artifacts);
  await checkEquipment(page, artifacts);
  await checkFixedWebRTC(page);
  await checkC100xControls(page, artifacts);
  await checkPendingMicrophone(page);
  const microphoneStart = await checkMicrophoneParallel(page);
  await checkRingEndStart(page);
  await checkAnsweredRing(page);
  await checkQuickReplies(page, artifacts);
  await checkEventHistory(page, artifacts);
  await checkEditorFocus(page);
  await checkReadinessKeyboard(page);
  await checkBlockedSound(origin);
  await checkPictureControls(page);
  await checkPictureUnits(browser, origin);
  await checkHassUpdates(page);
  await checkSharedSubscription(page);
  const steadyStarts = await checkSteadyStreamStart(page);
  const stillFrames = await checkStillUntilLive(page);
  const pictureShapes = await checkPictureShapeStart(page);
  await checkMatchingPictureLayout(page, artifacts);
  await checkSnapshotLayout(page, artifacts);
  const assertFooterLayout = async (label) => {
    const failures = await page.evaluate(() => {
      const root = lab.card.shadowRoot;
      const outer = lab.card.getBoundingClientRect();
      const body = root.querySelector(".body");
      const bodyRect = body.getBoundingClientRect();
      const style = getComputedStyle(body);
      const top = bodyRect.top + parseFloat(style.paddingTop);
      const bottom = bodyRect.bottom - parseFloat(style.paddingBottom);
      const center = (top + bottom) / 2;
      const failures = [];
      if (document.documentElement.scrollWidth > innerWidth) failures.push("page overflow");
      const text = root.querySelector(".entity-text").getBoundingClientRect();
      const narrow = outer.width < 240;
      const rowRect = root.querySelector(".row-actions").getBoundingClientRect();
      const rowCenter = (rowRect.top + rowRect.bottom) / 2;
      if (narrow && (text.width <= 0 || text.height <= 0 || text.top < top - 1
        || text.left < outer.left || text.right > outer.right + 1)) failures.push("narrow footer text bounds");
      for (const selector of [".row-actions", ".device-actions"]) {
        const element = root.querySelector(selector);
        const rect = element.getBoundingClientRect();
        if (rect.width && rect.height) {
          if (Math.abs((rect.top + rect.bottom) / 2 - (narrow ? rowCenter : center)) > 1) {
            failures.push(`${selector} not vertically centered${narrow ? " in action row" : ""}`);
          }
          if (narrow && (rect.top < text.bottom - 1 || rect.bottom > bottom + 1)) failures.push(`${selector} not below text within footer`);
        }
      }
      const buttons = [...root.querySelectorAll("button")].filter((button) => button.getBoundingClientRect().width);
      for (const button of buttons) {
        const rect = button.getBoundingClientRect();
        if (rect.left < outer.left || rect.right > outer.right + 1 || rect.bottom > outer.bottom + 1) failures.push(button.className);
        if (!button.getAttribute("aria-label")) failures.push("missing accessible button label");
        for (const other of buttons) {
          if (other === button) continue;
          const otherRect = other.getBoundingClientRect();
          if (rect.left < otherRect.right && rect.right > otherRect.left
            && rect.top < otherRect.bottom && rect.bottom > otherRect.top) failures.push("overlapping buttons");
        }
        if (rect.left < text.right && rect.right > text.left
          && rect.top < text.bottom && rect.bottom > text.top) failures.push("button overlaps text");
      }
      return failures;
    });
    assert.deepEqual(failures, [], label);
  };
  for (const width of [240, 320, 390, 1024]) {
    await page.setViewport({ width, height: 800 });
    for (const language of ["de", "en", "es", "fr", "it"]) {
      await page.evaluate((language) => {
        lab.hass.language = language;
        lab.hass.states[lab.camera].attributes.friendly_name = "Synthetic very long door station name for layout testing";
        lab.card._error = "Synthetic long error message that must wrap without moving the door and light buttons below the text.";
        lab.card.hass = { ...lab.hass };
      }, language);
      await page.evaluate(() => new Promise(requestAnimationFrame));
      assert.equal(await page.evaluate(() => {
        const secondary = lab.card.shadowRoot.querySelector(".secondary");
        return secondary.offsetHeight > parseFloat(getComputedStyle(secondary).lineHeight);
      }), true, "Long status text did not wrap");
      await assertFooterLayout(`${width}px ${language}`);
    }
    await page.screenshot({ path: resolve(artifacts, `card-${width}.png`) });
  }
  await page.evaluate(async () => {
    const canvas = document.createElement("canvas");
    canvas.width = 320; canvas.height = 240;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#337799"; ctx.fillRect(0, 0, 320, 240);
    lab.previewUrl = URL.createObjectURL(await new Promise((done) => canvas.toBlob(done, "image/jpeg")));
    lab.hass.states[lab.camera].attributes.stream_snapshots = true;
    lab.card.hass = { ...lab.hass };
    lab.card._snapshots.showPreview(lab.previewUrl, 1800000000);
    await lab.card._snapshotEl.decode();
  });
  for (const width of [240, 320, 390, 1024]) {
    await page.setViewport({ width, height: 800 });
    for (const language of ["de", "en", "es", "fr", "it"]) {
      const result = await page.evaluate(async (language) => {
        lab.hass.language = language;
        lab.card.hass = { ...lab.hass };
        await new Promise(requestAnimationFrame);
        const image = lab.card._snapshotEl;
        const rect = image.getBoundingClientRect();
        const media = lab.card.shadowRoot.querySelector(".media").getBoundingClientRect();
        // The time is written as in the saved pictures, the same in every language.
        const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { hourCycle: "h23", year: "numeric",
          month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
          ...(lab.hass.config?.time_zone ? { timeZone: lab.hass.config.time_zone } : {}) })
          .formatToParts(new Date(1800000000000)).map(({ type, value }) => [type, value]));
        const expected = `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}`;
        return { text: image.getAttribute("aria-label"), expected,
          visible: !image.hidden, overlay: !!lab.card.shadowRoot.querySelector(".snapshot-label"),
          contained: rect.left >= media.left && rect.bottom <= media.bottom,
          top: Math.abs(rect.top - media.top), right: Math.abs(media.right - rect.right) };
      }, language);
      assert.ok(result.text.endsWith(result.expected));
      assert.equal(result.overlay, false);
      assert.equal(result.visible && result.contained, true, `${width}px ${language} snapshot bounds`);
      assert.ok(result.top < 1 && result.right < 1, `${width}px ${language} snapshot position`);
    }
    await page.screenshot({ path: resolve(artifacts, `snapshot-${width}.png`) });
  }
  await page.evaluate(() => {
    lab.card._snapshots.showPreview("", 0);
    URL.revokeObjectURL(lab.previewUrl);
    lab.hass.states[lab.camera].attributes.stream_snapshots = false;
    lab.card.hass = { ...lab.hass };
  });
  const click = async (selector) => { await page.evaluate((selector) => lab.card.shadowRoot.querySelector(selector).click(), selector); };
  for (const width of [320, 1024]) {
    await page.setViewport({ width, height: 800 });
    for (const [showDoor, showLight] of [[false, true], [true, false], [false, false], [true, true]]) {
      await page.evaluate(([showDoor, showLight]) => {
        lab.card.setConfig({ ...lab.card._config, show_door_unlock: showDoor, show_stair_light: showLight });
      }, [showDoor, showLight]);
      await page.evaluate(() => new Promise(requestAnimationFrame));
      const actual = await page.evaluate(() => {
        const root = lab.card.shadowRoot;
        return [".door-action", ".light-action", ".device-actions"].map((selector) => {
          const element = root.querySelector(selector);
          return getComputedStyle(element).display !== "none" && element.getBoundingClientRect().width > 0;
        });
      });
      assert.deepEqual(actual, [showDoor, showLight, showDoor || showLight]);
      await assertFooterLayout(`${width}px door=${showDoor} light=${showLight}`);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      const before = await page.evaluate(() => lab.calls.length);
      if (!showDoor) await click(".door-action");
      if (!showLight) await click(".light-action");
      assert.equal(await page.evaluate(() => lab.calls.length), before, "Hidden device action was executed");
      await page.screenshot({ path: resolve(artifacts, `buttons-${width}-${Number(showDoor)}-${Number(showLight)}.png`) });
    }
  }
  await click(".door-action");
  await click(".light-action");
  await page.waitForFunction(() => lab.calls.length === 2);
  assert.deepEqual(await page.evaluate(() => lab.calls.map((call) => call.data.entity_id)), ["button.synthetic_door", "button.synthetic_light"]);
  for (const [on, icon] of [[true, "mdi:lightbulb-on"], [false, "mdi:lightbulb-on-outline"]]) {
    await page.evaluate((on) => {
      lab.hass.states["button.synthetic_light"].attributes.stair_light_on = on;
      lab.card.hass = { ...lab.hass };
    }, on);
    await page.evaluate(() => new Promise(requestAnimationFrame));
    const light = await page.evaluate(() => {
      const element = lab.card.shadowRoot.querySelector(".light-action");
      return [element.classList.contains("active"), element.querySelector("ha-icon").getAttribute("icon"),
        element.disabled, lab.calls.length];
    });
    assert.deepEqual(light, [on, icon, false, 2]);
  }
  await page.evaluate(() => {
    lab.hass.states["button.synthetic_door"].state = "unavailable";
    lab.card.hass = { ...lab.hass };
  });
  await page.waitForFunction(() => lab.card.shadowRoot.querySelector(".door-action").disabled);
  await click(".door-action");
  assert.equal(await page.evaluate(() => lab.calls.length), 2);
  await page.evaluate(() => {
    lab.hass.states["button.synthetic_door"].state = "unknown";
    lab.hass.callService = async (domain, service, data) => {
      lab.calls.push({ domain, service, data });
      // Only the door press stays pending; other actions still complete.
      if (data?.entity_id === "button.synthetic_door") await new Promise((resolve) => { lab.releaseAction = resolve; });
    };
    lab.card.hass = { ...lab.hass };
  });
  await page.waitForFunction(() => !lab.card.shadowRoot.querySelector(".door-action").disabled);
  await click(".door-action");
  await click(".door-action");
  assert.equal(await page.evaluate(() => lab.calls.length), 3, "Pending action was sent twice");
  await page.evaluate(() => lab.releaseAction());
  await page.evaluate(() => {
    lab.card.setConfig({ ...lab.card._config, mode: "auto" });
    lab.card.hass = { ...lab.hass };
  });
  for (let cycle = 0; cycle < 2; cycle++) {
    const width = cycle === 0 ? 320 : 1024;
    await page.setViewport({ width, height: 800 });
    await click(".row-action");
    await page.waitForFunction(() => lab.card._videoEl.videoWidth === 320 && lab.card._videoEl.readyState >= 2);
    assert.equal(await page.evaluate(() => [...lab.card.shadowRoot.querySelectorAll("button")]
      .filter((button) => button.getBoundingClientRect().width).length), 5);
    if (cycle === 0) {
      await page.setViewport({ width: 240, height: 800 });
      await assertFooterLayout("240px with all five controls");
      await page.screenshot({ path: resolve(artifacts, "stream-compact-controls.png") });
      await page.setViewport({ width, height: 800 });
    } else {
      await page.evaluate(() => { document.querySelector("#mount").style.width = "240px"; });
      await assertFooterLayout("240px dashboard card in a wide viewport");
      await page.screenshot({ path: resolve(artifacts, "stream-narrow-column.png") });
      await page.evaluate(() => { document.querySelector("#mount").style.width = ""; });
    }
    await assertFooterLayout(`${width}px streaming with microphone and Home Call`);
    const pixels = await page.evaluate(() => {
      const canvas = document.createElement("canvas"); canvas.width = 320; canvas.height = 240;
      const ctx = canvas.getContext("2d"); ctx.drawImage(lab.card._videoEl, 0, 0);
      return [...ctx.getImageData(80, 80, 1, 1).data];
    });
    assert.ok(pixels[0] > 150 && pixels[1] > 150 && pixels[2] < 100, "Video has no expected synthetic pixels");
    const frames = await page.evaluate(() => lab.card._videoEl.getVideoPlaybackQuality().totalVideoFrames);
    await page.waitForFunction((before) => lab.card._videoEl.getVideoPlaybackQuality().totalVideoFrames > before + 1, {}, frames);
    assert.equal(await page.evaluate(() => {
      const rect = lab.card._videoEl.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && rect.right <= innerWidth
        && getComputedStyle(lab.card._videoEl).objectFit === "contain"
        && document.documentElement.scrollWidth <= innerWidth;
    }), true);
    await page.screenshot({ path: resolve(artifacts, `stream-${width}.png`) });
    await click(".mic-action");
    assert.equal(await page.evaluate(() => lab.card._micStream.getAudioTracks()[0].enabled), false);
    await click(".mic-action");
    assert.equal(await page.evaluate(() => lab.card._micStream.getAudioTracks()[0].enabled), true);
    await click(".row-action");
    await page.waitForFunction(() => !lab.card._webrtc.running && lab.peers.size === 0);
    assert.equal(await page.evaluate(() => lab.card._videoEl.srcObject), null);
  }
  await click(".row-action");
  await page.waitForFunction(() => lab.card._videoEl.readyState >= 2);
  await page.evaluate(() => {
    lab.oldTracks = [...lab.card._micStream.getTracks(), ...lab.card._webrtc.remoteStream.getTracks()];
    lab.card.setConfig({ ...lab.card._config, name: "Reconfigured door" });
    lab.card.hass = { ...lab.hass };
  });
  await page.waitForFunction(() => lab.peers.size === 0 && lab.listeners.size === 1);
  assert.equal(await page.evaluate(() => lab.oldTracks.every((track) => track.readyState === "ended")), true);
  assert.equal(await page.evaluate(() => lab.card._videoEl.srcObject), null);
  await click(".row-action");
  await page.waitForFunction(() => lab.card._videoEl.readyState >= 2);
  await page.evaluate(() => {
    lab.oldTracks = [...lab.card._micStream.getTracks(), ...lab.card._webrtc.remoteStream.getTracks()];
    lab.card.remove();
  });
  await page.waitForFunction(() => lab.peers.size === 0 && lab.listeners.size === 0);
  assert.equal(await page.evaluate(() => lab.oldTracks.every((track) => track.readyState === "ended")), true);
  assert.deepEqual(errors, []);
  console.log(`Steady stream start (snapshot -> starting -> playing, microphone notice): ${steadyStarts.join(", ")}`);
  console.log(`Picture frame at 468 px, first stream in the browser and the next:\n  ${pictureShapes.join("\n  ")}`);
  console.log(`Still until live: the still stayed for ${stillFrames.stationFrames} (station) and ${stillFrames.unitFrames} (outdoor unit) frames of the start wait, no blank frame`);
  console.log(`Microphone and client configuration in parallel: offer ${microphoneStart.offerMs} ms after the click with a ${microphoneStart.microphoneMs} ms microphone and a ${microphoneStart.configMs} ms configuration reply; ${microphoneStart.cases.length} cases: ${microphoneStart.cases.join(", ")}`);
  console.log(`Module load: ${moduleLoad.requests} requests for ${moduleLoad.files} modules, each fetched and evaluated once`);
  console.log("Browser smoke passed: matching 5:3 snapshot/live at 4 widths inline/expanded with rendered edge pixels, 20 wrapped-text layouts, 8 button layouts, actions, RTC cycles, microphone, reconfigure and detach cleanup");
} finally {
  await browser?.close();
  await new Promise((done) => server.close(done));
}
