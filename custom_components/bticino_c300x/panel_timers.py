"""On-demand timer list details. Only opaque action keys leave Home Assistant."""

from collections import Counter

from .panel_controls import Control
from .panel_details import feature_mask, number


async def load(hass, state):
    if state.entity_id == "timer_list.all":
        return {}
    result = await hass.services.async_call(
        "timer_list",
        "get_timers",
        {"entity_id": state.entity_id},
        blocking=True,
        return_response=True,
    )
    data = result.get(state.entity_id) if isinstance(result, dict) else None
    timers = data.get("timers") if isinstance(data, dict) else None
    if not isinstance(timers, list):
        return {}
    ids = Counter(
        t["timer_id"]
        for t in timers
        if isinstance(t, dict) and isinstance(t.get("timer_id"), str)
    )
    items = {}
    for item in timers:
        if not isinstance(item, dict):
            continue
        uid = item.get("timer_id")
        if not isinstance(uid, str) or not uid or ids[uid] != 1:
            continue
        status = item.get("status")
        if status not in ("active", "paused", "finished", "cancelled"):
            continue
        items[uid] = item
    return items


def choices(state, items, path, de):
    flags = feature_mask(state.attributes.get("supported_features"))
    rows = {}

    def add(label, service, value=None):
        button = Control(label, service, value=value)
        rows[button.key] = button

    if path and path[0] in items:
        uid = path[0]
        status = items[uid]["status"]
        target = (uid, status)
        title = items[uid].get("name") or f"Timer {list(items).index(uid) + 1}"
        add(("Zurück" if de else "Back") + f" / {title}", "timer_back")
        if status in ("active", "paused"):
            if flags & 2:
                if status == "active":
                    add("Pause", "pause_timer", target)
                else:
                    add("Resume", "unpause_timer", target)
            if flags & 8:
                add("+1 min", "add_time", target)
                if number(left := items[uid].get("remaining")) and left > 60:
                    add("-1 min", "subtract_time", target)
            if flags & 4:
                add("Cancel", "cancel_timer", target)
            if flags & 32:
                add("Finish now", "finish_timer", target)
        elif flags & 16:
            add("Entfernen" if de else "Remove", "remove_timer", target)
        return rows

    path.clear()
    add("Aktualisieren" if de else "Refresh", "timer_refresh")
    labels = {
        "active": "Aktiv",
        "paused": "Pausiert",
        "cancelled": "Abgebrochen",
        "finished": "Beendet",
    }
    for i, (uid, item) in enumerate(items.items(), 1):
        status = item["status"]
        title = item.get("name") or f"Timer {i}"
        caption = labels[status] if de else status.capitalize()
        if status in ("active", "paused") and number(left := item.get("remaining")):
            minutes, seconds = divmod(max(0, round(left)), 60)
            caption += f" {minutes}:{seconds:02}"
        add(f"{caption} / {title}", "timer_detail", uid)
    return rows


async def execute(hass, state, control):
    uid, _ = control.value
    items = await load(hass, state)
    if hass.states.get(state.entity_id) is not state or control.key not in choices(
        state, items, [uid], False
    ):
        raise ValueError("Timer changed")
    data = {"entity_id": state.entity_id, "timer_id": uid}
    if control.service in ("add_time", "subtract_time"):
        data["duration"] = 60
    await hass.services.async_call("timer_list", control.service, data, blocking=True)
