export const C300X_MEDIA_TRANSLATIONS = {
  en: {
    stop: "Stop", connecting: "Connecting",
    picture: "Adjust camera picture", brightness: "Brightness", contrast: "Contrast", saturation: "Colour saturation",
    picture_unavailable: "Picture settings are not available right now.",
    picture_not_applied: "The station did not apply this setting.", picture_busy: "The station is busy. Try again.", picture_reset: "Reset",
    previous: "Older media", next: "Newer media", history: "Media history",
    play: "Play", pause: "Pause", mute: "Mute", unmute: "Unmute", volume: "Volume",
    fullscreen: "Full screen", exit_fullscreen: "Exit full screen", seek: "Playback position",
    image: "Snapshot", video: "Recording", live: "Live", audio_live: "Connected, audio only",
    audio_only: "Audio only: this outdoor unit has no camera",
    loading: "Loading media", empty: "No saved media", unavailable: "Media unavailable",
    controls: "Media controls", expand: "Open large view", close: "Close",
  },
  de: {
    stop: "Stopp", connecting: "Verbindung wird aufgebaut",
    picture: "Kamerabild einstellen", brightness: "Helligkeit", contrast: "Kontrast", saturation: "Farbsättigung",
    picture_unavailable: "Die Bildeinstellungen sind gerade nicht verfügbar.",
    picture_not_applied: "Die Station hat diese Einstellung nicht übernommen.", picture_busy: "Die Station ist beschäftigt. Bitte erneut versuchen.", picture_reset: "Zurücksetzen",
    previous: "\u00c4ltere Medien", next: "Neuere Medien", history: "Medienverlauf",
    play: "Wiedergabe", pause: "Pause", mute: "Stummschalten", unmute: "Ton einschalten", volume: "Lautst\u00e4rke",
    fullscreen: "Vollbild", exit_fullscreen: "Vollbild beenden", seek: "Wiedergabeposition",
    image: "Schnappschuss", video: "Aufnahme", live: "Live", audio_live: "Verbunden, nur Ton",
    audio_only: "Nur Ton: Diese Außenstelle hat keine Kamera",
    loading: "Medien werden geladen", empty: "Keine gespeicherten Medien", unavailable: "Medien nicht verf\u00fcgbar",
    controls: "Mediensteuerung", expand: "Gro\u00dfe Ansicht \u00f6ffnen", close: "Schlie\u00dfen",
  },
  fr: {
    stop: "Arrêter", connecting: "Connexion",
    picture: "Régler l’image", brightness: "Luminosité", contrast: "Contraste", saturation: "Saturation",
    picture_unavailable: "Les réglages de l’image ne sont pas disponibles pour le moment.",
    picture_not_applied: "La station n’a pas appliqué ce réglage.", picture_busy: "La station est occupée. Réessayez.", picture_reset: "Réinitialiser",
    previous: "M\u00e9dias plus anciens", next: "M\u00e9dias plus r\u00e9cents", history: "Historique des m\u00e9dias",
    play: "Lire", pause: "Pause", mute: "Couper le son", unmute: "Activer le son", volume: "Volume",
    fullscreen: "Plein \u00e9cran", exit_fullscreen: "Quitter le plein \u00e9cran", seek: "Position de lecture",
    image: "Instantan\u00e9", video: "Enregistrement", live: "Direct", audio_live: "Connecté, audio seul",
    audio_only: "Audio seul : ce poste extérieur n’a pas de caméra",
    loading: "Chargement du m\u00e9dia", empty: "Aucun m\u00e9dia enregistr\u00e9", unavailable: "M\u00e9dia indisponible",
    controls: "Commandes multim\u00e9dias", expand: "Ouvrir la vue agrandie", close: "Fermer",
  },
  it: {
    stop: "Ferma", connecting: "Connessione",
    picture: "Regola immagine", brightness: "Luminosità", contrast: "Contrasto", saturation: "Saturazione",
    picture_unavailable: "Le impostazioni dell’immagine non sono disponibili al momento.",
    picture_not_applied: "La postazione non ha applicato questa impostazione.", picture_busy: "La postazione è occupata. Riprova.", picture_reset: "Ripristina",
    previous: "Media precedenti", next: "Media successivi", history: "Cronologia media",
    play: "Riproduci", pause: "Pausa", mute: "Disattiva audio", unmute: "Attiva audio", volume: "Volume",
    fullscreen: "Schermo intero", exit_fullscreen: "Esci da schermo intero", seek: "Posizione di riproduzione",
    image: "Istantanea", video: "Registrazione", live: "Diretta", audio_live: "Connesso, solo audio",
    audio_only: "Solo audio: questo posto esterno non ha una telecamera",
    loading: "Caricamento media", empty: "Nessun media salvato", unavailable: "Media non disponibili",
    controls: "Controlli multimediali", expand: "Apri la vista ingrandita", close: "Chiudi",
  },
  es: {
    stop: "Detener", connecting: "Conectando",
    picture: "Ajustar la imagen de la cámara", brightness: "Brillo", contrast: "Contraste", saturation: "Saturación",
    picture_unavailable: "Los ajustes de imagen no están disponibles en este momento.",
    picture_not_applied: "El videoportero no ha aplicado este ajuste.", picture_busy: "El videoportero está ocupado. Inténtalo de nuevo.", picture_reset: "Restablecer",
    previous: "Multimedia anterior", next: "Multimedia posterior", history: "Historial multimedia",
    play: "Reproducir", pause: "Pausa", mute: "Silenciar", unmute: "Activar sonido", volume: "Volumen",
    fullscreen: "Pantalla completa", exit_fullscreen: "Salir de pantalla completa", seek: "Posición de reproducción",
    image: "Instantánea", video: "Grabación", live: "En directo", audio_live: "Conectado, solo audio",
    audio_only: "Solo audio: esta placa exterior no tiene cámara",
    loading: "Cargando multimedia", empty: "No hay multimedia guardada", unavailable: "Multimedia no disponible",
    controls: "Controles multimedia", expand: "Abrir la vista ampliada", close: "Cerrar",
  },
};

export function mediaLanguage(hass) {
  return String(hass?.language || hass?.locale?.language || "en").toLowerCase().split("-")[0];
}

export function mediaLocalize(hass, key) {
  return C300X_MEDIA_TRANSLATIONS[mediaLanguage(hass)]?.[key] || C300X_MEDIA_TRANSLATIONS.en[key] || key;
}

// The time as it is written into an image: date and time in the zone of Home Assistant.
export function mediaStamp(hass, at) {
  const date = new Date(at * 1000), options = { hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" };
  let parts;
  if (!Number.isFinite(date.getTime())) return "";
  try { parts = new Intl.DateTimeFormat("en-CA", { ...options, timeZone: hass?.config?.time_zone }).formatToParts(date); }
  catch { parts = new Intl.DateTimeFormat("en-CA", options).formatToParts(date); }
  const part = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${part.year}-${part.month}-${part.day} ${part.hour}:${part.minute}:${part.second}`;
}
