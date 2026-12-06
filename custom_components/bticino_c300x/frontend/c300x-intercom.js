// The station's intercom calls as one intercom card sees them: from the
// station's Intercom call event entity, whose peer is the other unit's bus
// address. Only the last event is known; nothing is fetched from the history.
// If HA missed the end, age the last event by the native intercom_call.h deadlines.
const LOST_END_MS = {ringing: 90_000, answered: 30 * 60_000};

// The intercom units the station calls: an internal one at 1N, an external
// one (another apartment) at 1N#2 on the public riser, or 1N when its archive
// entry lacks the level.
const PEERS = {internal_intercom: /^1[0-9]{1,2}$/, external_intercom: /^1[0-9]{1,2}(?:#2)?$/};
export const callablePeer = (address, kind = "internal_intercom") =>
  typeof address === "string" && !!PEERS[kind]?.test(address);

export function intercomCall(state, now = Date.now()) {
  const attrs = state?.attributes || {}, at = Date.parse(state?.state || "");
  if (!Number.isFinite(at) || attrs.restored || !["incoming","outgoing"].includes(attrs.direction)) return null;
  const ended = attrs.event_type === "ended" || attrs.phase === "ended";
  const expiresAt = at + LOST_END_MS[attrs.phase];
  // An external call no apartment interface took: the station rang it as an internal one.
  const downgraded = attrs.kind === "internal" && attrs.requested_kind === "external";
  return {at, direction: attrs.direction, answered: attrs.answered === true, ended, downgraded,
    targetKind: downgraded ? "external" : attrs.kind,
    peer: typeof attrs.peer === "string" ? attrs.peer : null,
    expiresAt, live: !ended && Number.isFinite(expiresAt) && now < expiresAt,
    talking: attrs.phase === "answered"};
}

// The same address can name a unit on either riser. Only an external
// peer can be written with or without the public-riser suffix.
function samePeer(call, address, kind) {
  if (!callablePeer(address, kind)) return false;
  if (kind === "external_intercom") {
    return call.targetKind === "external" && call.peer?.replace(/#2$/, "") === address.replace(/#2$/, "");
  }
  // General and pager calls reach only the station's own riser.
  return ["internal", "general", "pager"].includes(call.targetKind) && call.peer === address;
}

// busy: the station is in an intercom call, with this unit or another one.
export function intercomStatus(state, address, now = Date.now(), kind = "internal_intercom") {
  const call = intercomCall(state, now), mine = !!call && samePeer(call, address, kind);
  if (!call || (!call.live && (!call.ended || !mine))) return {key: "idle", busy: false};
  const downgraded = mine && call.downgraded ? {downgraded: true} : {};
  if (call.live) {
    // An incoming call names its caller only a few seconds later.
    const key = !mine ? "intercom_station_busy" : call.talking ? "intercom_conversation"
      : call.direction === "outgoing" ? "calling" : "intercom_ringing";
    return {key, busy: true, mine, expiresAt: call.expiresAt, ...downgraded};
  }
  return {key: "intercom_last", busy: false, direction: call.direction, answered: call.answered, at: call.at,
    ...downgraded};
}

// Only a repaint is due. It cannot end a call or change the event entity.
export function syncIntercomExpiry(card, {at, stamp, callId} = {}) {
  const previous = card._intercomExpiry;
  if (previous?.at === at && previous?.stamp === stamp && previous?.callId === callId) return;
  if (previous) window.clearTimeout(previous.timer);
  card._intercomExpiry = null;
  if (!Number.isFinite(at)) return;
  const pending = card._intercomExpiry = {at, stamp, callId};
  const arm = () => {
    pending.timer = window.setTimeout(() => {
      if (card._intercomExpiry !== pending) return;
      if (Date.now() < at) return arm(); // Clock moved back or the browser's maximum delay elapsed.
      card._intercomExpiry = null;
      if (!card._disposed && card.isConnected !== false) card._updateState();
    }, Math.min(2147483647, Math.max(0, at - Date.now())));
  };
  arm();
}

export function intercomStatusText(label, language, status, now = Date.now()) {
  const text = statusText(label, language, status, now);
  return status.downgraded ? text + ", " + label("intercom_downgraded") : text;
}

function statusText(label, language, status, now) {
  if (status.key !== "intercom_last") return label(status.key);
  const at = new Date(status.at), today = new Date(now).toDateString() === at.toDateString();
  let time;
  try {
    time = at.toLocaleString(language, today ? {hour: "2-digit", minute: "2-digit"}
      : {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
  } catch { time = at.toISOString().slice(0, 16).replace("T", " "); }
  return label("intercom_last") + ": " + [label("intercom_" + status.direction),
    label(status.answered ? "intercom_answered" : "intercom_missed"), time].join(", ");
}
