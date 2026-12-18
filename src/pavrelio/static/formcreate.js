"use strict";

/* ───────────── Create form ("Form oluştur") ─────────────
   Built on the shared page editor (editor.js). Every form widget is an item of type "formfield"
   ({ kind, name, rect, ... }); the buttons of a radio group are several items that share a name.
   Existing AcroForm fields (from /api/forms/describe) are loaded as items too: they can be moved,
   resized, edited and deleted. `build()` sends the changes to POST /api/forms/create:
     - new items                      -> field specs
     - moved / resized existing       -> { replace, geometry_only, widgets } (nothing else touched)
     - edited existing                -> a full spec with `replace` (the old field is rewritten)
     - existing items that were removed -> `delete`
   Coordinates are displayed points, like everywhere else in the editor. */

const fc = {
  editor: null,
  docId: null,
  token: 0,
  loading: false,
  error: null,
  info: null,
  original: new Map(), // existing field name -> { signature, widgets }
  ui: {},
};

const FC_KINDS = ["text", "multiline", "date", "checkbox", "radio", "combo", "list", "signature"];
const FC_SIZES = { text: [160, 24], multiline: [200, 70], date: [110, 24], checkbox: [16, 16], radio: [16, 16], combo: [140, 24], list: [140, 70], signature: [180, 50] };
const FC_GLYPHS = {
  text: "<path d='M4 8h16v8H4zM7 11v2'/>",
  multiline: "<path d='M4 5h16v14H4zM7 9h10M7 12h10M7 15h6'/>",
  date: "<path d='M5 6h14v14H5zM5 10h14M9 4v4M15 4v4'/>",
  checkbox: "<path d='M5 5h14v14H5zM8 12l3 3 5-6'/>",
  radio: "<circle cx='12' cy='12' r='8'/><circle cx='12' cy='12' r='3.5'/>",
  combo: "<path d='M4 7h16v10H4zM14 11l2 2 2-2'/>",
  list: "<path d='M5 4h14v16H5zM8 9h8M8 12h8M8 15h5'/>",
  signature: "<path d='M3 19c3-5 5-9 7-9s0 8 3 8 2-5 4-5 2 2 4 2M3 21h18'/>",
};
const fcSvg = PavEditor.svg;
const fcClone = (value) => structuredClone(value);

function fcDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

/* ───────────── Names ───────────── */
function fcItems() { return fc.editor ? fc.editor.items : []; }

function fcNameError(item) {
  const name = String(item.name || "").trim();
  if (!name) return "formc.errEmpty";
  if (name.includes(".") || /[\u0000-\u001f]/.test(name)) return "formc.errChars";
  const clash = fcItems().some((other) => other.id !== item.id && String(other.name || "").trim() === name && !(other.kind === "radio" && item.kind === "radio"));
  if (clash) return "formc.errDuplicate";
  if (item.kind === "radio") {
    const mixed = fcItems().some((other) => other.id !== item.id && String(other.name || "").trim() === name && other.kind !== "radio");
    if (mixed) return "formc.errDuplicate";
    const exports = fcItems().filter((other) => other.kind === "radio" && String(other.name || "").trim() === name).map((other) => String(other.export || "").trim());
    if (!String(item.export || "").trim() || exports.filter((value) => value === String(item.export).trim()).length > 1) return "formc.errExport";
  }
  if (item.kind === "checkbox" && !String(item.export || "Yes").trim()) return "formc.errExport";
  if ((item.kind === "combo" || item.kind === "list") && !fcOptions(item).length) return "formc.errOptions";
  return null;
}

function fcUniqueName(prefix) {
  const names = new Set(fcItems().map((item) => String(item.name || "").trim()));
  let number = 1;
  while (names.has(`${prefix}${number}`)) number += 1;
  return `${prefix}${number}`;
}

function fcOptions(item) {
  return String(item.optionsText || "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
    const [value, ...rest] = line.split("|");
    return { value: value.trim(), label: (rest.join("|") || value).trim() };
  }).filter((option) => option.value);
}

/* ───────────── Item type ───────────── */
PavEditor.registerType("formfield", {
  group: (item) => (item.existing ? "formc.groupExisting" : "formc.groupNew"),
  label: (item) => `${fcNameError(item) ? "⚠ " : ""}${item.name || "?"} · ${t(`formc.kind.${item.kind}`)}${item.kind === "radio" ? ` (${item.export || "?"})` : ""}`,
  resize(item, rect) { item.rect = rect; },
  movable: (item) => !item.fixed,
  render(item, ctx) {
    const [x0, y0, x1, y1] = item.rect;
    const bad = fcNameError(item);
    const border = bad ? "#cf3427" : item.border || "#1a7f70";
    const group = fcSvg("g");
    const common = { fill: item.background || "rgba(35,166,146,.14)", stroke: border, "stroke-width": Math.max(item.border_width || 1, 1) * 1, "stroke-dasharray": item.kind === "signature" ? `${3} ${2}` : "" };
    if (item.kind === "radio") {
      group.append(fcSvg("ellipse", { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, rx: (x1 - x0) / 2, ry: (y1 - y0) / 2, ...common }));
      if (item.selected) group.append(fcSvg("ellipse", { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, rx: (x1 - x0) * 0.22, ry: (y1 - y0) * 0.22, fill: "#000" }));
      return group;
    }
    group.append(fcSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, ...common }));
    if (item.kind === "checkbox") {
      if (item.checked) group.append(fcSvg("path", { d: `M${x0 + (x1 - x0) * 0.2} ${y0 + (y1 - y0) * 0.5}L${x0 + (x1 - x0) * 0.42} ${y0 + (y1 - y0) * 0.78}L${x0 + (x1 - x0) * 0.8} ${y0 + (y1 - y0) * 0.22}`, fill: "none", stroke: "#000", "stroke-width": Math.max(1, (x1 - x0) * 0.12) }));
      return group;
    }
    const size = Math.max(5, Math.min(11, (y1 - y0) * 0.6));
    const text = fcSvg("text", { x: x0 + 3, y: y0 + Math.min(size + 2, (y1 - y0) * 0.78), "font-size": size, "font-family": "Helvetica, Arial, sans-serif", fill: "#0f4f45", "pointer-events": "none" });
    const preview = item.kind === "signature" ? t("formc.kind.signature") : item.value || item.name || "";
    text.textContent = String(preview).slice(0, Math.max(4, Math.floor((x1 - x0) / (size * 0.55))));
    group.append(fcSvg("clipPath", { id: `fc-clip-${item.id}` }, fcSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0 })));
    text.setAttribute("clip-path", `url(#fc-clip-${item.id})`);
    group.append(text);
    return group;
  },
});

/* ───────────── Tools ───────────── */
function fcNewItem(kind, rect) {
  const radio = kind === "radio";
  const last = fcItems().filter((item) => item.kind === "radio").pop();
  const group = radio && last ? last.name : fcUniqueName(t(`formc.prefix.${kind}`));
  const used = fcItems().filter((item) => item.kind === "radio" && item.name === group).length;
  return {
    type: "formfield", kind, rect, name: group, tooltip: "", required: false, readonly: false, value: "",
    export: kind === "checkbox" ? "Yes" : radio ? `${t("formc.optionPrefix")}${used + 1}` : "", checked: false, selected: false,
    max_length: 0, font_size: 0, align: 0, optionsText: kind === "combo" || kind === "list" ? "Seçenek 1\nSeçenek 2" : "", multiple: false, editable: false,
    format: "dd.mm.yyyy", border: "#6b7280", background: "", border_width: 1, text_color: "", _focus: true,
  };
}

function fcRegisterTools(editor) {
  FC_KINDS.forEach((kind) => {
    const [w, h] = FC_SIZES[kind];
    editor.addTool({
      id: kind, label: `formc.kind.${kind}`, mode: "rect", icon: FC_GLYPHS[kind], hint: kind === "radio" ? "formc.hintRadio" : "formc.hintDraw",
      once: kind !== "radio", minSize: 6,
      preview: ({ rect }) => ({ ...fcNewItem(kind, rect), id: "ghost" }),
      create: ({ rect }) => fcNewItem(kind, rect),
      click: ([x, y]) => fcNewItem(kind, [Math.min(x, editor.size.width - w), Math.min(y, editor.size.height - h), Math.min(x, editor.size.width - w) + w, Math.min(y, editor.size.height - h) + h]),
    });
  });
}

/* ───────────── Properties ───────────── */
function fcProp(labelKey, control, { wide = false } = {}) {
  const row = PavEditor.html("label", `ed-opt${wide ? " wide" : ""}`);
  row.append(PavEditor.html("span", "", t(labelKey)), control);
  return row;
}

function fcInput(type, value, attrs = {}) {
  const input = PavEditor.html("input");
  input.type = type;
  if (type === "checkbox") input.checked = Boolean(value);
  else input.value = value ?? "";
  Object.entries(attrs).forEach(([key, val]) => { input[key] = val; });
  return input;
}

function fcRenderProps(item) {
  if (!fc.editor) return; // the tool was never opened (e.g. a language switch)
  const box = fc.editor.propsEl;
  box.replaceChildren();
  if (!item || item.type !== "formfield") return;
  box.append(PavEditor.html("h3", "ed-list-head", t("formc.properties")));
  const error = PavEditor.html("p", "ed-error");
  const showError = () => {
    const key = fcNameError(item);
    error.textContent = key ? t(key) : "";
    error.hidden = !key;
  };
  const bind = (control, apply, { event = "input", name = false } = {}) => {
    control.addEventListener(event, () => {
      apply(control);
      fc.editor.render();
      if (name) showError();
      showError();
      updateSubmitState();
    });
    control.addEventListener("change", () => fc.editor.commit());
    return control;
  };
  const locked = Boolean(item.propsLocked);
  if (locked) box.append(PavEditor.html("p", "muted", t("formc.locked")));
  const add = (labelKey, control, opts) => { if (locked) control.disabled = true; box.append(fcProp(labelKey, control, opts)); return control; };
  const nameInput = bind(fcInput("text", item.name, { maxLength: 120, autocomplete: "off" }), (c) => {
    const old = item.name;
    item.name = c.value;
    if (item.kind === "radio") fc.editor.items.forEach((other) => { if (other !== item && other.kind === "radio" && other.name === old) other.name = c.value; });
  }, { name: true });
  add("formc.name", nameInput);
  box.append(error);
  showError();
  add("formc.tooltip", bind(fcInput("text", item.tooltip, { maxLength: 200 }), (c) => { item.tooltip = c.value; }));
  const flags = PavEditor.html("div", "ed-flags");
  const required = bind(fcInput("checkbox", item.required), (c) => { item.required = c.checked; }, { event: "change" });
  const readonly = bind(fcInput("checkbox", item.readonly), (c) => { item.readonly = c.checked; }, { event: "change" });
  [["formc.required", required], ["formc.readonly", readonly]].forEach(([key, control]) => {
    const label = PavEditor.html("label", "check-row");
    if (locked) control.disabled = true;
    label.append(control, PavEditor.html("span", "", t(key)));
    flags.append(label);
  });
  box.append(flags);
  if (["text", "multiline", "date"].includes(item.kind)) {
    add("formc.default", bind(fcInput("text", item.value, { maxLength: 500 }), (c) => { item.value = c.value; }));
    add("formc.maxLength", bind(fcInput("number", item.max_length || "", { min: "0", max: "10000" }), (c) => { item.max_length = Number(c.value) || 0; }));
  }
  if (item.kind === "date") {
    const select = PavEditor.html("select");
    ["dd.mm.yyyy", "dd/mm/yyyy", "mm/dd/yyyy", "yyyy-mm-dd"].forEach((format) => { const option = PavEditor.html("option", "", format); option.value = format; select.append(option); });
    select.value = item.format || "dd.mm.yyyy";
    add("formc.format", bind(select, (c) => { item.format = c.value; }, { event: "change" }));
    box.append(PavEditor.html("p", "muted", t("formc.dateHelp")));
  }
  if (["text", "multiline", "date", "combo", "list"].includes(item.kind)) {
    add("formc.fontSize", bind(fcInput("number", item.font_size || "", { min: "0", max: "72", placeholder: t("formc.auto") }), (c) => { item.font_size = Number(c.value) || 0; }));
    const align = PavEditor.html("select");
    [["0", "formc.alignLeft"], ["1", "formc.alignCenter"], ["2", "formc.alignRight"]].forEach(([value, key]) => { const option = PavEditor.html("option", "", t(key)); option.value = value; align.append(option); });
    align.value = String(item.align || 0);
    add("formc.align", bind(align, (c) => { item.align = Number(c.value); }, { event: "change" }));
  }
  if (item.kind === "checkbox") {
    add("formc.export", bind(fcInput("text", item.export, { maxLength: 60 }), (c) => { item.export = c.value; }, { name: true }));
    const label = PavEditor.html("label", "check-row");
    label.append(bind(fcInput("checkbox", item.checked), (c) => { item.checked = c.checked; }, { event: "change" }), PavEditor.html("span", "", t("formc.checked")));
    box.append(label);
  }
  if (item.kind === "radio") {
    add("formc.export", bind(fcInput("text", item.export, { maxLength: 60 }), (c) => { item.export = c.value; }, { name: true }));
    const label = PavEditor.html("label", "check-row");
    label.append(bind(fcInput("checkbox", item.selected), (c) => {
      item.selected = c.checked;
      if (c.checked) fc.editor.items.forEach((other) => { if (other !== item && other.kind === "radio" && other.name === item.name) other.selected = false; });
    }, { event: "change" }), PavEditor.html("span", "", t("formc.selected")));
    box.append(label);
    box.append(PavEditor.html("p", "muted", t("formc.radioHelp")));
  }
  if (item.kind === "combo" || item.kind === "list") {
    const area = PavEditor.html("textarea");
    area.rows = 4;
    area.value = item.optionsText || "";
    add("formc.options", bind(area, (c) => { item.optionsText = c.value; }, { name: true }), { wide: true });
    box.append(PavEditor.html("p", "muted", t("formc.optionsHelp")));
    add("formc.default", bind(fcInput("text", item.value, { maxLength: 200 }), (c) => { item.value = c.value; }));
    const flag = PavEditor.html("label", "check-row");
    const key = item.kind === "combo" ? "editable" : "multiple";
    flag.append(bind(fcInput("checkbox", item[key]), (c) => { item[key] = c.checked; }, { event: "change" }), PavEditor.html("span", "", t(`formc.${key}`)));
    box.append(flag);
  }
  const noBorder = fcInput("checkbox", item.border === null || item.border === "");
  const border = fcInput("color", item.border || "#6b7280");
  bind(border, (c) => { item.border = c.value; noBorder.checked = false; });
  bind(noBorder, (c) => { item.border = c.checked ? "" : border.value; }, { event: "change" });
  const borderRow = fcProp("formc.border", border);
  const none = PavEditor.html("label", "check-row");
  none.append(noBorder, PavEditor.html("span", "", t("formc.none")));
  borderRow.append(none);
  if (locked) [noBorder, border].forEach((control) => { control.disabled = true; });
  box.append(borderRow);
  const noBackground = fcInput("checkbox", !item.background);
  const background = fcInput("color", item.background || "#ffffff");
  bind(background, (c) => { item.background = c.value; noBackground.checked = false; });
  bind(noBackground, (c) => { item.background = c.checked ? "" : background.value; }, { event: "change" });
  const backgroundRow = fcProp("formc.background", background);
  const noneBackground = PavEditor.html("label", "check-row");
  noneBackground.append(noBackground, PavEditor.html("span", "", t("formc.none")));
  backgroundRow.append(noneBackground);
  if (locked) [noBackground, background].forEach((control) => { control.disabled = true; });
  box.append(backgroundRow);
  if (item._focus) {
    delete item._focus;
    window.setTimeout(() => { nameInput.focus({ preventScroll: true }); nameInput.select(); }, 30);
  }
}

/* ───────────── Loading existing fields ───────────── */
const FC_PROPS = ["name", "tooltip", "required", "readonly", "value", "export", "checked", "selected", "max_length", "font_size", "align", "optionsText", "multiple", "editable", "format", "border", "background", "border_width", "text_color", "kind"];

function fcSignature(item) {
  return JSON.stringify(FC_PROPS.map((key) => item[key] ?? null));
}

function fcFromField(field) {
  const kind = field.type;
  const optionsText = (field.options || []).map((option) => (option.label !== option.value ? `${option.value}|${option.label}` : option.value)).join("\n");
  return field.widgets.map((widget, index) => ({
    type: "formfield", existing: true, origName: field.name, widgetIndex: index, kind, page: widget.page, rect: widget.rect, name: field.name,
    tooltip: field.tooltip || "", required: Boolean(field.required), readonly: Boolean(field.readonly) && kind !== "signature",
    value: kind === "list" ? (Array.isArray(field.value) ? field.value[0] || "" : "") : ["checkbox", "radio"].includes(kind) ? "" : field.value ?? "",
    export: kind === "radio" ? widget.export : kind === "checkbox" ? field.on_value || "Yes" : "",
    checked: kind === "checkbox" && field.value === true, selected: kind === "radio" && widget.export === field.value,
    max_length: field.max_length || 0, font_size: field.font_size || 0, align: field.align || 0, optionsText,
    multiple: Boolean(field.multiple), editable: Boolean(field.editable), format: field.format || "dd.mm.yyyy",
    border: field.border || "", background: field.background || "", border_width: field.border_width ?? 1, text_color: field.text_color || "",
    propsLocked: Boolean(field.password), fixed: false,
    _listValue: kind === "list" && Array.isArray(field.value) ? field.value : null,
  }));
}

async function fcLoad(meta) {
  const token = ++fc.token;
  fc.docId = meta.docId;
  fc.loading = true;
  fc.error = null;
  fc.info = null;
  fc.original.clear();
  fc.editor.close();
  fc.editor.open({ docId: meta.docId, pages: meta.pages });
  fcStatus();
  try {
    const body = new FormData();
    body.append("document_id", meta.docId);
    const response = await api("/api/forms/describe", { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    if (token !== fc.token) return;
    fc.info = data;
    const items = data.fields.filter((field) => FC_KINDS.includes(field.type)).flatMap(fcFromField);
    items.forEach((item) => {
      if (!fc.original.has(item.origName)) fc.original.set(item.origName, { signature: fcSignature(item), widgets: [] });
      fc.original.get(item.origName).widgets[item.widgetIndex] = { page: item.page, rect: item.rect };
    });
    fc.editor.setItems(items);
  } catch (error) {
    if (token === fc.token) fc.error = error.message;
  } finally {
    if (token === fc.token) { fc.loading = false; fcStatus(); updateSubmitState(); }
  }
}

function fcStatus() {
  const status = $("#fc-status");
  const notices = $("#fc-notices");
  if (!status || !notices) return;
  notices.replaceChildren();
  status.textContent = "";
  if (!fcDocument()) return;
  if (fc.loading) status.textContent = t("formc.loading");
  else if (fc.error) status.textContent = fc.error;
  else if (fc.info) {
    if (fc.info.xfa === "only") { const box = el("div", "notice warn"); box.append(icon("alert"), el("p", "", t("forms.xfaOnly"))); notices.append(box); }
    if (fc.info.signatures) { const box = el("div", "notice warn"); box.append(icon("alert"), el("p", "", t("formc.signed", { count: fc.info.signatures }))); notices.append(box); }
  }
  $("#fc-allow-row").hidden = !fc.info?.signatures;
  const invalid = fcItems().filter((item) => fcNameError(item)).length;
  const summary = $("#fc-validation");
  summary.classList.toggle("invalid", invalid > 0);
  summary.textContent = invalid ? t("formc.invalid", { count: invalid }) : t("formc.count", { count: fcItems().length });
}

function fcEnsureEditor() {
  if (fc.editor) return;
  const editor = PavEditor.mount($("#fc-editor"));
  fc.editor = editor;
  fcRegisterTools(editor);
  editor.on("select", fcRenderProps);
  editor.on("change", () => { fcStatus(); updateSubmitState(); });
  editor.on("render", fcStatus);
  editor.relabel();
}

function fcSync() {
  if (currentTool !== "formcreate") return;
  fcEnsureEditor();
  const meta = fcDocument();
  $("#fc-editor").hidden = !meta;
  $("#fc-options").hidden = !meta;
  if (!meta) {
    if (fc.docId !== null) { fc.docId = null; fc.token += 1; fc.info = null; fc.editor.close(); }
    fcStatus();
    return;
  }
  if (fc.docId !== meta.docId) fcLoad(meta);
  fcStatus();
}

/* ───────────── Submit ───────────── */
function fcSpec(group) {
  const first = group[0];
  const spec = {
    name: first.name.trim(), type: first.kind, tooltip: first.tooltip || "", required: first.required, readonly: first.readonly,
    border: first.border || null, background: first.background || null, border_width: first.border ? first.border_width ?? 1 : 0,
    widgets: group.map((item) => ({ page: item.page, rect: item.rect, ...(first.kind === "radio" ? { export: item.export.trim() } : {}) })),
  };
  if (first.text_color) spec.text_color = first.text_color;
  if (["text", "multiline", "date", "combo", "list"].includes(first.kind)) { spec.font_size = first.font_size || 0; spec.align = first.align || 0; }
  if (["text", "multiline", "date"].includes(first.kind)) { spec.value = first.value || ""; spec.max_length = first.max_length || 0; }
  if (first.kind === "date") spec.format = first.format;
  if (first.kind === "checkbox") { spec.export = first.export.trim() || "Yes"; spec.value = first.checked; }
  if (first.kind === "radio") spec.value = group.find((item) => item.selected)?.export.trim() || "";
  if (first.kind === "combo" || first.kind === "list") {
    spec.options = fcOptions(first);
    spec.value = first.kind === "list" && first.multiple && first._listValue ? first._listValue : first.value || "";
    spec.editable = first.editable;
    spec.multiple = first.multiple;
  }
  return spec;
}

function fcChanges() {
  const groups = new Map();
  fcItems().forEach((item) => {
    const key = item.existing ? `old:${item.origName}` : `new:${item.name.trim()}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  });
  const fields = [];
  const deleted = [];
  fc.original.forEach((info, name) => {
    if (!groups.has(`old:${name}`)) deleted.push(name);
  });
  groups.forEach((group, key) => {
    if (key.startsWith("new:")) { fields.push(fcSpec(group)); return; }
    const name = key.slice(4);
    const original = fc.original.get(name);
    const ordered = [...group].sort((a, b) => a.widgetIndex - b.widgetIndex);
    const sameWidgets = ordered.length === original.widgets.length && ordered.every((item, index) => item.widgetIndex === index);
    const sameProps = sameWidgets && ordered.every((item) => fcSignature(item) === original.signature);
    const sameGeometry = sameWidgets && ordered.every((item, index) => JSON.stringify([item.page, item.rect]) === JSON.stringify([original.widgets[index].page, original.widgets[index].rect]));
    if (sameProps && sameGeometry) return;
    if (sameProps) fields.push({ replace: name, geometry_only: true, widgets: ordered.map((item) => ({ page: item.page, rect: item.rect })) });
    else fields.push({ ...fcSpec(group), replace: name });
  });
  return { fields, deleted };
}

function fcReady() {
  if (!fcDocument() || fc.loading || fc.error || !fc.editor || fc.info?.xfa === "only") return false;
  if (fc.info?.signatures && !$("#fc-allow-sig").checked) return false;
  if (fcItems().some((item) => fcNameError(item))) return false;
  const { fields, deleted } = fcChanges();
  return fields.length > 0 || deleted.length > 0;
}

function fcBuild(data) {
  const { fields, deleted } = fcChanges();
  data.append("fields", JSON.stringify(fields));
  data.append("delete", JSON.stringify(deleted));
  data.append("allow_breaking_signatures", String($("#fc-allow-sig").checked));
}

function fcDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-forms") || ""); } catch { /* no report */ }
  if (!report) return "";
  PavEditor.continueOnResult(response);
  const parts = [];
  if (report.created) parts.push(t("formc.resultCreated", { count: report.created }));
  if (report.moved) parts.push(t("formc.resultMoved", { count: report.moved }));
  if (report.deleted) parts.push(t("formc.resultDeleted", { count: report.deleted }));
  return parts.join(" · ");
}

$("#fc-allow-sig").addEventListener("change", () => { fcStatus(); updateSubmitState(); });

toolExtensions.formcreate = {
  select: fcSync,
  render: fcSync,
  ready: fcReady,
  build: fcBuild,
  detail: fcDetail,
  language: () => { fc.editor?.relabel(); fcRenderProps(fc.editor?.selected || null); fcStatus(); },
};
