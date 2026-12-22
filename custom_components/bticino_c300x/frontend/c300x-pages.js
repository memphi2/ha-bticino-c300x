import { c300xLanguage, c300xLocalize } from "./c300x-translations.js?v=3ca5d9804039d01c";

// Options form. Keep each page's controls and values together through a move.
class C300xPages extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this._open = new Set();
    this._rows = [];
  }

  set hass(hass) {
    const changed = c300xLanguage(this._hass) !== c300xLanguage(hass);
    this._hass = hass;
    if (this._picker) this._picker.hass = hass;
    for (const body of this.shadowRoot.querySelectorAll(".body")) {
      for (const child of body.shadowRoot.querySelectorAll("ha-selector")) child.hass = hass;
    }
    if (changed || !this.shadowRoot.firstChild) this._schedule();
  }

  set selector(selector) {
    const config = selector["c300x-pages"];
    if (this._config === config) return;
    this._config = config;
    for (const [name, def] of Object.entries(config.definitions)) {
      if (def.expanded) this._open.add(name);
    }
    this._schedule();
  }

  set value(value) {
    if (JSON.stringify(this._rows) === JSON.stringify(value || [])) return;
    this._rows = value || [];
    this._schedule();
  }

  get value() { return this._rows; }

  set disabled(value) {
    if (this._disabled === value) return;
    this._disabled = value;
    this._schedule();
  }

  _schedule() {
    if (this._pending) return;
    this._pending = true;
    queueMicrotask(() => {
      this._pending = false;
      if (this._config && this._hass) this._render();
    });
  }

  _change(rows, redraw = true) {
    this._rows = rows;
    if (redraw) this._schedule();
    this.dispatchEvent(new CustomEvent("value-changed", {
      composed: true, bubbles: true, detail: {value: rows},
    }));
  }

  _move(from, to) {
    if (this._disabled || from === to || !this._rows[from] || !this._rows[to]) return;
    const rows = [...this._rows];
    rows.splice(to, 0, ...rows.splice(from, 1));
    this._change(rows);
  }

  _button(icon, title, action) {
    const button = document.createElement("button");
    button.type = "button";
    button.disabled = !!this._disabled;
    button.title = title;
    button.setAttribute("aria-label", title);
    const glyph = document.createElement("ha-icon");
    glyph.icon = "mdi:" + icon;
    button.append(glyph);
    button.onclick = action;
    return button;
  }

  _input(selector, value, label, helper, change) {
    const input = document.createElement("ha-selector");
    Object.assign(input, {selector, value, label, helper, hass: this._hass,
      localizeValue: this.localizeValue, disabled: !!this._disabled, narrow: this.narrow});
    input.addEventListener("value-changed", event => {
      event.stopPropagation();
      if (!this._disabled) change(event.detail.value);
    });
    return input;
  }

  _tileValue(id) {
    for (const row of this._rows) {
      if (Object.hasOwn(row.tile_edits || {}, id)) return row.tile_edits[id];
    }
    const {entity, ...settings} = this._config.editor.values[id] || {};
    return settings;
  }

  _saveTile(id, settings) {
    this._editing = null;
    this._change(this._rows.map(row => {
      const key = this._config.definitions[row.name]?.key;
      if (!row[key]?.[key + "_items"]?.includes(id)) return row;
      return {...row, tile_edits: {...row.tile_edits, [id]: settings}};
    }));
  }

  _tileEditor(id) {
    const labelFor = key => c300xLocalize(this._hass, key);
    const spec = this._config.editor;
    const draft = structuredClone(this._tileValue(id));
    const domain = id.split(".")[0];
    const box = document.createElement("div");
    box.className = "tile-editor";
    const hint = document.createElement("small");
    hint.textContent = labelFor("tile_shared");
    const groups = [
      [labelFor("tile_content"), ["name","icon","color","hide_name","hide_icon","hide_state","unit","state_content","time_format","forecast_type","round_temperature","show_entity_picture"]],
      [labelFor("tile_interactions"), Object.keys(spec.fields).filter(k => k.endsWith("_action"))],
      [labelFor("tile_features"), ["features","first_choices","first_display","secondary","second_choices","second_display","alarm_modes","needle","min","max","segments","graph_min","graph_max","graph_detail","hours_to_show","colors","presets","numeric_style","features_position"]],
      [labelFor("tile_visibility"), ["visibility","visibility_attribute","states","above","below"]],
      [labelFor("tile_layout"), ["vertical","width","size"]],
      [labelFor("tile_advanced"), ["code"]],
    ];
    const controls = {};
    const refresh = () => {
      const selected = [draft.features, draft.secondary];
      const available = {
        alarm_modes: selected.includes("alarm-modes"),
        unit: domain === "sensor" || selected.includes("gauge"),
        hours_to_show: selected.includes("trend-graph"),
        graph_detail: selected.includes("trend-graph"),
        needle: selected.includes("gauge"),
        segments: selected.includes("bar-gauge") || selected.includes("gauge"),
        graph_min: selected.includes("trend-graph"),
        graph_max: selected.includes("trend-graph"),
        forecast_type: domain === "weather",
        round_temperature: domain === "weather",
        show_entity_picture: ["image","camera"].includes(domain),
        secondary: !!spec.features[draft.features],
        colors: selected.includes("light-color-favorites"),
        presets: selected.some(v => spec.presets.includes(v)),
        min: selected.includes("bar-gauge") || selected.includes("gauge"), max: selected.includes("bar-gauge") || selected.includes("gauge"),
        numeric_style: selected.includes("numeric-input"),
        features_position: !draft.vertical,
        visibility_attribute: ["state","state_not","numeric_state"].includes(draft.visibility),
        states: ["state","state_not"].includes(draft.visibility),
        above: draft.visibility === "numeric_state",
        below: draft.visibility === "numeric_state",
      };
      for (const [i,prefix] of ["first","second"].entries()) {
        const key = prefix + "_choices";
        const attr = spec.mode_attributes[selected[i]];
        const commands = spec.commands[selected[i]];
        available[prefix+"_display"] = !!attr;
        available[key] = !!(attr || commands);
        if (!available[key]) continue;
        const modes = this._hass.states?.[id]?.attributes?.[attr];
        const ids = [...new Set([...(draft[key] || []), ...(Array.isArray(modes) ? modes : [])])];
        controls[key].selector = {select:{options: commands || ids.filter(v => typeof v === "string" && v.trim()),
          multiple:true, sort:false, custom_value:false}};
      }
      for (const [key, active] of Object.entries(available)) {
        controls[key].hidden = !active;
        if (!active && Object.hasOwn(draft,key)) {
          delete draft[key];
          controls[key].value = undefined;
        }
      }
      const second = controls.secondary;
      second.selector = this._tileSelector("secondary", domain, id, draft.features);
    };
    box.append(hint);
    for (const [title, keys] of groups) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = title;
      details.open = title === groups[0][0];
      details.append(summary);
      for (const key of keys) {
        const input = this._input(this._tileSelector(key,domain,id), draft[key],
          spec.fields[key].label, spec.fields[key].helper, value => {
            if (["features","secondary"].includes(key) && draft[key] !== value) {
              for (const prefix of key === "features" ? ["first","second"] : ["second"]) {
                for (const suffix of ["_choices","_display"]) {
                  delete draft[prefix+suffix];
                  controls[prefix+suffix].value = undefined;
                }
              }
            }
            if (value == null || value === "" || (Array.isArray(value) && !value.length)) delete draft[key];
            else draft[key] = value;
            if (key === "features") {
              delete draft.secondary;
              controls.secondary.value = undefined;
            }
            if (["features","secondary","visibility","vertical"].includes(key)) refresh();
          });
        controls[key] = input;
        details.append(input);
      }
      box.append(details);
    }
    refresh();
    const actions = document.createElement("div");
    actions.className = "tile-actions";
    for (const [title, action] of [
      [labelFor("tile_reset"), () => this._saveTile(id,{})],
      [labelFor("tile_cancel"), () => {this._editing = null; this._schedule();}],
      [labelFor("tile_apply"), () => this._saveTile(id,draft)],
    ]) {
      const button = document.createElement("button");
      button.type = "button";
      button.disabled = !!this._disabled;
      button.textContent = title;
      button.onclick = action;
      actions.append(button);
    }
    box.append(actions);
    return box;
  }

  _tileSelector(key, domain, id, primary) {
    const spec = this._config.editor;
    const selector = structuredClone(spec.fields[key].selector);
    if (selector.select) {
      selector.select.mode = "dropdown";
      selector.select.options = selector.select.options.filter(item => {
        const value = item.value ?? item;
        if (key === "state_content" || key === "visibility_attribute") return !spec.content[value] || spec.content[value] === domain;
        if (key === "features" || key === "secondary") {
          if (value === "none" || value === "auto") return true;
          if (primary && (primary === value || [primary,value].every(v => ["toggle","humidifier-toggle"].includes(v)))) return false;
          return spec.features[value]?.includes(domain);
        }
        if (key.endsWith("_action")) {
          if (value.startsWith("script:")) return spec.scripts[value] === id;
          return value.startsWith("navigate:") || spec.gestures[value]?.includes(domain);
        }
        return true;
      });
    }
    return selector;
  }

  _items(field, ids, title, helper, page, update) {
    const labelFor = key => c300xLocalize(this._hass, key);
    const wrap = document.createElement("div");
    const style = document.createElement("style");
    style.textContent = `
      .tile-row,.tile-actions{display:flex;align-items:center;gap:4px}
      .tile-row{border-bottom:1px solid var(--divider-color)}
      .tile-label{flex:1;min-width:0;overflow-wrap:anywhere}
      small{display:block;color:var(--secondary-text-color);font-size:12px}
      button{color:var(--primary-text-color);background:none;border:0;cursor:pointer;min-height:44px;padding:8px}
      .tile-grip{cursor:grab;touch-action:none}
      .tile-editor{padding:10px;border-radius:12px;background:var(--secondary-background-color)}
      .tile-editor details{padding:10px 0;border-bottom:1px solid var(--divider-color)}
      .tile-editor summary{cursor:pointer}
      .tile-editor ha-selector:not([hidden]),ha-sortable{display:block;margin-top:8px;min-width:0}
      .tile-editor [hidden]{display:none}
      .tile-actions{justify-content:flex-end;flex-wrap:wrap}
      .tile-actions button{color:var(--primary-color);font-weight:500}
      .tile-actions button:first-child{margin-right:auto}
    `;
    const heading = document.createElement("div");
    heading.textContent = title;
    const hint = document.createElement("small");
    hint.textContent = helper || "";
    const list = document.createElement("div");
    const change = next => {
      this._editing = null;
      update(next);
      this._schedule();
    };
    const move = (from,to) => {
      if (this._disabled || !ids[from] || !ids[to] || from === to) return;
      const next = [...ids];
      next.splice(to,0,...next.splice(from,1));
      change(next);
    };
    for (const [index,id] of ids.entries()) {
      const block = document.createElement("div");
      block.className = "tile";
      const line = document.createElement("div");
      line.className = "tile-row";
      const name = this._tileValue(id).name || this._hass.states[id]?.attributes.friendly_name || id;
      const grip = this._button("drag-horizontal", labelFor("page_move") + " " + name, null);
      grip.className = "tile-grip";
      grip.onkeydown = e => {
        if (!["ArrowUp","ArrowDown"].includes(e.key)) return;
        e.preventDefault();
        move(index,index + (e.key === "ArrowUp" ? -1 : 1));
      };
      const label = document.createElement("div");
      label.className = "tile-label";
      label.textContent = name;
      if (name !== id) {
        const sub = document.createElement("small");
        sub.textContent = id;
        label.append(sub);
      }
      const open = this._editing?.page === page && this._editing.id === id;
      const edit = this._button("pencil",labelFor("tile_edit") + " " + name, () => {
        this._editing = open ? null : {page,id};
        this._schedule();
      });
      edit.setAttribute("aria-expanded", String(open));
      const remove = this._button("delete",labelFor("page_remove") + " " + name, () => change(ids.filter(v => v !== id)));
      line.append(grip,label,edit,remove);
      block.append(line);
      if (open) block.append(this._tileEditor(id));
      list.append(block);
    }
    const sortable = document.createElement("ha-sortable");
    sortable.setAttribute("handle-selector",".tile-grip");
    sortable.setAttribute("draggable-selector",".tile");
    sortable.disabled = !!this._disabled;
    sortable.append(list);
    sortable.addEventListener("item-moved", e => {
      if (e.target !== sortable) return;
      e.stopPropagation();
      move(e.detail.oldIndex,e.detail.newIndex);
    });
    const picker = this._input({entity:{...field.selector.entity, multiple:false, reorder:false, exclude_entities:ids}},
      undefined,labelFor("tile_add"),"",id => {
        if (typeof id === "string" && id && !ids.includes(id)) change([...ids,id]);
      });
    wrap.append(style,heading,sortable,picker,hint);
    return wrap;
  }

  _room(controls, def, row, update) {
    const labelFor = key => c300xLocalize(this._hass, key);
    const text = this._config.text[def.key] || {data: {}, data_description: {}};
    const fields = Object.fromEntries(def.fields.map(field => [field.name.slice(def.key.length + 1), field]));
    const values = row[def.key] || {};
    const layout = {...values[fields.layout.name]};
    const specs = fields.layout.selector.object.fields;
    const label = key => this.localizeValue?.("panel_room.fields." + key + ".name") || key;
    const title = this._input(fields.title.selector, values[fields.title.name] ?? row.name,
      text.data[fields.title.name], "", value => update(fields.title.name, value));
    const style = document.createElement("style");
    style.textContent = `
      ha-selector {display:block;min-width:0}
      .preview {display:flex;align-items:center;gap:14px;padding:12px;border-radius:12px;
        background:var(--secondary-background-color)}
      .mini {flex:none;display:grid;gap:3px;width:86px;height:50px}
      .mini span {background:var(--primary-color);border-radius:3px}
      .mini span.empty {background:var(--divider-color)}
      .caption {line-height:1.55;overflow-wrap:anywhere}
      .caption small {display:block;color:var(--secondary-text-color)}
      details {border:1px solid var(--divider-color);border-radius:10px;padding:12px}
      summary {cursor:pointer;font-weight:500}
      .fields {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;padding-top:14px}
      .fields ha-selector:nth-last-child(1){grid-column:1/-1}
      [hidden] {display:none!important}
    `;
    const preview = document.createElement("div");
    preview.className = "preview";
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = text.data[fields.layout.name];
    const settings = document.createElement("div");
    settings.className = "fields";
    details.append(summary, settings);
    let count = values[fields.items.name]?.length || 0;
    const editors = {};
    const refresh = () => {
      const kind = layout.card || "tiles";
      const grid = this._config.grid_cards.includes(kind);
      const automatic = !layout.columns && !layout.rows;
      const suggested = this._config.grids[Math.min(16, count)];
      const cols = layout.columns || (layout.rows ? Math.min(4, Math.ceil((count || 1) / layout.rows)) : suggested[0]);
      const rows = layout.rows || Math.min(4, Math.ceil((count || 1) / cols));
      editors.columns.hidden = editors.rows.hidden = !grid;
      editors.columns.placeholder = String(cols);
      editors.rows.placeholder = String(rows);
      const mini = document.createElement("div");
      mini.className = "mini";
      mini.hidden = !grid;
      mini.style.gridTemplateColumns = "repeat(" + cols + ",1fr)";
      for (let n = 0; n < cols * rows; n++) {
        const tile = document.createElement("span");
        if (n >= count) tile.className = "empty";
        mini.append(tile);
      }
      const caption = document.createElement("div");
      caption.className = "caption";
      const card = this.localizeValue?.("panel_board.options." + kind) || kind;
      caption.textContent = count + " " + labelFor(count === 1 ? "page_tile" : "page_tiles");
      const note = document.createElement("small");
      const size = grid ? " · " + cols + " × " + rows + (automatic ? " · Auto" : "") : "";
      note.textContent = card + size;
      if (def.area && !count && !values[fields.items.name]?.length) note.textContent = labelFor("page_no_matches");
      caption.append(note);
      preview.replaceChildren(mini, caption);
    };
    for (const key of ["card", "icon", "columns", "rows", "edit_card"]) {
      const spec = specs[key];
      const axis = key === "columns" || key === "rows";
      const selector = structuredClone(spec.selector);
      if (selector.select) selector.select.mode = "dropdown";
      const editor = this._input(selector, layout[key] ?? (axis ? undefined : spec.default),
        label(key), "", value => {
          if (value == null || value === "") delete layout[key];
          else layout[key] = value;
          update(fields.layout.name, {...layout});
          refresh();
        });
      editor.required = !axis;
      editors[key] = editor;
      settings.append(editor);
    }
    const items = this._items(fields.items, values[fields.items.name] || [],
      text.data[fields.items.name], def.area
        ? labelFor("page_automatic")
        : text.data_description[fields.items.name], row.name, value => {
          count = value?.length || 0;
          update(fields.items.name, value || []);
          refresh();
        });
    items.required = false;
    refresh();
    controls.append(style, title, preview, details, items);
  }

  _row(row, index) {
    const labelFor = key => c300xLocalize(this._hass, key);
    const def = Object.hasOwn(this._config.definitions, row.name)
      ? this._config.definitions[row.name] : null;
    const item = document.createElement("div");
    item.className = "page";
    const bar = document.createElement("div");
    bar.className = "bar";
    const grip = this._button("drag-horizontal", labelFor("page_move") + " " + row.name, null);
    grip.className = "grip";
    grip.onkeydown = event => {
      const delta = {ArrowUp: -1, ArrowDown: 1}[event.key];
      if (!delta || !this._rows[index + delta]) return;
      event.preventDefault();
      this._move(index, index + delta);
      queueMicrotask(() => this.shadowRoot.querySelectorAll(".grip")[index + delta]?.focus());
    };
    const open = this._open.has(row.name);
    const toggle = this._button(open ? "chevron-up" : "chevron-down", row.name, () => {
      if (open) this._open.delete(row.name);
      else this._open.add(row.name);
      item.replaceWith(this._row(this._rows[index], index));
    });
    toggle.className = "toggle";
    toggle.prepend(document.createTextNode((index + 1) + ". " + row.name));
    toggle.setAttribute("aria-expanded", String(open));
    const remove = this._button("delete", labelFor("page_remove") + " " + row.name, () => {
      this._open.delete(row.name);
      this._change(this._rows.filter((_, n) => n !== index));
    });
    bar.append(grip, toggle, remove);
    item.append(bar);
    if (!open) return item;
    const body = document.createElement("div");
    body.className = "body";
    // A touch drag clones the row. Keep live selectors out of the drag image.
    const controls = body.attachShadow({mode: "open"});
    if (!def?.fields.length) {
      controls.textContent = def || this._config.special.includes(row.name)
        ? labelFor("page_empty")
        : labelFor("page_choose");
    }
    const update = (key, value) => {
      const rows = [...this._rows];
      const fields = {...rows[index][def.key]};
      if (value == null || value === "") delete fields[key];
      else fields[key] = value;
      rows[index] = {...rows[index], [def.key]: fields};
      if (key === def.key + "_items") {
        const edits = {};
        for (const row of this._rows) {
          for (const [id, settings] of Object.entries(row.tile_edits || {})) {
            if (value.includes(id)) edits[id] = settings;
          }
        }
        rows[index].tile_edits = edits;
      }
      this._change(rows, false);
    };
    if (def?.key.startsWith("room_")) {
      this._room(controls, def, row, update);
    }
    for (const field of def?.key.startsWith("room_") ? [] : def?.fields || []) {
      const text = this._config.text[def.key] || {};
      if (field.name === def.key + "_items") {
        controls.append(this._items(field, row[def.key]?.[field.name] || [], text.data?.[field.name],
          text.data_description?.[field.name], row.name, value => update(field.name,value)));
        continue;
      }
      const input = this._input(field.selector || {[field.type]: {}},
        row[def.key]?.[field.name] ?? field.default,
        text.data?.[field.name] || field.name, text.data_description?.[field.name],
        value => update(field.name, value));
      input.required = !!field.required;
      input.style.minWidth = "0";
      controls.append(input);
    }
    item.append(body);
    return item;
  }

  _render() {
    const style = document.createElement("style");
    style.textContent = `
      :host,ha-selector,ha-sortable{display:block;min-width:0}
      .page{border:1px solid var(--divider-color);border-radius:12px;
        margin:6px 0;background:var(--card-background-color)}
      .bar{display:flex;align-items:center}
      button{border:0;background:none;color:var(--secondary-text-color);padding:10px;
        min-height:46px;cursor:pointer;border-radius:10px}
      button:hover{background:var(--secondary-background-color)}
      .grip{cursor:grab;touch-action:none}
      .toggle{display:flex;flex:1;align-items:center;justify-content:space-between;
        font:inherit;text-align:start;color:var(--primary-text-color);overflow-wrap:anywhere}
      .body:not([hidden]){display:grid;gap:12px;padding:12px;border-top:1px solid var(--divider-color)}
      small{display:block;color:var(--secondary-text-color);margin:6px 0}
    `;
    const list = document.createElement("div");
    this._rows.forEach((row, i) => list.append(this._row(row, i)));
    const sortable = document.createElement("ha-sortable");
    sortable.setAttribute("handle-selector", ".grip");
    sortable.setAttribute("draggable-selector", ".page");
    sortable.disabled = !!this._disabled;
    sortable.append(list);
    // Keep the handle under the pointer even with a long list of tiles.
    sortable.addEventListener("drag-start", event => {
      if (event.target !== sortable) return;
      for (const body of list.querySelectorAll(".body")) {
        if (body.getBoundingClientRect().top >= (list._gripY ?? 0)) body.hidden = true;
      }
    });
    list.addEventListener("pointerdown", event => {
      if (event.target.closest(".grip")) list._gripY = event.clientY;
    });
    sortable.addEventListener("drag-end", event => {
      if (event.target === sortable) {
        for (const body of list.querySelectorAll(".body")) body.hidden = false;
      }
    });
    sortable.addEventListener("item-moved", event => {
      if (event.target !== sortable) return;
      event.stopPropagation();
      this._move(event.detail.oldIndex, event.detail.newIndex);
    });
    const label = document.createElement("div");
    label.textContent = this.label || "";
    const helper = document.createElement("small");
    // Home Assistant passes the field description as a rendered Markdown
    // template; show its text the way its own fields do.
    const description = typeof this.helper === "string"
      ? this.helper
      : this.helper?.values?.find(value => typeof value === "string") || "";
    if (description) {
      const markdown = document.createElement("ha-markdown");
      markdown.breaks = true;
      markdown.content = description;
      helper.append(markdown);
    }
    const add = structuredClone(this._config.add);
    const select = add.object.fields.name.selector.select;
    if (select) select.options = select.options.filter(name => !this._rows.some(row => row.name === name));
    const picker = this._input(add, [], "", "", entries => {
      if (!entries?.length) return;
      const name = entries[0].name.trim();
      const existing = this._rows.findIndex(row => row.name === name);
      this._open.add(name);
      if (existing < 0) this._change([...this._rows, {name}]);
      else this._schedule();
      queueMicrotask(() => this.shadowRoot.querySelectorAll(".page")[existing < 0 ? this._rows.length - 1 : existing]?.scrollIntoView({block: "nearest"}));
    });
    this._picker = picker;
    this.shadowRoot.replaceChildren(style, label, sortable, picker, helper);
  }
}
if (!customElements.get("ha-selector-c300x-pages")) {
  customElements.define("ha-selector-c300x-pages", C300xPages);
}
