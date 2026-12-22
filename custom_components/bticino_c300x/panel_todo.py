"""To-do item actions for the expanded list. Only opaque keys reach the panel."""

import json
import re
from collections import Counter
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime
from hashlib import blake2s

from homeassistant.components.todo import TodoListEntityFeature

from . import panel_entry
from .panel_controls import Control
from .panel_details import feature_mask, unavailable


@dataclass(frozen=True)
class _Task(Control):
    due: str = ""
    description: str = dataclass_field(default="", repr=False)


def _editable(state):
    if unavailable(state) or state.domain != "todo" or state.entity_id == "todo.all":
        return False
    flags = feature_mask(state.attributes.get("supported_features", 0))
    return bool(flags & TodoListEntityFeature.UPDATE_TODO_ITEM)


def _key(entity_id, uid, summary, status):
    payload = json.dumps([entity_id, uid, summary, status]).encode()
    return "fd" + blake2s(payload, digest_size=4).hexdigest()


async def load(hass, state, de=False) -> dict[str, Control]:
    """Offer open items first. Reordering cannot redirect a press."""
    if not _editable(state):
        return {}
    entity_id = state.entity_id
    response = await hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": entity_id},
        blocking=True,
        return_response=True,
    )
    result = response.get(entity_id) if isinstance(response, dict) else None
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        return {}
    # HA accepts either a UID or a summary. Refuse ambiguous targets, including
    # a UID matching another item's summary beyond the visible page.
    names: Counter[str] = Counter()
    for item in items:
        if isinstance(item, dict):
            names.update(
                {
                    s
                    for s in (item.get("uid"), item.get("summary"))
                    if isinstance(s, str)
                }
            )
    controls = {}
    collisions = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        uid, summary, status = item.get("uid"), item.get("summary"), item.get("status")
        if not (
            isinstance(uid, str)
            and uid.strip()
            and names[uid] == 1
            and isinstance(summary, str)
            and summary.strip()
            and status in ("needs_action", "completed")
        ):
            continue
        key = _key(
            entity_id,
            uid,
            summary,
            (status, str(item.get("due")), item.get("description")),
        )
        if key in controls:
            collisions.add(key)
            continue
        done = status == "completed"
        action = (
            ("Wieder öffnen" if de else "Reopen")
            if done
            else ("Erledigen" if de else "Complete")
        )
        controls[key] = _Task(
            f"{action} / {summary}",
            "update_item",
            "item",
            uid,
            selected=done,
            due=str(item.get("due") or ""),
            description=item.get("description") or "",
        )
    for key in collisions:
        del controls[key]
    return dict(sorted(controls.items(), key=lambda row: row[1].selected))


def choices(state, items, path, de):
    if not items:
        path.clear()
        return {}
    if not path:
        edit = Control("Bearbeiten" if de else "Edit tasks", "edit_tasks")
        return {edit.key: edit, **items}
    back = Control("Zurück" if de else "Back", "todo_back", value=tuple(path))
    rows = {back.key: back}
    if len(path) == 1:
        for token, item in items.items():
            ctl = Control(item.label.partition(" / ")[2], "edit_task", value=token)
            rows[ctl.key] = ctl
        return rows
    token = path[1]
    if token not in items:
        path.clear()
        return choices(state, items, path, de)
    task = items[token]
    title = task.label.partition(" / ")[2]
    flags = state.attributes["supported_features"]
    clearable = {}
    if task.due:
        due = "due_date" if len(task.due) == 10 else "due_datetime"
        if not flags & TodoListEntityFeature.SET_DUE_DATE_ON_ITEM:
            due = "due_datetime"
        elif not flags & TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM:
            due = "due_date"
        if flags & (
            TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
            | TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM
        ):
            clearable[due] = "Fälligkeit entfernen" if de else "Clear due date"
    if task.description and flags & TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM:
        clearable["description"] = (
            "Beschreibung entfernen" if de else "Clear description"
        )
    if flags & TodoListEntityFeature.DELETE_TODO_ITEM:
        clearable["item"] = "Aufgabe löschen" if de else "Delete task"
    if len(path) > 2:
        if caption := clearable.get(path[2]):
            ctl = Control(f"{caption}? / {title}", "confirm_clear", path[2], token)
            rows[ctl.key] = ctl
        return rows
    for field, feature, label in [
        (
            "rename",
            TodoListEntityFeature.UPDATE_TODO_ITEM,
            "Umbenennen" if de else "Rename",
        ),
        (
            "due_date",
            TodoListEntityFeature.SET_DUE_DATE_ON_ITEM,
            "Fällig am" if de else "Due date",
        ),
        (
            "due_datetime",
            TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM,
            "Datum und Uhrzeit" if de else "Due date and time",
        ),
        (
            "description",
            TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM,
            "Beschreibung" if de else "Description",
        ),
    ]:
        if flags & feature:
            initial = {"rename": title, "description": task.description}.get(
                field, task.due
            )
            ctl = Control(
                f"{label} / {title}",
                "update_item",
                field,
                token,
                editor=True,
                initial=initial if isinstance(initial, str) else "",
            )
            rows[ctl.key] = ctl
    for name, caption in clearable.items():
        ctl = Control(f"{caption} / {title}", "ask_clear", name, token)
        rows[ctl.key] = ctl
    return rows


def _parse(ctl, text):
    if (
        not ctl.editor
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 96
        or not panel_entry.printable(text)
    ):
        raise ValueError("Invalid task input")
    value = text.strip()
    if ctl.field in ("due_date", "due_datetime"):
        pattern = "%Y-%m-%d" if ctl.field == "due_date" else "%Y-%m-%d %H:%M"
        parsed = datetime.strptime(value, pattern)
        if parsed.strftime(pattern) != value:
            raise ValueError("Invalid due date")
        value = (
            parsed.date().isoformat() if ctl.field == "due_date" else parsed.isoformat()
        )
    return value


async def edit(hass, state, ctl, text):
    path = ["edit", ctl.value]
    if ctl.service == "confirm_clear" and text is None:
        path.append(ctl.field)
        value = None
    else:
        value = _parse(ctl, text)
    items = await load(hass, state)
    current = hass.states.get(state.entity_id)
    if not _editable(current) or ctl.key not in choices(current, items, path, False):
        raise ValueError("Task changed")
    data = {"entity_id": state.entity_id, "item": items[ctl.value].value}
    deleting = ctl.service == "confirm_clear" and ctl.field == "item"
    if not deleting:
        data[ctl.field] = value
    await hass.services.async_call(
        "todo", "remove_item" if deleting else "update_item", data, blocking=True
    )


async def execute(hass, state, key) -> bool:
    """Never invert a changed status or address an item by its displayed title."""
    if not re.fullmatch("fd[0-9a-f]{8}", key):
        return False
    control = (await load(hass, state)).get(key)
    if control is None or not _editable(hass.states.get(state.entity_id)):
        return False
    await hass.services.async_call(
        "todo",
        "update_item",
        {
            "entity_id": state.entity_id,
            "item": control.value,
            "status": "needs_action" if control.selected else "completed",
        },
        blocking=True,
    )
    return True
