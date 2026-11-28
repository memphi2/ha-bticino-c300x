// HA owns the HLS provider. This card owns just one requested inline viewer.
const tag = "ha-hls-player";

export function stopUnitPlayer(card) {
  const session = card._unitPlayer;
  if (!session) return;
  card._unitPlayer = null;
  clearTimeout(session.timer);
  session.cancel();
  session.player?.remove();
}

export function syncUnitPlayer(card) {
  if (!card._unitPlayer) return;
  const role = card._sourceRole();
  const stream = role === "unit" ? card._unitRoute()?.stream : role === "equipment" ? card._equipmentRoute()?.stream : null;
  if (!stream || JSON.stringify(stream) !== card._unitPlayer.key
    || card._unitPlayer.connection !== card._hass?.connection || card._unitPlayer.auth !== card._hass?.auth
    || card._unitPlayer.user !== card._hass?.user?.id) stopUnitPlayer(card);
}

export async function startUnitPlayer(card, stream) {
  if (card._disposed || card.isConnected === false || card._unitPlayer) return;
  const session = {key: JSON.stringify(stream), connection: card._hass.connection, auth:card._hass.auth, user:card._hass.user?.id, status: "connecting"};
  const canceled = new Promise(resolve => { session.cancel = resolve; });
  card._unitPlayer = session;
  const current = () => {
    syncUnitPlayer(card);
    return card._unitPlayer === session && card.isConnected !== false;
  };
  const fail = () => {
    if (!current()) return;
    stopUnitPlayer(card);
    card._error = card._label("media_unavailable");
    card._updateState();
  };
  session.timer = setTimeout(fail, 30000);
  card._error = "";
  card._updateState();
  try {
    if (!customElements.get(tag)) {
      const helpers = await Promise.race([window.loadCardHelpers(), canceled]);
      if (!current()) return;
      // Load HA's camera components without mounting a card or starting media.
      helpers.createCardElement({type: "picture-entity", entity: stream.id});
      await Promise.race([customElements.whenDefined(tag), canceled]);
      if (!current()) return;
    }
    const response = await Promise.race([card._hass.callWS({
      type: "camera/stream", entity_id: stream.id, format: "hls",
    }), canceled]);
    if (!current()) return;
    if (!response?.url?.startsWith("/api/hls/")) { fail(); return; }
    const player = document.createElement(tag);
    session.player = player;
    player.url = card._hass.hassUrl(response.url);
    player.autoPlay = player.playsInline = player.muted = true;
    player.fitMode = "contain";
    player.addEventListener("load", () => {
      if (!current()) return;
      clearTimeout(session.timer);
      session.status = "live";
      card._updateState();
    });
    player.addEventListener("streams", event => {
      // HA can attach HLS immediately after dispatching this event. Disconnect after that stack.
      if (event.detail?.hasVideo === false) queueMicrotask(fail);
    });
    card._mediaEl.append(player);
  } catch { fail(); }
}
