import { C300X_UNIT_CARD_TYPES, c300xNeedsStationChoice } from "./c300x-entity-resolver.js?v=3ca5d9804039d01c";
import { confirmEquipmentButton } from "./c300x-equipment.js?v=3ca5d9804039d01c";
import { intercomStatus, intercomStatusText } from "./c300x-intercom.js?v=3ca5d9804039d01c";
import { mediaLocalize } from "./c300x-media-translations.js?v=3ca5d9804039d01c";
import { startUnitPlayer, stopUnitPlayer } from "./c300x-unit-player.js?v=3ca5d9804039d01c";
import { C300X_NOTICE_TIMEOUT_MS, c300xCardViewModel } from "./c300x-state-model.js?v=3ca5d9804039d01c";

function unitAction(card, route) {
  if (route?.action) {
    const ring = route.action;
    const owned = card._pinCanResumeRing(ring);
    const view = c300xCardViewModel({cameraEntity: card._entitySnapshot(ring.mediaId), doorbellAnswered: owned});
    const direct = view.action === "answer" && route.attrs.call_state === "ringing"
      || view.action === "hang_up" && owned;
    return {control: direct ? view.action : "open_station_call", ring, status: view.secondaryKey};
  }
  return route?.stream ? {control: card._unitPlayer ? "stop" : "play", stream: route.stream} : null;
}

export function handleUnitAction(card) {
  const action = unitAction(card, card._unitRoute());
  if (!action || card._renderedSourceAction !== JSON.stringify(action)) return;
  if (action.control === "play") return startUnitPlayer(card, action.stream);
  if (action.control === "stop") {
    stopUnitPlayer(card);
    card._updateState();
    return;
  }
  return card._openStationCall(action.ring, action.control);
}

function equipmentAction(card, route) {
  if (!route) return null;
  // During a live call with this unit the station's Hang up button takes the
  // place of its Call button, which otherwise stays, disabled, while it cannot be pressed.
  const id = route.intercom?.event && card._entitySnapshot(route.intercom.event)?.attributes?.intercom_call_id;
  const hangup = typeof id === "string" && /^[0-9a-f]{8}-[1-9][0-9]{0,9}$/.test(id)
    && route.intercom.hangup && intercomView(card, route)?.mine ? route.intercom.hangup : "";
  const control = route.stream ? card._unitPlayer ? "stop" : "play" : hangup ? "hangup" : route.intercom?.call ? "call"
    : route.button ? "activate" : route.child ? "details" : "";
  return control ? {control, identity:route.identity, stream:route.stream, button:hangup || route.button,
    device:hangup ? route.stationDevice : route.device, ...(hangup ? {intercom_call_id:id, entry_id:route.entry} : {})} : null;
}

// The station's intercom calls with this unit; busy while it is in any intercom
// call, or in any other call its call state names (a door ring, a view, the
// answering machine, a playback): the station refuses to call then, and the
// status says why Call waits.
function intercomView(card, route) {
  if (!route?.intercom) return null;
  const state = route.intercom.callState ? card._entitySnapshot(route.intercom.callState)?.state : null;
  const station = typeof state === "string" && !["idle", "unknown", "unavailable"].includes(state);
  const event = route.intercom.event && card._entitySnapshot(route.intercom.event);
  if (!event) return {busy: station, stamp: "", text: station ? card._label("station_busy") : ""};
  const status = intercomStatus(event, route.address, Date.now(), route.kind);
  const deadline = status.busy ? {at: status.expiresAt, stamp: event.state, callId: event.attributes?.intercom_call_id} : undefined;
  return {...status, busy: status.busy || station, stamp: event.state, deadline, text: !status.busy && station
    ? card._label("station_busy") : intercomStatusText(key => card._label(key),
      card._hass?.language || card._hass?.locale?.language || "en", status)};
}

// A control the card shows but cannot press now.
const blocked = (route, action, intercom) => action?.control === "call" ? !route.button || !!intercom?.busy
  : action?.control === "hangup" && !route.intercom?.hangupReady;

// The station's refusal ("busy", ...), for a short time or until the next intercom event.
function showRefusal(card, identity, stamp, text) {
  const failure = card._intercomError = {identity, stamp, text};
  window.clearTimeout(card._intercomErrorTimer);
  card._intercomErrorTimer = window.setTimeout(() => {
    if (card._intercomError !== failure) return;
    card._intercomError = null;
    if (!card._disposed) card._updateState();
  }, C300X_NOTICE_TIMEOUT_MS);
}

export async function handleEquipmentAction(card, details = false) {
  if (card._sourceRole() !== "equipment") return;
  const route = card._equipmentRoute(), displayed = card._renderedSourceAction;
  if (!route || !displayed || displayed !== JSON.stringify(equipmentAction(card, route))) return;
  const action = JSON.parse(displayed);
  if (!action) return;
  if (details || action.control === "details") {
    if (!route.child || !/^[a-zA-Z0-9_-]{1,64}$/.test(route.device)) return;
    history.pushState(null, "", "/config/devices/device/" + encodeURIComponent(route.device));
    window.dispatchEvent?.(new CustomEvent("location-changed"));
  } else if (action.control === "play") return startUnitPlayer(card, action.stream);
  else if (action.control === "stop") { stopUnitPlayer(card); card._updateState(); }
  else if (["activate","call","hangup"].includes(action.control) && !card._equipmentPending) {
    const intercom = intercomView(card, route);
    if (blocked(route, action, intercom) || !action.button) return;
    card._equipmentPending = action; card._error = ""; card._intercomError = null; card._updateState();
    try {
      if (!await confirmEquipmentButton(card, route, action.button) || card._equipmentPending !== action
        || JSON.stringify(equipmentAction(card, card._equipmentRoute())) !== JSON.stringify(action)) {
        if (card._equipmentPending === action) card._error = card._label("unavailable");
        return;
      }
      if (action.control === "hangup") {
        await card._hass.callWS({type:"bticino_c300x/intercom/hangup", entity_id:action.button,
          entry_id:action.entry_id, intercom_call_id:action.intercom_call_id});
      } else await card._hass.callService("button", "press", {entity_id:action.button});
    }
    catch (err) {
      if (card._equipmentRoute()?.identity !== action.identity) return;
      if (intercom) showRefusal(card, action.identity, intercom.stamp,
        typeof err?.message === "string" && err.message ? err.message : card._label("unavailable"));
      else card._error = card._label("unavailable");
    }
    finally {
      if (card._equipmentPending === action) { card._equipmentPending = null; if (!card._disposed) card._updateState(); }
    }
  }
}

// A camera with no station media contract never enters the station call lifecycle.
export function sourceView(card) {
  const role = card._sourceRole();
  if (role === "equipment") {
    const route = card._equipmentRoute(), action = equipmentAction(card, route), intercom = intercomView(card, route);
    const failed = card._intercomError, error = intercom && failed?.identity === route.identity
      && failed.stamp === intercom.stamp ? failed.text : "";
    // An intercom unit of this apartment or of another one (an external intercom).
    const kind = {internal_intercom: "intercom_internal", external_intercom: "intercom_external"}[route?.kind];
    return {role, title:route?.name || card._label("unavailable"), action, address:route?.address,
      intercomDeadline: intercom?.deadline,
      kindLabel: kind ? card._label(kind) : "",
      picture: route?.scope ? card._snapshotUrl || "" : "",
      hasDetails:!!route?.child && !!action && action.control !== "details", playback:card._unitPlayer?.status,
      showMedia:!!(route?.stream || route?.scope), status:!route ? "unavailable" : card._equipmentPending ? "busy" : route.stream ? "idle" : "",
      statusText: !card._equipmentPending && intercom?.text || "", blocked: !!route && blocked(route, action, intercom), error};
  }
  if (role === "unit") {
    const route = card._unitRoute();
    const outdoor = C300X_UNIT_CARD_TYPES.includes(card._config.card_type) ? card._equipmentRoute() : null;
    const picture = route ? card._snapshotUrl || "" : "";
    const action = unitAction(card, route);
    return {role, title: typeof card._config.name === "string" ? card._config.name : outdoor?.name || route?.title || card._label("unavailable"),
      picture, playback: card._unitPlayer?.status, status: action?.status || route?.status || "unavailable",
      action, ringPreview: route?.ringPreview,
      audioOnly: !!route?.audioOnly};
  }
  const entity = card._cameraEntity();
  const available = entity && !["unknown", "unavailable"].includes(entity.state);
  const inspect = role === "independent" && !!available;
  const picture = inspect && entity.attributes?.entity_picture;
  const title = role === "independent" ? card._displayName(entity) : card._label("unavailable");
  const status = c300xNeedsStationChoice(card._hass, card._config) ? "choose_station_camera" : "unavailable";
  return {role, inspect, picture: picture || "", title, status};
}

export function renderSource(card, view) {
  card._titleEl.textContent = view.title;
  const soundBlocked = !!view.playback && card._soundBlocked();
  const error = card._error || view.error || "";
  card._secondaryEl.textContent = error || card._notice || (soundBlocked ? card._label("tap_for_sound")
    : view.playback ? mediaLocalize(card._hass, view.playback) : view.statusText
    || (view.inspect || view.status === "" ? "" : card._label(view.status || "unavailable")));
  if (view.address) card._secondaryEl.textContent = [card._secondaryEl.textContent, view.kindLabel,
    card._label("bus_address") + ": " + view.address].filter(Boolean).join(" / ");
  card._secondaryEl.title = card._secondaryEl.textContent;
  card._secondaryEl.classList.toggle("error", !!error);
  card._secondaryEl.classList.toggle("notice", !error && soundBlocked);
  // A unit without a camera: this text in place of a picture, also while it rings or talks.
  const audio = !!view.audioOnly || view.playback === "audio_live";
  card._emptyEl.textContent = audio ? mediaLocalize(card._hass, "audio_only") : view.role === "equipment" ? ""
    : card._label(view.role === "unit" ? "no_active_door_call" : "unavailable");
  const browsing = card._cardMedia?.browsing;
  card._emptyEl.style.display = view.picture || (view.playback && !audio) || browsing ? "none" : "";
  card._mediaEl.style.display = view.showMedia === false ? "none" : "";
  // A started view keeps the still until its player shows a picture; a ring
  // preview replaces it at once, as before.
  const playerShows = !!view.playback && (view.playback === "live" || !!card._unitPlayer?.ring);
  card._snapshotEl.hidden = !view.picture || playerShows || !!browsing;
  if (view.picture) {
    if (card._sourcePicture !== view.picture) card._snapshotEl.src = view.picture;
  } else card._snapshotEl.removeAttribute("src");
  card._sourcePicture = view.picture;
  card._snapshotEl.setAttribute("aria-label", view.title);
  card._renderedSourceAction = JSON.stringify(view.action);
  card._actionButtonEl.hidden = !view.inspect && !view.action;
  card._actionButtonEl.disabled = card._actionButtonEl.hidden || !!card._equipmentPending || !!view.blocked;
  const control = view.action?.control;
  card._actionButtonEl.title = control === "play" ? card._label("stream") : view.action?.ring ? card._label(control)
    : ["details","activate"].includes(control) ? card._label(control) : control === "call" ? card._label("intercom_call")
    : control === "hangup" ? card._label("hang_up")
    : control ? mediaLocalize(card._hass, control) : view.title;
  card._actionButtonEl.setAttribute("aria-label", card._actionButtonEl.title);
  const icons = {answer: "mdi:phone-in-talk", hang_up: "mdi:phone-hangup", open_station_call: "mdi:phone-forward",
    details:"mdi:information-outline", activate:"mdi:gesture-tap-button", call:"mdi:phone-outgoing",
    hangup:"mdi:phone-hangup"};
  // A unit without a camera is a phone call, as on the station.
  const phone = control === "play" && !!view.audioOnly;
  const icon = audio && control === "stop" ? "mdi:phone-hangup" : phone ? "mdi:phone" : icons[control];
  card._actionIconEl.setAttribute("icon", icon || (control ? "mdi:" + control : "mdi:camera"));
  for (const key of ["active", "dialing", "answerable", "blocked", "recording"]) {
    card._actionButtonEl.classList.toggle(key, control === "answer" && ["active", "answerable", "dialing"].includes(key));
  }
  for (const el of [card._homeActionButtonEl, card._micButtonEl, card._doorButtonEl, card._lightButtonEl]) {
    el.disabled = true;
    el.classList.toggle("hidden", true);
  }
  card._deviceActionsEl.classList.toggle("hidden", true);
  card._updateMicButton();
  if (card._detailsEl) {
    card._detailsEl.hidden = !view.hasDetails;
    card._detailsEl.disabled = !view.hasDetails;
    card._detailsEl.title = card._label("details");
    card._detailsEl.setAttribute("aria-label", card._detailsEl.title);
  }
  if (view.role === "unit") card._updateDeviceActionButtons();
  card._readinessEl.classList.toggle("hidden", true);
  card._cardMedia?.configure();
  const preview = view.ringPreview;
  const key = preview && JSON.stringify(preview);
  const connection = card._hass?.connection;
  if (card._previewWaitConnection !== connection || !key) card._cancelPreviewWait?.();
  if (key && !card._unitPlayer && card._lastUnitRingPreview !== key) {
    if (connection?.connected === false) {
      if (!card._cancelPreviewWait && connection.addEventListener) {
        const ready = () => {
          card._cancelPreviewWait();
          card._scheduleUpdate();
        };
        card._previewWaitConnection = connection;
        card._cancelPreviewWait = () => {
          connection.removeEventListener("ready", ready);
          card._previewWaitConnection = card._cancelPreviewWait = null;
        };
        connection.addEventListener("ready", ready);
      }
      return;
    }
    card._cancelPreviewWait?.();
    card._lastUnitRingPreview = key;
    void startUnitPlayer(card, preview);
  }
}
