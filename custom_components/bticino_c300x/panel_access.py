"""One-shot confirmations for a selected lock or alarm panel."""

import asyncio
import math
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from homeassistant.core import Event, HomeAssistant, State, callback, valid_entity_id
from homeassistant.util import dt

from .panel_details import feature_mask
from .panel_language import translate

ACCESS = "smart_home_access"
ALARMO = "smart_home_alarmo"
MODES = {
    "home": (1, "armed_home"),
    "away": (2, "armed_away"),
    "night": (4, "armed_night"),
    "custom": (16, "armed_custom_bypass"),
    "vacation": (32, "armed_vacation"),
}
ALARM_MODES = (*(target for _, target in MODES.values()), "disarmed")
ERRORS = {
    "invalid_code": "Invalid code",
    "open_sensors": "Check open sensors",
    "not_allowed": "Action not allowed",
}


EXTRA_DOMAINS = ("button", "input_button", "scene", "script", "input_boolean", "switch")


def valid_shortcut(key: object) -> bool:
    return (
        isinstance(key, str)
        and valid_entity_id(key)
        and key.partition(".")[0] in EXTRA_DOMAINS
        and not key.endswith(".all")
    )


def shortcut_action(hass: HomeAssistant, key: str) -> tuple[str, str, str] | None:
    """Offer one explicit action. Never stop an already running script."""
    if not valid_shortcut(key):
        return None
    state = hass.states.get(key)
    if state is None or state.state == "unavailable":
        return None
    domain = state.domain
    if domain == "script" and state.state != "off":
        return None
    if domain in ("input_boolean", "switch"):
        if state.state not in ("on", "off"):
            return None
        service = "turn_on" if state.state == "off" else "turn_off"
    else:
        service = "press" if domain in ("button", "input_button") else "turn_on"
    return state.name, domain, service


def _alarmo(hass: HomeAssistant, key: str) -> object | None:
    """Match the selected area or master without requiring Alarmo at import time."""
    data = getattr(hass, "data", {}).get("alarmo")
    if not isinstance(data, dict):
        return None
    areas = data.get("areas", {})
    if not isinstance(areas, dict):
        return None
    return next(
        (
            item
            for item in (*areas.values(), data.get("master"))
            if getattr(item, "entity_id", None) == key
        ),
        None,
    )


def _policy(state: State, item: object | None) -> dict[str, int]:
    a = state.attributes
    flags = feature_mask(a.get("supported_features", 0))
    code = a.get("code_format")
    # 0 confirmation only, 1 numeric, 2 printable text
    keypad = 0 if not code else 1 if code == "number" else 2
    # Locks publish a pattern. Recognise common PIN shapes without executing it.
    if (
        state.domain == "lock"
        and isinstance(code, str)
        and re.fullmatch(r"\^?(?:\\d|\[0-9\])(?:[+*]|\{[0-9]+(?:,[0-9]*)?\})?\$?", code)
    ):
        keypad = 1
    mode = state.state
    if state.domain == "lock":
        lock_actions = []
        if mode == "locked":
            lock_actions.append("unlock")
        if mode == "unlocked":
            lock_actions.append("lock")
        if mode in ("locked", "unlocked") and flags & 1:
            lock_actions.append("open")
        return dict.fromkeys(lock_actions, keypad)
    if state.domain != "alarm_control_panel":
        return {}
    actions = {}
    if mode in ("arming", "pending", "triggered") or mode in {
        v for _, v in MODES.values()
    }:
        actions["disarm"] = keypad
    if mode in ("arming", "pending") and item is not None:
        actions["skip"] = 0
    if mode == "disarmed" or mode in {v for _, v in MODES.values()}:
        arm = 0 if a.get("code_arm_required") is False else keypad or 1
        for name, (flag, target) in MODES.items():
            if flags & flag and mode != target:
                actions[name] = arm
    return actions


def _open_contacts(
    data: Mapping[str, Any], item: object, state: State
) -> dict[str, int] | None:
    """Read Alarmo's current blockers, grouped by the modes they prevent."""
    validate = getattr(data.get("sensor_handler"), "validate_arming_event", None)
    if not callable(validate) or state.state != "disarmed":
        return None
    areas = (
        data["areas"].values()
        if data.get("master") is item and data.get("areas")
        else (item,)
    )
    config = getattr(data["sensor_handler"], "_config", {}) or {}
    flags = feature_mask(state.attributes.get("supported_features"))
    if not flags:
        return None
    contacts: dict[str, int] = {}
    checked = False
    try:
        for area in areas:
            area_id = getattr(area, "area_id", None)
            if not area_id:
                return None
            current = getattr(area, "state", state.state)
            for bit, target in MODES.values():
                area_flags = getattr(area, "supported_features", flags)
                if not isinstance(area_flags, int) or area_flags < 0:
                    return None
                if not flags & area_flags & bit or current == target:
                    continue
                opened, _ = validate(area_id, target, use_delay=False)
                if not isinstance(opened, dict):
                    return None
                checked = True
                for key in opened:
                    if not isinstance(key, str):
                        continue
                    if (
                        current == "disarmed"
                        and config.get(key, {}).get("type") == "motion"
                    ):
                        continue
                    contacts[key] = contacts.get(key, 0) | bit
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return contacts if checked else None


type Signature = tuple[str, str, datetime, int, tuple[tuple[str, int], ...]]
type TimerKey = tuple[datetime, str, str, list[str]]


class Access:
    def __init__(
        self, hass: HomeAssistant, options: Mapping[str, Any], changed: asyncio.Event
    ) -> None:
        self.hass = hass
        self.options = options
        self.changed = changed
        self.modes: Sequence[str] | None = None
        self.key: str | None = None
        self.unsub: list[Callable[[], None]] = []
        self.token: str | None = None
        self.context: int | None = None
        self.notice = "-"
        self.blocked: list[str] = []
        self.timer: tuple[TimerKey, bytes] | None = None
        self.busy = False
        self.bound: Signature | None = None

    def select(self, key: str | None, *, modes: Sequence[str] | None = None) -> None:
        self.modes = modes
        for unsubscribe in self.unsub:
            unsubscribe()
        self.unsub.clear()
        self.key = (
            key if key and key.startswith(("lock.", "alarm_control_panel.")) else None
        )
        self.timer = None
        self.bound = self.context = self.token = None
        self.notice = "-"
        self.blocked = []
        if self.item is not None:
            for name in (
                "alarmo_failed_to_arm",
                "alarmo_command_success",
                "alarmo_ready_to_arm_modes_updated",
            ):
                self.unsub.append(self.hass.bus.async_listen(name, self.event))

    @property
    def item(self) -> object | None:
        if self.key and self.options.get(ALARMO) is True:
            return _alarmo(self.hass, self.key)
        return None

    @callback
    def event(self, event: Event[dict[str, Any]]) -> None:
        data = event.data
        if data.get("entity_id") != self.key:
            return
        if event.event_type == "alarmo_ready_to_arm_modes_updated":
            self.changed.set()
            return
        if self.context is None or data.get("context_id") != self.context:
            return
        self.context = None
        if event.event_type == "alarmo_failed_to_arm":
            self.notice = ERRORS.get(data.get("reason", ""), "Request refused")
            sensors = data.get("sensors")
            self.blocked = (
                list(sensors) if isinstance(sensors, (list, tuple, dict)) else []
            )
        else:
            self.notice = "-"
            self.blocked = []
        self.changed.set()

    def snapshot(self) -> tuple[State, object | None, dict[str, int]] | None:
        state = self.hass.states.get(self.key) if self.key else None
        if not state or state.state in ("unknown", "unavailable"):
            return None
        item = self.item
        enabled = self.options.get(ACCESS)
        allowed = isinstance(enabled, (list, tuple)) and self.key in enabled
        policy = _policy(state, item) if allowed else {}
        if state.domain == "alarm_control_panel" and self.modes is not None:
            policy = {
                name: pad
                for name, pad in policy.items()
                if name == "skip"
                or ("disarmed" if name == "disarm" else MODES[name][1]) in self.modes
            }
        if item is not None and policy:
            store = getattr(
                getattr(self.hass.data["alarmo"].get("coordinator"), "store", None),
                "config",
                None,
            )
            if getattr(store, "code_format", None) == "text":
                policy = {k: 2 if v else 0 for k, v in policy.items()}
        return state, item, policy

    @staticmethod
    def signature(
        state: State, item: object | None, policy: dict[str, int]
    ) -> Signature:
        return (
            state.entity_id,
            state.state,
            state.last_changed,
            id(item),
            tuple(policy.items()),
        )

    def rows(self, clean: Callable[[str], str], *, de: bool = False) -> bytes:
        snap = self.snapshot()
        if not snap:
            self.timer = None
            self.bound = self.token = self.context = None
            return b"&-\n"
        state, item, policy = snap
        signature = self.signature(*snap)
        if self.bound != signature:
            self.bound = signature
            self.context = None
            self.notice = "-"
            self.blocked = []
            self.token = None
        if self.token is None and policy and not self.busy:
            self.token = secrets.token_hex(8)
        ready = getattr(item, "_ready_to_arm_modes", None)
        if not isinstance(ready, (set, frozenset, list, tuple, dict)):
            ready = None
        readiness = (
            0
            if ready is None
            else sum(flag for flag, name in MODES.values() if name in ready)
        )
        remaining = 0
        expires = getattr(item, "expiration", None)
        if (
            isinstance(expires, datetime)
            and expires.tzinfo
            and state.state
            in (
                "pending",
                "arming",
                "triggered",
            )
        ):
            remaining = max(
                0, min(86400, math.ceil((expires - dt.utcnow()).total_seconds()))
            )
        actions = ",".join(f"{k}{v}" for k, v in policy.items()) or "-"
        kind = (
            "Alarmo"
            if item is not None
            else "Lock"
            if state.domain == "lock"
            else "Alarm"
        )
        lines = [
            f"&{self.token or '-'}\t{kind}\t{actions}\t{readiness if ready is not None else -1}\t{remaining}\t{clean(translate(self.notice) if de else self.notice)}\n"
        ]
        a = state.attributes
        if item is not None:
            contacts = _open_contacts(self.hass.data["alarmo"], item, state)
            opened = a.get("open_sensors")
            if contacts is not None:
                opened = contacts
            elif opened is None:
                opened = getattr(item, "open_sensors", None)
                if opened is None:
                    opened = getattr(item, "_open_sensors", None)
            if isinstance(opened, (tuple, list, dict)):
                self.blocked = [k for k in self.blocked if k in opened]
            else:
                opened = self.blocked
            if contacts is not None and not contacts and self.notice == "-":
                lines[0] = (
                    lines[0].removesuffix("-\n")
                    + ("Keine offenen Sensoren" if de else "No open sensors")
                    + "\n"
                )
            seen = set()
            for group, ids in (
                ("Open", opened),
                ("Bypassed", a.get("bypassed_sensors")),
            ):
                if not isinstance(ids, (list, tuple, dict)):
                    continue
                for sensor in ids:
                    if not isinstance(sensor, str) or sensor in seen:
                        continue
                    seen.add(sensor)
                    s = self.hass.states.get(sensor)
                    label = s.name if s else sensor
                    mask = (
                        contacts.get(sensor, 0) if contacts and group == "Open" else 0
                    )
                    lines.append(f":{group[0]}{mask}\t{clean(label)}\n")
                    if len(lines) >= 65:
                        break
                if len(lines) >= 65:
                    break
        # LVGL counts down locally. Rebase only when a new view is sent.
        payload = "".join(lines).encode()
        if remaining and isinstance(expires, datetime):
            identity = (expires, lines[0].rsplit("\t", 2)[0], self.notice, lines[1:])
            if self.timer and self.timer[0] == identity:
                return self.timer[1]
            self.timer = (identity, payload)
        else:
            self.timer = None
        return payload

    def perform(self, message: str) -> None:
        """Use only the current entity. Never retain or log a submitted code."""
        parts = message.split(" ", 4)
        if len(parts) != 5 or parts[0] != "A":
            return
        _, token, action, flags, code = parts
        snap = self.snapshot()
        if (
            not snap
            or self.busy
            or token != self.token
            or self.signature(*snap) != self.bound
        ):
            return
        state, item, policy = snap
        if action not in policy or flags not in ("0", "1", "2", "3"):
            return
        if flags != "0" and (item is None or action not in MODES):
            return
        pad = policy[action]
        if (
            bool(pad) != bool(code)
            or not code.isascii()
            or len(code) > 32
            or (pad == 1 and not code.isdecimal())
            or (code and not code.isprintable())
        ):
            return
        key = state.entity_id
        data: dict[str, Any] = {"entity_id": key}
        if code:
            data["code"] = code
        domain = state.domain
        service = action
        if item is not None:
            domain = "alarmo"
            if action == "skip":
                service = "skip_delay"
            else:
                self.context = secrets.randbits(31)
                data["context_id"] = self.context
                if action in MODES:
                    service = "arm"
                    data.update(
                        mode=action,
                        skip_delay=bool(int(flags) & 1),
                        force=bool(int(flags) & 2),
                    )
        elif domain == "alarm_control_panel":
            service = (
                "alarm_disarm"
                if action == "disarm"
                else "alarm_arm_" + MODES[action][1].removeprefix("armed_")
            )
        self.token = None
        self.busy = True
        self.notice = "Request sent"
        self.changed.set()
        # Consume the confirmation before scheduling, without blocking navigation.
        self.hass.async_create_task(self._send(key, domain, service, data))

    async def _send(
        self, key: str, domain: str, service: str, data: dict[str, Any]
    ) -> None:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except Exception:  # noqa: BLE001 - never include service data in panel errors
            if self.key == key:
                self.notice = "Request failed"
        finally:
            self.busy = False
            self.changed.set()
