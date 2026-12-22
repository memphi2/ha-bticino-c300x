"""Small state summaries from the selected entity alone."""

from datetime import datetime

from homeassistant.util import dt

ACTIVITY = {
    "ai_task",
    "conversation",
    "image",
    "infrared",
    "notify",
    "radio_frequency",
    "stt",
    "tts",
    "wake_word",
}

# Pair each off/on meaning with the same pair in German.
_BINARY = {
    "battery": ("Normal", "Low battery", "Normal", "Batterie schwach"),
    "battery_charging": ("Not charging", "Charging", "Lädt nicht", "Lädt"),
    "carbon_monoxide": ("Clear", "CO detected", "Frei", "CO erkannt"),
    "cold": ("Normal", "Cold", "Normal", "Kalt"),
    "connectivity": ("Disconnected", "Connected", "Getrennt", "Verbunden"),
    "door": ("Door closed", "Door open", "Tür zu", "Tür offen"),
    "gas": ("Clear", "Gas detected", "Frei", "Gas erkannt"),
    "glass_break": ("Clear", "Glass break", "Frei", "Glasbruch"),
    "heat": ("Normal", "Hot", "Normal", "Heiß"),
    "light": ("Dark", "Light", "Dunkel", "Hell"),
    "lock": ("Locked", "Unlocked", "Verriegelt", "Entriegelt"),
    "moisture": ("Dry", "Wet", "Trocken", "Nass"),
    "motion": ("Clear", "Motion detected", "Frei", "Bewegung"),
    "moving": ("Stationary", "Moving", "Still", "In Bewegung"),
    "occupancy": ("Clear", "Occupied", "Frei", "Belegt"),
    "opening": ("Closed", "Open", "Geschlossen", "Offen"),
    "plug": ("Unplugged", "Plugged in", "Ausgesteckt", "Eingesteckt"),
    "power": ("No power", "Powered", "Stromlos", "Strom vorhanden"),
    "presence": ("Away", "Home", "Abwesend", "Zu Hause"),
    "problem": ("OK", "Problem", "OK", "Problem"),
    "running": ("Stopped", "Running", "Gestoppt", "Läuft"),
    "safety": ("Safe", "Unsafe", "Sicher", "Unsicher"),
    "smoke": ("Clear", "Smoke detected", "Frei", "Rauch erkannt"),
    "sound": ("Quiet", "Sound detected", "Ruhig", "Geräusch erkannt"),
    "tamper": ("Clear", "Tampering detected", "Frei", "Manipulation"),
    "update": ("Up to date", "Update available", "Aktuell", "Update verfügbar"),
    "vibration": ("Still", "Vibration", "Still", "Vibration"),
    "window": ("Window closed", "Window open", "Fenster zu", "Fenster offen"),
}
_BINARY["garage_door"] = _BINARY["door"]

_EVENTS = {
    "ring": ("Ring", "Klingeln"),
    "opened": ("Opened", "Geöffnet"),
    "closed": ("Closed", "Geschlossen"),
    "unlock_requested": ("Unlock requested", "Türöffnung angefragt"),
    "activated": ("Activated", "Aktiviert"),
    "executed": ("Executed", "Ausgeführt"),
    "missed": ("Missed", "Verpasst"),
    "caller_address": ("Caller address", "Rufadresse"),
    "call_ended": ("Call ended", "Ruf beendet"),
    "call_missed": ("Missed call", "Verpasster Ruf"),
    "incoming": ("Incoming", "Eingehend"),
    "outgoing": ("Outgoing", "Ausgehend"),
    "answered": ("Answered", "Angenommen"),
    "ended": ("Ended", "Beendet"),
    "peer_identified": ("Peer identified", "Gegenstelle erkannt"),
    "completed": ("Completed", "Abgeschlossen"),
    "failed": ("Failed", "Fehlgeschlagen"),
    "in_progress": ("In progress", "Läuft"),
    "door_unlock": ("Unlock requested", "Türöffnung angefragt"),
    "stair_light": ("Light requested", "Licht angefragt"),
    "actuator_press": ("Press requested", "Betätigung angefragt"),
    "door_opened": ("Door open", "Tür offen"),
    "door_closed": ("Door closed", "Tür zu"),
    "floor_call": ("Floor call", "Etagenruf"),
    "incoming_call": ("Incoming call", "Eingehender Ruf"),
    "call_answered": ("Call answered", "Ruf angenommen"),
    "camera_view": ("Camera requested", "Kamera angefragt"),
    "intercom_request": ("Intercom request", "Interner Ruf"),
}
_SOURCES = {
    "service": ("Service", "Dienst"),
    "station": ("Station", "Station"),
    "display": ("Display", "Display"),
    "agent": ("Agent", "Agent"),
    "app": ("App", "App"),
    "ha": ("HA", "HA"),
    "bus": ("Bus", "Bus"),
    "contact": ("Contact", "Kontakt"),
    "entrance": ("Entrance", "Eingang"),
    "floor": ("Floor", "Etage"),
    "local": ("Local", "Lokal"),
}


def binary_status(kind, active, de):
    labels = _BINARY.get(kind)
    return labels[2 * de + active] if labels else None


def local_time(value):
    # A malformed or out-of-range attribute shows as missing, not as an error.
    try:
        if isinstance(value, str):
            value = dt.parse_datetime(value)
        if isinstance(value, datetime) and value.tzinfo:
            return dt.as_local(value).strftime("%d.%m. %H:%M")
    except (ValueError, OverflowError):
        return None
    return None


def secondary(state, status, extra, de):
    """Never include notification contents, coordinates or media URLs."""
    domain, a, raw = state.domain, state.attributes, state.state
    if domain == "timer_list" and raw.isdecimal():
        return raw, "Aktive Timer" if de else "Active timers"
    if domain == "tag":
        return (
            local_time(raw) or ("Noch kein Scan" if de else "Not scanned yet"),
            ("Letzter Scan" if de else "Last scan") if raw != "unknown" else "-",
        )
    if domain == "alert":
        status = {
            "idle": ("Idle", "Inaktiv"),
            "on": ("Active", "Aktiv"),
            "off": ("Acknowledged", "Bestätigt"),
        }.get(raw, (status, status))[de]
    elif domain == "plant":
        if raw == "problem":
            status = "Problem"
            extra = a.get("problem") or extra
        elif raw == "ok":
            status = "OK"
            if isinstance(a.get("moisture"), (int, float)):
                extra = ("Feuchte " if de else "Moisture ") + f"{a['moisture']:g}%"
    elif domain == "configurator":
        status = {
            "configure": ("Setup required", "Einrichtung nötig"),
            "configured": ("Configured", "Eingerichtet"),
        }.get(raw, (status, status))[de]
    elif domain == "remember_the_milk":
        status = (
            "OK" if raw == "ok" else ("Anmeldung prüfen" if de else "Check sign-in")
        )
    elif domain in ACTIVITY:
        if raw == "unknown":
            return (
                ("Noch kein Bild" if de else "No image yet", "-")
                if domain == "image"
                else ("Noch unbenutzt" if de else "No activity yet", "-")
            )
        if when := local_time(raw):
            label = (
                ("Updated", "Aktualisiert")
                if domain == "image"
                else ("Last used", "Zuletzt")
            )
            return when, label[de]
    elif domain == "event":
        if raw == "unknown":
            return ("Kein Ereignis" if de else "No event yet"), "-"
        kind = str(a.get("event_type") or "")
        if kind in _EVENTS:
            status = _EVENTS[kind][de]
        source = _SOURCES.get(str(a.get("source")))
        if source:
            origin = source[de] + ("?" if a.get("attribution") == "inferred" else "")
            target = a.get("target_name") or a.get("unit_name") or a.get("address")
            extra = origin + (f" / {target}" if target else "")
        elif when := local_time(raw):
            extra = when
    elif domain == "assist_satellite" and de:
        status = {
            "listening": "Hört zu",
            "processing": "Verarbeitet",
            "responding": "Antwortet",
        }.get(raw, status)
    elif domain == "group" and isinstance(a.get("entity_id"), (list, tuple)):
        extra = ("Entitäten " if de else "Entities ") + str(len(a["entity_id"]))
    elif domain in ("automation", "script"):
        if when := local_time(a.get("last_triggered")):
            extra = ("Zuletzt " if de else "Last run ") + when
    elif domain == "schedule":
        if when := local_time(a.get("next_event")):
            extra = ("Wechsel " if de else "Next change ") + when
    elif domain == "todo":
        extra = "Offene Aufgaben" if de else "Open tasks"
    elif domain == "counter" and a.get("step") is not None:
        extra = ("Schritt " if de else "Step ") + str(a["step"])
    elif domain in ("air_quality", "geo_location", "proximity"):
        status = (raw + " " + str(a.get("unit_of_measurement") or "")).strip()
        if domain == "air_quality" and a.get("air_quality_index") is not None:
            extra = f"AQI {a['air_quality_index']}"
        elif domain == "geo_location" and a.get("source"):
            extra = str(a["source"])
    elif domain == "sun" and de and extra.endswith(" degrees"):
        extra = extra.removesuffix(" degrees") + " Grad"
    return status, extra
