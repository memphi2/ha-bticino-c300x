import { c300xPictureRatio } from "./c300x-picture-frame.js?v=cc13146385ef3957";
import { C300XWebrtcClient } from "./c300x-webrtc-client.js?v=cc13146385ef3957";
import { joinsRunningView } from "./c300x-unit-route.js?v=cc13146385ef3957";

export function stopUnitPlayer(card) {
  const session = card._unitPlayer;
  if (!session) return;
  card._unitPlayer = null;
  clearTimeout(session.timer);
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
    || card._unitPlayer.user !== card._hass?.user?.id) stopUnitPlayer(card);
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
  const current = () => {
    syncUnitPlayer(card);
    return card._unitPlayer === session && card.isConnected !== false;
  };
  const fail = (reason) => {
    if (!current()) return;
    stopUnitPlayer(card);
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
  card._error = "";
  const resize = () => {
    if (!current()) return;
    const ratio = c300xPictureRatio(player.videoWidth, player.videoHeight);
    if (ratio) card.style.setProperty("--c300x-fixed-picture-ratio", String(ratio));
  };
  player.addEventListener("loadedmetadata", resize);
  player.addEventListener("resize", resize);
  player.addEventListener("playing", () => {
    if (!current()) return;
    resize();
    clearTimeout(session.timer);
    session.status = "live";
    card._updateState();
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
      microphoneStream: session.talks ? card._micStream : null, attachOnFirstTrack: true, clientConfig});
  } catch { fail(); }
}
