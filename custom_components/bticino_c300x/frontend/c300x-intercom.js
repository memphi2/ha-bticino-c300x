// The station's intercom calls as one intercom card sees them: from the
// station's Intercom call event entity, whose peer is the other unit's bus
// address. Only the last event is known; nothing is fetched from the history.
const LIVE_PHASES = ["ringing", "answered"];
// A live call whose end Home Assistant missed (a restart in the call) does
// not keep the card busy: the station ends an unanswered call within a
// minute, and the agent reports every end it sees.
const STALE_MS = 10 * 60 * 1000;

export const callablePeer = address => typeof address === "string" && /^1[0-9]{1,2}$/.test(address);

export function intercomCall(state, now = Date.now()) {
  const attrs = state?.attributes || {}, at = Date.parse(state?.state || "");
  if (!Number.isFinite(at) || attrs.restored || !["incoming","outgoing"].includes(attrs.direction)) return null;
  const ended = attrs.event_type === "ended" || attrs.phase === "ended";
  return {at, direction: attrs.direction, answered: attrs.answered === true, ended,
    peer: typeof attrs.peer === "string" ? attrs.peer : null,
    live: !ended && LIVE_PHASES.includes(attrs.phase) && now - at < STALE_MS,
    talking: attrs.phase === "answered"};
}

// busy: the station is in an intercom call, with this unit or another one.
export function intercomStatus(state, address, now = Date.now()) {
  const call = intercomCall(state, now);
  if (!call || (!call.live && (!call.ended || call.peer !== address))) return {key: "idle", busy: false};
  if (call.live) {
    // An incoming call names its caller only a few seconds later.
    const key = call.peer !== address ? "intercom_station_busy" : call.talking ? "intercom_conversation"
      : call.direction === "outgoing" ? "calling" : "intercom_ringing";
    return {key, busy: true, mine: call.peer === address};
  }
  return {key: "intercom_last", busy: false, direction: call.direction, answered: call.answered, at: call.at};
}

export function intercomStatusText(label, language, status, now = Date.now()) {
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
