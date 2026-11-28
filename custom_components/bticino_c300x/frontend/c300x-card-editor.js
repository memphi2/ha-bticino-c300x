import {
  c300xLanguage,
  c300xLocalize,
} from "./c300x-translations.js?v=5f8031cfc75f1fe6";
import {
  C300X_CAMERA_KEY,
  C300X_DEFAULT_CONFIG,
  c300xActionChoices,
  c300xCameraRole,
  c300xEntryId,
  c300xNeedsStationChoice,
  c300xResolveEntity,
} from "./c300x-entity-resolver.js?v=5f8031cfc75f1fe6";

import { stationUnits } from "./c300x-unit-route.js?v=5f8031cfc75f1fe6";

export const C300X_CARD_EDITOR_TAG = "c300x-doorbell-call-card-editor";

export function c300xDoorbellCardStubConfig(hass, entityId) {
  return {
    entity: c300xResolveEntity(hass, {entity: entityId}, "camera", C300X_CAMERA_KEY),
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
      entity: this._displayedEntity,
      show_media_readiness: this._config.show_media_readiness !== false,
      show_door_unlock: this._config.show_door_unlock !== false,
      show_stair_light: this._config.show_stair_light !== false,
      show_media_history: this._config.show_media_history !== false,
      show_picture_controls: this._config.show_picture_controls !== false,
    };
    this._displayedChoices = this._choiceKey();
    const schemaKey = `${this._config.mode === "doorbell_call"}:${c300xLanguage(this._hass)}:${this._displayedChoices}`;
    if (schemaKey !== this._schemaKey) {
      this._schemaKey = schemaKey;
      form.schema = this._schema(this._config.mode === "doorbell_call");
    }
  }

  _schema(doorbellOnlyMode) {
    const role = c300xCameraRole(this._hass, this._config);
    const units = this._unitOptions();
    const fields = [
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
        selector: { entity: { domain: "camera" } },
      },
      {
        name: "name",
        selector: { entity_name: {} },
        context: { entity: "entity" },
      },
      ...(units.length > 1 || this._config.unit_id != null ? [{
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
    if (role === "unit") {
      return fields.filter(field => ["entity", "name", "unit_id", "show_door_unlock", "show_stair_light", "stair_light_entity"].includes(field.name));
    }
    if (this._config.entity && role !== "media") {
      return fields.filter(field => ["entity", "name"].includes(field.name));
    }
    return fields;
  }

  _setConfig(config) {
    const nextConfig = { ...config };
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
    return c300xLocalize(this._hass, key);
  }

  _choiceKey() {
    return JSON.stringify(this._unitOptions()) + c300xCameraRole(this._hass, this._config)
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

  _unitOptions() {
    const entity = c300xResolveEntity(this._hass, this._config, "camera", C300X_CAMERA_KEY);
    if (this._hass?.entities?.[entity]?.translation_key !== C300X_CAMERA_KEY) return [];
    const units = stationUnits(this._hass, {...this._config, entity});
    return units.filter(u => units.filter(other => u.unit === other.unit).length === 1)
      .map(u => ({value: u.unit, label: u.name}));
  }
}

if (!customElements.get(C300X_CARD_EDITOR_TAG)) {
  customElements.define(C300X_CARD_EDITOR_TAG, C300XDoorbellCallCardEditor);
}
