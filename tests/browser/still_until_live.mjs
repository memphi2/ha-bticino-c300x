import assert from "node:assert/strict";

// A view started from the idle still: the station needs one to two seconds to
// set the call up, and Home Assistant reports the start long before the first
// picture. The still stays for that wait and gives way to the first live
// picture, on plain HTTP without a microphone too.
const SETUP_MS = 400;

async function prepare(page, { still = true } = {}) {
  await page.reload();
  await page.waitForFunction(() => window.lab?.listeners.size);
  await page.evaluate(async ({ still, setup }) => {
    document.querySelector("#mount").style.height = "auto";
    // Plain HTTP: the browser has no microphone API at all.
    Object.defineProperty(navigator.mediaDevices, "getUserMedia", { value: undefined, configurable: true });
    const image = await new Promise((done) => lab.source.toBlob(done, "image/jpeg"));
    const now = Math.floor(Date.now() / 1000);
    const poster = still ? { stream_snapshots: true, snapshot_latest: "still-1", snapshot_captured_at: now - 60 } : {};
    const item = { id: "a".repeat(64), kind: "image", at: now - 60, expires_at: now + 3600, revision: "1" };
    lab.now = { ...lab.hass, language: "en", states: { ...lab.hass.states } };
    lab.now.entities = { ...lab.now.entities,
      "camera.front_unit": { device_id: "front-unit", platform: "bticino_c300x", translation_key: "unit_camera" } };
    lab.cameraState = (attributes = {}) => ({ entity_id: lab.camera, state: "idle", attributes: {
      friendly_name: "Synthetic door", media_state: "idle", media_primary_action: "start_stream", video_owner: "idle",
      door_entity_id: "button.synthetic_door", ...poster, ...attributes } });
    lab.now.states[lab.camera] = lab.cameraState();
    lab.now.states["camera.front_unit"] = { entity_id: "camera.front_unit", state: "idle",
      attributes: { friendly_name: "Front", unit_id: "20", supported_features: 2, ...poster } };
    lab.now.fetchWithAuth = async (url) => {
      const path = new URL(url, location.origin).pathname;
      if (path === "/api/bticino_c300x/snapshots/entry-one/latest") {
        return new Response(image, { headers: { "Content-Type": "image/jpeg", "X-Bticino-Snapshot-Id": "still-1" } });
      }
      if (path === "/api/bticino_c300x/media-history/entry-one") return Response.json({ items: [item], scope: { unit_id: "20" } });
      if (path === `/api/bticino_c300x/media-history/entry-one/${item.id}`) {
        return new Response(image, { headers: { "Content-Type": "image/jpeg" } });
      }
      throw new Error(`Unexpected fetch ${url}`);
    };
    // As Home Assistant: the event first, then the new hass with new objects.
    lab.report = (attributes) => {
      const state = lab.cameraState(attributes);
      for (const notify of [...lab.listeners]) notify({ data: { entity_id: lab.camera, new_state: state } });
      lab.now = { ...lab.now, states: { ...lab.now.states, [lab.camera]: state } };
      lab.card.hass = lab.now;
    };
    lab.outcome = "answer";
    const subscribe = lab.now.connection.subscribeMessage;
    lab.now.connection = { ...lab.now.connection, subscribeMessage: async (callback, message) => {
      if (message.type === "bticino_c300x/home_call/webrtc/offer") {
        // A Home Call rings the intercom first; it never brings a picture.
        const ringing = { media_state: "home_call_ringing", media_primary_action: "hangup", video_owner: "idle" };
        lab.report(ringing);
        await new Promise((done) => setTimeout(done, setup));
        const unsubscribe = await subscribe(callback, message);
        lab.report({ ...ringing, media_state: "home_call_active" });
        return unsubscribe;
      }
      if (message.type !== "camera/webrtc/offer") return subscribe(callback, message);
      // The offer reached Home Assistant: the station sets the call up.
      const station = message.entity_id === lab.camera;
      const running = { media_state: "on_demand_starting", media_primary_action: "stop_stream", video_owner: "agent" };
      if (station) lab.report(running);
      await new Promise((done) => setTimeout(done, setup));
      if (lab.outcome === "error") {
        if (station) lab.report({});
        callback({ type: "error", code: "webrtc_offer_failed", message: "The door station did not answer" });
        return () => {};
      }
      const unsubscribe = await subscribe(callback, message);
      if (station) lab.report({ ...running, media_state: "on_demand_active" });
      return unsubscribe;
    } };
    localStorage.setItem(`c300x-picture-ratio:${lab.camera}`, "1.3333");
    lab.start = async (config, done, button = ".row-action") => {
      const card = lab.card = lab.mount({ show_media_history: false, ...config });
      card.hass = lab.now;
      const root = card.shadowRoot;
      // Hit testing skips the still otherwise; only this check asks what is on top.
      card._snapshotEl.style.pointerEvents = "auto";
      const shown = () => {
        const stillShown = !card._snapshotEl.hidden && !!card._snapshotEl.getAttribute("src")
          && card._snapshotEl.naturalWidth > 0 && getComputedStyle(card._snapshotEl).display !== "none";
        const player = card._unitPlayer?.player || card._videoEl;
        const live = player.readyState >= 2 && player.videoWidth > 0;
        // What is on top at the picture's centre.
        const box = card._mediaEl.getBoundingClientRect();
        const top = root.elementsFromPoint(box.left + box.width / 2, box.top + box.height / 2)
          .find((element) => element === card._snapshotEl || element.tagName === "VIDEO");
        return { still: stillShown, live, top: top === card._snapshotEl ? "still" : top ? "video" : "",
          mode: root.querySelector("c300x-media-controls").shadowRoot.querySelector(".mode").textContent,
          secondary: root.querySelector(".secondary").textContent, error: card._error || "",
          reported: card._cameraEntity()?.attributes?.media_state || "", snapshot: !!card._snapshotUrl,
          height: Math.round(box.height * 10) / 10 };
      };
      if (still) {
        const deadline = performance.now() + 5000;
        while (!shown().still && performance.now() < deadline) await new Promise(requestAnimationFrame);
      }
      for (let frame = 0; frame < 3; frame++) await new Promise(requestAnimationFrame);
      const before = shown();
      const samples = [];
      let recording = true;
      const sample = () => { samples.push(shown()); if (recording) requestAnimationFrame(sample); };
      sample();
      root.querySelector(button).click();
      const deadline = performance.now() + 8000;
      while (performance.now() < deadline && !done(shown(), card)) await new Promise((next) => setTimeout(next, 25));
      for (let frame = 0; frame < 5; frame++) await new Promise(requestAnimationFrame);
      recording = false;
      return { before, samples, after: shown() };
    };
  }, { still, setup: SETUP_MS });
}

function checkStart(label, run, liveLabel) {
  const { before, samples, after } = run;
  const text = JSON.stringify({ before, after, samples: samples.length });
  assert.deepEqual([before.still, before.top, before.mode], [true, "still", "Snapshot"], `${label}: starts from the still: ${text}`);
  assert.deepEqual([after.still, after.live, after.top, after.error], [false, true, "video", ""], `${label}: ends live: ${text}`);
  const blank = samples.filter((row) => !(row.still && row.top === "still") && !row.live);
  assert.equal(blank.length, 0, `${label}: ${blank.length} of ${samples.length} frames showed neither the still nor a live picture`);
  const waiting = samples.filter((row) => !row.live);
  assert.ok(waiting.length >= 10, `${label}: the wait was sampled: ${text}`);
  // The still never passes for live video, and the start stays recognisable.
  assert.deepEqual([...new Set(waiting.map((row) => row.mode))], ["Snapshot"], `${label}: the still is named a snapshot`);
  assert.ok(waiting.some((row) => row.secondary && row.secondary !== before.secondary), `${label}: the footer shows the start: ${text}`);
  if (liveLabel) assert.equal(after.mode, liveLabel, `${label}: live label`);
  const heights = samples.map((row) => row.height);
  assert.ok(Math.max(...heights) - Math.min(...heights) < 1, `${label}: the picture frame kept its size: ${Math.min(...heights)}..${Math.max(...heights)}`);
  return waiting.length;
}

export async function checkStillUntilLive(page) {
  await page.setViewport({ width: 480, height: 900 });

  // Station card.
  await prepare(page);
  const station = await page.evaluate(() => lab.start({}, (shown) => shown.live && !shown.still));
  const reported = station.samples.filter((row) => !row.live && row.reported === "on_demand_starting");
  assert.ok(reported.length >= 5, "Home Assistant reported the start during the wait");
  const stationFrames = checkStart("station", station, "Live");
  assert.equal(await page.evaluate(() => lab.card._hasMicrophoneTrack()), false);

  // A Home Call from the same card has no picture to wait for: the still goes
  // as it did before the hold, and nothing names a still "Snapshot".
  await prepare(page);
  const homeCall = await page.evaluate(() => lab.start({ mode: "auto" },
    (shown, card) => shown.reported === "home_call_active" && !!card._webrtc.remoteStream, ".home-action"));
  const homeText = JSON.stringify({ before: homeCall.before, after: homeCall.after });
  assert.deepEqual([homeCall.before.still, homeCall.before.mode], [true, "Snapshot"], `home call: starts from the still: ${homeText}`);
  for (const reported of ["home_call_ringing", "home_call_active"]) {
    const rows = homeCall.samples.filter((row) => row.reported === reported);
    assert.ok(rows.length > 0, `home call: ${reported} was sampled: ${homeText}`);
    // The toolbar follows Home Assistant's report one update later, as it did
    // before the hold existed; from then on it must not name a still.
    const held = rows.filter((row, index) => row.still || row.snapshot || (index > 0 && row.mode === "Snapshot"));
    assert.equal(held.length, 0, `home call: ${held.length} of ${rows.length} ${reported} frames kept the still: ${JSON.stringify(held[0])}`);
  }
  assert.deepEqual([homeCall.after.still, homeCall.after.snapshot, homeCall.after.live], [false, false, false]);

  // An error during the start: its message, and the still is not live video.
  await prepare(page);
  const failed = await page.evaluate(async () => {
    lab.outcome = "error";
    // The card logs the failed start; the suite treats console errors as failures.
    const log = console.error;
    const logged = [];
    console.error = (...args) => logged.push(String(args[0]));
    try { return { ...await lab.start({}, (shown) => !!shown.error), logged }; }
    finally { console.error = log; }
  });
  assert.deepEqual(failed.logged, ["C300X talkback failed"]);
  assert.equal(failed.after.error, "The door station did not answer");
  assert.equal(failed.after.secondary, "The door station did not answer");
  assert.deepEqual([failed.after.still, failed.after.live, failed.after.mode], [true, false, "Snapshot"]);
  assert.equal(await page.evaluate(() => lab.card._webrtc.running || !!lab.card._webrtc.remoteStream), false);
  assert.equal(failed.samples.filter((row) => !row.still).length, 0, "the still stayed through the failed start");

  // No still: as before, nothing is held and the stream plays.
  await prepare(page, { still: false });
  const bare = await page.evaluate(() => lab.start({}, (shown) => shown.live));
  assert.equal(bare.samples.filter((row) => row.still).length, 0);
  assert.deepEqual([bare.after.live, bare.after.top, bare.after.mode], [true, "video", "Live"]);

  // Outdoor unit card: its own player, the same wait.
  await prepare(page);
  const unit = await page.evaluate(() => lab.start({ entity: "camera.front_unit" },
    (shown, card) => card._unitPlayer?.status === "live" && !shown.still));
  assert.ok(unit.samples.some((row) => !row.live && row.secondary === "Connecting"), "the unit card shows it connects");
  const unitFrames = checkStart("outdoor unit", unit);

  await page.evaluate(() => localStorage.removeItem(`c300x-picture-ratio:${lab.camera}`));
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
  return { stationFrames, unitFrames };
}
