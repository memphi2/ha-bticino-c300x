// A camera with no station media contract never enters the station call lifecycle.
export function sourceView(card) {
  const role = card._sourceRole();
  const entity = card._cameraEntity();
  const available = entity && !["unknown", "unavailable"].includes(entity.state);
  const inspect = role === "independent" && !!available;
  const picture = (inspect || role === "unit" && available) && entity.attributes?.entity_picture;
  return {role, inspect, picture: picture || "", title: card._displayName(entity)};
}

export function renderSource(card, view) {
  card._titleEl.textContent = view.title;
  card._secondaryEl.textContent = view.role === "missing" ? card._label("unavailable") : "";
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
  card._actionButtonEl.hidden = !view.inspect;
  card._actionButtonEl.disabled = !view.inspect;
  card._actionButtonEl.title = view.title;
  card._actionButtonEl.setAttribute("aria-label", view.title);
  card._actionIconEl.setAttribute("icon", "mdi:camera");
  for (const key of ["active", "dialing", "answerable", "blocked", "recording"]) {
    card._actionButtonEl.classList.toggle(key, false);
  }
  for (const el of [card._homeActionButtonEl, card._micButtonEl, card._doorButtonEl, card._lightButtonEl]) {
    el.disabled = true;
    el.classList.toggle("hidden", true);
  }
  card._deviceActionsEl.classList.toggle("hidden", true);
  card._readinessEl.classList.toggle("hidden", true);
  card._cardMedia?.configure();
}
