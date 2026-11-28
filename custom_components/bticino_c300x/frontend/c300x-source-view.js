import { c300xNeedsStationChoice } from "./c300x-entity-resolver.js?v=b8ec3b155fa95be8";

// A camera with no station media contract never enters the station call lifecycle.
export function sourceView(card) {
  const role = card._sourceRole();
  if (role === "unit") {
    const route = card._unitRoute();
    let picture = route?.image || "";
    if (picture && route.imageState) picture += (picture.includes("?") ? "&" : "?") + "v=" + encodeURIComponent(route.imageState);
    return {role, title: typeof card._config.name === "string" ? card._config.name : route?.title || card._label("unavailable"),
      picture, status: route?.status || "unavailable", action: route?.action};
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
  card._secondaryEl.textContent = card._error || (view.inspect ? "" : card._label(view.status || "unavailable"));
  card._secondaryEl.title = card._secondaryEl.textContent;
  card._secondaryEl.classList.toggle("error", false);
  card._secondaryEl.classList.toggle("notice", false);
  card._emptyEl.textContent = card._label(view.role === "unit" ? "no_active_door_call" : "unavailable");
  card._emptyEl.style.display = view.picture ? "none" : "";
  card._mediaEl.style.display = "";
  card._snapshotEl.hidden = !view.picture;
  if (view.picture) {
    if (card._sourcePicture !== view.picture) card._snapshotEl.src = view.picture;
  } else card._snapshotEl.removeAttribute("src");
  card._sourcePicture = view.picture;
  card._snapshotEl.setAttribute("aria-label", view.title);
  card._renderedSourceAction = JSON.stringify(view.action);
  card._actionButtonEl.hidden = !view.inspect && !view.action;
  card._actionButtonEl.disabled = card._actionButtonEl.hidden;
  card._actionButtonEl.title = view.action ? card._label("open_station_call") : view.title;
  card._actionButtonEl.setAttribute("aria-label", card._actionButtonEl.title);
  card._actionIconEl.setAttribute("icon", view.action ? "mdi:phone-forward" : "mdi:camera");
  for (const key of ["active", "dialing", "answerable", "blocked", "recording"]) {
    card._actionButtonEl.classList.toggle(key, false);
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
