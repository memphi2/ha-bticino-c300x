import { c300xPictureRatio } from "./c300x-picture-frame.js?v=3ca5d9804039d01c";
import { C300XWebrtcClient } from "./c300x-webrtc-client.js?v=3ca5d9804039d01c";
import { joinsRunningView, unitAudioOnly } from "./c300x-unit-route.js?v=3ca5d9804039d01c";

export function stopUnitPlayer(card, {resetPreview = false} = {}) {
  card._cancelPreviewWait?.();
  if (resetPreview) {
    card._lastUnitRingPreview = null;
    card._retriedPreview = null;
  }
  const session = card._unitPlayer;
  if (!session) return;
  card._unitPlayer = null;
  clearTimeout(session.timer);
  clearInterval(session.probe);
  session.client.close();
  if (session.talks) card._releaseMicrophone();
  session.player.remove();
  card.style.removeProperty("--c300x-fixed-picture-ratio");
}

export function syncUnitPlayer(card) {
  if (!card._unitPlayer) return;
  const role = card._sourceRole();
  const stream = role === "unit" ? card._unitRoute()?.[card._unitPlayer.ring ? "ringPreview" : "stream"]
    : role === "equipment" ? card._equipmentRoute()?.stream : null;
  if (!stream || JSON.stringify(stream) !== card._unitPlayer.key
    || card._unitPlayer.connection !== card._hass?.connection || card._unitPlayer.auth !== card._hass?.auth
    || card._unitPlayer.user !== card._hass?.user?.id) stopUnitPlayer(card, {resetPreview: true});
}

export async function startUnitPlayer(card, stream) {
  if (card._disposed || card.isConnected === false || card._unitPlayer) return;
  const player = document.createElement("video");
  player.autoplay = player.playsInline = true;
  const session = {key: JSON.stringify(stream), connection: card._hass.connection,
    auth: card._hass.auth, user: card._hass.user?.id, status: "connecting", player, ring: !!stream.callId};
  // An outdoor unit's live view talks like the station's; a ring preview, a camera
  // and a start that joins a running view of this unit do not.
  session.talks = !session.ring && card._sourceRole() === "unit" && !joinsRunningView(card, "unit");
  // A unit without a camera (its camera entity says video: false, or the card
  // is an audio unit card) talks like the station does with it: audio only. An
  // unknown one starts with video; the station's answer decides, and the agent
  // goes on with audio only then.
  const noCamera = () => unitAudioOnly(card, stream.id);
  session.audioOnly = !session.ring && noCamera();
  const current = () => {
    syncUnitPlayer(card);
    return card._unitPlayer === session && card.isConnected !== false;
  };
  const fail = (reason) => {
    if (!current()) return;
    stopUnitPlayer(card);
    if (session.ring && card._retriedPreview !== session.key &&
        (reason === "failed" || reason === "disconnected" || session.connection.connected === false)) {
      card._retriedPreview = session.key;
      card._lastUnitRingPreview = null;
    }
    card._error = card._label(reason === "view_taken_over" ? reason : "media_unavailable");
    card._updateState();
  };
  session.client = new C300XWebrtcClient({
    getHass: () => card._hass,
    getEntityId: () => stream.id,
    ringPreviewCallId: stream.callId,
    isHomeCallMode: () => false,
    getPlayback: () => ({volume: card._playbackVolume, muted: card._playbackMuted}),
    onPlaybackBlocked: () => card._scheduleUpdate(),
    onTrack: () => { if (current()) card._updateState(); },
    onClosed: fail,
  });
  card._unitPlayer = session;
  session.timer = setTimeout(() => fail(), 30000);
  const settle = (status) => {
    if (!current() || session.status === status) return;
    clearTimeout(session.timer);
    if (status === "live" || session.audioOnly || noCamera()) clearInterval(session.probe);
    session.status = status;
    player.hidden = status === "audio_live";
    // The first view of a unit not known yet asked for video: Chromium plays
    // its audio only once the element holds no video track that stays empty.
    session.client.playAudioOnly(status === "audio_live");
    card._updateState();
  };
  // Live on the door audio alone: at once for a unit without a camera, when Home
  // Assistant learns meanwhile that it has none, or after 4 s of audio without
  // a picture (the agent answers a view with video only after its first frame).
  // A picture that comes after that makes it live as well.
  const lastPackets = new Map();
  let audioIntervals = 0, sampling = false;
  if (!session.ring) session.probe = setInterval(async () => {
    if (sampling || !current() || !["connecting", "audio_live"].includes(session.status)) return;
    sampling = true;
    const media = await session.client.receivedMedia();
    sampling = false;
    if (!current()) return;
    if (session.status === "audio_live") {
      if (media.video) settle("live");
      else if (noCamera()) clearInterval(session.probe);
      return;
    }
    if (session.status !== "connecting") return;
    let progressed = false;
    for (const [id, count] of media.audioPackets) {
      if (count > (lastPackets.get(id) ?? 0)) progressed = true;
      lastPackets.set(id, count);
    }
    audioIntervals = progressed && !media.video ? audioIntervals + 1 : 0;
    if (audioIntervals && (session.audioOnly || noCamera() || audioIntervals >= 8)) settle("audio_live");
  }, 500);
  card._error = "";
  const resize = () => {
    if (!current()) return;
    const ratio = c300xPictureRatio(player.videoWidth, player.videoHeight);
    if (ratio) card.style.setProperty("--c300x-fixed-picture-ratio", String(ratio));
  };
  player.addEventListener("loadedmetadata", resize);
  player.addEventListener("resize", resize);
  // With a video track the browser plays from the first picture on.
  player.addEventListener("playing", () => {
    if (!current()) return;
    resize();
    if (session.status !== "audio_live") settle(session.audioOnly ? "audio_live" : "live");
  });
  player.addEventListener("error", () => fail());
  card._mediaEl.append(player);
  card._updateState();
  try {
    // One websocket round trip runs beside the microphone prompt.
    const clientConfig = session.talks && current() ? session.client.requestClientConfig() : null;
    if (session.talks && current()) await card._prepareMicrophone(current);
    // A ring preview offer must stay video-only.
    if (current()) await session.client.start({mediaElement: player, receiveAudio: !session.ring,
      receiveVideo: !session.audioOnly,
      microphoneStream: session.talks ? card._micStream : null, attachOnFirstTrack: true, clientConfig});
  } catch { fail(); }
}
