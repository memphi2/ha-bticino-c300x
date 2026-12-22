import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import { readFile, readdir } from "node:fs/promises";
import { resolve, sep } from "node:path";

// Home Assistant loads two entry points: the picker metadata as an extra
// module and the card as a Lovelace resource (frontend.py). A module is one
// instance per URL, so every file must be requested under one URL only.
const PREFIX = "/bticino_c300x/frontend/";
const CARD = "c300x-doorbell-call-card.js";
const METADATA = "c300x-doorbell-call-card-metadata.js";

export async function checkModuleLoad(browser, frontend) {
  const metadataSource = await readFile(resolve(frontend, METADATA));
  // frontend.py: the metadata URL carries the file's hash, the resource URL
  // the version the metadata module imports the card with.
  const metadataUrl = `${PREFIX}${METADATA}?v=${createHash("sha256").update(metadataSource).digest("hex").slice(0, 16)}`;
  const imported = /["']\.\/c300x-doorbell-call-card\.js\?v=([0-9a-f]{16})["']/.exec(metadataSource.toString());
  assert.ok(imported, "metadata module imports the card with a bundle hash");
  const cardUrl = `${PREFIX}${CARD}?v=${imported[1]}`;
  const requests = [];
  const server = createServer(async (request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    if (url.pathname === "/") {
      response.setHeader("Content-Type", "text/html");
      response.end(`<!doctype html><script type="module" src="${metadataUrl}"></script>`
        + `<script type="module" src="${cardUrl}"></script>`);
      return;
    }
    const path = url.pathname.startsWith(PREFIX) ? resolve(frontend, url.pathname.slice(PREFIX.length)) : "";
    if (!path.startsWith(frontend + sep) || !path.endsWith(".js")) { response.writeHead(404).end(); return; }
    requests.push(url.pathname.slice(PREFIX.length) + url.search);
    try {
      response.setHeader("Content-Type", "text/javascript");
      // Each served module reports its own evaluation.
      const name = JSON.stringify(url.pathname.slice(PREFIX.length));
      response.end(`${await readFile(path)}\n;(globalThis.__evaluated ||= []).push(${name});\n`);
    } catch { response.writeHead(404).end(); }
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const page = await browser.newPage();
  try {
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/`, { waitUntil: "networkidle0" });
    await page.evaluate(() => customElements.whenDefined("c300x-doorbell-call-card"));
    const evaluated = await page.evaluate(() => globalThis.__evaluated);
    const picker = await page.evaluate(() => (window.customCards || []).map((card) => card.type));
    assert.deepEqual(errors, []);
    assert.deepEqual(picker, ["c300x-doorbell-call-card"], "the picker entry is registered once");
    const files = (await readdir(frontend)).filter((name) => name.endsWith(".js"));
    // The debug collector is imported on demand only.
    const eager = files.filter((name) => name !== "c300x-webrtc-debug.js").sort();
    assert.deepEqual([...requests].map((url) => url.split("?")[0]).sort(), eager,
      `every module is fetched exactly once: ${requests.join(", ")}`);
    assert.deepEqual([...evaluated].sort(), eager, "every module is evaluated exactly once");
    assert.equal(new Set(requests.map((url) => url.split("?")[1])).size, 2,
      "one bundle hash for all imports and the resource, the file hash for the metadata entry");
    const pages = await page.evaluate(async () => {
      const editor = document.createElement("ha-selector-c300x-pages");
      editor.hass = { language: "de", states: {} };
      // The tile editor's fields as the options flow sends them (config_flow_panel_tiles.tile_editor).
      const keys = ["name", "icon", "color", "hide_name", "hide_icon", "hide_state", "unit", "state_content",
        "time_format", "forecast_type", "round_temperature", "show_entity_picture",
        "tap_action", "hold_action", "double_tap_action", "icon_tap_action", "icon_hold_action",
        "icon_double_tap_action", "features", "first_choices", "first_display", "secondary", "second_choices",
        "second_display", "alarm_modes", "needle", "min", "max", "segments", "graph_min", "graph_max",
        "graph_detail", "hours_to_show", "colors", "presets", "numeric_style", "features_position", "visibility",
        "visibility_attribute", "states", "above", "below", "vertical", "width", "size", "code"];
      const fields = Object.fromEntries(keys.map((key) => [key, { selector: { text: {} }, label: key, helper: "" }]));
      for (const key of keys.filter((key) => key.endsWith("_action"))) {
        fields[key].selector = { select: { options: [
          { value: "toggle", label: "Toggle" }, { value: "open_cover", label: "Open" },
          { value: "script:0123456789", label: "switch.pump / Party" }, { value: "navigate:lights", label: "→ Lights" },
        ] } };
      }
      editor.selector = { "c300x-pages": {
        editor: {
          fields, values: { "light.a": { entity: "light.a", name: "Lamp" } },
          features: { toggle: ["light"] }, presets: [], content: {},
          gestures: { toggle: ["light"], open_cover: ["cover"] }, scripts: { "script:0123456789": "switch.pump" },
          mode_attributes: {}, commands: {},
        },
        definitions: {
          Lights: { key: "lights", fields: [{ name: "lights_items", selector: { entity: { multiple: true } } }] },
          Energy: { key: "energy", fields: [] },
        },
        text: {}, special: ["Energy"],
        add: { object: { fields: { name: { selector: { select: { options: ["Lights", "TV"] } } } } } },
      } };
      editor.value = [{ name: "Lights", lights: { lights_items: ["light.a"] } }, { name: "Energy" }];
      document.body.append(editor);
      await Promise.resolve();
      const root = editor.shadowRoot;
      for (const [language, move, remove] of [["fr-FR","Déplacer","Supprimer"],["it","Sposta","Rimuovi"],["es","Mover","Eliminar"]]) {
        editor.hass = {language, states: {}};
        await Promise.resolve();
        if (root.querySelector(".grip").title !== move + " Lights"
          || root.querySelector(".bar button:last-child").title !== remove + " Lights") throw Error(language);
      }
      const change = (input, value) => input.dispatchEvent(new CustomEvent("value-changed", {
        bubbles: true, composed: true, detail: { value },
      }));
      root.querySelector(".toggle").click();
      await Promise.resolve();
      const body = () => root.querySelector(".body").shadowRoot;
      const named = body().querySelector(".tile-label").firstChild.textContent;
      change(body().querySelector("ha-selector"), "light.b");
      await Promise.resolve();
      body().querySelectorAll(".tile-row")[0].querySelectorAll("button")[1].click();
      await Promise.resolve();
      const tile = body().querySelector(".tile-editor");
      const tap = [...tile.querySelectorAll("ha-selector")].find((input) => input.label === "tap_action");
      const gestures = tap.selector.select.options.map((option) => option.value);
      change(tile.querySelector("ha-selector"), "Desk lamp");
      tile.querySelector(".tile-actions button:last-child").click();
      await Promise.resolve();
      root.querySelector("ha-sortable").dispatchEvent(new CustomEvent("item-moved", {
        detail: { oldIndex: 0, newIndex: 1 },
      }));
      await Promise.resolve();
      const moved = root.querySelectorAll(".toggle")[1].textContent;
      root.querySelector(".bar button:last-child").click();
      await Promise.resolve();
      const picker = root.querySelector("ha-selector");
      const offered = picker.selector.object.fields.name.selector.select.options;
      change(picker, [{ name: "TV" }]);
      await Promise.resolve();
      // Home Assistant hands the field description over as a rendered template.
      const helpers = [];
      for (const helper of [{ strings: ["", ""], values: ["Drag to reorder."] }, "Plain help."]) {
        editor.helper = helper;
        editor._render();
        const small = editor.shadowRoot.querySelector("small");
        helpers.push([small.querySelector("ha-markdown")?.content, small.textContent.includes("[object")]);
      }
      return { named, gestures, moved, offered, rows: editor.value, expanded: root.querySelectorAll(".body").length, helpers };
    });
    // A mode row lists the entity's modes in the chosen order; an alarm tile its arming choices.
    const rows = await page.evaluate(async () => {
      const editor = document.createElement("ha-selector-c300x-pages");
      editor.hass = { language: "en", states: { "climate.room": { attributes: { hvac_modes: ["heat", "cool", "off"] } } } };
      const keys = ["name", "icon", "color", "hide_name", "hide_icon", "hide_state", "unit", "state_content",
        "time_format", "forecast_type", "round_temperature", "show_entity_picture", "tap_action", "features",
        "first_choices", "first_display", "secondary", "second_choices", "second_display", "alarm_modes", "needle",
        "min", "max", "segments", "graph_min", "graph_max", "graph_detail", "hours_to_show", "colors", "presets",
        "numeric_style", "features_position", "visibility", "visibility_attribute", "states", "above", "below",
        "vertical", "width", "size", "code"];
      const fields = Object.fromEntries(keys.map((key) => [key, { selector: { text: {} }, label: key, helper: "" }]));
      fields.features.selector = { select: { options: ["none", "climate-hvac-modes", "alarm-modes"] } };
      fields.visibility.selector = { select: { options: ["always", "state"] } };
      editor.selector = { "c300x-pages": {
        editor: {
          fields, presets: [], content: {}, gestures: {}, scripts: {},
          values: { "alarm_control_panel.house": { entity: "alarm_control_panel.house", features: "alarm-modes",
            alarm_modes: ["armed_home", "disarmed"] } },
          features: { "climate-hvac-modes": ["climate"], "alarm-modes": ["alarm_control_panel"] },
          mode_attributes: { "climate-hvac-modes": "hvac_modes" },
          commands: { "timer-actions": [{ label: "Start", value: "start" }] },
        },
        definitions: { Home: { key: "home", fields: [{ name: "home_items", selector: { entity: { multiple: true } } }] } },
        text: {}, special: [], add: { object: { fields: { name: { selector: { select: { options: [] } } } } } },
      } };
      editor.value = [{ name: "Home", home: { home_items: ["climate.room", "alarm_control_panel.house"] } }];
      document.body.append(editor);
      await Promise.resolve();
      const root = editor.shadowRoot;
      root.querySelector(".toggle").click();
      await Promise.resolve();
      const body = () => root.querySelector(".body").shadowRoot;
      const open = async (index) => {
        body().querySelectorAll(".tile-row")[index].querySelectorAll("button")[1].click();
        await Promise.resolve();
        const tile = body().querySelector(".tile-editor");
        return [tile, Object.fromEntries([...tile.querySelectorAll("ha-selector")].map((input) => [input.label, input]))];
      };
      const change = (input, value) => input.dispatchEvent(new CustomEvent("value-changed", {
        bubbles: true, composed: true, detail: { value },
      }));
      let [tile, inputs] = await open(0);
      const before = [inputs.first_choices.hidden, inputs.alarm_modes.hidden, inputs.visibility_attribute.hidden];
      change(inputs.features, "climate-hvac-modes");
      const offered = inputs.first_choices.selector.select.options;
      const shown = [inputs.first_choices.hidden, inputs.first_display.hidden];
      change(inputs.first_choices, ["cool", "heat"]);
      change(inputs.visibility, "state");
      const compare = inputs.visibility_attribute.hidden;
      tile.querySelector(".tile-actions button:last-child").click();
      await Promise.resolve();
      [tile, inputs] = await open(1);
      const alarm = [inputs.alarm_modes.hidden, inputs.alarm_modes.value];
      change(inputs.features, "none");
      const cleared = inputs.alarm_modes.hidden;
      tile.querySelector(".tile-actions button:last-child").click();
      await Promise.resolve();
      return { before, offered, shown, compare, alarm, cleared, edits: editor.value[0].tile_edits };
    });
    assert.deepEqual(rows, {
      before: [true, true, true], offered: ["heat", "cool", "off"], shown: [false, false], compare: false,
      alarm: [false, ["armed_home", "disarmed"]], cleared: true,
      edits: {
        "climate.room": { features: "climate-hvac-modes", first_choices: ["cool", "heat"], visibility: "state" },
        "alarm_control_panel.house": { features: "none" },
      },
    });
    assert.deepEqual(pages, {
      named: "Lamp", gestures: ["toggle", "navigate:lights"],
      moved: "2. Lights", offered: ["TV"], expanded: 2,
      rows: [{
        name: "Lights", lights: { lights_items: ["light.a", "light.b"] }, tile_edits: { "light.a": { name: "Desk lamp" } },
      }, { name: "TV" }],
      helpers: [["Drag to reorder.", false], ["Plain help.", false]],
    });
    assert.deepEqual(errors, []);
    return { requests: requests.length, files: eager.length };
  } finally {
    await page.close();
    await new Promise((done) => server.close(done));
  }
}
