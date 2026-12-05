"use strict";

/* ───────────── Fill form + flatten, PDF → PowerPoint settings, batch options ─────────────
   Loaded after app.js: it shares app.js's globals (state, api, t, el, $, placeBox, ...) and plugs
   into it through `toolExtensions`. The page viewer works like Redact / Sign: widget rectangles
   arrive in "displayed points" (origin top left of the visible page after /Rotate), so
   `placeBox(node, geometry, rect)` positions an HTML control exactly over each widget. Every field
   also has a row in the side list (grouped by page); both controls edit the same value. */

state.settings.pptxMode ||= "fidelity";
state.settings.pptxDpi ||= "150";

const frm = {
  docId: null,
  token: 0,
  loading: false,
  error: null,
  data: null, // answer of /api/forms/fields
  fields: new Map(), // name -> field
  values: new Map(), // name -> current value
  initial: new Map(), // name -> value as loaded (JSON text)
  page: 1,
  selected: null,
  geometry: new Map(), // "docId:page" -> { width, height, rotate }
  pending: new Set(),
  listControls: new Map(), // name -> [elements] of the side list
  layerControls: new Map(), // name -> [elements] over the page
  listKey: "",
  observer: null,
};

const frmStage = $("#frm-stage");
const frmLayer = $("#frm-layer");
const frmSame = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function frmDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

function frmReset() {
  frm.token += 1;
  frm.docId = null;
  frm.loading = false;
  frm.error = null;
  frm.data = null;
  frm.fields.clear();
  frm.values.clear();
  frm.initial.clear();
  frm.page = 1;
  frm.selected = null;
  frm.geometry.clear();
  frm.listKey = "";
}

async function frmLoad(meta) {
  const token = ++frm.token;
  frm.docId = meta.docId;
  frm.loading = true;
  frm.error = null;
  frm.data = null;
  renderForms();
  try {
    const body = new FormData();
    body.append("document_id", meta.docId);
    const response = await api("/api/forms/fields", { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    if (token !== frm.token) return;
    frm.data = data;
    frm.fields.clear();
    frm.values.clear();
    frm.initial.clear();
    data.fields.forEach((field) => {
      frm.fields.set(field.name, field);
      frm.values.set(field.name, structuredClone(field.value));
      frm.initial.set(field.name, structuredClone(field.value));
    });
    frm.page = data.fields.length ? Math.min(...data.fields.map((field) => field.widgets[0].page)) : 1;
  } catch (error) {
    if (token === frm.token) frm.error = error.message;
  } finally {
    if (token === frm.token) {
      frm.loading = false;
      frm.listKey = "";
      renderForms();
      updateSubmitState();
    }
  }
}

function frmSyncDocument() {
  const meta = currentTool === "forms" ? frmDocument() : null;
  if (!meta) {
    if (frm.docId !== null) frmReset();
    return null;
  }
  if (frm.docId !== meta.docId) frmLoad(meta);
  return meta;
}

/* ───────────── Values ───────────── */
const frmChanged = () => [...frm.fields.keys()].filter((name) => !frmSame(frm.values.get(name), frm.initial.get(name)));

function frmEmpty(field, value) {
  if (field.type === "checkbox") return !value;
  if (Array.isArray(value)) return !value.some((item) => String(item).trim());
  return !String(value ?? "").trim();
}

function frmMissing() {
  return [...frm.fields.values()]
    .filter((field) => field.required && !field.readonly && field.type !== "signature" && frmEmpty(field, frm.values.get(field.name)))
    .map((field) => field.name);
}

function frmPaint(field, control, value) {
  if (field.type === "checkbox") control.checked = Boolean(value);
  else if (field.type === "radio") control.checked = control.dataset.export === value;
  else if (field.type === "list") [...control.options].forEach((option) => { option.selected = value.includes(option.value); });
  else control.value = value ?? "";
}

function frmSet(name, value, origin) {
  const field = frm.fields.get(name);
  if (!field) return;
  frm.values.set(name, value);
  [frm.listControls, frm.layerControls].forEach((registry) => {
    (registry.get(name) || []).forEach((control) => {
      if (control !== origin) frmPaint(field, control, value);
    });
  });
  frmUpdateStatus();
  updateSubmitState();
}

/* ───────────── Controls ───────────── */
function frmRegister(registry, name, control) {
  if (!registry.has(name)) registry.set(name, []);
  registry.get(name).push(control);
}

function frmLabel(field) {
  return field.name.length > 60 ? `${field.name.slice(0, 57)}…` : field.name;
}

// One control for a field (a radio group gets one input per option / widget). `radioIndex` ties
// the radios of one place (list or page) together.
function frmControl(field, registry, widget = null, radioGroup = "") {
  const name = field.name;
  const locked = field.readonly || field.type === "signature";
  let control;
  switch (field.type) {
    case "multiline":
      control = el("textarea");
      control.rows = 3;
      break;
    case "text":
      control = el("input");
      control.type = field.password ? "password" : "text";
      control.autocomplete = "off";
      break;
    case "checkbox":
      control = el("input");
      control.type = "checkbox";
      break;
    case "radio":
      control = el("input");
      control.type = "radio";
      control.name = radioGroup;
      control.dataset.export = widget.export;
      break;
    case "combo": {
      control = el("select");
      const empty = el("option", "", t("forms.choose"));
      empty.value = "";
      control.append(empty);
      const known = new Set();
      (field.options || []).forEach((option) => {
        const node = el("option", "", option.label);
        node.value = option.value;
        known.add(option.value);
        control.append(node);
      });
      const current = frm.values.get(name);
      if (current && !known.has(current)) {
        const node = el("option", "", current);
        node.value = current;
        control.append(node);
      }
      break;
    }
    case "list":
      control = el("select");
      control.multiple = Boolean(field.multiple);
      control.size = Math.min(Math.max((field.options || []).length, 2), 5);
      (field.options || []).forEach((option) => {
        const node = el("option", "", option.label);
        node.value = option.value;
        control.append(node);
      });
      break;
    default:
      return el("span", "frm-sign", `${t("forms.signature")}${field.signed === undefined ? "" : ` · ${t(field.signed ? "forms.signatureSigned" : "forms.signatureEmpty")}`}`);
  }
  control.setAttribute("aria-label", field.type === "radio" ? `${frmLabel(field)}: ${widget.export}` : frmLabel(field));
  if (field.max_length > 0 && (field.type === "text" || field.type === "multiline")) {
    control.maxLength = field.max_length;
    control.title = t("forms.maxLength", { max: field.max_length });
  }
  if (field.required) control.required = true;
  if (locked) control.disabled = true;
  frmPaint(field, control, frm.values.get(name));
  frmRegister(registry, name, control);
  const read = () => {
    if (field.type === "checkbox") return control.checked;
    if (field.type === "list") {
      const chosen = [...control.selectedOptions].map((option) => option.value);
      return chosen;
    }
    return control.value;
  };
  if (field.type === "radio") {
    control.addEventListener("change", () => { if (control.checked) frmSet(name, widget.export, control); });
  } else {
    const eventName = field.type === "text" || field.type === "multiline" ? "input" : "change";
    control.addEventListener(eventName, () => frmSet(name, read(), control));
  }
  control.addEventListener("focus", () => frmSelect(name));
  return control;
}

/* ───────────── Side list ───────────── */
function frmSortedFields() {
  const first = (field) => field.widgets[0];
  return [...frm.fields.values()].sort((a, b) => {
    const wa = first(a);
    const wb = first(b);
    return wa.page - wb.page || wa.rect[1] - wb.rect[1] || wa.rect[0] - wb.rect[0];
  });
}

function frmRow(field) {
  const row = el("li", "frm-item");
  row.dataset.name = field.name;
  const head = el("div", "frm-item-head");
  head.append(el("strong", "", frmLabel(field)));
  head.title = field.name;
  const tags = el("span", "frm-tags");
  tags.append(el("small", "", t(`forms.type.${field.type}`)));
  if (field.required) tags.append(el("small", "frm-tag required", t("forms.required")));
  if (field.readonly && field.type !== "signature") tags.append(el("small", "frm-tag", t("forms.readonly")));
  head.append(tags);
  const body = el("div", "frm-item-body");
  if (field.type === "radio") {
    const group = `frm-list-${frm.listControls.size}-${field.name}`;
    field.widgets.forEach((widget, index) => {
      if (field.widgets.findIndex((other) => other.export === widget.export) !== index) return;
      const label = el("label", "check-row");
      label.append(frmControl(field, frm.listControls, widget, group), el("span", "", widget.export));
      body.append(label);
    });
  } else if (field.type === "checkbox") {
    const label = el("label", "check-row");
    label.append(frmControl(field, frm.listControls), el("span", "", t("forms.option")));
    body.append(label);
  } else {
    body.append(frmControl(field, frm.listControls));
  }
  const show = el("button", "ghost-button frm-show", t("forms.show"));
  show.type = "button";
  show.addEventListener("click", () => frmShow(field.name));
  row.append(head, body, show);
  return row;
}

function renderFrmList() {
  const list = $("#frm-list");
  const key = `${frm.docId}|${I18N.lang}|${frm.fields.size}`;
  if (frm.listKey === key) return;
  frm.listKey = key;
  frm.listControls.clear();
  list.replaceChildren();
  let page = 0;
  frmSortedFields().forEach((field) => {
    const first = field.widgets[0].page;
    if (first !== page) {
      page = first;
      const heading = el("li", "frm-page-heading", t("forms.page", { page }));
      list.append(heading);
    }
    list.append(frmRow(field));
  });
  frmMarkSelected();
}

function frmMarkSelected() {
  document.querySelectorAll("#frm-list .frm-item").forEach((row) => row.classList.toggle("selected", row.dataset.name === frm.selected));
  frmLayer.querySelectorAll(".frm-widget").forEach((node) => node.classList.toggle("selected", node.dataset.field === frm.selected));
}

// A control got focus (on the page or in the list): highlight it in both places.
function frmSelect(name) {
  frm.selected = name;
  frmMarkSelected();
  document.querySelector(`#frm-list .frm-item[data-name="${CSS.escape(name)}"]`)?.scrollIntoView({ block: "nearest" });
}

function frmShow(name) {
  const field = frm.fields.get(name);
  if (!field) return;
  frm.selected = name;
  frm.page = field.widgets[0].page;
  renderForms();
  const node = frmLayer.querySelector(`.frm-widget[data-field="${CSS.escape(name)}"]`);
  node?.scrollIntoView({ block: "center", behavior: "smooth" });
  node?.classList.add("flash");
  window.setTimeout(() => node?.classList.remove("flash"), 1400);
  node?.querySelector("input, textarea, select")?.focus({ preventScroll: true });
}

/* ───────────── Page viewer ───────────── */
async function loadFrmGeometry(key, docId, page) {
  if (frm.pending.has(key)) return;
  frm.pending.add(key);
  try {
    const response = await api(`/api/documents/${encodeURIComponent(docId)}/pages/${page}/geometry`);
    if (response.ok) frm.geometry.set(key, await response.json());
  } catch { /* the page stays without an overlay */ }
  frm.pending.delete(key);
  renderFrmViewer();
}

function frmScaleFonts() {
  const geometry = frm.geometry.get(`${frm.docId}:${frm.page}`);
  if (!geometry || !frmStage.clientWidth) return;
  frmLayer.style.setProperty("--pt", `${frmStage.clientWidth / geometry.width}px`);
}

function renderFrmViewer() {
  const meta = frmDocument();
  const visible = Boolean(meta && frm.data && frm.fields.size && frm.data.xfa !== "only");
  $("#frm-viewer").hidden = !visible;
  if (!visible) return;
  const total = frm.data.pages || meta.pages || 1;
  frm.page = Math.min(Math.max(frm.page, 1), total);
  const pageInput = $("#frm-page");
  if (document.activeElement !== pageInput) pageInput.value = String(frm.page);
  pageInput.max = String(total);
  $("#frm-page-total").textContent = `/ ${total}`;
  $("#frm-prev").disabled = frm.page <= 1;
  $("#frm-next").disabled = frm.page >= total;
  const key = `${meta.docId}:${frm.page}`;
  const image = $("#frm-page-image");
  if (image.dataset.key !== key) {
    image.dataset.key = key;
    image.src = `/api/documents/${encodeURIComponent(meta.docId)}/pages/${frm.page}/thumbnail?width=640`;
  }
  frmLayer.replaceChildren();
  frm.layerControls.clear();
  const geometry = frm.geometry.get(key);
  let count = 0;
  frm.fields.forEach((field) => {
    count += field.widgets.filter((widget) => widget.page === frm.page).length;
  });
  $("#frm-caption").textContent = t("forms.caption", { page: frm.page, count });
  if (!geometry) {
    loadFrmGeometry(key, meta.docId, frm.page);
    return;
  }
  image.style.aspectRatio = `${geometry.width} / ${geometry.height}`;
  [...frm.fields.values()].forEach((field) => {
    field.widgets.forEach((widget, index) => {
      if (widget.page !== frm.page) return;
      const node = el("div", `frm-widget ${field.type}${field.readonly ? " locked" : ""}${field.name === frm.selected ? " selected" : ""}`);
      node.dataset.field = field.name;
      placeBox(node, geometry, { x0: widget.rect[0], y0: widget.rect[1], x1: widget.rect[2], y1: widget.rect[3] });
      node.append(frmControl(field, frm.layerControls, widget, `frm-page-${field.name}`));
      frmLayer.append(node);
    });
  });
  frmScaleFonts();
}

if (typeof ResizeObserver === "function") {
  frm.observer = new ResizeObserver(frmScaleFonts);
  frm.observer.observe(frmStage);
}
$("#frm-prev").addEventListener("click", () => { frm.page -= 1; renderFrmViewer(); });
$("#frm-next").addEventListener("click", () => { frm.page += 1; renderFrmViewer(); });
$("#frm-page").addEventListener("change", () => {
  frm.page = Number($("#frm-page").value) || 1;
  renderFrmViewer();
});

/* ───────────── Panel ───────────── */
function frmNotice(kind, key, params = {}) {
  const box = el("div", `notice ${kind}`);
  const icon_ = icon(kind === "warn" ? "alert" : "info");
  box.append(icon_, el("p", "", t(key, params)));
  return box;
}

function frmUpdateStatus() {
  const missing = frmMissing();
  const validation = $("#frm-validation");
  const changed = frmChanged().length;
  validation.classList.toggle("invalid", missing.length > 0);
  if (missing.length) {
    validation.textContent = t("forms.requiredMissing", {
      count: missing.length,
      names: `${missing.slice(0, 4).join(", ")}${missing.length > 4 ? "…" : ""}`,
    });
  } else {
    validation.textContent = changed ? t("forms.changed", { count: changed }) : t("forms.unchanged");
  }
  document.querySelectorAll("#frm-list .frm-item").forEach((row) => {
    row.classList.toggle("invalid", missing.includes(row.dataset.name));
  });
}

function renderForms() {
  const active = currentTool === "forms";
  const meta = frmSyncDocument();
  const status = $("#frm-status");
  const notices = $("#frm-notices");
  notices.replaceChildren();
  const hasFields = Boolean(frm.data && frm.fields.size && frm.data.xfa !== "only");
  $("#frm-layout").hidden = !(active && hasFields);
  $("#frm-options").hidden = !(active && (hasFields || (frm.data && frm.data.xfa !== "only")));
  if (!active) return;
  status.textContent = "";
  if (!meta) return;
  if (frm.loading) status.textContent = t("forms.loading");
  else if (frm.error) status.textContent = frm.error;
  else if (frm.data) {
    if (frm.data.xfa === "only") notices.append(frmNotice("warn", "forms.xfaOnly"));
    else if (!frm.fields.size) status.textContent = t("forms.none");
    if (frm.data.xfa === "hybrid") notices.append(frmNotice("neutral", "forms.xfaHybrid"));
    if (frm.data.signatures) notices.append(frmNotice("warn", "forms.signed", { count: frm.data.signatures }));
  }
  $("#frm-allow-row").hidden = !(frm.data && frm.data.signatures);
  $("#frm-flatten-all-row").hidden = !$("#frm-flatten").checked;
  if (hasFields) {
    renderFrmList();
    renderFrmViewer();
    frmUpdateStatus();
  }
}

function formsReady() {
  if (!frmDocument() || frm.loading || !frm.data || frm.data.xfa === "only") return false;
  const changed = frmChanged().length;
  const flatten = $("#frm-flatten").checked;
  if (!changed && !flatten) return false;
  if (!frm.fields.size && !(flatten && $("#frm-flatten-all").checked)) return false;
  if (changed && frmMissing().length) return false;
  if (frm.data.signatures && !$("#frm-allow-sig").checked) return false;
  return true;
}

function formsBuild(data) {
  const values = {};
  frmChanged().forEach((name) => { values[name] = frm.values.get(name); });
  const flatten = $("#frm-flatten").checked;
  data.append("values", JSON.stringify(values));
  data.append("flatten", String(flatten));
  data.append("flatten_all", String(flatten && $("#frm-flatten-all").checked));
  data.append("allow_breaking_signatures", String($("#frm-allow-sig").checked));
  data.append("check_required", String(Object.keys(values).length > 0));
}

function formsDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-forms") || ""); } catch { /* no report */ }
  if (!report) return "";
  const parts = [];
  if (report.filled) parts.push(t("forms.result", { count: report.filled }) + (report.flattened ? `, ${t("forms.resultFlat")}` : ""));
  else if (report.flattened) parts.push(t("forms.resultOnlyFlat"));
  if (report.xfa_removed) parts.push(t("forms.resultXfa"));
  if (report.skipped_readonly?.length) parts.push(t("forms.resultSkipped", { count: report.skipped_readonly.length }));
  if (report.missing_required?.length) parts.push(t("forms.resultMissing", { count: report.missing_required.length }));
  return parts.join(" · ");
}

["#frm-flatten", "#frm-flatten-all", "#frm-allow-sig"].forEach((selector) => {
  $(selector).addEventListener("change", () => { renderForms(); updateSubmitState(); });
});

toolExtensions.forms = {
  select: () => { renderForms(); },
  render: renderForms,
  ready: formsReady,
  build: formsBuild,
  detail: formsDetail,
  language: () => { frm.listKey = ""; renderForms(); },
};

/* ───────────── PDF → PowerPoint and batch options ───────────── */
toolExtensions.powerpoint = {
  build(data) {
    data.append("mode", state.settings.pptxMode);
    data.append("dpi", state.settings.pptxDpi);
    data.append("pages", $("#pptx-pages").value.trim() || "all");
    data.append("notes", String($("#pptx-notes").checked));
  },
};
toolExtensions["batch:powerpoint"] = {
  options: () => ({
    mode: state.settings.pptxMode,
    dpi: Number(state.settings.pptxDpi),
    pages: $("#pptx-pages").value.trim() || "all",
    notes: $("#pptx-notes").checked,
  }),
};
toolExtensions["batch:flatten"] = {
  options: () => ({ flatten_all: $("#bflat-all").checked, allow_breaking_signatures: $("#bflat-sig").checked }),
};

syncSettings();
