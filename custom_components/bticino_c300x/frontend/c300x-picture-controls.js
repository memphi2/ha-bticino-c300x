import { mediaLocalize } from "./c300x-media-translations.js?v=3ca5d9804039d01c";

const keys = ["brightness", "contrast", "saturation"];

export class C300XPictureControls extends HTMLElement {
  constructor() {
    super();
    this.generation = 0;
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `<style>
      :host {position:absolute;inset:4px 8px;pointer-events:none;z-index:2;color:white;font:inherit}
      :host([hidden]),[hidden]{display:none!important}
      button,section {pointer-events:auto;color:white}
      button {background:#202124;position:absolute;left:0;bottom:clamp(0px,100% - 36px,48px);border:0;border-radius:50%;width:36px;height:36px;cursor:pointer}
      section {position:absolute;bottom:clamp(0px,100% - 145px,48px);left:42px;
        box-sizing:border-box;width:min(200px,100% - 42px);max-height:min(145px,100%);
        overflow:auto;overscroll-behavior:contain;padding:4px;border-radius:6px;background:#202124}
      :host([live]) section {background:rgb(32 33 36/.5);text-shadow:0 0 2px #000,0 0 2px #000,0 1px 3px #000}
      label {display:grid;grid-template-columns:1fr auto;font-size:12px}
      input {grid-column:1/-1;width:100%;margin:0}
      p {margin:0;font-size:12px}
      #reset {position:static;width:auto;height:auto;margin-top:4px;padding:2px 8px;border-radius:4px;
        font:inherit;font-size:12px;background:rgb(255 255 255/.15)}
    </style><button type="button" aria-expanded="false" aria-controls="settings"><ha-icon icon="mdi:tune"></ha-icon></button>
    <section id="settings" hidden><p role="status"></p>${keys.map(k =>
      `<label><span></span><output></output><input type="range" min="0" max="100" step="10" data-key="${k}"></label>`).join("")}
    <button type="button" id="reset"></button></section>`;
    this.button = root.querySelector("button");
    this.panel = root.querySelector("section");
    this.status = root.querySelector("p");
    this.inputs = [...root.querySelectorAll("input")];
    this.resetButton = root.querySelector("#reset");
    // Home Assistant forgets the values it keeps for this outdoor unit and
    // puts back the station's own.
    this.resetButton.onclick = () => void this.request({reset: true});
    this.button.onclick = () => {
      if (this.open) { this.close(); return; }
      this.setOpen(true);
      void this.request({});
    };
    for (const input of this.inputs) {
      input.oninput = () => { input.previousElementSibling.value = input.value + "%"; };
      input.onchange = () => void this.request({control: input.dataset.key, value: Number(input.value)});
    }
  }

  configure(hass, cameraId, session) {
    if (cameraId !== this.cameraId || session !== this.session) this.close();
    this.session = session;
    this.hass = hass;
    this.cameraId = cameraId;
    // Called on every Home Assistant update: touch the DOM only for a change.
    if (this.hidden !== !session) this.hidden = !session;
    const title = mediaLocalize(hass, "picture");
    if (this.button.title !== title) this.button.title = title;
    if (this.button.getAttribute("aria-label") !== title) this.button.setAttribute("aria-label", title);
    for (const input of this.inputs) {
      const label = input.parentElement.firstElementChild;
      const text = mediaLocalize(hass, input.dataset.key);
      if (label.textContent !== text) label.textContent = text;
    }
    const reset = mediaLocalize(hass, "picture_reset");
    if (this.resetButton.textContent !== reset) this.resetButton.textContent = reset;
  }

  disconnectedCallback() { this.close(); }
  close() {
    this.generation++;
    this.values = null;
    this.setOpen(false);
  }

  get open() { return !this.panel.hidden; }
  // Every open and close, also the ones the panel does on its own, is told:
  // the card hides the media toolbar under the open panel.
  setOpen(open) {
    this.panel.hidden = !open;
    this.button.setAttribute("aria-expanded", String(open));
    this.dispatchEvent(new Event("picture-toggle"));
  }

  async request(fields) {
    if (this.panel.hidden || !this.cameraId) return;
    const generation = ++this.generation;
    for (const input of this.inputs) {
      input.disabled = true;
      input.parentElement.hidden = !fields.control;
    }
    this.resetButton.disabled = true;
    this.status.textContent = mediaLocalize(this.hass, "loading");
    const call = data => this.hass.callWS({type:"call_service",domain:"bticino_c300x",
      service:"camera_picture",service_data:{entity_id:this.cameraId,...data},return_response:true});
    const valid = values => keys.every(k => Number.isInteger(values?.[k]) && values[k] >= 0 && values[k] <= 100);
    try {
      let values = (await call(fields))?.response;
      // A reset outside a known video only forgets: read what the station shows.
      if (fields.reset && !valid(values) && generation === this.generation) values = (await call({}))?.response;
      if (generation !== this.generation) return;
      if (!valid(values)) throw Error();
      this.status.textContent = "";
      this.show(this.values = values);
    } catch (error) {
      if (generation !== this.generation) return;
      // The service error names the agent's code. Not applied or busy: the
      // station kept the last confirmed values, so the sliders stay.
      const code = /\b(picture_not_applied|media_busy)\b/.exec(String(error?.message || ""))?.[1];
      this.status.textContent = mediaLocalize(this.hass,
        code === "picture_not_applied" ? "picture_not_applied" : code ? "picture_busy" : "picture_unavailable");
      this.show(code && this.values);
    }
  }

  show(values) {
    this.resetButton.disabled = false;
    for (const input of this.inputs) {
      input.parentElement.hidden = input.disabled = !values;
      if (!values) continue;
      input.value = values[input.dataset.key];
      input.oninput();
    }
  }
}
if (!customElements.get("c300x-picture-controls")) customElements.define("c300x-picture-controls", C300XPictureControls);
