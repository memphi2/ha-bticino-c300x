import {
  c300xLanguage,
  c300xLocalize,
} from "./c300x-translations.js?v=3ca5d9804039d01c";
import {
  C300X_CAMERA_KEY,
  C300X_DEFAULT_CONFIG,
  c300xActionChoices,
  c300xCameraRole,
  c300xEntryId,
  c300xNeedsStationChoice,
  c300xMatchingEntityIds,
  c300xResolveEntity,
} from "./c300x-entity-resolver.js?v=3ca5d9804039d01c";

import { stationUnits } from "./c300x-unit-route.js?v=3ca5d9804039d01c";
import { EquipmentRegistry, equipmentChoices, equipmentIds } from "./c300x-equipment.js?v=3ca5d9804039d01c";

import { diagnosticsTitle, sessionSensors, sessionTarget } from "./c300x-diagnostics.js?v=3ca5d9804039d01c";

const types = ["station","outdoor_unit","audio_unit","camera","intercom","actuator","diagnostics"];

export const C300X_CARD_EDITOR_TAG = "c300x-doorbell-call-card-editor";

export function c300xDoorbellCardStubConfig(hass, entityId) {
  return {
    entity: c300xResolveEntity(hass, {entity: typeof entityId === "string" ? entityId : ""}, "camera", C300X_CAMERA_KEY),
    ...C300X_DEFAULT_CONFIG,
  };
}

function c300xFireConfigChanged(element, config) {
  element.dispatchEvent(new CustomEvent("config-changed", {
    detail: { config },
    bubbles: true,
    composed: true,
  }));
}

export class C300XDoorbellCallCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = {
      ...C300X_DEFAULT_CONFIG,
      ...config,
    };
    this._render();
  }

  set hass(hass) {
    const languageChanged = c300xLanguage(this._hass) !== c300xLanguage(hass);
    this._hass = hass;
    const entity = c300xResolveEntity(hass, this._config, "camera", C300X_CAMERA_KEY);
    if (!this._form || languageChanged || entity !== this._displayedEntity
      || this._choiceKey() !== this._displayedChoices) {
      this._render();
      return;
    }
    this._form.hass = hass;
  }

  // HA calls setConfig after every config-changed: the form is made once and
  // only gets new data, or the field being edited would lose the focus.
  _ensureForm() {
    if (this._form) {
      return this._form;
    }
    const root = this.shadowRoot || this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <ha-form></ha-form>
    `;
    const form = root.querySelector("ha-form");
    form.computeLabel = (schema) => this._label(schema.name.replace(/^(door_unlock|stair_light)_entity$/, "$1"));
    form.addEventListener("value-changed", (event) => {
      this._setConfig(event.detail.value || {});
    });
    this._form = form;
    return form;
  }

  _render() {
    if (!this._config || !this._hass) {
      return;
    }
    const form = this._ensureForm();
    form.hass = this._hass;
    // An inferred camera is display-only until the user changes the picker.
    this._displayedEntity = c300xResolveEntity(
      this._hass, this._config, "camera", C300X_CAMERA_KEY,
    );
    form.data = {
      ...this._config,
      card_type: this._type(),
      device_id: this._displayedDevice(),
      entity: this._type() === "diagnostics" ? sessionTarget(this._hass, this._config)?.value || "" : this._displayedEntity,
      show_media_readiness: this._config.show_media_readiness !== false,
      show_door_unlock: this._config.show_door_unlock !== false,
      show_stair_light: this._config.show_stair_light !== false,
      show_media_history: this._config.show_media_history !== false,
      show_picture_controls: this._config.show_picture_controls !== false,
      show_event_history: this._config.show_event_history === true,
    };
    this._displayedChoices = this._choiceKey();
    const schemaKey = `${this._config.card_type || ""}:${this._config.mode === "doorbell_call"}:${c300xLanguage(this._hass)}:${this._displayedChoices}`;
    if (schemaKey !== this._schemaKey) {
      this._schemaKey = schemaKey;
      form.schema = this._schema(this._config.mode === "doorbell_call");
    }
  }

  _schema(doorbellOnlyMode) {
    const picker = {name:"card_type", required:true, selector:{select:{mode:"dropdown",
      options:types.map(value => ({value,label:this._label("type_" + value)}))}}};
    if (this._type() === "diagnostics") return [
      picker,
      {name:"entity", required:true, selector:{select:{mode:"dropdown",
        options:sessionSensors(this._hass).map(({value,label}) => ({value,label}))}}},
      {name:"name", selector:{text:{}}},
    ];
    const role = c300xCameraRole(this._hass, this._config);
    const units = this._unitOptions();
    const fields = [
      picker,
      {
        name: "mode",
        required: true,
        selector: {
          select: {
            mode: "dropdown",
            options: [
              { value: "auto", label: this._label("auto_mode") },
              { value: "doorbell_call", label: this._label("doorbell_call") },
              { value: "home_call", label: this._label("home_call") },
            ],
          },
        },
      },
      {
        name: "entity",
        required: c300xNeedsStationChoice(this._hass, this._config),
        selector: { entity: { domain: "camera", include_entities: this._stationCameras() } },
      },
      {
        name: "name",
        selector: { entity_name: {} },
        context: { entity: "entity" },
      },
      ...(!this._config.card_type && (units.length > 0 || this._config.unit_id != null) ? [{
        name: "unit_id", selector: {select: {mode: "dropdown", options: units}},
      }] : []),
      {
        name: "show_media_readiness",
        selector: { boolean: {} },
      },
      {
        name: "show_door_unlock",
        selector: { boolean: {} },
      },
      {
        name: "show_stair_light",
        selector: { boolean: {} },
      },
      {
        name: "show_media_history",
        selector: { boolean: {} },
      },
      { name: "show_picture_controls", selector: { boolean: {} } },
      { name: "show_event_history", selector: { boolean: {} } },
      { name: "quick_replies", selector: { text: { multiple: true } } },
      ...["door_unlock", "stair_light"].flatMap(key => {
        const options = this._actionOptions(key);
        return options.length || this._config[`${key}_entity`]
          ? [{name: `${key}_entity`, selector: {select: {mode: "dropdown", options}}}]
          : [];
      }),
      ...(doorbellOnlyMode ? [] : [
        {
          name: "ringback_tone",
          selector: { boolean: {} },
        },
        {
          name: "ringback_volume",
          selector: {
            number: {
              min: 0,
              max: 100,
              step: 1,
              mode: "slider",
              unit_of_measurement: "%",
            },
          },
        },
      ]),
    ];
    if (this._equipmentEditor()) {
      const type = this._type();
      const picker = {name:"device_id", required:true, selector:{select:{mode:"dropdown",
        options:this._equipmentChoices().map(({value,label}) => ({value,label}))}}};
      // An outdoor unit without a camera has no pictures to browse.
      return [fields[0], picker, ...fields.filter(field => (type === "camera" || type === "outdoor_unit")
        && field.name === "show_media_history" || (type === "outdoor_unit" || type === "audio_unit")
        && field.name === "show_door_unlock" || type === "outdoor_unit" && !this._config.card_type
        && ["show_stair_light","stair_light_entity"].includes(field.name))];
    }
    if (!this._config.card_type && this._config.entity && role !== "media") {
      return fields.filter(field => ["card_type", "entity", "name"].includes(field.name));
    }
    return fields;
  }

  _setConfig(config) {
    const previous = this._type();
    if (config.card_type && config.card_type !== previous && types.includes(config.card_type)) {
      const next = {type:this._config.type, card_type:config.card_type};
      const entry = this._config.entry_id || c300xEntryId(this._hass, this._config, this._config.entity);
      if (entry) next.entry_id = entry;
      if (config.card_type === "diagnostics") {
        const sensor = sessionTarget(this._hass, next);
        if (sensor) Object.assign(next, {entity:sensor.value, entry_id:sensor.entry});
      }
      if (config.card_type === "station") next.mode = "auto";
      this._config = next; c300xFireConfigChanged(this, next); this._render(); return;
    }
    if (previous === "diagnostics") {
      const sensor = sessionSensors(this._hass).find(s => s.value === config.entity);
      const {mode, ringback_tone, ringback_volume, ...next} = this._config;
      if (sensor && config.entity !== sessionTarget(this._hass, this._config)?.value) {
        delete next.device_id;
        Object.assign(next, {entity:sensor.value, entry_id:sensor.entry});
      }
      if (config.name) next.name = config.name; else delete next.name;
      this._config = next; c300xFireConfigChanged(this,next); this._render(); return;
    }
    if (this._equipmentEditor()) {
      const selected = this._equipmentChoices().find(d => d.value === config.device_id);
      if (!this._config.card_type && config.device_id === this._displayedDevice()) {
        // Editing an old pin's display options must not migrate its saved identity.
        const next = {...this._config};
        for (const key of ["show_media_history","show_door_unlock","show_stair_light"]) {
          if (config[key] === false) next[key] = false; else delete next[key];
        }
        if (config.stair_light_entity) next.stair_light_entity = config.stair_light_entity;
        else delete next.stair_light_entity;
        this._config = next; c300xFireConfigChanged(this,next); this._render(); return;
      }
      const next = {...this._config, card_type:previous};
      if (selected && (!this._config.entity || config.device_id !== this._displayedDevice())) {
        Object.assign(next, {device_id:selected.value, entity:selected.entity, entry_id:selected.entry});
      }
      else if (!selected && config.device_id !== this._displayedDevice()) {
        delete next.device_id; delete next.entity;
      }
      for (const key of ["mode","ringback_tone","ringback_volume","unit_id","source_id"]) delete next[key];
      for (const key of ["show_media_history","show_door_unlock"]) {
        if (config[key] === false) next[key] = false; else delete next[key];
      }
      this._config = next; c300xFireConfigChanged(this, next); this._render(); return;
    }
    const nextConfig = { ...config };
    if (!this._config.card_type) delete nextConfig.card_type;
    delete nextConfig.device_id;
    const modeChanged = this._config.mode !== nextConfig.mode;
    const entityChanged = (nextConfig.entity || "") !== this._displayedEntity;
    for (const [key, value] of Object.entries(nextConfig)) {
      if (value === "") {
        delete nextConfig[key];
      }
    }
    for (const key of ["show_media_readiness", "show_door_unlock", "show_stair_light", "show_media_history", "show_picture_controls"]) {
      if (nextConfig[key] !== false) {
        delete nextConfig[key];
      }
    }
    // Off by default: only an opt-in is saved.
    if (nextConfig.show_event_history !== true) delete nextConfig.show_event_history;
    // An empty row stays while the user types; the card shows no button for it.
    if (!nextConfig.quick_replies?.length) delete nextConfig.quick_replies;
    if (nextConfig.mode === "doorbell_call") {
      delete nextConfig.ringback_tone;
      delete nextConfig.ringback_volume;
    }
    delete nextConfig.home_call_entity;
    delete nextConfig.doorbell_state_entity;
    if (entityChanged) {
      delete nextConfig.unit_id;
      delete nextConfig.source_id;
      delete nextConfig.door_unlock_entity;
      delete nextConfig.stair_light_entity;
    } else if (nextConfig.unit_id !== this._config.unit_id) {
      delete nextConfig.door_unlock_entity;
    }
    if (nextConfig.unit_id && !this._config.entity && !this._config.entry_id && !entityChanged) {
      nextConfig.entity = this._displayedEntity;
      nextConfig.entry_id = c300xEntryId(this._hass, {}, nextConfig.entity);
    } else if (!this._config.entity && !entityChanged) {
      delete nextConfig.entity;
    } else if (entityChanged && nextConfig.entity) {
      const entryId = c300xEntryId(this._hass, {}, nextConfig.entity);
      if (entryId) nextConfig.entry_id = entryId;
      else delete nextConfig.entry_id;
    }
    if (JSON.stringify(this._config) === JSON.stringify(nextConfig)) {
      return;
    }
    this._config = nextConfig;
    c300xFireConfigChanged(this, nextConfig);
    if (modeChanged || entityChanged) {
      this._render();
    }
  }

  _label(key) {
    if (key === "type_diagnostics") return diagnosticsTitle(this._hass);
    if (key === "entity" && this._type() === "diagnostics") key = "device_id";
    return c300xLocalize(this._hass, key);
  }

  _stationCameras() {
    return c300xMatchingEntityIds(this._hass, "camera", C300X_CAMERA_KEY);
  }

  _choiceKey() {
    if (this._type() === "diagnostics") return JSON.stringify(sessionSensors(this._hass));
    if (this._equipmentEditor()) return JSON.stringify([this._type(),this._equipmentChoices(),
      !this._config.card_type && this._type() === "outdoor_unit" ? this._actionOptions("stair_light") : null]);
    return JSON.stringify([this._stationCameras(), this._unitOptions()]) + c300xCameraRole(this._hass, this._config)
      + c300xNeedsStationChoice(this._hass, this._config) + JSON.stringify(["door_unlock", "stair_light"].map(key =>
      [this._config?.[`${key}_entity`], this._actionOptions(key)]));
  }

  _actionOptions(key) {
    const ids = c300xActionChoices(this._hass, this._config, key);
    if (ids.length === 1 && !this._config?.[`${key}_entity`] && !this._hass.states[ids[0]].attributes?.activation_id) return [];
    return ids.map(value => {
      const attrs = this._hass.states[value].attributes;
      return {value, label: attrs?.lock_name || attrs?.friendly_name || value};
    });
  }

  _type() {
    if (this._config?.card_type) return this._config.card_type;
    const role = c300xCameraRole(this._hass,this._config);
    return role === "unit" ? "outdoor_unit" : role === "equipment" ? "camera" : "station";
  }

  _equipmentEditor() { return this._type() !== "station"; }

  _displayedDevice() {
    if (this._config.device_id) return this._config.device_id;
    if (!this._config.card_type && this._config.unit_id != null) {
      return stationUnits(this._hass,this._config).find(u => u.unit === this._config.unit_id)?.device || "";
    }
    return this._hass.entities?.[this._config.entity]?.device_id || "";
  }

  _equipmentChoices() {
    // Every station's devices: the labels name the station, and a choice binds the card to its station.
    const type = this._type(), h = this._hass;
    const registry = this._equipmentRegistry ||= new EquipmentRegistry();
    registry.prepare(h, equipmentIds(h, type), () => { if (this.isConnected !== false) this._render(); });
    return equipmentChoices(h, type, registry);
  }

  _unitOptions() {
    const entity = c300xResolveEntity(this._hass, this._config, "camera", C300X_CAMERA_KEY);
    if (this._hass?.entities?.[entity]?.translation_key !== C300X_CAMERA_KEY) return [];
    const units = stationUnits(this._hass, {...this._config, entity});
    return units.map(u => ({value: u.unit, label: u.name}));
  }
}

if (!customElements.get(C300X_CARD_EDITOR_TAG)) {
  customElements.define(C300X_CARD_EDITOR_TAG, C300XDoorbellCallCardEditor);
}
