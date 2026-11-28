import { c300xNamedCameraId, c300xNeedsStationChoice } from "./c300x-entity-resolver.js?v=520fb9325f319159";
import { mediaLocalize } from "./c300x-media-translations.js?v=520fb9325f319159";
import { startUnitPlayer, stopUnitPlayer } from "./c300x-unit-player.js?v=520fb9325f319159";
import { c300xCardViewModel } from "./c300x-state-model.js?v=520fb9325f319159";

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

// A camera with no station media contract never enters the station call lifecycle.
export function sourceView(card) {
  const role = card._sourceRole();
  if (role === "unit") {
    const route = card._unitRoute();
    const picture = route ? card._snapshotUrl || "" : "";
    const action = unitAction(card, route);
    return {role, title: typeof card._config.name === "string" ? card._config.name : route?.title || card._label("unavailable"),
      picture, playback: card._unitPlayer?.status, status: action?.status || route?.status || "unavailable", action};
  }
  const entity = card._cameraEntity();
  const available = entity && !["unknown", "unavailable"].includes(entity.state);
  const inspect = role === "independent" && !!available;
  const named = role === "independent" && c300xNamedCameraId(card._hass, card._config);
  const picture = inspect && !named && entity.attributes?.entity_picture;
  const title = named ? (card._config.name || entity?.attributes?.friendly_name || card._config.entity)
    : role === "independent" ? card._displayName(entity) : card._label("unavailable");
  const status = c300xNeedsStationChoice(card._hass, card._config) ? "choose_station_camera" : "unavailable";
  return {role, inspect, picture: picture || "", title, status};
}

export function renderSource(card, view) {
  card._titleEl.textContent = view.title;
  card._secondaryEl.textContent = card._error || (view.playback ? mediaLocalize(card._hass, view.playback)
    : view.inspect ? "" : card._label(view.status || "unavailable"));
  card._secondaryEl.title = card._secondaryEl.textContent;
  card._secondaryEl.classList.toggle("error", !!card._error);
  card._secondaryEl.classList.toggle("notice", false);
  card._emptyEl.textContent = card._label(view.role === "unit" ? "no_active_door_call" : "unavailable");
  const browsing = card._cardMedia?.browsing;
  card._emptyEl.style.display = view.picture || view.playback || browsing ? "none" : "";
  card._mediaEl.style.display = "";
  card._snapshotEl.hidden = !view.picture || !!view.playback || !!browsing;
  if (view.picture) {
    if (card._sourcePicture !== view.picture) card._snapshotEl.src = view.picture;
  } else card._snapshotEl.removeAttribute("src");
  card._sourcePicture = view.picture;
  card._snapshotEl.setAttribute("aria-label", view.title);
  card._renderedSourceAction = JSON.stringify(view.action);
  card._actionButtonEl.hidden = !view.inspect && !view.action;
  card._actionButtonEl.disabled = card._actionButtonEl.hidden;
  const control = view.action?.control;
  card._actionButtonEl.title = control === "play" ? card._label("stream") : view.action?.ring ? card._label(control)
    : control ? mediaLocalize(card._hass, control) : view.title;
  card._actionButtonEl.setAttribute("aria-label", card._actionButtonEl.title);
  const icons = {answer: "mdi:phone-in-talk", hang_up: "mdi:phone-hangup", open_station_call: "mdi:phone-forward"};
  card._actionIconEl.setAttribute("icon", icons[control] || (control ? "mdi:" + control : "mdi:camera"));
  for (const key of ["active", "dialing", "answerable", "blocked", "recording"]) {
    card._actionButtonEl.classList.toggle(key, control === "answer" && ["active", "answerable", "dialing"].includes(key));
  }
  for (const el of [card._homeActionButtonEl, card._micButtonEl, card._doorButtonEl, card._lightButtonEl]) {
    el.disabled = true;
    el.classList.toggle("hidden", true);
  }
  card._deviceActionsEl.classList.toggle("hidden", true);
  if (view.role === "unit") card._updateDeviceActionButtons();
  card._readinessEl.classList.toggle("hidden", true);
  card._cardMedia?.configure();
}
