"use strict";

/* ───────────── Tool definitions ───────────── */
// kind: which files the tool accepts. Text comes from i18n keys "<tool>.*".
const configs = {
  merge: { group: "nav.edit", endpoint: "/api/merge", kind: "pdf", multiple: true, minFiles: 2, maxFiles: 30, queue: "merge" },
  split: { group: "nav.edit", endpoint: "/api/split", kind: "pdf", multiple: false, queue: "single" },
  organize: { group: "nav.edit", endpoint: "/api/organize", kind: "pdf", multiple: true, maxFiles: 10, queue: "organize" },
  compress: { group: "nav.edit", endpoint: "/api/compress", kind: "pdf", multiple: false, queue: "single" },
  stamp: { group: "nav.edit", endpoint: "/api/stamp", kind: "pdf", multiple: false, queue: "single" },
  metadata: { group: "nav.edit", endpoint: "/api/metadata", kind: "pdf", multiple: false, queue: "single" },
  word: { group: "nav.convert", endpoint: "/api/convert/word", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  excel: { group: "nav.convert", endpoint: "/api/convert/excel", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  images: { group: "nav.convert", endpoint: "/api/convert/images", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  fromimages: { group: "nav.convert", endpoint: "/api/images-to-pdf", kind: "image", multiple: true, maxFiles: 100, queue: "fromimages" },
  ocr: { group: "nav.convert", endpoint: "/api/ocr", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // Protection tools come last so the Ctrl/Cmd+1-9 shortcuts of the tools above stay unchanged.
  // Repair and extract are new: appended here (not placed after "metadata"/"ocr") for the same reason.
  repair: { group: "nav.edit", endpoint: "/api/repair", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  extract: { group: "nav.convert", endpoint: "/api/extract", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  protect: { group: "nav.security", endpoint: "/api/protect", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  unlock: { group: "nav.security", endpoint: "/api/unlock", kind: "pdf", multiple: false, queue: "single", drop: "single", offline: true },
};
const toolOrder = Object.keys(configs);

const sourceColors = ["#1a7f70", "#3b82f6", "#16a34a", "#a855f7", "#f59e0b", "#ec4899", "#0ea5e9", "#84cc16", "#6366f1", "#14b8a6"];
const IMAGE_EXTENSIONS = /\.(jpe?g|png|webp|gif|bmp|tiff?)$/i;
const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

/* ───────────── Elements ───────────── */
const $ = (selector) => document.querySelector(selector);
const form = $("#upload-form");
const fileInput = $("#file-input");
const fileList = $("#file-list");
const queueSection = $("#queue-section");
const sourceLibrary = $("#source-library");
const pageSequence = $("#page-sequence");
const splitPreview = $("#split-preview-text");
const splitChips = $("#split-chips");
const selectionSummary = $("#selection-summary");
const replaceNotice = $("#replace-notice");
const submit = $("#submit-button");
const buttonLabel = $("#button-label");
const message = $("#message");
const resultBox = $("#result");
const dropOverlay = $("#drop-overlay");
const toolButtons = [...document.querySelectorAll(".tool")];

/* ───────────── State ───────────── */
let currentTool = "merge";
let nextFileId = 1;
let draggedFileId = null;
let draggedPageIndex = null;
let busy = false;
let lastSaved = null;
let lastResult = null;
let ocrInfo = null;
let messageKey = null;
const state = {
  files: [],
  metadata: new Map(), // id -> { status, pages, docId, error, info, objectUrl }
  outputPages: [], // { fileId, page, rotation }
  splitMode: "every",
  replaceIndex: null,
  settings: {
    conversionMode: "fidelity",
    compressionLevel: "balanced",
    imageFormat: "png",
    imageDpi: "150",
    pageSize: "fit",
    orientation: "auto",
    margin: "small",
    ocrMode: "skip-text",
    extractMode: "text",
  },
  ocrLanguages: new Set(["tur", "eng"]),
};

/* ───────────── Helpers ───────────── */
function api(url, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Lang", I18N.lang);
  return fetch(url, { ...options, headers });
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "i");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function desktopApi() {
  return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
}

function formatBytes(bytes) {
  const decimal = I18N.lang === "tr" ? "," : ".";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${Math.ceil(bytes / 1024)} KB`;
  return `${(bytes / 1048576).toFixed(1).replace(".", decimal)} MB`;
}

function fileKey(file) {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

function config() {
  return configs[currentTool];
}

function isImageFile(file) {
  return file.type.startsWith("image/") || IMAGE_EXTENSIONS.test(file.name);
}

function isPdfFile(file) {
  return file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
}

function thumbnail(fileId, page, width = 180, rotation = 0) {
  const wrapper = el("span", "thumb");
  const meta = state.metadata.get(fileId);
  let source = null;
  if (meta?.objectUrl) source = meta.objectUrl;
  else if (meta?.docId) {
    const pixels = width <= 100 ? 208 : 368; // two fixed sizes keep the server cache effective
    source = `/api/documents/${encodeURIComponent(meta.docId)}/pages/${page}/thumbnail?width=${pixels}`;
  }
  if (!source) return wrapper;
  if (rotation) {
    wrapper.classList.add("rotated");
    wrapper.style.setProperty("--rotation", `${rotation}deg`);
    wrapper.style.setProperty("--rotation-scale", rotation % 180 ? "0.77" : "1");
  }
  const image = new Image();
  image.alt = "";
  image.decoding = "async";
  image.loading = "lazy";
  image.draggable = false;
  image.addEventListener("load", () => {
    image.classList.add("loaded");
    wrapper.classList.add("ready");
  });
  image.addEventListener("error", () => wrapper.classList.add("failed"));
  image.src = source;
  wrapper.append(image);
  return wrapper;
}

/* ───────────── Static text & tool switching ───────────── */
function applyToolText() {
  const cfg = config();
  const tool = currentTool;
  const queueKey = cfg.queue === "single" ? "single" : cfg.queue;
  const dropKey = cfg.drop || tool;
  $("#step-label").textContent = t(cfg.group);
  $("#panel-title").textContent = t(`${tool}.title`);
  $("#panel-description").textContent = t(`${tool}.description`);
  $("#queue-title").textContent = t(`${queueKey}.queue`);
  $("#queue-help").textContent = t(`${queueKey}.queueHelp`);
  $("#drop-title").textContent = t(`${dropKey}.drop`);
  if (!busy) buttonLabel.textContent = t(`${tool}.button`);
  document.title = `${t(`tool.${tool}`)} · Pavrelio`;
}

toolButtons.forEach((button, index) => {
  button.addEventListener("click", () => selectTool(button.dataset.tool));
  button.addEventListener("keydown", (event) => {
    let target = null;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") target = (index + 1) % toolButtons.length;
    if (event.key === "ArrowUp" || event.key === "ArrowLeft") target = (index - 1 + toolButtons.length) % toolButtons.length;
    if (event.key === "Home") target = 0;
    if (event.key === "End") target = toolButtons.length - 1;
    if (target === null) return;
    event.preventDefault();
    toolButtons[target].focus();
    selectTool(toolButtons[target].dataset.tool);
  });
});

function selectTool(tool) {
  if (busy || !configs[tool]) return;
  const previous = currentTool;
  const cfg = configs[tool];
  currentTool = tool;
  toolButtons.forEach((button) => {
    const active = button.dataset.tool === tool;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
    button.tabIndex = active ? 0 : -1;
  });
  form.setAttribute("aria-labelledby", `tool-${tool}`);
  fileInput.multiple = cfg.multiple;
  fileInput.accept = cfg.kind === "image" ? "image/*" : "application/pdf,.pdf";
  document.querySelectorAll("[data-tools]").forEach((section) => {
    section.hidden = !section.dataset.tools.split(" ").includes(tool);
  });
  applyToolText();
  hideResult();
  hideMessage();

  // Keep compatible files when switching tools instead of throwing them away.
  if (previous !== tool && state.files.length) {
    // Locked PDFs cannot be previewed, so the unlock tool never registers its files.
    if (configs[previous].kind !== cfg.kind || Boolean(configs[previous].offline) !== Boolean(cfg.offline)) {
      clearFiles(false);
    } else {
      const limit = cfg.multiple ? cfg.maxFiles || Infinity : 1;
      state.files.slice(limit).forEach((entry) => forgetFile(entry.id));
      state.files = state.files.slice(0, limit);
      state.outputPages = [];
      state.replaceIndex = null;
      if (tool === "organize") seedOrganize();
    }
  }
  if (previous !== tool) clearPasswords();
  if (tool === "metadata") fillMetadataForm();
  if (tool === "ocr") loadOcrStatus();
  renderAll();
}

/* ───────────── File intake ───────────── */
fileInput.addEventListener("change", () => {
  addFiles([...fileInput.files]);
  fileInput.value = "";
});
$("#add-more").addEventListener("click", () => fileInput.click());
$("#clear-files").addEventListener("click", () => clearFiles());

let dragDepth = 0;
const hasFiles = (event) => [...(event.dataTransfer?.types || [])].includes("Files");
window.addEventListener("dragenter", (event) => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  dragDepth += 1;
  dropOverlay.hidden = false;
});
window.addEventListener("dragover", (event) => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
});
window.addEventListener("dragleave", (event) => {
  if (!hasFiles(event)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) dropOverlay.hidden = true;
});
window.addEventListener("drop", (event) => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  dragDepth = 0;
  dropOverlay.hidden = true;
  if (busy) return;
  const files = [...event.dataTransfer.files];
  // Dropping images on a PDF tool (or the reverse) switches to the matching tool.
  if (config().kind === "pdf" && files.length && files.every(isImageFile)) selectTool("fromimages");
  else if (config().kind === "image" && files.length && files.every(isPdfFile)) selectTool("merge");
  addFiles(files);
});

function addFiles(incoming) {
  const cfg = config();
  const accepted = incoming.filter(cfg.kind === "image" ? isImageFile : isPdfFile);
  if (!accepted.length) {
    showMessage(cfg.kind === "image" ? "files.onlyImages" : "files.onlyPdf");
    return;
  }
  const known = cfg.multiple ? new Set(state.files.map(({ file }) => fileKey(file))) : new Set();
  const unique = accepted.filter((file) => !known.has(fileKey(file)));
  if (!cfg.multiple) clearFiles(false);
  const room = cfg.maxFiles ? Math.max(0, cfg.maxFiles - state.files.length) : unique.length;
  const selected = cfg.multiple ? unique.slice(0, room) : unique.slice(0, 1);
  const entries = selected.map((file) => ({ id: nextFileId++, file }));
  state.files.push(...entries);
  hideResult();
  if (cfg.maxFiles && unique.length > room) showMessage("files.max", { max: cfg.maxFiles });
  else if (!cfg.multiple && accepted.length > 1) showMessage("files.single");
  else hideMessage();
  entries.forEach((entry) => {
    if (cfg.kind === "image") {
      state.metadata.set(entry.id, { status: "ready", objectUrl: URL.createObjectURL(entry.file) });
    } else if (cfg.offline) {
      state.metadata.set(entry.id, { status: "ready" });
    } else {
      loadDocument(entry);
    }
  });
  renderAll();
}

async function loadDocument(entry) {
  state.metadata.set(entry.id, { status: "loading" });
  const data = new FormData();
  data.append("file", entry.file);
  try {
    const response = await api("/api/documents", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || t("files.readError"));
    if (!state.files.some((item) => item.id === entry.id)) {
      api(`/api/documents/${body.id}`, { method: "DELETE" }).catch(() => {});
      return;
    }
    state.metadata.set(entry.id, { status: "ready", pages: body.pages, docId: body.id, info: body.metadata });
    if (currentTool === "organize") seedOrganize();
    if (currentTool === "metadata" && state.files[0]?.id === entry.id) fillMetadataForm();
  } catch (error) {
    if (!state.files.some((item) => item.id === entry.id)) return;
    state.metadata.set(entry.id, { status: "error", error: error.message });
    showRawMessage(`${entry.file.name}: ${error.message}`);
  }
  renderAll();
}

function seedOrganize() {
  // Start the new document with every page of the first ready source.
  if (state.outputPages.length) return;
  const first = state.files[0];
  const meta = first && state.metadata.get(first.id);
  if (meta?.status !== "ready" || !meta.pages) return;
  state.outputPages = Array.from({ length: meta.pages }, (_, index) => ({ fileId: first.id, page: index + 1, rotation: 0 }));
}

function forgetFile(id) {
  const meta = state.metadata.get(id);
  if (meta?.docId) api(`/api/documents/${meta.docId}`, { method: "DELETE" }).catch(() => {});
  if (meta?.objectUrl) URL.revokeObjectURL(meta.objectUrl);
  state.metadata.delete(id);
}

function clearFiles(render = true) {
  state.files.forEach((entry) => forgetFile(entry.id));
  state.files = [];
  state.outputPages = [];
  state.replaceIndex = null;
  fileInput.value = "";
  if (currentTool === "metadata") fillMetadataForm();
  if (render) {
    hideResult();
    hideMessage();
    renderAll();
  }
}

function removeFile(id) {
  forgetFile(id);
  state.files = state.files.filter((entry) => entry.id !== id);
  state.outputPages = state.outputPages.filter((page) => page.fileId !== id);
  cancelReplace();
  renderAll();
}

function moveFile(id, offset) {
  const index = state.files.findIndex((entry) => entry.id === id);
  const target = index + offset;
  if (index < 0 || target < 0 || target >= state.files.length) return;
  const [entry] = state.files.splice(index, 1);
  state.files.splice(target, 0, entry);
  renderAll();
}

function reorderFile(sourceId, targetId) {
  if (sourceId === targetId) return;
  const from = state.files.findIndex((entry) => entry.id === sourceId);
  const to = state.files.findIndex((entry) => entry.id === targetId);
  if (from < 0 || to < 0) return;
  const [entry] = state.files.splice(from, 1);
  state.files.splice(to, 0, entry);
  renderAll();
}

/* ───────────── Rendering ───────────── */
function renderAll() {
  form.classList.toggle("has-files", state.files.length > 0);
  renderFiles();
  renderSourceLibrary();
  renderSequence();
  updateSplitPreview();
  updateSummary();
  updateSubmitState();
}

function renderFiles() {
  queueSection.hidden = state.files.length === 0;
  const cfg = config();
  const sortable = cfg.multiple && state.files.length > 1;
  fileList.replaceChildren();
  state.files.forEach((entry, index) => {
    const meta = state.metadata.get(entry.id);
    const card = el("div", "file-card");
    card.draggable = sortable;
    card.dataset.fileId = entry.id;

    const grip = el("span", "grip");
    grip.append(icon("grip"));
    const preview = meta?.status === "ready" ? thumbnail(entry.id, 1, 44) : el("span", "thumb");
    if (meta?.status === "error") preview.classList.add("failed");

    const info = el("span", "file-info");
    const name = el("strong");
    if (cfg.multiple) name.append(el("span", "file-order", `${index + 1}.`));
    name.append(entry.file.name);
    name.title = entry.file.name;
    const detail = el("small");
    if (cfg.kind === "image") detail.textContent = formatBytes(entry.file.size);
    else if (meta?.status === "ready" && !meta.pages) detail.textContent = formatBytes(entry.file.size);
    else if (meta?.status === "ready") detail.textContent = t("files.pages", { pages: meta.pages, size: formatBytes(entry.file.size) });
    else if (meta?.status === "error") {
      detail.textContent = meta.error;
      detail.classList.add("error");
    } else detail.textContent = t("files.reading", { size: formatBytes(entry.file.size) });
    info.append(name, detail);

    const actions = el("span", "file-actions");
    if (cfg.multiple) {
      actions.append(
        iconButton("up", t("files.moveUp"), () => moveFile(entry.id, -1), index === 0),
        iconButton("down", t("files.moveDown"), () => moveFile(entry.id, 1), index === state.files.length - 1),
      );
    }
    actions.append(iconButton("x", t("files.remove"), () => removeFile(entry.id), false, "danger"));
    card.append(grip, preview, info, el("span"), actions);

    card.addEventListener("dragstart", (event) => {
      draggedFileId = entry.id;
      card.classList.add("dragging-card");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", String(entry.id));
    });
    card.addEventListener("dragend", () => {
      draggedFileId = null;
      fileList.querySelectorAll(".file-card").forEach((item) => item.classList.remove("dragging-card", "drag-over"));
    });
    card.addEventListener("dragover", (event) => {
      if (draggedFileId === null) return;
      event.preventDefault();
      card.classList.add("drag-over");
    });
    card.addEventListener("dragleave", () => card.classList.remove("drag-over"));
    card.addEventListener("drop", (event) => {
      if (draggedFileId === null) return;
      event.preventDefault();
      event.stopPropagation();
      reorderFile(draggedFileId, entry.id);
    });
    fileList.append(card);
  });
}

function iconButton(name, label, handler, disabled = false, extraClass = "") {
  const button = el("button", `icon-button ${extraClass}`.trim());
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.disabled = disabled;
  button.append(icon(name));
  button.addEventListener("click", handler);
  return button;
}

/* ───────────── Generic option controls ───────────── */
function syncSettings() {
  document.querySelectorAll("[data-setting]").forEach((group) => {
    const value = state.settings[group.dataset.setting];
    group.querySelectorAll("[data-value]").forEach((button) => {
      const active = button.dataset.value === value;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
  });
  syncExtractPanel();
}

// Hints and the layout switch of "Extract content" follow the chosen mode.
function syncExtractPanel() {
  document.querySelectorAll("[data-extract-only]").forEach((node) => {
    node.hidden = node.dataset.extractOnly !== state.settings.extractMode;
  });
}
document.querySelectorAll("[data-setting]").forEach((group) => {
  group.setAttribute("role", "radiogroup");
  group.querySelectorAll("[data-value]").forEach((button) => {
    button.addEventListener("click", () => {
      state.settings[group.dataset.setting] = button.dataset.value;
      syncSettings();
    });
  });
});

/* ───────────── Split ───────────── */
document.querySelectorAll("[data-split-mode]").forEach((button) => {
  button.addEventListener("click", () => setSplitMode(button.dataset.splitMode));
});
["#chunk-size", "#split-after", "#custom-groups"].forEach((selector) => {
  $(selector).addEventListener("input", () => {
    updateSplitPreview();
    updateSubmitState();
  });
});

function setSplitMode(mode) {
  state.splitMode = mode;
  document.querySelectorAll("[data-split-mode]").forEach((button) => {
    const active = button.dataset.splitMode === mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  document.querySelectorAll("[data-mode-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.modePanel !== mode;
  });
  updateSplitPreview();
  updateSubmitState();
}

function getSplitGroups(validate = false) {
  const entry = state.files[0];
  const pageCount = entry ? state.metadata.get(entry.id)?.pages : null;
  if (!pageCount) {
    if (validate) throw new Error(t("split.errWait"));
    return null;
  }
  if (state.splitMode === "every") {
    return Array.from({ length: pageCount }, (_, index) => String(index + 1)).join("; ");
  }
  if (state.splitMode === "chunk") {
    const size = Number.parseInt($("#chunk-size").value, 10);
    if (!Number.isInteger(size) || size < 1) throw new Error(t("split.errChunk"));
    const groups = [];
    for (let start = 1; start <= pageCount; start += size) {
      const end = Math.min(pageCount, start + size - 1);
      groups.push(start === end ? String(start) : `${start}-${end}`);
    }
    return groups.join("; ");
  }
  if (state.splitMode === "after") {
    const raw = $("#split-after").value.trim();
    if (!raw) throw new Error(t("split.errAfterEmpty"));
    if (!/^\s*\d+\s*(,\s*\d+\s*)*$/.test(raw)) throw new Error(t("split.errAfterFormat"));
    const points = [...new Set(raw.split(",").map(Number))].sort((a, b) => a - b);
    if (points.some((point) => point < 1 || point >= pageCount)) {
      throw new Error(t("split.errAfterRange", { max: Math.max(1, pageCount - 1) }));
    }
    const groups = [];
    let start = 1;
    points.forEach((point) => {
      groups.push(start === point ? String(start) : `${start}-${point}`);
      start = point + 1;
    });
    groups.push(start === pageCount ? String(start) : `${start}-${pageCount}`);
    return groups.join("; ");
  }
  const custom = $("#custom-groups").value.trim();
  if (!custom) throw new Error(t("split.errCustom"));
  return custom;
}

function updateSplitPreview() {
  if (currentTool !== "split") return;
  splitChips.replaceChildren();
  const entry = state.files[0];
  const meta = entry ? state.metadata.get(entry.id) : null;
  if (!entry) {
    splitPreview.textContent = t("split.planEmpty");
    return;
  }
  if (meta?.status === "loading") {
    splitPreview.textContent = t("split.planLoading");
    return;
  }
  if (meta?.status === "error") {
    splitPreview.textContent = t("split.planError");
    return;
  }
  try {
    const groups = getSplitGroups();
    if (!groups) return;
    const pieces = groups.split(";").map((part) => part.trim()).filter(Boolean);
    splitPreview.textContent = t("split.planResult", { pages: meta.pages, count: pieces.length });
    pieces.slice(0, 60).forEach((piece, index) => splitChips.append(el("span", "plan-chip", `${index + 1}: ${piece}`)));
    if (pieces.length > 60) splitChips.append(el("span", "plan-chip", `+${pieces.length - 60}`));
  } catch (error) {
    splitPreview.textContent = error.message;
  }
}

/* ───────────── Organize ───────────── */
function renderSourceLibrary() {
  if (currentTool !== "organize") return;
  sourceLibrary.replaceChildren();
  if (!state.files.length) {
    sourceLibrary.append(el("div", "empty-state", t("organize.sourcesEmpty")));
    return;
  }
  state.files.forEach((entry, fileIndex) => {
    const meta = state.metadata.get(entry.id);
    const doc = el("article", "source-doc");
    doc.style.setProperty("--source-color", sourceColors[fileIndex % sourceColors.length]);

    const head = el("header", "source-doc-head");
    const name = el("strong", "", `${fileIndex + 1}. ${entry.file.name}`);
    name.title = entry.file.name;
    const status = meta?.status === "ready" ? t("organize.pageCount", { count: meta.pages })
      : meta?.status === "error" ? t("organize.readError") : t("organize.reading");
    head.append(el("span", "source-dot"), name, el("small", "", status));
    if (meta?.status === "ready") {
      const addAll = el("button", "ghost-button");
      addAll.type = "button";
      addAll.append(icon("plus"), t("organize.addAll"));
      addAll.addEventListener("click", () => {
        const pages = Array.from({ length: meta.pages }, (_, page) => ({ fileId: entry.id, page: page + 1, rotation: 0 }));
        if (state.replaceIndex !== null) {
          state.outputPages.splice(state.replaceIndex, 1, ...pages);
          cancelReplace();
        } else {
          state.outputPages.push(...pages);
        }
        renderSequence();
        updateSubmitState();
      });
      head.append(addAll);
    }
    doc.append(head);

    if (meta?.status === "ready") {
      const grid = el("div", "page-grid");
      for (let page = 1; page <= meta.pages; page += 1) {
        const tile = el("button", "page-tile source-page");
        tile.type = "button";
        tile.title = t("organize.addHint", { name: entry.file.name, page });
        const badge = el("span", "add-badge");
        badge.append(icon(state.replaceIndex !== null ? "swap" : "plus"));
        tile.append(thumbnail(entry.id, page, 92), el("small", "", t("organize.page", { page })), badge);
        tile.addEventListener("click", () => {
          addSourcePage(entry.id, page);
          tile.classList.remove("flash");
          void tile.offsetWidth;
          tile.classList.add("flash");
        });
        grid.append(tile);
      }
      doc.append(grid);
    } else {
      doc.append(el("div", "empty-state", meta?.status === "error" ? meta.error : t("organize.loading")));
    }
    sourceLibrary.append(doc);
  });
}

function addSourcePage(fileId, page) {
  const sourcePage = { fileId, page, rotation: 0 };
  if (state.replaceIndex !== null) {
    state.outputPages.splice(state.replaceIndex, 1, sourcePage);
    cancelReplace();
  } else {
    state.outputPages.push(sourcePage);
  }
  renderSequence();
  updateSubmitState();
}

function renderSequence() {
  if (currentTool !== "organize") return;
  pageSequence.replaceChildren();
  replaceNotice.hidden = state.replaceIndex === null;
  $("#sequence-count").textContent = state.outputPages.length ? t("organize.pageCount", { count: state.outputPages.length }) : "";
  if (!state.outputPages.length) {
    pageSequence.append(el("p", "empty-state", t("organize.empty")));
    return;
  }
  state.outputPages.forEach((sourcePage, index) => {
    const fileIndex = state.files.findIndex((entry) => entry.id === sourcePage.fileId);
    const entry = state.files[fileIndex];
    if (!entry) return;
    const card = el("article", "page-tile page-card");
    if (state.replaceIndex === index) card.classList.add("selected-replace");
    card.draggable = true;
    card.style.setProperty("--source-color", sourceColors[fileIndex % sourceColors.length]);
    card.title = `${entry.file.name} — ${t("organize.page", { page: sourcePage.page })}`;

    const actions = el("span", "page-actions");
    actions.append(
      pageAction("rotate", t("organize.rotate"), () => {
        sourcePage.rotation = ((sourcePage.rotation || 0) + 90) % 360;
        renderSequence();
      }),
      pageAction("copy", t("organize.duplicate"), () => {
        state.outputPages.splice(index + 1, 0, { ...sourcePage });
        renderSequence();
        updateSubmitState();
      }),
      pageAction("swap", t("organize.replace"), () => {
        state.replaceIndex = state.replaceIndex === index ? null : index;
        renderSourceLibrary();
        renderSequence();
        if (state.replaceIndex !== null) sourceLibrary.scrollIntoView({ behavior: "smooth", block: "start" });
      }),
      pageAction("x", t("organize.remove"), () => {
        state.outputPages.splice(index, 1);
        cancelReplace();
        renderSequence();
        updateSubmitState();
      }),
    );
    const label = t("organize.cardLabel", { index: fileIndex + 1, page: sourcePage.page });
    const rotationLabel = sourcePage.rotation ? ` · ${sourcePage.rotation}°` : "";
    card.append(
      thumbnail(entry.id, sourcePage.page, 92, sourcePage.rotation || 0),
      el("span", "pos", String(index + 1)),
      actions,
      el("small", "", label + rotationLabel),
    );

    card.addEventListener("dragstart", (event) => {
      draggedPageIndex = index;
      card.classList.add("dragging-page");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", String(index));
    });
    card.addEventListener("dragend", () => {
      draggedPageIndex = null;
      pageSequence.querySelectorAll(".page-card").forEach((item) => item.classList.remove("dragging-page", "drag-over"));
    });
    card.addEventListener("dragover", (event) => {
      if (draggedPageIndex === null) return;
      event.preventDefault();
      card.classList.add("drag-over");
    });
    card.addEventListener("dragleave", () => card.classList.remove("drag-over"));
    card.addEventListener("drop", (event) => {
      if (draggedPageIndex === null) return;
      event.preventDefault();
      event.stopPropagation();
      reorderPage(draggedPageIndex, index);
    });
    pageSequence.append(card);
  });
}

function pageAction(name, label, handler) {
  const button = el("button");
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.append(icon(name));
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    handler();
  });
  return button;
}

function reorderPage(from, to) {
  if (from === to) return;
  const [page] = state.outputPages.splice(from, 1);
  state.outputPages.splice(to, 0, page);
  cancelReplace();
  renderSequence();
}

function cancelReplace() {
  const wasReplacing = state.replaceIndex !== null;
  state.replaceIndex = null;
  replaceNotice.hidden = true;
  if (wasReplacing) renderSourceLibrary();
}

$("#clear-pages").addEventListener("click", () => {
  state.outputPages = [];
  cancelReplace();
  renderSequence();
  updateSubmitState();
});
$("#reverse-pages").addEventListener("click", () => {
  state.outputPages.reverse();
  cancelReplace();
  renderSequence();
});
$("#rotate-all").addEventListener("click", () => {
  state.outputPages.forEach((page) => { page.rotation = ((page.rotation || 0) + 90) % 360; });
  renderSequence();
});
$("#cancel-replace").addEventListener("click", () => {
  cancelReplace();
  renderSequence();
});

/* ───────────── Stamp ───────────── */
function syncStampCards() {
  $("#numbers-card").classList.toggle("off", !$("#stamp-numbers").checked);
  $("#watermark-card").classList.toggle("off", !$("#stamp-watermark").checked);
  $("#opacity-out").textContent = `${$("#watermark-opacity").value}%`;
  $("#wm-size-out").textContent = $("#watermark-size").value;
  $("#angle-out").textContent = `${$("#watermark-angle").value}°`;
  updateSubmitState();
}
["#stamp-numbers", "#stamp-watermark", "#watermark-opacity", "#watermark-size", "#watermark-angle", "#watermark-text"].forEach((selector) => {
  $(selector).addEventListener("input", syncStampCards);
});
$("#watermark-text").addEventListener("input", () => {
  if ($("#watermark-text").value.trim()) $("#stamp-watermark").checked = true;
  syncStampCards();
});

function stampReady() {
  const numbers = $("#stamp-numbers").checked;
  const watermark = $("#stamp-watermark").checked && $("#watermark-text").value.trim();
  return Boolean(numbers || watermark);
}

/* ───────────── Metadata ───────────── */
const metaFields = ["title", "author", "subject", "keywords", "creator"];

function fillMetadataForm() {
  const entry = state.files[0];
  const info = entry ? state.metadata.get(entry.id)?.info : null;
  metaFields.forEach((field) => { $(`#meta-${field}`).value = info?.[field] || ""; });
  const infoLine = $("#meta-info");
  if (!info) {
    infoLine.dataset.i18n = "meta.waiting";
    infoLine.textContent = t("meta.waiting");
    return;
  }
  delete infoLine.dataset.i18n;
  const date = (value) => (value ? new Date(value).toLocaleString(I18N.lang) : t("meta.unknown"));
  infoLine.textContent = t("meta.info", {
    producer: info.producer || t("meta.unknown"),
    created: date(info.created),
    modified: date(info.modified),
  });
}

/* ───────────── Protect / unlock ───────────── */
const passwordInputs = ["protect-user", "protect-confirm", "protect-owner", "unlock-password"];

function protectReady() {
  const password = $("#protect-user").value;
  return Boolean(password) && password === $("#protect-confirm").value;
}

function updateProtectStatus() {
  const password = $("#protect-user").value;
  const confirm = $("#protect-confirm").value;
  const status = $("#protect-status");
  const key = !password ? "protect.statusEmpty" : password !== confirm ? "protect.statusMismatch" : "protect.statusOk";
  status.dataset.i18n = key;
  status.textContent = t(key);
  updateSubmitState();
}

function setPasswordToggle(button, visible) {
  const key = visible ? "pw.hide" : "pw.show";
  button.setAttribute("aria-pressed", String(visible));
  button.dataset.i18nAria = key;
  button.dataset.i18nTitle = key;
  button.setAttribute("aria-label", t(key));
  button.title = t(key);
}

// Passwords live only in these inputs; wipe them as soon as a request has been sent.
function clearPasswords() {
  passwordInputs.forEach((id) => {
    const input = $(`#${id}`);
    input.value = "";
    input.type = "password";
  });
  document.querySelectorAll("[data-toggle-password]").forEach((button) => setPasswordToggle(button, false));
  updateProtectStatus();
}

document.querySelectorAll("[data-toggle-password]").forEach((button) => {
  button.addEventListener("click", () => {
    const input = $(`#${button.dataset.togglePassword}`);
    const visible = input.type === "password";
    input.type = visible ? "text" : "password";
    setPasswordToggle(button, visible);
  });
});
["protect-user", "protect-confirm"].forEach((id) => $(`#${id}`).addEventListener("input", updateProtectStatus));
updateProtectStatus();

/* ───────────── OCR ───────────── */
const OCR_INSTALL = {
  win: "winget install UB-Mannheim.TesseractOCR",
  mac: "brew install tesseract tesseract-lang",
  linux: "sudo apt install tesseract-ocr tesseract-ocr-tur",
};

async function loadOcrStatus(refresh = false) {
  if (ocrInfo && !refresh) return renderOcrStatus();
  $("#ocr-status").hidden = false;
  $("#ocr-status p").textContent = t("ocr.checking");
  try {
    ocrInfo = await (await api(`/api/ocr/status${refresh ? "?refresh=true" : ""}`)).json();
  } catch {
    ocrInfo = { available: false, languages: [] };
  }
  renderOcrStatus();
}

function renderOcrStatus() {
  if (!ocrInfo) return;
  const available = ocrInfo.available;
  $("#ocr-status").hidden = !available;
  $("#ocr-status p").textContent = available ? t("ocr.ready", { version: ocrInfo.version }) : "";
  $("#ocr-missing").hidden = available;
  $("#ocr-options").hidden = !available;
  const platform = isMac ? "mac" : /Win/.test(navigator.platform || navigator.userAgent) ? "win" : "linux";
  $("#ocr-install").textContent = OCR_INSTALL[platform];
  const codes = new Set(ocrInfo.languages.map((language) => language.code));
  state.ocrLanguages = new Set([...state.ocrLanguages].filter((code) => codes.has(code)));
  if (!state.ocrLanguages.size && codes.size) state.ocrLanguages.add(codes.has("eng") ? "eng" : [...codes][0]);
  const container = $("#ocr-languages");
  container.replaceChildren();
  ocrInfo.languages.forEach(({ code, name }) => {
    const chip = el("button", "chip");
    chip.type = "button";
    chip.textContent = name;
    chip.title = code;
    const active = state.ocrLanguages.has(code);
    chip.classList.toggle("active", active);
    chip.setAttribute("aria-pressed", String(active));
    chip.addEventListener("click", () => {
      if (state.ocrLanguages.has(code)) state.ocrLanguages.delete(code);
      else if (state.ocrLanguages.size < 4) state.ocrLanguages.add(code);
      renderOcrStatus();
    });
    container.append(chip);
  });
  updateSubmitState();
}
$("#ocr-recheck").addEventListener("click", () => loadOcrStatus(true));

/* ───────────── Summary & submit ───────────── */
function updateSummary() {
  if (!state.files.length) {
    selectionSummary.textContent = t("summary.empty");
    return;
  }
  const totalSize = state.files.reduce((sum, entry) => sum + entry.file.size, 0);
  const pages = state.files.reduce((sum, entry) => sum + (state.metadata.get(entry.id)?.pages || 0), 0);
  selectionSummary.textContent = t("summary.files", { count: state.files.length, size: formatBytes(totalSize) })
    + (pages ? t("summary.pages", { pages }) : "");
}

function updateSubmitState() {
  const cfg = config();
  const allReady = state.files.every((entry) => state.metadata.get(entry.id)?.status === "ready");
  let enabled = !busy && state.files.length >= (cfg.minFiles || 1) && allReady;
  if (enabled && currentTool === "split") {
    try { getSplitGroups(); } catch { enabled = false; }
  }
  if (enabled && currentTool === "organize") enabled = state.outputPages.length > 0;
  if (enabled && currentTool === "stamp") enabled = stampReady();
  if (enabled && currentTool === "protect") enabled = protectReady();
  if (enabled && currentTool === "ocr") enabled = Boolean(ocrInfo?.available && state.ocrLanguages.size);
  submit.disabled = !enabled;
}

function buildRequest() {
  const data = new FormData();
  const s = state.settings;
  if (configs[currentTool].multiple) state.files.forEach((entry) => data.append("files", entry.file));
  else data.append("file", state.files[0].file);

  switch (currentTool) {
    case "split":
      data.append("groups", getSplitGroups(true));
      break;
    case "organize": {
      const composition = state.outputPages.map((page) => {
        const index = state.files.findIndex((entry) => entry.id === page.fileId);
        if (index < 0) throw new Error(t("organize.missing"));
        return `${index + 1}:${page.page}${page.rotation ? `@${page.rotation}` : ""}`;
      });
      data.append("pages", composition.join("; "));
      break;
    }
    case "word":
      data.append("mode", s.conversionMode);
      break;
    case "compress":
      data.append("level", s.compressionLevel);
      break;
    case "stamp": {
      if (!stampReady()) throw new Error(t("stamp.errNothing"));
      data.append("page_numbers", String($("#stamp-numbers").checked));
      data.append("position", $("#stamp-position").value);
      data.append("number_format", $("#stamp-format").value);
      data.append("start_number", $("#stamp-start").value || "1");
      data.append("font_size", $("#stamp-size").value || "11");
      data.append("skip_first", String($("#stamp-skip-first").checked));
      data.append("watermark", $("#stamp-watermark").checked ? $("#watermark-text").value : "");
      data.append("watermark_color", $("#watermark-color").value);
      data.append("watermark_opacity", String(Number($("#watermark-opacity").value) / 100));
      data.append("watermark_size", $("#watermark-size").value);
      data.append("watermark_angle", $("#watermark-angle").value);
      data.append("pages", $("#stamp-pages").value.trim() || "all");
      break;
    }
    case "protect":
      if (!protectReady()) throw new Error(t("protect.errPassword"));
      data.append("user_password", $("#protect-user").value);
      data.append("owner_password", $("#protect-owner").value);
      data.append("allow_print", String($("#protect-print").checked));
      data.append("allow_copy", String($("#protect-copy").checked));
      data.append("allow_modify", String($("#protect-modify").checked));
      break;
    case "unlock":
      data.append("password", $("#unlock-password").value);
      break;
    case "metadata":
      metaFields.forEach((field) => data.append(field, $(`#meta-${field}`).value));
      break;
    case "extract":
      data.append("mode", s.extractMode);
      data.append("layout", String(s.extractMode === "text" && $("#extract-layout").checked));
      data.append("pages", $("#extract-pages").value.trim() || "all");
      break;
    case "images":
      data.append("format", s.imageFormat);
      data.append("dpi", s.imageDpi);
      data.append("pages", $("#image-pages").value.trim() || "all");
      break;
    case "fromimages":
      data.append("page_size", s.pageSize);
      data.append("orientation", s.orientation);
      data.append("margin", s.margin);
      break;
    case "ocr":
      if (!state.ocrLanguages.size) throw new Error(t("ocr.errLanguage"));
      data.append("languages", [...state.ocrLanguages].join("+"));
      data.append("mode", s.ocrMode);
      break;
    default:
      break;
  }
  return data;
}

function filenameFrom(response) {
  const disposition = response.headers.get("content-disposition") || "";
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if (encoded) {
    try { return decodeURIComponent(encoded); } catch { /* fall through */ }
  }
  return disposition.match(/filename="?([^";]+)"?/)?.[1] || "sonuc";
}

function setBusy(value) {
  busy = value;
  form.classList.toggle("busy", value);
  form.setAttribute("aria-busy", String(value));
  buttonLabel.textContent = value ? t("action.busy") : t(`${currentTool}.button`);
  toolButtons.forEach((button) => { button.disabled = value && !button.classList.contains("active"); });
  updateSubmitState();
}

function repairDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-repair") || ""); } catch { /* no report */ }
  if (!report) return "";
  if (!report.recovered) return t("repair.healthy", { pages: report.pages });
  return t("repair.fixed", { pages: report.pages, count: report.warning_count });
}

function resultDetail(response) {
  if (currentTool === "compress") {
    const saved = Number(response.headers.get("x-saved-percent") || 0);
    const before = Number(response.headers.get("x-original-size") || 0);
    const after = Number(response.headers.get("x-output-size") || 0);
    return saved > 0
      ? t("compress.saved", { percent: saved, before: formatBytes(before), after: formatBytes(after) })
      : t("compress.already");
  }
  if (currentTool === "repair") return repairDetail(response);
  if (currentTool === "ocr") {
    const recognised = Number(response.headers.get("x-pages-recognised") || 0);
    const skipped = Number(response.headers.get("x-pages-skipped") || 0);
    return recognised ? t("ocr.result", { recognised, skipped }) : t("ocr.nothing");
  }
  return "";
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled || busy) return;
  let data;
  try {
    data = buildRequest();
  } catch (error) {
    showRawMessage(error.message);
    return;
  }
  hideMessage();
  hideResult();
  setBusy(true);
  try {
    const response = await api(config().endpoint, { method: "POST", body: data });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    }
    clearPasswords();
    const filename = filenameFrom(response);
    const resultId = response.headers.get("x-result-id");
    const detail = resultDetail(response);
    if (desktopApi() && resultId) {
      // The desktop shell keeps its own copy: drop the body instead of loading it (GBs).
      if (response.body) await response.body.cancel();
      else await response.arrayBuffer();
      showResult({ filename, detail, resultId });
      await saveDesktopResult(resultId, filename, detail);
    } else {
      downloadBlob(await response.blob(), filename);
      showResult({ filename, detail: [detail, t("result.downloading")].filter(Boolean).join(" · ") });
    }
  } catch (error) {
    showRawMessage(error.message);
  } finally {
    setBusy(false);
  }
});

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = el("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}

async function saveDesktopResult(resultId, filename, detail) {
  const desktop = desktopApi();
  if (!desktop) return;
  const outcome = await desktop.save_result(resultId);
  if (outcome?.saved) {
    lastSaved = outcome.path;
    showResult({ filename: outcome.name, detail: [detail, outcome.path].filter(Boolean).join(" · "), saved: true });
  } else if (outcome?.error) {
    showRawMessage(outcome.error);
    showResult({ filename, detail: t("result.notSaved"), resultId });
  } else {
    showResult({ filename, detail: t("result.cancelled"), resultId });
  }
}

/* ───────────── Result & messages ───────────── */
function showResult(result) {
  lastResult = result;
  const { filename, detail = "", resultId = null, saved = false } = result;
  $("#result-title").textContent = t(saved ? "result.saved" : "result.ready", { name: filename });
  $("#result-detail").textContent = detail;
  $("#result-detail").title = detail;
  const save = $("#result-save");
  save.hidden = !resultId;
  save.onclick = resultId ? () => saveDesktopResult(resultId, filename, "") : null;
  $("#result-reveal").hidden = !saved;
  $("#result-open").hidden = !saved;
  resultBox.hidden = false;
  resultBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

$("#result-reveal").addEventListener("click", () => lastSaved && desktopApi()?.reveal(lastSaved));
$("#result-open").addEventListener("click", () => lastSaved && desktopApi()?.open(lastSaved));

function hideResult() {
  resultBox.hidden = true;
  lastResult = null;
}

// Messages from i18n keys are re-translated when the language changes.
function showMessage(key, params = {}) {
  messageKey = { key, params };
  message.textContent = t(key, params);
  message.classList.remove("success");
  message.hidden = false;
}

function showRawMessage(text) {
  messageKey = null;
  message.textContent = text;
  message.classList.remove("success");
  message.hidden = false;
}

function hideMessage() {
  messageKey = null;
  message.hidden = true;
  message.classList.remove("success");
}

/* ───────────── Theme & language ───────────── */
function applyTheme(choice) {
  if (choice === "light" || choice === "dark") document.documentElement.dataset.theme = choice;
  else delete document.documentElement.dataset.theme;
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    button.setAttribute("aria-checked", String(button.dataset.themeChoice === (choice || "system")));
  });
}
document.querySelectorAll("[data-theme-choice]").forEach((button) => {
  button.addEventListener("click", () => {
    const choice = button.dataset.themeChoice;
    try {
      if (choice === "system") localStorage.removeItem("pav-theme");
      else localStorage.setItem("pav-theme", choice);
    } catch { /* storage unavailable */ }
    applyTheme(choice);
  });
});
try { applyTheme(localStorage.getItem("pav-theme") || "system"); } catch { applyTheme("system"); }

function applyLanguage() {
  I18N.apply();
  document.querySelectorAll("[data-lang-choice]").forEach((button) => {
    button.setAttribute("aria-checked", String(button.dataset.langChoice === I18N.lang));
  });
  applyToolText();
  if (appVersion) $("#app-version").textContent = t("app.version", { version: appVersion });
  if (updateInfo?.update_available) $("#update-text").textContent = t("updates.available", { version: updateInfo.latest });
  if (messageKey) showMessage(messageKey.key, messageKey.params);
  if (lastResult) showResult(lastResult);
  if (aboutDialog.open) {
    $("#about-version").textContent = appVersion ? t("about.version", { version: appVersion }) : "";
    renderLicenses();
  }
  if (settingsDialog.open) renderUpdateStatus();
  if (currentTool === "metadata") fillMetadataForm();
  renderOcrStatus();
  renderAll();
}
document.querySelectorAll("[data-lang-choice]").forEach((button) => {
  button.addEventListener("click", () => {
    I18N.set(button.dataset.langChoice);
    applyLanguage();
  });
});

/* ───────────── Updates ───────────── */
let appVersion = null;
let updateInfo = null;
const updateToggle = $("#update-toggle");
try { updateToggle.checked = localStorage.getItem("pav-updates") !== "off"; } catch { /* default on */ }
updateToggle.addEventListener("change", () => {
  try { localStorage.setItem("pav-updates", updateToggle.checked ? "on" : "off"); } catch { /* ignore */ }
  if (updateToggle.checked) checkForUpdates();
  else $("#update-banner").hidden = true;
});

async function checkForUpdates(force = false) {
  try {
    updateInfo = await (await api(`/api/update-check${force ? "?force=true" : ""}`)).json();
  } catch {
    updateInfo = { update_available: false, error: "network" };
    return updateInfo;
  }
  if (!updateInfo.update_available) return updateInfo;
  const banner = $("#update-banner");
  banner.href = updateInfo.url;
  $("#update-text").textContent = t("updates.available", { version: updateInfo.latest });
  banner.hidden = false;
  return updateInfo;
}

/* ───────────── Settings ───────────── */
const settingsDialog = $("#settings");
let updateStatus = null; // { key, params } of the last manual check, re-translated on language change

function renderUpdateStatus() {
  const node = $("#update-status");
  node.textContent = updateStatus ? t(updateStatus.key, updateStatus.params) : t("updates.manualHelp");
  node.classList.toggle("ok", updateStatus?.key === "updates.upToDate");
  node.classList.toggle("warn", updateStatus?.key === "updates.failed");
}

$("#update-check-now").addEventListener("click", async () => {
  const button = $("#update-check-now");
  button.disabled = true;
  updateStatus = { key: "updates.checking" };
  renderUpdateStatus();
  const info = await checkForUpdates(true);
  if (info.error) updateStatus = { key: "updates.failed" };
  else if (info.update_available) updateStatus = { key: "updates.available", params: { version: info.latest } };
  else updateStatus = { key: "updates.upToDate", params: { version: appVersion || "" } };
  renderUpdateStatus();
  button.disabled = false;
});

function openSettings() {
  if (aboutDialog.open) aboutDialog.close();
  renderUpdateStatus();
  settingsDialog.showModal();
}
$("#settings-open").addEventListener("click", openSettings);
$("#settings-close").addEventListener("click", () => settingsDialog.close());
settingsDialog.addEventListener("click", (event) => {
  if (event.target === settingsDialog) settingsDialog.close(); // click on the backdrop
});

/* ───────────── About & licenses ───────────── */
const aboutDialog = $("#about");
let licenseData = null;

async function openAbout() {
  $("#about-version").textContent = appVersion ? t("about.version", { version: appVersion }) : "";
  aboutDialog.showModal();
  if (!licenseData) {
    try {
      licenseData = await (await api("/api/licenses")).json();
    } catch {
      $("#licenses-text").replaceChildren(el("span", "muted", t("error.generic")));
      return;
    }
    $("#app-license").textContent = licenseData.app_license || "MIT License";
  }
  renderLicenses();
}

// One flowing sentence: "… built on Python (PSF-2.0), FastAPI (MIT), … and Uvicorn (BSD-3-Clause)."
function renderLicenses() {
  if (!licenseData) return;
  const text = $("#licenses-text");
  const components = licenseData.components;
  text.replaceChildren(document.createTextNode(t("about.builtWith", { count: components.length }) + " "));
  components.forEach((component, index) => {
    if (index > 0) {
      const last = index === components.length - 1;
      text.append(document.createTextNode(last ? ` ${t("about.and")} ` : ", "));
    }
    const version = component.version ? ` ${component.version}` : "";
    text.append(
      externalLink("license-name", component.name, component.url, t("about.homepage")),
      document.createTextNode(`${version} (`),
      externalLink("license-id", component.license, licenseUrl(component), t("about.licenseLink")),
      document.createTextNode(")"),
    );
  });
  text.append(document.createTextNode("."));
}

// Only http(s) links are rendered as links; anything else stays plain text.
function externalLink(className, text, url, title) {
  if (!/^https?:\/\//i.test(url || "")) return el("span", className, text);
  const link = el("a", className, text);
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener";
  link.title = `${title}: ${url}`;
  return link;
}

function licenseUrl(component) {
  const ids = component.spdx || [];
  if (ids.length === 1) return `https://spdx.org/licenses/${encodeURIComponent(ids[0])}.html`;
  if (/^[A-Za-z0-9.+-]+$/.test(component.license || "") && component.license !== "UNKNOWN") {
    return `https://spdx.org/licenses/${encodeURIComponent(component.license)}.html`;
  }
  return component.url || "";
}

$("#about-open").addEventListener("click", openAbout);
$("#about-close").addEventListener("click", () => aboutDialog.close());
aboutDialog.addEventListener("click", (event) => {
  if (event.target === aboutDialog) aboutDialog.close(); // click on the backdrop
});

/* ───────────── External links ───────────── */
// In the desktop window, open web links (donations, releases) in the system browser.
document.addEventListener("click", (event) => {
  const link = event.target.closest?.('a[target="_blank"]');
  const desktop = desktopApi();
  if (!link || !desktop?.open_external) return;
  event.preventDefault();
  desktop.open_external(link.href);
});

/* ───────────── Keyboard shortcuts ───────────── */
document.querySelectorAll(".mod-key").forEach((node) => { node.textContent = isMac ? "⌘" : "Ctrl"; });

document.addEventListener("keydown", (event) => {
  const mod = isMac ? event.metaKey : event.ctrlKey;
  if (mod && event.key === ",") {
    event.preventDefault();
    if (settingsDialog.open) settingsDialog.close();
    else openSettings();
  } else if (mod && event.key.toLowerCase() === "o") {
    event.preventDefault();
    if (!busy) fileInput.click();
  } else if (mod && event.key === "Enter") {
    event.preventDefault();
    form.requestSubmit();
  } else if (mod && /^[1-9]$/.test(event.key)) {
    event.preventDefault();
    selectTool(toolOrder[Number(event.key) - 1]);
  } else if (event.key === "Escape" && state.replaceIndex !== null) {
    cancelReplace();
    renderSequence();
  }
});

/* ───────────── Boot ───────────── */
// PDFs passed on the command line / "Open with…" are loaded automatically.
async function loadStartupFiles() {
  try {
    const list = await (await api("/api/startup-files")).json();
    if (!list.length) return;
    const files = await Promise.all(list.map(async ({ index, name }) => {
      const blob = await (await api(`/api/startup-files/${index}`)).blob();
      return new File([blob], name, { type: "application/pdf", lastModified: Date.now() });
    }));
    if (files.length === 1) selectTool("organize");
    addFiles(files);
  } catch { /* nothing to preload */ }
}

syncSettings();
syncStampCards();
selectTool("merge");
applyLanguage();
api("/api/health")
  .then((response) => response.json())
  .then((body) => {
    appVersion = body.version;
    $("#app-version").textContent = t("app.version", { version: appVersion });
  })
  .catch(() => {});
if (updateToggle.checked) checkForUpdates();
loadStartupFiles();
