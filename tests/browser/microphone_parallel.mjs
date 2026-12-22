import assert from "node:assert/strict";

// The start asks the browser for the microphone and Home Assistant for the
// WebRTC client configuration at the same time. The offer still waits for
// both, so its tracks and directions are those of the sequential start in
// every microphone outcome.
const CONFIG_MS = 150;
const MIC_MS = 300;

async function run(page, scenario) {
  await page.reload();
  await page.waitForFunction(() => window.lab?.listeners.size);
  return page.evaluate(async ({ scenario, configMs, micMs }) => {
    const wait = (ms) => new Promise((done) => setTimeout(done, ms));
    const frames = async (count) => { for (let frame = 0; frame < count; frame++) await new Promise(requestAnimationFrame); };
    const audio = new AudioContext();
    const stream = audio.createMediaStreamDestination().stream;
    const times = {};
    let origin = 0;
    const mark = (name) => { times[name] ??= Math.round(performance.now() - origin); };
    const micDelay = scenario.micMs ?? micMs;
    if (scenario.microphone === "unavailable") {
      // Plain HTTP: the browser has no microphone API.
      Object.defineProperty(navigator.mediaDevices, "getUserMedia", { value: undefined, configurable: true });
    } else {
      navigator.mediaDevices.getUserMedia = async () => {
        mark("microphoneAsked");
        await wait(micDelay);
        mark("microphoneAnswered");
        if (scenario.microphone === "granted") return stream;
        throw new DOMException(scenario.microphone === "dismissed" ? "Permission dismissed" : "Permission denied", "NotAllowedError");
      };
    }
    const hass = { ...lab.hass, language: "en", states: { ...lab.hass.states }, entities: { ...lab.hass.entities } };
    hass.entities["camera.front_unit"] = { device_id: "front-unit", platform: "bticino_c300x", translation_key: "unit_camera" };
    hass.states["camera.front_unit"] = { entity_id: "camera.front_unit", state: "idle",
      attributes: { friendly_name: "Front", unit_id: "20", supported_features: 2 } };
    const callWS = hass.callWS;
    const configs = [];
    hass.callWS = async (message) => {
      if (!message.type.endsWith("/get_client_config")) return callWS(message);
      configs.push(message.entity_id);
      mark("configAsked");
      await wait(configMs);
      mark("configAnswered");
      if (scenario.config === "fails") throw new Error("Client configuration refused");
      return callWS(message);
    };
    const offers = [];
    const subscribe = hass.connection.subscribeMessage;
    hass.connection = { ...hass.connection, subscribeMessage: (callback, message) => {
      if (!lab.isOffer(message)) return subscribe(callback, message);
      mark("offer");
      const sections = message.offer.split(/\r?\nm=/).slice(1).map((section) => {
        const kind = section.split(" ")[0];
        return `${kind}:${/\na=(sendrecv|recvonly|sendonly|inactive)/.exec(section)?.[1]}`;
      });
      offers.push({ entity: message.entity_id, sections });
      return subscribe(callback, message);
    } };
    const errors = [];
    const log = console.error, warn = console.warn;
    console.error = (...args) => errors.push(String(args[0]));
    console.warn = () => {};
    const card = lab.card = lab.mount(scenario.unit ? { entity: "camera.front_unit", show_media_history: false } : {});
    card.hass = hass;
    const notices = [];
    const showNotice = card._showTemporaryNotice.bind(card);
    card._showTemporaryNotice = (notice) => { notices.push(notice); showNotice(notice); };
    await frames(3);
    const busy = () => card._talkbackStarting || (card._unitPlayer && card._unitPlayer.status !== "live");
    const playing = () => {
      const player = card._unitPlayer?.player || card._videoEl;
      return player.readyState >= 2 && player.videoWidth > 0;
    };
    try {
      origin = performance.now();
      card._actionButtonEl.click();
      if (scenario.cancel) {
        // The prompt is open; the user stops the start or the card goes away.
        await wait(micDelay / 2);
        mark("cancelled");
        if (scenario.cancel === "second_click") card._actionButtonEl.click();
        else card.remove();
        await wait(micDelay + configMs);
        if (scenario.settle) {
          const deadline = performance.now() + 8000;
          while (performance.now() < deadline && !(!busy() && playing())) await wait(20);
        }
      } else {
        const deadline = performance.now() + 8000;
        const done = () => scenario.config === "fails" ? !busy() && !!card._error : !busy() && playing();
        while (performance.now() < deadline && !done()) await wait(20);
      }
      await frames(3);
      const microphone = stream.getAudioTracks()[0];
      return {
        times, configs, offers, notices, errors,
        end: {
          offers: offers.map((offer) => offer.sections.join(" ")),
          playing: playing(), peers: lab.peers.size,
          running: !!(card._webrtc.running || card._unitPlayer),
          starting: !!(card._talkbackStarting || card._lifecycle.startingCall),
          talks: card._hasMicrophoneTrack(), microphoneTrack: microphone.readyState,
          micButton: !card._micButtonEl.classList.contains("hidden"),
          error: card._error || "", notices,
        },
      };
    } finally {
      console.error = log;
      console.warn = warn;
      card._closePeer(true);
      stream.getTracks().forEach((track) => track.stop());
      await audio.close();
    }
  }, { scenario, configMs: CONFIG_MS, micMs: MIC_MS });
}

const live = (extra) => ({ playing: true, peers: 1, running: true, starting: false, error: "", ...extra });
const REQUIRED = "Microphone access requires HTTPS or Home Assistant Cloud";
const LISTEN_ONLY = "Microphone unavailable; listen only";
const SCENARIOS = [
  { name: "granted", microphone: "granted",
    end: live({ offers: ["video:recvonly audio:sendrecv"], talks: true, microphoneTrack: "live", micButton: true, notices: [] }) },
  { name: "denied", microphone: "denied",
    end: live({ offers: ["video:recvonly audio:recvonly"], talks: false, microphoneTrack: "live", micButton: false, notices: [LISTEN_ONLY] }) },
  { name: "dismissed", microphone: "dismissed",
    end: live({ offers: ["video:recvonly audio:recvonly"], talks: false, microphoneTrack: "live", micButton: false, notices: [LISTEN_ONLY] }) },
  { name: "slow prompt", microphone: "granted", micMs: 2000,
    end: live({ offers: ["video:recvonly audio:sendrecv"], talks: true, microphoneTrack: "live", micButton: true, notices: [] }) },
  { name: "no microphone API", microphone: "unavailable",
    end: live({ offers: ["video:recvonly audio:recvonly"], talks: false, microphoneTrack: "live", micButton: false, notices: [REQUIRED] }) },
  { name: "client configuration fails", microphone: "granted", config: "fails",
    end: { offers: [], playing: false, peers: 0, running: false, starting: false, talks: false, microphoneTrack: "ended",
      micButton: false, error: "Client configuration refused", notices: [] }, logged: ["C300X talkback failed"] },
  { name: "client configuration fails, slow prompt", microphone: "granted", config: "fails", micMs: 800,
    end: { offers: [], playing: false, peers: 0, running: false, starting: false, talks: false, microphoneTrack: "ended",
      micButton: false, error: "Client configuration refused", notices: [] }, logged: ["C300X talkback failed"] },
  // The station card takes a second click during the prompt as the same start.
  { name: "second click during the prompt", microphone: "granted", cancel: "second_click", settle: true,
    end: live({ offers: ["video:recvonly audio:sendrecv"], talks: true, microphoneTrack: "live", micButton: true, notices: [] }) },
  { name: "card removed during the prompt", microphone: "granted", cancel: "removed",
    end: { offers: [], playing: false, peers: 0, running: false, starting: false, talks: false, microphoneTrack: "ended",
      micButton: false, error: "", notices: [] } },
  { name: "outdoor unit, granted", microphone: "granted", unit: true,
    end: live({ offers: ["video:recvonly audio:sendrecv"], talks: true, microphoneTrack: "live", micButton: true, notices: [] }) },
  // An outdoor unit's card stops with the second click.
  { name: "outdoor unit, stopped during the prompt", microphone: "granted", unit: true, cancel: "second_click",
    end: { offers: [], playing: false, peers: 0, running: false, starting: false, talks: false, microphoneTrack: "ended",
      micButton: false, error: "", notices: [] } },
  { name: "outdoor unit, no microphone API", microphone: "unavailable", unit: true,
    end: live({ offers: ["video:recvonly audio:recvonly"], talks: false, microphoneTrack: "live", micButton: false, notices: [REQUIRED] }) },
];

export async function checkMicrophoneParallel(page) {
  const results = [];
  for (const scenario of SCENARIOS) results.push({ scenario, result: await run(page, scenario) });
  // First what every case ends in: the same as with the sequential start.
  for (const { scenario, result } of results) {
    assert.deepEqual(result.end, scenario.end, `${scenario.name}: ${JSON.stringify(result)}`);
    assert.deepEqual(result.errors, scenario.logged || [], scenario.name);
  }
  // Then the order: both requests overlap, the offer follows both.
  for (const { scenario, result } of results) {
    const { times } = result;
    const text = `${scenario.name}: ${JSON.stringify(times)}`;
    // Asked for once per start, also by a start that is cancelled later.
    assert.equal(result.configs.length, 1, `one client configuration request: ${text}`);
    if (scenario.microphone !== "unavailable") {
      assert.ok(times.configAsked < times.microphoneAnswered, `the client configuration is asked for during the prompt: ${text}`);
      assert.ok(times.configAsked - times.microphoneAsked < 50, `both are asked for at once: ${text}`);
    }
    if (times.offer !== undefined) {
      assert.ok(times.offer >= times.configAnswered, `the offer waits for the client configuration: ${text}`);
      if (scenario.microphone !== "unavailable") {
        assert.ok(times.offer >= times.microphoneAnswered, `the offer waits for the microphone: ${text}`);
      }
    }
  }
  await page.reload();
  await page.waitForFunction(() => !!window.lab);
  const granted = results[0].result.times;
  return { offerMs: granted.offer, microphoneMs: MIC_MS, configMs: CONFIG_MS,
    cases: SCENARIOS.map((scenario) => scenario.name) };
}
