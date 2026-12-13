// Sentences Home Assistant says to the visitor while a call rings: one button
// each, from the card's `quick_replies`. A tap answers the call, says the
// sentence and hangs up (action bticino_c300x.reply_to_call).

export const C300X_QUICK_REPLY_LIMIT = 5;
const MESSAGE_LIMIT = 200;

export function c300xQuickReplies(config) {
  const list = Array.isArray(config?.quick_replies) ? config.quick_replies : [];
  const seen = new Set();
  return list
    .map(text => (typeof text === "string" ? text.replace(/\s+/g, " ").trim() : ""))
    .filter(text => text && text.length <= MESSAGE_LIMIT && !seen.has(text) && seen.add(text))
    .slice(0, C300X_QUICK_REPLY_LIMIT);
}

// Home Assistant sends an action's error in English; its translation is asked
// for separately, like Home Assistant's own pages do.
async function translatedError(hass, err) {
  const {translation_domain: domain, translation_key: key} = err || {};
  if (domain && key) {
    try {
      const localize = await hass.loadBackendTranslation("exceptions", domain);
      const text = localize(`component.${domain}.exceptions.${key}.message`, err.translation_placeholders);
      if (text) return text;
    } catch (_err) { /* the English message below */ }
  }
  return err?.message || `${err}`;
}

export class C300XQuickReplies {
  constructor(card, element) {
    this._card = card;
    this._element = element;
    this._pending = "";
    this._rendered = "";
  }

  get pending() {
    return this._pending;
  }

  // The call the buttons would reply to, or null: only a ring that still
  // rings at the station card, and only when the action exists and Home
  // Assistant can speak in the station's audio codec (quick_reply_supported).
  _call() {
    const card = this._card;
    if (card._isHomeCallMode() || card._sourceRole?.() !== "media" || card._handoff
      || !card._hass?.services?.bticino_c300x?.reply_to_call) return null;
    const attributes = card._cameraEntity()?.attributes || {};
    if (attributes.call_state !== "ringing" || attributes.quick_reply_supported !== true) return null;
    const data = card._callData();
    return data?.call_id ? data : null;
  }

  render() {
    const element = this._element;
    if (!element) return;
    const replies = c300xQuickReplies(this._card._config);
    const call = replies.length ? this._call() : null;
    const signature = JSON.stringify([call ? replies : [], call, this._pending]);
    if (signature === this._rendered) return;
    this._rendered = signature;
    element.hidden = !call;
    element.replaceChildren(...(call ? replies : []).map(text => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "quick-reply";
      button.textContent = text;
      button.title = text;
      button.disabled = !!this._pending;
      button.addEventListener("click", () => this.send(text, call.call_id));
      return button;
    }));
  }

  async send(text, renderedCallId) {
    const card = this._card;
    const data = this._call();
    // The button was drawn for another call than the one that rings now.
    if (card._disposed || this._pending || !data || data.call_id !== renderedCallId) return;
    const lifecycle = card._lifecycle;
    const isCurrent = () => !card._disposed && card._lifecycle === lifecycle;
    this._pending = data.call_id;
    card._error = "";
    card._clearNotice();
    card._notice = card._label("reply_sending");
    card._updateState();
    try {
      const result = await card._hass.callService(
        "bticino_c300x", "reply_to_call", {...data, message: text}, undefined, false, true,
      );
      if (isCurrent()) {
        card._showTemporaryNotice(card._label(result?.response?.played === false ? "reply_call_ended" : "reply_sent"));
      }
    } catch (err) {
      const text = await translatedError(card._hass, err);
      if (isCurrent()) {
        card._clearNotice();
        card._error = text;
      }
    } finally {
      this._pending = "";
      if (isCurrent()) card._updateState();
    }
  }
}
