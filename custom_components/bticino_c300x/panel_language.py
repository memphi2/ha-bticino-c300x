"""Presentation strings for the station. Never translate action IDs or entity names."""

from typing import Protocol

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_cached_translations

WEATHER_DE = {
    "sunny": "Sonnig",
    "clear-night": "Klar",
    "cloudy": "Bewölkt",
    "partlycloudy": "Teilweise bewölkt",
    "rainy": "Regen",
    "pouring": "Starkregen",
    "fog": "Nebel",
    "lightning": "Gewitter",
    "lightning-rainy": "Gewitter",
    "snowy": "Schnee",
    "snowy-rainy": "Schneeregen",
    "windy": "Windig",
    "windy-variant": "Windig",
    "hail": "Hagel",
    "exceptional": "Unwetter",
}


def condition(value, de):
    label = str(value or "-")
    if de:
        return WEATHER_DE.get(label, label)
    return {
        "partlycloudy": "Partly cloudy",
        "snowy-rainy": "Snow and rain",
        "windy-variant": "Windy and cloudy",
    }.get(label, label.replace("-", " ").capitalize())

DE = {
    "New timer": "Neuer Timer",
    "Set duration": "Dauer einstellen",
    "Set time": "Uhrzeit einstellen",
    "One-hour event": "Termin (1 Stunde)",
    "Set start and end": "Start und Ende festlegen",
    "All-day event": "Ganztägiger Termin",
    "Script": "Skript",
    "Slower": "Langsamer",
    "Faster": "Schneller",
    "Option": "Auswahl",
    "Set value": "Wert setzen",
    "Finish now": "Jetzt beenden",
    "Resume": "Fortsetzen",
    "Seconds": "Sekunden",
    "Seconds %": "Sekunden %",
    "Volume %": "Lautstärke %",
    "Change seconds": "Sekunden +/-",
    "Scan image": "Bild prüfen",
    "Announce": "Durchsage",
    "Skip version": "Überspringen",
    "Undo skip": "Wieder zeigen",
    "Group with": "Gruppieren mit",
    "Leave group": "Gruppe verlassen",
    "Horizontal": "Horizontal",
    "Start mowing": "Mähen",
    "Start siren": "Sirene starten",
    "Tone": "Ton",
    "Activity": "Aktivität",
    "Run with conditions": "Mit Bedingungen",
    "Edit text": "Text ändern",
    "Send message": "Nachricht senden",
    "Add item": "Eintrag hinzufügen",
    "Locate": "Suchen",
    "Clean spot": "Punktreinigung",
    "Up to date": "Aktuell",
    "Update available": "Update verfügbar",
    "People": "Personen",
    "Above horizon": "Über dem Horizont",
    "Below horizon": "Unter dem Horizont",
    "Mowing": "Mähen",
    "Set date": "Datum einstellen",
    "Set date and time": "Datum und Uhrzeit einstellen",
    "Start": "Start",
    "Play": "Abspielen",
    "Pause": "Pause",
    "Cancel": "Abbrechen",
    "Return to dock": "Zur Station",
    "Increase": "Erhöhen",
    "Decrease": "Verringern",
    "Reset": "Zurücksetzen",
    "No events": "Keine Termine",
    "Active": "Aktiv",
    "Docked": "Angedockt",
    "Cleaning": "Reinigt",
    "Returning": "Rückkehr",
    "Not home": "Abwesend",
    "Unavailable": "Nicht verfügbar",
    "Unknown": "Unbekannt",
    "On": "Ein",
    "Off": "Aus",
    "Open": "Offen",
    "Closed": "Geschlossen",
    "Opening": "Öffnet",
    "Closing": "Schließt",
    "Locked": "Verriegelt",
    "Unlocked": "Entriegelt",
    "Unlocking": "Entriegelt gerade",
    "Locking": "Verriegelt gerade",
    "Jammed": "Blockiert",
    "Disarmed": "Deaktiviert",
    "Armed": "Aktiviert",
    "Armed home": "Aktiviert (Zuhause)",
    "Armed away": "Aktiviert (Abwesend)",
    "Armed night": "Aktiviert (Nacht)",
    "Armed vacation": "Aktiviert (Urlaub)",
    "Armed custom bypass": "Aktiviert (Mit Bypass)",
    "Pending": "Anstehend",
    "Triggered": "Ausgelöst",
    "Arming": "Wird aktiviert",
    "Disarming": "Wird deaktiviert",
    "Activate scene": "Szene starten",
    "Press": "Drücken",
    "Ready": "Bereit",
    "Warm white": "Warmweiß",
    "Neutral white": "Neutralweiß",
    "Cool white": "Kaltweiß",
    "Door open": "Tür offen",
    "Door closed": "Tür geschlossen",
    "Door opening": "Tür öffnet",
    "Door closing": "Tür schließt",
    "Window open": "Fenster offen",
    "Window closed": "Fenster zu",
    "Clear": "Frei",
    "Motion detected": "Bewegung",
    "Occupied": "Belegt",
    "Away": "Abwesend",
    "Home": "Zuhause",
    "Dry": "Trocken",
    "Wet": "Nass",
    "Low battery": "Batterie schwach",
    "Smoke detected": "Rauch erkannt",
    "Gas detected": "Gas erkannt",
    "Tampering detected": "Manipulation",
    "Disconnected": "Getrennt",
    "Connected": "Verbunden",
    "Stopped": "Gestoppt",
    "Running": "Läuft",
    "All closed": "Alles geschlossen",
    "Playing": "Wiedergabe",
    "Paused": "Pausiert",
    "Idle": "Leerlauf",
    "Notifying": "Benachrichtigung",
    "Buffering": "Wird geladen",
    "Standby": "Standby",
    "Electric": "Elektrisch",
    "Performance": "Leistung",
    "High demand": "Hoher Bedarf",
    "Heat pump": "Wärmepumpe",
    "Heating": "Heizt",
    "Cooling": "Kühlt",
    "Drying": "Entfeuchtet",
    "Fan": "Lüfter",
    "Heat": "Heizen",
    "Cool": "Kühlen",
    "Heat cool": "Heizen/Kühlen",
    "Fan only": "Lüften",
    "Auto": "Automatik",
    "None": "Keine",
    "Eco": "Sparen",
    "Sleep": "Schlafen",
    "Comfort": "Komfort",
    "Lower target": "Untergrenze",
    "Upper target": "Obergrenze",
    "Low": "Niedrig",
    "Medium": "Mittel",
    "High": "Hoch",
    "White temperature": "Farbtemperatur",
    "Red": "Rot",
    "Amber": "Orange",
    "Yellow": "Gelb",
    "Green": "Grün",
    "Blue": "Blau",
    "Violet": "Violett",
    "White": "Weiß",
    "Effect": "Effekt",
    "Speed": "Drehzahl",
    "Oscillation": "Schwenken",
    "Direction": "Richtung",
    "Forward": "Vorwärts",
    "Reverse": "Rückwärts",
    "Preset": "Profil",
    "Range position": "Wert",
    "Activate": "Aktivieren",
    "Stop": "Stopp",
    "Brightness %": "Helligkeit %",
    "Position %": "Position %",
    "Target temperature": "Solltemperatur",
    "Slat angle %": "Lamellenwinkel %",
    "Humidity %": "Luftfeuchte %",
    "Speed %": "Drehzahl %",
    "White temperature K": "Farbtemperatur K",
    "Slat angle": "Lamellenwinkel",
    "Open slats": "Lamellen auf",
    "Close slats": "Lamellen zu",
    "Stop slats": "Lamellen stoppen",
    "Humidity": "Luftfeuchte",
    "Mode": "Modus",
    "Swing": "Schwenken",
    "Turn on": "Einschalten",
    "Turn off": "Ausschalten",
    "Volume": "Lautstärke",
    "Mute": "Stumm",
    "Unmute": "Ton an",
    "Previous": "Zurück",
    "Next": "Weiter",
    "Quieter": "Leiser",
    "Louder": "Lauter",
    "Shuffle": "Zufall",
    "Repeat": "Wiederholen",
    "One": "Ein Titel",
    "All": "Alle",
    "Source": "Quelle",
    "Sound": "Klang",
    "Bypassed": "Umgangen",
    "Invalid code": "Code falsch",
    "Check open sensors": "Offene Sensoren prüfen",
    "Action not allowed": "Aktion nicht erlaubt",
    "Request refused": "Abgelehnt",
    "Request failed": "Fehlgeschlagen",
    "Request sent": "Gesendet",
}


def german(hass: HomeAssistant | None) -> bool:
    language = getattr(getattr(hass, "config", None), "language", "en")
    return str(language).lower().replace("_", "-").split("-")[0] == "de"


def translate(label: str) -> str:
    for prefix, translated in (
        ("Since ", "Seit "),
        ("Last used ", "Zuletzt "),
        ("Open sensors: ", "Offene Sensoren: "),
    ):
        if label.startswith(prefix):
            return translated + label[len(prefix) :]
    return DE.get(label, label)


def control_label(label: str) -> str:
    name, sep, value = label.partition(" / ")
    if not sep:
        return translate(name)
    if name == "Start" and value in ("Seconds", "Seconds %", "Volume %"):
        value = DE[value]
    if name in ("Mode", "Fan", "Direction", "Repeat", "Preset", "Swing", "Horizontal"):
        value = DE.get(value.capitalize(), value)
    return translate(name) + sep + value


type TileFields = tuple[str, str, str, *tuple[object, ...]]


def display_fields(
    state: State | None, area: str | None, value: str, fields: TileFields
) -> tuple[str, TileFields]:
    icon, status, extra, *raw = fields
    if not state or state.state in ("unknown", "unavailable"):
        return translate(value), (icon, translate(status), translate(extra), *raw)
    domain = state.domain
    a = state.attributes
    if domain == "weather":
        extra = condition(state.state, True)
    if not (
        (domain == "calendar" and a.get("message"))
        or (domain == "cover" and area)
        or domain in ("select", "input_select", "text", "input_text")
        or (domain == "media_player" and a.get("media_title"))
        or (domain == "light" and a.get("effect") == status)
    ):
        status = translate(status)
    if domain != "media_player" or not (a.get("media_artist") or a.get("source")):
        extra = translate(extra)
    if domain == "weather":
        value = extra
    elif domain in ("button", "input_button", "scene", "assist_satellite", "update"):
        value = status
    elif (
        domain in ("sensor", "number", "input_number")
        and state.state.replace(".", "", 1).lstrip("-").isdecimal()
    ):
        value = value.replace(state.state, state.state.replace(".", ","), 1)
    elif domain in ("cover", "valve") and value.endswith("% open"):
        value = value.removesuffix(" open") + " offen"
    elif (
        domain not in ("select", "input_select", "sensor", "text", "input_text")
        and value == state.state
    ):
        value = translate(value.replace("_", " ").capitalize())
    return value, (icon, status, extra, *raw)


class LabelLookup(Protocol):
    def __call__(self, value: object, attribute: str | None = None) -> str | None: ...


def ha_labels(hass: HomeAssistant | None, state: State | None) -> LabelLookup | None:
    """Use only the two relevant HA translation caches for a visible entity."""
    if (
        not isinstance(hass, HomeAssistant)
        or not state
        or state.state in ("unknown", "unavailable")
    ):
        return None
    language = hass.config.language
    domain = state.domain
    entry = er.async_get(hass).async_get(state.entity_id)
    sources = []
    if entry and entry.translation_key:
        names = async_get_cached_translations(hass, language, "entity", entry.platform)
        sources.append(
            (
                names,
                f"component.{entry.platform}.entity.{domain}.{entry.translation_key}",
            )
        )
    common = async_get_cached_translations(hass, language, "entity_component", domain)
    if kind := state.attributes.get("device_class"):
        sources.append((common, f"component.{domain}.entity_component.{kind}"))
    sources.append((common, f"component.{domain}.entity_component._"))

    def lookup(value: object, attribute: str | None = None) -> str | None:
        suffix = f"state.{value}"
        if attribute:
            suffix = f"state_attributes.{attribute}.{suffix}"
        for labels, prefix in sources:
            if label := labels.get(f"{prefix}.{suffix}"):
                return label
        return None

    return lookup


def localized_fields(
    state: State,
    area: str | None,
    value: str,
    fields: TileFields,
    lookup: LabelLookup,
    original_value: str,
    original_status: str,
) -> tuple[str, TileFields]:
    """Keep live measurements, custom names and the command state intact."""
    icon, status, extra, *raw = fields
    domain, a = state.domain, state.attributes
    label = lookup(state.state)
    if domain in ("climate", "water_heater"):
        action, preset = a.get("hvac_action"), a.get("preset_mode")
        status = (lookup(action, "hvac_action") if action else label) or status
        extra = (lookup(preset, "preset_mode") if preset else label) or extra
    elif domain == "weather":
        value = extra = label or extra
    elif domain == "event":
        value = status = lookup(a.get("event_type"), "event_type") or status
    elif domain == "fan" and a.get("preset_mode"):
        extra = lookup(a["preset_mode"], "preset_mode") or extra
    if label and domain not in (
        "text",
        "input_text",
        "input_select",
        "calendar",
        "event",
    ):
        if original_value == state.state or domain == "binary_sensor":
            value = label
        if domain in (
            "binary_sensor",
            "select",
            "alarm_control_panel",
            "lock",
            "update",
            "assist_satellite",
        ) or (
            original_status == state.state.replace("_", " ").capitalize()
            and domain not in ("climate", "water_heater", "weather")
            and not (domain == "cover" and area)
            and not (domain == "light" and a.get("effect"))
            and not (domain == "media_player" and a.get("media_title"))
        ):
            status = label
    return value, (icon, status, extra, *raw)
