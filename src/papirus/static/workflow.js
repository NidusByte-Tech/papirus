"use strict";

/* Workflows (#38): several batch operations chained per file. Steps are snapshots of the batch
   operation picker plus its options (batchOptions() in app.js); Start sends them to /api/batch as
   operation "pipeline" with { steps: [{ operation, options }] }. The state lives in
   `workflowState` (app.js) so the batch code can read it before this file has loaded.
   Saved workflows are kept in localStorage and can be exported / imported as JSON; passwords are
   never stored or exported. */

const WORKFLOW_KEY = "pav-workflows";
const WORKFLOW_FORMAT = "papirus-workflow";
const WORKFLOW_MAX_STEPS = 12; // batch_service.MAX_STEPS
const WORKFLOW_MAX_FILE = 1024 * 1024;
const WORKFLOW_FIRST_ONLY = new Set(["office", "html"]); // read non-PDF files
const WORKFLOW_LAST_ONLY = new Set(["images", "extract", "powerpoint"]); // do not produce a PDF
const WORKFLOW_SECRETS = {
  protect: [["user_password", "workflow.userPassword"], ["owner_password", "workflow.ownerPassword"]],
  unlock: [["password", "workflow.unlockPassword"]],
};

function workflowOpName(operation) {
  const option = [...batchOpSelect.options].find((node) => node.value === operation);
  return option ? option.textContent : operation;
}

function workflowKnownOp(operation) {
  return [...batchOpSelect.options].some((node) => node.value === operation);
}

// The reason a list of operation ids cannot run in this order, or "".
function workflowOrderError(operations) {
  for (let index = 0; index < operations.length; index += 1) {
    const op = operations[index];
    if (index > 0 && WORKFLOW_FIRST_ONLY.has(op)) return t("workflow.errFirstOnly", { name: workflowOpName(op) });
    if (index < operations.length - 1 && WORKFLOW_LAST_ONLY.has(op)) return t("workflow.errAfterLast", { name: workflowOpName(op) });
  }
  return "";
}

function workflowStripSecrets(step) {
  const options = { ...step.options };
  (WORKFLOW_SECRETS[step.operation] || []).forEach(([key]) => { delete options[key]; });
  return { operation: step.operation, options };
}

// The form control behind every option a step can hold ("#id" or a data-setting group). Its label and
// choices are already translated, so the summary reads like the form the step was made with.
const WORKFLOW_CONTROLS = {
  compress: { level: "compressionLevel", quality: "#compress-quality", dpi: "#compress-dpi", grayscale: "#compress-gray", lossless: "#compress-lossless", strip_metadata: "#compress-strip-metadata", strip_extras: "#compress-strip-extras" },
  protect: { allow_print: "#protect-print", allow_copy: "#protect-copy", allow_modify: "#protect-modify" },
  scan: { remove_blank: "#scan-blank", blank_sensitivity: "#scan-sensitivity", blank_report_only: "#scan-report-only", auto_rotate: "#scan-rotate", deskew: "#scan-deskew", enhance: "#scan-enhance", mode: "#scan-mode", dpi: "#scan-dpi", sharpen: "#scan-sharpen" },
  crop: { mode: "cropMode", top: "#crop-top", right: "#crop-right", bottom: "#crop-bottom", left: "#crop-left", padding: "#crop-padding", permanent: "#crop-permanent" },
  stamp: { page_numbers: "#stamp-numbers", position: "#stamp-position", number_format: "#stamp-format", start_number: "#stamp-start", font_size: "#stamp-size", skip_first: "#stamp-skip-first", watermark: "#stamp-watermark", watermark_color: "#watermark-color", watermark_opacity: "#watermark-opacity", watermark_size: "#watermark-size", watermark_angle: "#watermark-angle" },
  metadata: { title: "#meta-title", author: "#meta-author", subject: "#meta-subject", keywords: "#meta-keywords", creator: "#meta-creator" },
  rotate: { angle: "batchRotate" },
  images: { format: "imageFormat", dpi: "imageDpi", color_mode: "imageColor", threshold: "#img-threshold", quality: "#img-quality", lossless: "#img-lossless", compression: "#img-compression", multipage: "#img-multipage" },
  extract: { mode: "extractMode", layout: "#extract-layout" },
  ocr: { mode: "ocrMode" },
  html: { paper: "#html-paper", orientation: "#html-orientation", margins: "#html-margins", background: "#html-background", scale: "#html-scale", javascript: "#html-javascript" },
  powerpoint: { mode: "pptxMode", dpi: "pptxDpi", notes: "#pptx-notes" },
  flatten: { flatten_all: "#bflat-all", allow_breaking_signatures: "#bflat-sig" },
  "bookmarks-auto": { max_levels: "#bbm-levels", replace: "#bbm-replace", show_on_open: "#bbm-show", allow_breaking_signatures: "#bbm-sig" },
  "bookmarks-remove": { allow_breaking_signatures: "#bbmr-sig" },
  "attachments-remove": { allow_breaking_signatures: "#batt-sig" },
};

// "tur" -> "Türkçe"; Tesseract's own codes ("chi_sim") have no name and stay as they are.
function workflowLanguageName(code) {
  try {
    return new Intl.DisplayNames([I18N.lang], { type: "language" }).of(code) || code;
  } catch {
    return code;
  }
}

// One option in the interface language ("Dengeli", "Çözünürlük: 200 dpi").
function workflowOptionText(operation, key, value) {
  const text = (node) => node?.textContent.trim().replace(/\s*\([^)]{5,}\)$/, "") || ""; // no "(explanation)", but keep "(mm)"
  const short = (shown) => (shown.length > 40 ? `${shown.slice(0, 39)}…` : shown);
  const raw = Array.isArray(value) ? value.join("+") : String(value);
  if (key === "pages") return t("workflow.sum.pages", { value: short(raw) });
  if (operation === "pdfa" && key === "level") return text(document.querySelector(`[data-pdfa-level="${CSS.escape(raw)}"] b`)) || raw;
  if (operation === "ocr" && key === "languages") return raw.split("+").map(workflowLanguageName).join(" + ");
  const control = WORKFLOW_CONTROLS[operation]?.[key];
  if (control && !control.startsWith("#")) {
    const choice = text(document.querySelector(`[data-setting="${control}"] [data-value="${CSS.escape(raw)}"] b`)) || raw;
    if (key === "level") return t("workflow.sum.level", { value: choice });
    return key === "dpi" ? `${choice} dpi` : choice;
  }
  const input = control && $(control);
  // An imported workflow can hold an option this version does not know: shown as it is.
  const label = text(input?.closest("label")?.querySelector("[data-i18n]")) || key.replace(/_/g, " ");
  if (value === true) return label;
  const option = input?.tagName === "SELECT" && [...input.options].find((node) => node.value === raw);
  const shown = option ? text(option) : key === "watermark_opacity" ? `${Math.round(value * 100)}%` : raw;
  return `${label}: ${short(shown)}`;
}

// A short description of a step's options ("Seviye: Güçlü · Görselleri gri tonlamaya çevir").
function workflowSummary(step) {
  const secrets = new Set((WORKFLOW_SECRETS[step.operation] || []).map(([key]) => key));
  const parts = [];
  Object.entries(step.options || {}).forEach(([key, value]) => {
    if (secrets.has(key) || value === "" || value === false || value === null || value === undefined) return;
    if (key === "pages" && value === "all") return;
    parts.push(workflowOptionText(step.operation, key, value));
  });
  if (secrets.size) parts.push(t("workflow.sum.secret"));
  return parts.join(" · ");
}

/* ── Steps ── */
function workflowChanged() {
  // The first step decides which files the batch accepts (PDF, Office or HTML).
  if (state.files.length && fileInput.accept !== batchAccept()) clearFiles(false);
  fileInput.accept = batchAccept();
  workflowRenderSteps();
  renderAll();
}

function workflowAdd() {
  hideMessage();
  const operation = batchState.op;
  const steps = workflowState.steps;
  if (steps.length >= WORKFLOW_MAX_STEPS) return showRawMessage(t("workflow.errMax", { max: WORKFLOW_MAX_STEPS }));
  const error = workflowOrderError([...steps.map((step) => step.operation), operation]);
  if (error) return showRawMessage(error);
  let options;
  try {
    options = batchOptions();
  } catch (problem) {
    return showRawMessage(problem.message);
  }
  steps.push({ operation, options: JSON.parse(JSON.stringify(options)) });
  workflowChanged();
}

function workflowMove(index, delta) {
  const steps = workflowState.steps;
  const target = index + delta;
  if (target < 0 || target >= steps.length) return;
  const order = steps.map((step) => step.operation);
  [order[index], order[target]] = [order[target], order[index]];
  const error = workflowOrderError(order);
  if (error) return showRawMessage(error);
  hideMessage();
  [steps[index], steps[target]] = [steps[target], steps[index]];
  workflowChanged();
}

function workflowRemove(index) {
  hideMessage();
  workflowState.steps.splice(index, 1);
  workflowChanged();
}

function workflowSecretInputs(step) {
  const fields = WORKFLOW_SECRETS[step.operation];
  if (!fields) return null;
  const box = el("div", "workflow-secrets");
  fields.forEach(([key, label]) => {
    const input = el("input");
    input.type = "password";
    input.autocomplete = "new-password";
    input.placeholder = t(label);
    input.setAttribute("aria-label", t(label));
    input.value = step.options[key] || "";
    input.addEventListener("input", () => {
      step.options[key] = input.value;
      updateSubmitState();
    });
    box.append(input);
  });
  return box;
}

function workflowToolButton(name, label, handler, disabled = false) {
  const button = el("button", `icon-button${name === "trash" ? " danger" : ""}`);
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.disabled = disabled;
  button.append(icon(name));
  button.addEventListener("click", handler);
  return button;
}

function workflowRenderSteps() {
  const list = $("#workflow-steps");
  const steps = workflowState.steps;
  list.replaceChildren(...steps.map((step, index) => {
    const row = el("li", "workflow-step");
    const text = el("div", "workflow-step-text");
    text.append(el("b", "", workflowOpName(step.operation)));
    const summary = workflowSummary(step);
    if (summary) {
      const note = el("small", "", summary);
      note.title = summary;
      text.append(note);
    }
    const tools = el("div", "workflow-step-tools");
    tools.append(
      workflowToolButton("up", t("workflow.up"), () => workflowMove(index, -1), index === 0),
      workflowToolButton("down", t("workflow.down"), () => workflowMove(index, 1), index === steps.length - 1),
      workflowToolButton("trash", t("workflow.remove"), () => workflowRemove(index)),
    );
    row.append(text, tools);
    const secrets = workflowSecretInputs(step);
    if (secrets) row.append(secrets);
    return row;
  }));
}

function workflowRender() {
  const count = workflowState.steps.length;
  $("#workflow-empty").hidden = count > 0;
  $("#workflow-clear").hidden = count === 0;
  $("#workflow-active").hidden = count === 0;
  $("#workflow-add-label").textContent = t("workflow.add", { name: workflowOpName(batchState.op) });
  $("#workflow-add").disabled = count >= WORKFLOW_MAX_STEPS;
  if (currentTool === "batch" && !busy) {
    buttonLabel.textContent = count ? t("workflow.button", { count }) : t("batch.button");
  }
}

function workflowReady() {
  return workflowState.steps.every((step) => step.operation !== "protect" || Boolean(step.options.user_password));
}

function workflowRequestOptions() {
  const steps = workflowState.steps;
  const missing = steps.findIndex((step) => step.operation === "protect" && !step.options.user_password);
  if (missing >= 0) throw new Error(t("workflow.errPassword", { step: missing + 1 }));
  return { steps: steps.map((step) => ({ operation: step.operation, options: step.options })) };
}

function workflowClearSecrets() {
  let changed = false;
  workflowState.steps.forEach((step) => {
    (WORKFLOW_SECRETS[step.operation] || []).forEach(([key]) => {
      if (step.options[key]) { step.options[key] = ""; changed = true; }
    });
  });
  if (changed) workflowRenderSteps();
}

/* ── Library: localStorage, export, import ── */
function workflowStored() {
  try {
    const list = JSON.parse(localStorage.getItem(WORKFLOW_KEY) || "[]");
    return Array.isArray(list) ? list.filter((item) => workflowParse(item, false)) : [];
  } catch {
    return [];
  }
}

function workflowStore(list) {
  try {
    localStorage.setItem(WORKFLOW_KEY, JSON.stringify(list));
    return true;
  } catch {
    showRawMessage(t("workflow.errStorage"));
    return false;
  }
}

// Checks a saved / imported workflow; returns { name, steps } without secrets, or null.
function workflowParse(data, needFormat = true) {
  if (!data || typeof data !== "object" || Array.isArray(data)) return null;
  if (needFormat && (data.format !== WORKFLOW_FORMAT || data.version !== 1)) return null;
  const { steps } = data;
  if (!Array.isArray(steps) || !steps.length || steps.length > WORKFLOW_MAX_STEPS) return null;
  const clean = [];
  for (const step of steps) {
    if (!step || typeof step !== "object" || typeof step.operation !== "string" || !workflowKnownOp(step.operation)) return null;
    const options = step.options ?? {};
    if (typeof options !== "object" || Array.isArray(options)) return null;
    const plain = Object.values(options).every((value) => value === null || ["string", "number", "boolean"].includes(typeof value)
      || (Array.isArray(value) && value.every((item) => typeof item === "string")));
    if (!plain) return null;
    clean.push(workflowStripSecrets({ operation: step.operation, options }));
  }
  if (workflowOrderError(clean.map((step) => step.operation))) return null;
  const name = typeof data.name === "string" ? data.name.trim().slice(0, 80) : "";
  return { name, steps: clean };
}

function workflowRenderLibrary(selected = $("#workflow-saved").value) {
  const select = $("#workflow-saved");
  const list = workflowStored();
  if (!list.length) {
    const option = el("option", "", t("workflow.none"));
    option.value = "";
    select.replaceChildren(option);
  } else {
    select.replaceChildren(...list.map((item) => {
      const option = el("option", "", `${item.name} (${item.steps.length})`);
      option.value = item.name;
      return option;
    }));
    if (list.some((item) => item.name === selected)) select.value = selected;
  }
  select.disabled = !list.length;
  $("#workflow-load").disabled = !list.length;
  $("#workflow-delete").disabled = !list.length;
  $("#workflow-name").placeholder = t("workflow.namePlaceholder");
}

function workflowNotice(key, params) {
  showMessage(key, params);
  message.classList.add("success");
}

function workflowUse(parsed) {
  workflowState.steps = parsed.steps.map((step) => ({ operation: step.operation, options: { ...step.options } }));
  if (parsed.name) $("#workflow-name").value = parsed.name;
  workflowChanged();
  workflowNotice("workflow.loaded", { name: parsed.name || "—", count: parsed.steps.length });
}

function workflowCurrentName() {
  return $("#workflow-name").value.trim().slice(0, 80);
}

$("#workflow-add").addEventListener("click", workflowAdd);
$("#workflow-clear").addEventListener("click", () => {
  hideMessage();
  workflowState.steps = [];
  workflowChanged();
});

$("#workflow-save").addEventListener("click", () => {
  const name = workflowCurrentName();
  if (!workflowState.steps.length) return showRawMessage(t("workflow.errEmpty"));
  if (!name) return showRawMessage(t("workflow.errName"));
  const list = workflowStored().filter((item) => item.name.toLocaleLowerCase() !== name.toLocaleLowerCase());
  list.push({ name, steps: workflowState.steps.map(workflowStripSecrets) });
  list.sort((a, b) => a.name.localeCompare(b.name));
  if (!workflowStore(list)) return;
  workflowRenderLibrary(name);
  workflowNotice("workflow.saved.ok", { name });
});

$("#workflow-load").addEventListener("click", () => {
  const item = workflowStored().find((entry) => entry.name === $("#workflow-saved").value);
  if (item) workflowUse(item);
});

$("#workflow-delete").addEventListener("click", () => {
  const name = $("#workflow-saved").value;
  if (!name) return;
  if (!workflowStore(workflowStored().filter((item) => item.name !== name))) return;
  workflowRenderLibrary();
  workflowNotice("workflow.deleted", { name });
});

$("#workflow-export").addEventListener("click", () => {
  if (!workflowState.steps.length) return showRawMessage(t("workflow.errEmpty"));
  const name = workflowCurrentName();
  const body = { format: WORKFLOW_FORMAT, version: 1, name, steps: workflowState.steps.map(workflowStripSecrets) };
  const base = name.replace(/[\\/:*?"<>|\x00-\x1f]+/g, "-").replace(/^[\s.-]+|[\s.-]+$/g, "") || t("workflow.fileName");
  downloadBlob(new Blob([JSON.stringify(body, null, 2)], { type: "application/json" }), `${base}.json`);
});

$("#workflow-import").addEventListener("click", () => $("#workflow-file").click());
$("#workflow-file").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (!file) return;
  let parsed = null;
  try {
    if (file.size <= WORKFLOW_MAX_FILE) parsed = workflowParse(JSON.parse(await file.text()));
  } catch {
    parsed = null;
  }
  if (!parsed) return showRawMessage(t("workflow.errFile"));
  workflowUse(parsed);
});

/* ── Ready-made presets (#39): GET /api/presets, localized by the server ── */
const presets = { list: null, loading: false, failed: false, lang: "" };

async function presetsLoad() {
  if (presets.loading) return;
  presets.loading = true;
  presets.failed = false;
  const lang = I18N.lang;
  presetsRender();
  try {
    const response = await api("/api/presets");
    if (!response.ok) throw new Error(String(response.status));
    presets.list = (await response.json()).presets;
    presets.lang = lang;
  } catch {
    presets.failed = true;
  } finally {
    presets.loading = false;
    presetsRender();
  }
}

function presetsRender() {
  const box = $("#preset-list");
  if (!presets.list) {
    box.replaceChildren(el("p", "muted", t(presets.failed ? "presets.error" : "presets.loading")));
    return;
  }
  box.replaceChildren(...presets.list.map((preset) => {
    const card = el("button", "preset-card");
    card.type = "button";
    card.dataset.preset = preset.id;
    card.disabled = !preset.available;
    card.append(el("b", "", preset.name), el("small", "", preset.description));
    const notes = [preset.steps.map((step) => workflowOpName(step.operation)).join(" → ")];
    if (preset.kind === "office" || preset.kind === "html") notes.push(t(`presets.${preset.kind}`));
    if (preset.needs_password) notes.push(t("presets.password"));
    card.append(el("small", "preset-steps", notes.join(" · ")));
    if (!preset.available) card.append(el("small", "preset-missing", preset.missing.join(" ")));
    card.addEventListener("click", () => {
      hideMessage();
      workflowUse({ name: preset.name, steps: preset.steps.map(workflowStripSecrets) });
      $("#workflow-presets").open = false; // the loaded steps are above the list
      $("#workflow-steps").scrollIntoView({ block: "nearest" });
    });
    return card;
  }));
}

toolExtensions.workflow = {
  ready: workflowReady,
  requestOptions: workflowRequestOptions,
  clearSecrets: workflowClearSecrets,
  render() {
    workflowRender();
    // Fetched when the batch tool is first shown (engine availability is checked by the server).
    if (currentTool === "batch" && !presets.loading && (!presets.list || presets.lang !== I18N.lang) && !presets.failed) presetsLoad();
  },
  language() {
    workflowRenderSteps();
    workflowRenderLibrary();
    if (presets.list && presets.lang !== I18N.lang) presetsLoad();
    else presetsRender();
  },
};

workflowRenderSteps();
workflowRenderLibrary();
workflowRender();
presetsRender();
