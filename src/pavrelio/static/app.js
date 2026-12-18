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
  // Office -> PDF needs an installed LibreOffice; appended last so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  office: { group: "nav.convert", endpoint: "/api/convert/office", kind: "office", multiple: true, maxFiles: 30, queue: "office" },
  protect: { group: "nav.security", endpoint: "/api/protect", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  unlock: { group: "nav.security", endpoint: "/api/unlock", kind: "pdf", multiple: false, queue: "single", drop: "single", offline: true },
  // Crop is the newest tool: appended last so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  crop: { group: "nav.edit", endpoint: "/api/crop", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // Redaction is newer still: appended last, in the protection group, so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  redact: { group: "nav.security", endpoint: "/api/redact", kind: "pdf", multiple: false, queue: "single" },
  // Batch is the newest tool and starts the "Otomasyon" group; the file kind follows the chosen operation.
  batch: { group: "nav.automation", endpoint: "/api/batch", kind: "pdf", multiple: true, maxFiles: 200, queue: "batch", drop: "batch", offline: true },
  // Clean up scan is appended last (sidebar: edit group) so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  scan: { group: "nav.edit", endpoint: "/api/scan/clean", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // Signatures (sign.js) live in the protection group; appended so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  sign: { group: "nav.security", endpoint: "/api/sign/visual", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  digisign: { group: "nav.security", endpoint: "/api/sign/digital", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  verify: { group: "nav.security", endpoint: "/api/verify", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // PDF/A (packs.js) needs an installed Ghostscript; appended so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  pdfa: { group: "nav.convert", endpoint: "/api/pdfa", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // Fill form + flatten (forms.js), PDF -> PowerPoint and Compare PDFs (compare.js): appended last so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  forms: { group: "nav.edit", endpoint: "/api/forms/fill", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  powerpoint: { group: "nav.convert", endpoint: "/api/convert/powerpoint", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  compare: { group: "nav.convert", endpoint: "/api/compare", kind: "pdf", multiple: true, minFiles: 2, maxFiles: 2, queue: "compare" },
  // Annotate and Create form (editor.js, annotate.js, formcreate.js): appended so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  annotate: { group: "nav.edit", endpoint: "/api/annotate", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  formcreate: { group: "nav.edit", endpoint: "/api/forms/create", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // Bookmarks (bookmarks.js) and attachments (attachments.js): appended last, in the edit group.
  bookmarks: { group: "nav.edit", endpoint: "/api/bookmarks/save", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  attachments: { group: "nav.edit", endpoint: "/api/attachments/save", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // Edit content (contentedit.js): appended last, in the edit group.
  contentedit: { group: "nav.edit", endpoint: "/api/edit/apply", kind: "pdf", multiple: false, queue: "single", drop: "single" },
  // HTML -> PDF (htmlpdf.js) needs an installed Chromium-based browser; appended so the Ctrl/Cmd+1-9 shortcuts stay unchanged.
  htmlpdf: { group: "nav.convert", endpoint: "/api/convert/html", kind: "html", multiple: true, maxFiles: 30, queue: "htmlpdf" },
};
// Tools implemented in their own files register hooks here (sign.js):
// { select(previous), render(), ready(), build(formData), submit(), detail(response), language(), settings(), clearSecrets() }
const toolExtensions = {};
const toolOrder = Object.keys(configs);

const sourceColors = ["#1a7f70", "#3b82f6", "#16a34a", "#a855f7", "#f59e0b", "#ec4899", "#0ea5e9", "#84cc16", "#6366f1", "#14b8a6"];
const IMAGE_EXTENSIONS = /\.(jpe?g|png|webp|gif|bmp|tiff?)$/i;
const OFFICE_EXTENSIONS = /\.(docx?|odt|rtf|xlsx?|ods|csv|pptx?|odp)$/i;
const OFFICE_MACRO_EXTENSIONS = /\.(docm|dotm|xlsm|xltm|xlam|pptm|potm|ppsm)$/i;
const OFFICE_ACCEPT = ".doc,.docx,.odt,.rtf,.xls,.xlsx,.ods,.csv,.ppt,.pptx,.odp";
const HTML_EXTENSIONS = /\.(html?|zip)$/i;
const HTML_ACCEPT = ".html,.htm,.zip";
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
let nextStepFile = null; // a small PDF result, kept for "continue with the result"
let ocrInfo = null;
let officeInfo = null; // { available, version, path, source, configured_path? } from the server
let messageKey = null;
// Batch processing state and elements; declared early because updateSubmitState (which redraws the batch panel) can run during start-up.
const batchState = {
  op: "compress",
  jobId: null, // the job shown in the progress panel
  status: null, // last answer of GET /api/batch/{id}, or { state: "lost" }
  starting: false, // files are being uploaded
  cancelling: false,
  timer: null,
  polling: false,
  unseenDone: false, // a job ended while another tool was open
};
const BATCH_FINAL = new Set(["done", "cancelled", "failed", "lost"]);
// Workflow (#38, workflow.js): batch steps chained per file. With steps, Start runs them instead of the picked operation.
const workflowState = { steps: [] }; // [{ operation, options }]
const batchOpSelect = $("#batch-op");
const batchPanel = $("#batch-progress");
const batchBadge = $("#batch-badge");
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
    cropMode: "margins",
    redactMode: "search",
    redactFill: "black",
  },
  compressCustom: false, // true once an advanced compression field was edited (preset label "Özel")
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
  const decimal = (1.5).toLocaleString(I18N.locale()).charAt(1) === "," ? "," : ".";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${Math.ceil(bytes / 1024)} KB`;
  return `${(bytes / 1048576).toFixed(1).replace(".", decimal)} MB`;
}

function fileKey(file) {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

function config() {
  return toolConfig(currentTool);
}

function isImageFile(file) {
  return file.type.startsWith("image/") || IMAGE_EXTENSIONS.test(file.name);
}

function isOfficeFile(file) {
  return OFFICE_EXTENSIONS.test(file.name);
}

function isHtmlFile(file) {
  return HTML_EXTENSIONS.test(file.name);
}

function fileFilter(kind) {
  return kind === "image" ? isImageFile : kind === "office" ? isOfficeFile : kind === "html" ? isHtmlFile : isPdfFile;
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
  $("#panel-title").textContent = t(`tool.${tool}`);
  $("#panel-description").textContent = t(`${tool}.description`);
  $("#queue-title").textContent = t(`${queueKey}.queue`);
  $("#queue-help").textContent = t(`${queueKey}.queueHelp`);
  $("#drop-title").textContent = t(`${dropKey}.drop`);
  if (!busy) buttonLabel.textContent = t(`${tool}.button`);
  updateCrumbs();
  renderNav();
}

/* ───────────── Views: home, recent operations, a tool ───────────── */
let view = "tool";
const VIEWS = { home: "#home", recent: "#recent" };

function setView(name) {
  if (busy && name !== "tool") return;
  view = name;
  Object.entries(VIEWS).forEach(([key, selector]) => { $(selector).hidden = key !== name; });
  form.hidden = name !== "tool";
  if (name === "home") renderHome();
  if (name === "recent") renderRecent();
  renderNav();
  updateCrumbs();
}

const showHome = () => setView("home");
const showRecent = () => setView("recent");

/* ───────────── Title bar: location, search ───────────── */
function updateCrumbs() {
  const tool = view === "tool";
  $("#crumb-group").textContent = tool ? t(config().group) : "";
  $("#crumb-tool").textContent = tool ? t(`tool.${currentTool}`) : t(view === "home" ? "home.title" : "home.recent");
  $(".crumb-sep").style.display = tool ? "" : "none";
  document.title = tool ? `${t(`tool.${currentTool}`)} · Pavrelio` : "Pavrelio";
}

const searchDialog = $("#search-dialog");
const searchInput = $("#search-input");
const searchResults = $("#search-results");
let searchIndex = 0;

function normalizeSearch(text) {
  return text.toLocaleLowerCase(document.documentElement.lang || undefined).normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ı/g, "i");
}

function currentTheme() {
  return document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
}

// Commands next to the tools in the search: everything the sidebar and its footer offer.
function searchCommands() {
  return [
    { id: "home", icon: "home", label: t("home.title"), run: showHome },
    { id: "recent", icon: "clock", label: t("home.recent"), run: showRecent },
    { id: "settings", icon: "sliders", label: t("command.settings"), run: () => openSettings() },
    { id: "about", icon: "info", label: t("command.about"), run: () => openAbout() },
    {
      id: "theme", icon: "cat-convert", label: t("command.theme"), run: () => {
        const next = currentTheme() === "dark" ? "light" : "dark";
        try { localStorage.setItem("pav-theme", next); } catch { /* storage unavailable */ }
        applyTheme(next);
      },
    },
    { id: "rail", icon: "rail", label: t("command.rail"), run: () => setRail(!document.documentElement.classList.contains("rail")) },
  ];
}

function searchMatches() {
  const query = normalizeSearch(searchInput.value.trim());
  const tools = toolButtons
    .filter((button) => !button.hidden)
    .map((button) => ({
      id: button.dataset.tool,
      icon: toolIconName(button.dataset.tool),
      label: button.querySelector("span").textContent,
      group: t(toolConfig(button.dataset.tool).group),
      run: () => { selectTool(button.dataset.tool); button.focus(); },
    }));
  const commands = searchCommands().map((command) => ({ ...command, group: t("command.group") }));
  return [...tools, ...commands].filter(({ label, group }) => !query || normalizeSearch(`${label} ${group}`).includes(query));
}

function renderSearch() {
  const matches = searchMatches();
  searchIndex = Math.min(searchIndex, Math.max(0, matches.length - 1));
  searchResults.replaceChildren();
  if (!matches.length) {
    searchResults.append(el("li", "search-empty", t("search.empty")));
    searchInput.removeAttribute("aria-activedescendant");
    return;
  }
  matches.forEach((match, index) => {
    const item = el("li", "search-item");
    item.id = `search-${match.id}`;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", String(index === searchIndex));
    item.append(icon(match.icon), el("span", "search-label", match.label), el("small", "search-group", match.group));
    item.addEventListener("mousedown", (event) => event.preventDefault());
    item.addEventListener("click", () => chooseSearch(match));
    searchResults.append(item);
  });
  searchInput.setAttribute("aria-activedescendant", `search-${matches[searchIndex].id}`);
  searchResults.children[searchIndex]?.scrollIntoView({ block: "nearest" });
}

function openSearch() {
  if (busy || searchDialog.open) return;
  searchInput.value = "";
  searchIndex = 0;
  renderSearch();
  searchDialog.showModal();
  searchInput.focus();
}

function chooseSearch(match) {
  searchDialog.close();
  match.run();
}

$("#search-open").addEventListener("click", openSearch);
searchInput.addEventListener("input", () => { searchIndex = 0; renderSearch(); });
searchInput.addEventListener("keydown", (event) => {
  const matches = searchMatches();
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    if (!matches.length) return;
    searchIndex = (searchIndex + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length;
    renderSearch();
  } else if (event.key === "Enter") {
    event.preventDefault();
    if (matches[searchIndex]) chooseSearch(matches[searchIndex]);
  }
});
searchDialog.addEventListener("click", (event) => { if (event.target === searchDialog) searchDialog.close(); });

/* ───────────── Sidebar: categories ───────────── */
// The sidebar lists the open category's tools (the first few, the rest behind "N more tools")
// and the other categories with their tool counts. Collapsed, it is a rail of category icons.
const GROUPS = ["nav.edit", "nav.convert", "nav.security", "nav.automation"];
const GROUP_ICONS = { "nav.edit": "cat-edit", "nav.convert": "cat-convert", "nav.security": "cat-security", "nav.automation": "cat-automation" };
const NAV_VISIBLE = 5;
const lastToolOf = {};
let navExpanded = false;

function toolIconName(tool) {
  return $(`#tool-${tool} use`).getAttribute("href").slice(3);
}

function toolIcon(tool) {
  return icon(toolIconName(tool));
}

function groupTools(group) {
  return toolButtons.filter((button) => !button.hidden && toolConfig(button.dataset.tool).group === group);
}

function openGroup(group) {
  const tools = groupTools(group).map((button) => button.dataset.tool);
  const tool = tools.includes(lastToolOf[group]) ? lastToolOf[group] : tools[0];
  if (tool) selectTool(tool);
}

function renderNav() {
  const group = view === "tool" ? config().group : null;
  const inGroup = group ? groupTools(group) : [];
  const shown = new Set(inGroup.filter((button, index) => navExpanded || index < NAV_VISIBLE || button.dataset.tool === currentTool));
  toolButtons.forEach((button) => {
    button.classList.toggle("nav-off", !shown.has(button));
    const active = view === "tool" && button.dataset.tool === currentTool;
    button.classList.toggle("active", active);
  });
  $("#nav-current-label").textContent = group ? t(group) : t("nav.all");
  const more = $("#nav-more");
  const rest = inGroup.length - shown.size;
  more.hidden = !group || inGroup.length <= NAV_VISIBLE;
  more.setAttribute("aria-expanded", String(navExpanded));
  $("#nav-more-label").textContent = navExpanded ? t("nav.less") : t("nav.more", { n: rest });
  $("#nav-other-label").hidden = !group;
  $("#nav-other-label").textContent = t("nav.others");
  $("#nav-cats").replaceChildren(...GROUPS.filter((name) => groupTools(name).length).map((name) => {
    const button = el("button", "nav-link nav-cat");
    button.type = "button";
    button.classList.toggle("is-current", name === group);
    button.title = t(name);
    button.setAttribute("aria-label", t(name));
    button.append(icon(GROUP_ICONS[name]), el("span", "nav-cat-name", t(name)), el("span", "nav-count", String(groupTools(name).length)));
    if (name === "nav.automation") button.append(batchBadge); // a job running in the background shows here
    button.addEventListener("click", () => openGroup(name));
    return button;
  }));
  $("#home-button").classList.toggle("active", view === "home");
  $("#recent-button").classList.toggle("active", view === "recent");
}

$("#nav-more").addEventListener("click", () => { navExpanded = !navExpanded; renderNav(); });
$("#home-button").addEventListener("click", showHome);
$("#recent-button").addEventListener("click", showRecent);

const railToggle = $("#rail-toggle");
function setRail(collapsed) {
  document.documentElement.classList.toggle("rail", collapsed);
  railToggle.setAttribute("aria-pressed", String(collapsed));
  const key = collapsed ? "nav.expand" : "nav.collapse";
  railToggle.title = t(key);
  railToggle.setAttribute("aria-label", t(key));
  try { localStorage.setItem("pavrelio.rail", collapsed ? "1" : "0"); } catch { /* private mode */ }
}
railToggle.addEventListener("click", () => setRail(!document.documentElement.classList.contains("rail")));

/* ───────────── Home & recent operations ───────────── */
const HOME_TOOLS = ["merge", "compress", "word", "ocr", "split", "organize", "sign", "protect"];
const RECENT_KEY = "pavrelio.recent";
const RECENT_MAX = 30;

function readRecent() {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]").filter((item) => configs[item.tool]); } catch { return []; }
}

function rememberRecent(tool, filename) {
  const items = [{ tool, filename, time: Date.now() }, ...readRecent()].slice(0, RECENT_MAX);
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(items)); } catch { /* private mode */ }
}

function timeAgo(time) {
  const minutes = Math.floor((Date.now() - time) / 60000);
  if (minutes < 1) return t("home.justNow");
  if (minutes < 60) return t("home.minutes", { n: minutes });
  if (minutes < 60 * 24) return t("home.hours", { n: Math.floor(minutes / 60) });
  return t("home.days", { n: Math.floor(minutes / (60 * 24)) });
}

function recentCard(item) {
  const row = el("button", "home-recent-item");
  row.type = "button";
  row.title = item.filename;
  row.append(icon("doc"));
  const copy = el("span", "home-tile-copy");
  copy.append(el("strong", "", item.filename), el("small", "", `${t(`tool.${item.tool}`)} · ${timeAgo(item.time)}`));
  row.append(copy);
  row.addEventListener("click", () => selectTool(item.tool));
  return row;
}

function renderHome() {
  const tiles = HOME_TOOLS.filter((tool) => configs[tool] && !$(`#tool-${tool}`)?.hidden).map((tool) => {
    const tile = el("button", "home-tile");
    tile.type = "button";
    const badge = el("span", "tile-icon");
    badge.append(toolIcon(tool));
    const copy = el("span", "home-tile-copy");
    copy.append(el("strong", "", t(`tool.${tool}`)), el("small", "", t(`home.desc.${tool}`)));
    tile.append(badge, copy);
    tile.addEventListener("click", () => selectTool(tool));
    return tile;
  });
  $("#home-tools").replaceChildren(...tiles);
  const recent = readRecent().slice(0, 3);
  $("#home-recent-section").hidden = !recent.length;
  $("#home-recent").replaceChildren(...recent.map(recentCard));
}

function renderRecent() {
  const items = readRecent();
  $("#recent-empty").hidden = items.length > 0;
  $("#recent-clear").hidden = !items.length;
  $("#recent-list").replaceChildren(...items.map(recentCard));
}

$("#recent-clear").addEventListener("click", () => {
  try { localStorage.removeItem(RECENT_KEY); } catch { /* private mode */ }
  renderRecent();
});
$("#home-all").addEventListener("click", openSearch);
$("#home-input").addEventListener("change", () => {
  const files = [...$("#home-input").files];
  $("#home-input").value = "";
  openWithFiles(files);
});

// Files that arrive with no tool chosen yet: one PDF opens page editing, several are merged.
function openWithFiles(files) {
  if (!files.length) return;
  if (files.every(isImageFile)) selectTool("fromimages");
  else if (files.every(isOfficeFile)) selectTool("office");
  else selectTool(files.filter(isPdfFile).length > 1 ? "merge" : "organize");
  addFiles(files);
}

// Arrow keys move through the tools the sidebar shows.
toolButtons.forEach((button) => {
  button.addEventListener("click", () => selectTool(button.dataset.tool));
  button.addEventListener("keydown", (event) => {
    const visible = toolButtons.filter((item) => !item.hidden && !item.classList.contains("nav-off"));
    const index = visible.indexOf(button);
    let target = null;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") target = (index + 1) % visible.length;
    if (event.key === "ArrowUp" || event.key === "ArrowLeft") target = (index - 1 + visible.length) % visible.length;
    if (event.key === "Home") target = 0;
    if (event.key === "End") target = visible.length - 1;
    if (target === null) return;
    event.preventDefault();
    visible[target].focus();
    selectTool(visible[target].dataset.tool);
  });
});

function selectTool(tool) {
  if (busy || !configs[tool]) return;
  const previous = currentTool;
  const reopened = view !== "tool";
  const cfg = toolConfig(tool);
  currentTool = tool;
  lastToolOf[cfg.group] = tool;
  if (toolConfig(previous).group !== cfg.group) navExpanded = false;
  toolButtons.forEach((button) => {
    const active = button.dataset.tool === tool;
    button.setAttribute("aria-selected", String(active));
    button.tabIndex = active ? 0 : -1;
  });
  if (reopened) setView("tool");
  form.setAttribute("aria-labelledby", `tool-${tool}`);
  fileInput.multiple = cfg.multiple;
  fileInput.accept = cfg.kind === "image" ? "image/*" : cfg.kind === "office" ? OFFICE_ACCEPT : cfg.kind === "html" ? HTML_ACCEPT : "application/pdf,.pdf";
  document.querySelectorAll("[data-tools]").forEach((section) => {
    section.hidden = !section.dataset.tools.split(" ").some((name) => visibleTools(tool).includes(name));
  });
  applyToolText();
  hideResult();
  hideMessage();

  // Keep compatible files when switching tools instead of throwing them away.
  if (previous !== tool && state.files.length) {
    // Locked PDFs cannot be previewed, so the unlock tool never registers its files.
    if (toolConfig(previous).kind !== cfg.kind || Boolean(toolConfig(previous).offline) !== Boolean(cfg.offline)) {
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
  if (tool === "office") loadOfficeStatus();
  if (tool === "scan") onScanSelected();
  if (tool === "batch") onBatchSelected();
  toolExtensions[tool]?.select?.(previous);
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
  if (view !== "tool") {
    openWithFiles(files);
    return;
  }
  // Dropping images, PDFs or Office documents on a tool for another kind switches to the matching tool.
  const kind = config().kind;
  if (currentTool === "batch") { /* dropped files stay in the batch tool */ } else if (files.length && kind !== "image" && files.every(isImageFile)) selectTool("fromimages");
  else if (files.length && kind !== "office" && files.every(isOfficeFile)) selectTool("office");
  else if (files.length && kind !== "pdf" && files.every(isPdfFile)) selectTool("merge");
  addFiles(files);
});

function addFiles(incoming) {
  const cfg = config();
  const accepted = incoming.filter(fileFilter(cfg.kind));
  if (!accepted.length) {
    if (cfg.kind === "office" && incoming.some((file) => OFFICE_MACRO_EXTENSIONS.test(file.name))) showMessage("files.officeMacro");
    else showMessage(cfg.kind === "image" ? "files.onlyImages" : cfg.kind === "office" ? "files.onlyOffice" : cfg.kind === "html" ? "files.onlyHtml" : "files.onlyPdf");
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
    } else if (cfg.offline || cfg.kind === "office" || cfg.kind === "html") {
      state.metadata.set(entry.id, { status: "ready" }); // no PDF preview for Office files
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

/* ───────────── Settings column & stage ───────────── */
// The tool screen has two parts: the settings column (what the tool is, the chosen file, the
// options, the result and the run button) and the stage (drop area, file queue, the tool's own
// visual editor, or a page preview with before/after once there is a result).
const stage = $("#content");
const viewer = {
  page: 1,
  zoom: 1,
  showAfter: true,
  result: null, // { docId, pages } of the last PDF result, registered for previews
  resultFor: null, // the file key the result was made from
};
const ZOOM_STEPS = [0.5, 0.67, 0.8, 1, 1.25, 1.5, 2];

function hasStageEditor() {
  return [...stage.querySelectorAll("section[data-tools]")].some((section) => !section.hidden);
}

function translated(key, fallback) {
  const text = t(key);
  return text === key ? t(fallback) : text;
}

function renderToolCard() {
  const cfg = config();
  $("#tool-card-icon").replaceChildren(toolIcon(currentTool));
  const steps = [
    t(cfg.multiple ? "steps.pickMany" : "steps.pickOne"),
    translated(`${currentTool}.step`, "steps.options"),
    t("steps.save"),
  ];
  const done = state.files.length ? 1 : 0;
  $("#tool-steps").replaceChildren(...steps.map((text, index) => {
    const item = el("li", index === done ? "current" : index < done ? "done" : "");
    item.append(el("span", "step-number", String(index + 1)), el("span", "", text));
    return item;
  }));
}

function singleFile() {
  return config().queue === "single" && state.files.length === 1 ? state.files[0] : null;
}

function previewDocument() {
  const entry = singleFile();
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId && meta.pages ? meta : null;
}

function renderStage() {
  const entry = singleFile();
  const editor = hasStageEditor();
  const source = previewDocument();
  const showViewer = Boolean(source) && !editor && currentTool !== "batch";

  // Settings column: the steps until a file is chosen, then the file itself.
  renderToolCard();
  $("#tool-steps").hidden = state.files.length > 0;
  const card = $("#file-card");
  card.hidden = !entry;
  if (entry) {
    const meta = state.metadata.get(entry.id);
    $("#file-card-name").textContent = entry.file.name;
    $("#file-card-name").title = entry.file.name;
    const detail = $("#file-card-meta");
    detail.classList.toggle("error", meta?.status === "error");
    $("#file-card-pages").textContent = meta?.pages ? `${t("file.pages", { n: meta.pages })} · ` : "";
    if (meta?.status === "error") detail.textContent = meta.error;
    else if (meta?.status === "ready") detail.textContent = formatBytes(entry.file.size);
    else detail.textContent = t("files.reading", { size: formatBytes(entry.file.size) });
  }

  // Stage: one file is shown in the settings column, so the queue is only for several.
  if (entry) queueSection.hidden = true;
  stage.classList.toggle("empty", state.files.length === 0);
  stage.classList.toggle("viewing", showViewer);
  // The queue has its own "add files" button; one file is changed from the settings column.
  $("#dropzone").hidden = (Boolean(entry) && (showViewer || editor)) || !queueSection.hidden;
  $("#viewer").hidden = !showViewer;
  if (showViewer) renderViewer(source);
  updateActionStatus();
}

function viewedDocument(source) {
  const after = viewer.result && viewer.showAfter && viewer.resultFor === fileKey(singleFile().file);
  return after ? viewer.result : source;
}

function renderViewer(source) {
  const comparable = Boolean(viewer.result) && viewer.resultFor === fileKey(singleFile().file);
  $("#viewer-compare").hidden = !comparable;
  $("#viewer-before").setAttribute("aria-pressed", String(comparable && !viewer.showAfter));
  $("#viewer-after").setAttribute("aria-pressed", String(comparable && viewer.showAfter));
  const doc = viewedDocument(source);
  viewer.page = Math.min(Math.max(1, viewer.page), doc.pages);
  $("#viewer-name").textContent = comparable ? "" : singleFile().file.name;
  $("#viewer-zoom").textContent = viewer.zoom.toLocaleString(document.documentElement.lang || undefined, { style: "percent" });
  $("#viewer-zoom-out").disabled = viewer.zoom <= ZOOM_STEPS[0];
  $("#viewer-zoom-in").disabled = viewer.zoom >= ZOOM_STEPS[ZOOM_STEPS.length - 1];

  const page = $("#viewer-page");
  const key = `${doc.docId}:${viewer.page}`;
  if (page.dataset.key !== key) {
    page.dataset.key = key;
    const image = new Image();
    image.alt = t("stage.page", { n: viewer.page });
    image.decoding = "async";
    image.draggable = false;
    image.src = `/api/documents/${encodeURIComponent(doc.docId)}/pages/${viewer.page}/thumbnail?width=640`;
    const sheet = el("div", "viewer-sheet");
    sheet.append(image);
    page.replaceChildren(sheet);
  }
  page.style.setProperty("--zoom", viewer.zoom);

  const strip = $("#viewer-thumbs");
  const stripKey = `${doc.docId}:${doc.pages}`;
  if (strip.dataset.key !== stripKey) {
    strip.dataset.key = stripKey;
    const count = Math.min(doc.pages, 60); // the strip is for orientation; long files scroll the page instead
    strip.replaceChildren(...Array.from({ length: count }, (_, index) => {
      const button = el("button", "viewer-thumb");
      button.type = "button";
      button.dataset.page = index + 1;
      button.setAttribute("aria-label", t("stage.page", { n: index + 1 }));
      const image = new Image();
      image.alt = "";
      image.loading = "lazy";
      image.decoding = "async";
      image.src = `/api/documents/${encodeURIComponent(doc.docId)}/pages/${index + 1}/thumbnail?width=208`;
      button.append(image);
      button.addEventListener("click", () => { viewer.page = index + 1; renderStage(); });
      return button;
    }));
  }
  strip.querySelectorAll(".viewer-thumb").forEach((button) => {
    const current = Number(button.dataset.page) === viewer.page;
    button.classList.toggle("current", current);
    if (current) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  $("#viewer-count").textContent = `${viewer.page} / ${doc.pages}`;
}

function zoomViewer(direction) {
  const index = ZOOM_STEPS.findIndex((step) => step >= viewer.zoom - 0.001);
  viewer.zoom = ZOOM_STEPS[Math.min(ZOOM_STEPS.length - 1, Math.max(0, index + direction))];
  renderStage();
}

$("#viewer-zoom-in").addEventListener("click", () => zoomViewer(1));
$("#viewer-zoom-out").addEventListener("click", () => zoomViewer(-1));
$("#viewer-before").addEventListener("click", () => { viewer.showAfter = false; renderStage(); });
$("#viewer-after").addEventListener("click", () => { viewer.showAfter = true; renderStage(); });
$("#file-card-change").addEventListener("click", () => { if (!busy) fileInput.click(); });
$("#file-card-remove").addEventListener("click", () => { const entry = singleFile(); if (entry && !busy) removeFile(entry.id); });
$("#viewer").addEventListener("keydown", (event) => {
  const doc = previewDocument() && viewedDocument(previewDocument());
  if (!doc) return;
  if (event.key === "ArrowRight" || event.key === "PageDown") viewer.page = Math.min(doc.pages, viewer.page + 1);
  else if (event.key === "ArrowLeft" || event.key === "PageUp") viewer.page = Math.max(1, viewer.page - 1);
  else return;
  event.preventDefault();
  renderStage();
});

// A PDF result is registered like an input file, so its pages can be shown next to the original.
async function previewResult(file) {
  const entry = singleFile();
  dropResultPreview();
  if (!entry || !previewDocument() || hasStageEditor()) return;
  const data = new FormData();
  data.append("file", file);
  viewer.pending = true;
  try {
    const response = await api("/api/documents", { method: "POST", body: data });
    if (!response.ok) return;
    const body = await response.json();
    if (singleFile() !== entry) {
      api(`/api/documents/${body.id}`, { method: "DELETE" }).catch(() => {});
      return;
    }
    viewer.result = { docId: body.id, pages: body.pages };
    viewer.resultFor = fileKey(entry.file);
    viewer.showAfter = true;
    renderStage();
  } catch { /* the preview is optional */ } finally {
    viewer.pending = false;
  }
}

function dropResultPreview() {
  if (viewer.result) api(`/api/documents/${viewer.result.docId}`, { method: "DELETE" }).catch(() => {});
  viewer.result = null;
  viewer.resultFor = null;
}

function updateActionStatus() {
  const status = $("#action-status");
  if (!state.files.length) status.textContent = t("status.pickFirst");
  else status.textContent = selectionSummary.textContent;
}

/* ───────────── Rendering ───────────── */
function renderAll() {
  form.classList.toggle("has-files", state.files.length > 0);
  renderFiles();
  renderSourceLibrary();
  renderSequence();
  updateSplitPreview();
  updateSummary();
  syncCompressPanel();
  renderCropPreview();
  renderScan();
  renderRedact();
  Object.values(toolExtensions).forEach((extension) => extension.render?.());
  renderStage();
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
    const preview = cfg.kind === "office" || cfg.kind === "html"
      ? el("span", "thumb ext", (entry.file.name.split(".").pop() || "").slice(0, 4).toUpperCase())
      : meta?.status === "ready" ? thumbnail(entry.id, 1, 44) : el("span", "thumb");
    if (meta?.status === "error") preview.classList.add("failed");

    const info = el("span", "file-info");
    const name = el("strong");
    if (cfg.multiple) name.append(el("span", "file-order", `${index + 1}.`));
    name.append(entry.file.name);
    name.title = entry.file.name;
    const detail = el("small");
    if (cfg.kind === "image" || cfg.kind === "office" || cfg.kind === "html") detail.textContent = formatBytes(entry.file.size);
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
  syncCompressPanel();
  syncCropPanel();
  syncRedactPanel();
  Object.values(toolExtensions).forEach((extension) => extension.sync?.());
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
      if (group.dataset.setting === "compressionLevel") {
        state.compressCustom = false;
        fillCompressFields();
      }
      syncSettings();
    });
  });
});

/* ───────────── Compress: advanced settings ───────────── */
// Picking a preset fills the advanced fields; editing any of them switches to "Özel" / "Custom".
const COMPRESS_PRESETS = {
  light: { quality: 84, dpi: "300" },
  balanced: { quality: 68, dpi: "200" },
  strong: { quality: 46, dpi: "150" },
};
const compressFields = ["#compress-quality", "#compress-dpi", "#compress-gray", "#compress-lossless", "#compress-strip-metadata", "#compress-strip-extras"];

function fillCompressFields() {
  const preset = COMPRESS_PRESETS[state.settings.compressionLevel];
  $("#compress-quality").value = preset.quality;
  $("#compress-dpi").value = preset.dpi;
  $("#compress-gray").checked = false;
  $("#compress-lossless").checked = false;
  $("#compress-strip-metadata").checked = false;
  $("#compress-strip-extras").checked = false;
}

function syncCompressPanel() {
  const custom = state.compressCustom;
  $("#compress-preset-label").textContent = custom ? t("compress.custom") : t(`compress.${state.settings.compressionLevel}`);
  $("#compress-quality-out").textContent = $("#compress-quality").value;
  if (custom) {
    document.querySelectorAll('[data-setting="compressionLevel"] [data-value]').forEach((button) => {
      button.classList.remove("active");
      button.setAttribute("aria-pressed", "false");
    });
  }
  const lossless = $("#compress-lossless").checked;
  ["#compress-quality", "#compress-dpi", "#compress-gray"].forEach((selector) => {
    const input = $(selector);
    input.disabled = lossless;
    input.closest("label").classList.toggle("disabled", lossless);
  });
}

compressFields.forEach((selector) => {
  $(selector).addEventListener("input", () => {
    state.compressCustom = true;
    syncSettings();
  });
});
fillCompressFields();

/* ───────────── Crop pages ───────────── */
const MM_TO_PT = 72 / 25.4;
const CROP_MIN_MM = 10;
const cropSideInputs = [...document.querySelectorAll("[data-crop-side]")];
const cropGeometry = new Map(); // "docId:page" -> { width, height, rotate } (points, as displayed)
const cropPending = new Set();
let cropAuto = null; // { key, margins } answered by /api/crop/preview (points, displayed sides)
let cropDetecting = false;

function cropNumber(input, fallback = 0) {
  const value = Number.parseFloat(String(input.value).replace(",", "."));
  return Number.isFinite(value) ? Math.min(Math.max(value, 0), 200) : fallback;
}

function cropMargins() {
  return Object.fromEntries(["top", "right", "bottom", "left"].map((side) => [side, cropNumber($(`#crop-${side}`))]));
}

function cropPadding() {
  return cropNumber($("#crop-padding"), 5);
}

function cropReady() {
  return state.settings.cropMode === "auto" || Object.values(cropMargins()).some((value) => value > 0);
}

// The preview shows the first page of the chosen range ("all" or no number: page 1).
function cropPage(meta) {
  const first = $("#crop-pages").value.match(/\d+/);
  const page = first ? Number(first[0]) : 1;
  return Math.min(Math.max(page, 1), meta.pages || 1);
}

function cropDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

function syncCropPanel() {
  document.querySelectorAll("[data-crop-only]").forEach((node) => {
    node.hidden = node.dataset.cropOnly !== state.settings.cropMode;
  });
  renderCropPreview();
  updateSubmitState();
}

async function loadCropGeometry(key, docId, page) {
  if (cropPending.has(key)) return;
  cropPending.add(key);
  try {
    const response = await api(`/api/documents/${encodeURIComponent(docId)}/pages/${page}/geometry`);
    if (response.ok) cropGeometry.set(key, await response.json());
  } catch { /* the overlay simply stays hidden */ }
  cropPending.delete(key);
  renderCropPreview();
}

function drawCropBox(geometry, margins, invalid) {
  const box = $("#crop-box");
  const width = geometry.width - margins.left - margins.right;
  const height = geometry.height - margins.top - margins.bottom;
  if (width <= 0 || height <= 0) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.style.left = `${(margins.left / geometry.width) * 100}%`;
  box.style.top = `${(margins.top / geometry.height) * 100}%`;
  box.style.width = `${(width / geometry.width) * 100}%`;
  box.style.height = `${(height / geometry.height) * 100}%`;
  box.classList.toggle("invalid", invalid);
}

function renderCropPreview() {
  const figure = $("#crop-preview");
  const meta = currentTool === "crop" ? cropDocument() : null;
  figure.hidden = !meta;
  if (!meta) return;
  const page = cropPage(meta);
  const key = `${meta.docId}:${page}`;
  const image = $("#crop-image");
  if (image.dataset.key !== key) {
    image.dataset.key = key;
    image.src = `/api/documents/${encodeURIComponent(meta.docId)}/pages/${page}/thumbnail?width=368`;
  }
  const caption = $("#crop-caption");
  const geometry = cropGeometry.get(key);
  $("#crop-box").hidden = true;
  caption.textContent = t("crop.previewPage", { page });
  if (!geometry) {
    loadCropGeometry(key, meta.docId, page);
    return;
  }
  image.style.aspectRatio = `${geometry.width} / ${geometry.height}`;
  const minimum = CROP_MIN_MM * MM_TO_PT;
  const tooSmall = (margins) => geometry.width - margins.left - margins.right < minimum
    || geometry.height - margins.top - margins.bottom < minimum;
  if (state.settings.cropMode === "margins") {
    const margins = Object.fromEntries(Object.entries(cropMargins()).map(([side, value]) => [side, value * MM_TO_PT]));
    drawCropBox(geometry, margins, tooSmall(margins));
    if (tooSmall(margins)) caption.textContent = t("crop.tooSmall", { page });
  } else if (cropDetecting) {
    caption.textContent = t("crop.detecting");
  } else if (cropAuto?.key === `${key}:${cropPadding()}`) {
    if (!cropAuto.margins) {
      caption.textContent = t("crop.blank", { page });
    } else {
      drawCropBox(geometry, cropAuto.margins, tooSmall(cropAuto.margins));
      if (tooSmall(cropAuto.margins)) caption.textContent = t("crop.tooSmall", { page });
    }
  } else {
    caption.textContent = t("crop.detectHint", { page });
  }
}

cropSideInputs.forEach((input) => {
  input.addEventListener("input", () => {
    if ($("#crop-link").checked) cropSideInputs.forEach((other) => { if (other !== input) other.value = input.value; });
    renderCropPreview();
    updateSubmitState();
  });
});
$("#crop-link").addEventListener("change", () => {
  if ($("#crop-link").checked) cropSideInputs.forEach((input) => { input.value = $("#crop-top").value; });
  renderCropPreview();
  updateSubmitState();
});
["#crop-pages", "#crop-padding"].forEach((selector) => {
  $(selector).addEventListener("input", renderCropPreview);
});

$("#crop-detect").addEventListener("click", async () => {
  const meta = cropDocument();
  if (!meta || busy || cropDetecting) return;
  const page = cropPage(meta);
  const padding = cropPadding();
  const data = new FormData();
  data.append("document_id", meta.docId);
  data.append("page", String(page));
  data.append("padding", String(padding));
  cropDetecting = true;
  $("#crop-detect").disabled = true;
  renderCropPreview();
  try {
    const response = await api("/api/crop/preview", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    cropGeometry.set(`${meta.docId}:${page}`, { width: body.width, height: body.height, rotate: body.rotate });
    cropAuto = { key: `${meta.docId}:${page}:${padding}`, margins: body.margins };
  } catch (error) {
    showRawMessage(error.message);
  } finally {
    cropDetecting = false;
    $("#crop-detect").disabled = false;
    renderCropPreview();
  }
});

/* ───────────── Clean up scan ───────────── */
// The analysis preview comes from /api/scan/analyze for a registered document; blank pages the user
// unticks there are sent as keep_pages.
const scanPreview = { docId: null, sensitivity: "", pages: [], keep: new Set(), loading: false };
const SCAN_ROW_LIMIT = 200;

function scanSteps() {
  const rotate = $("#scan-rotate");
  return {
    blank: $("#scan-blank").checked,
    rotate: rotate.checked && !rotate.disabled,
    deskew: $("#scan-deskew").checked,
    enhance: $("#scan-enhance").checked,
  };
}

function scanReady() {
  return Object.values(scanSteps()).some(Boolean);
}

function scanDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

function scanPageList(pages) {
  const shown = pages.slice(0, 8).join(", ");
  return pages.length > 8 ? `${shown}…` : shown;
}

function syncScanPanel() {
  const noOcr = ocrInfo !== null && !ocrInfo.available;
  const rotate = $("#scan-rotate");
  rotate.disabled = noOcr;
  if (noOcr) rotate.checked = false;
  $("#scan-rotate-hint").hidden = !noOcr;
  const blank = $("#scan-blank").checked;
  $("#scan-sensitivity").disabled = !blank;
  $("#scan-report-only").disabled = !blank;
  $("#scan-enhance-fields").hidden = !$("#scan-enhance").checked;
  const single = currentTool === "scan";
  document.querySelectorAll("[data-scan-single]").forEach((node) => {
    node.hidden = !single || (node.id === "scan-preview" && !scanPreview.pages.length);
  });
  $("#scan-analyze").disabled = !scanDocument() || busy || scanPreview.loading;
}

function onScanSelected() {
  syncScanPanel();
  loadOcrStatus().then(() => { syncScanPanel(); updateSubmitState(); });
}

function scanInvalidate() {
  scanPreview.pages = [];
  scanPreview.keep = new Set();
  scanPreview.docId = null;
  $("#scan-analyze-status").textContent = "";
  renderScan();
}

function scanKeepPages() {
  const meta = scanDocument();
  const valid = meta && scanPreview.docId === meta.docId && scanPreview.sensitivity === $("#scan-sensitivity").value;
  if (!valid || !scanPreview.keep.size) return "";
  return [...scanPreview.keep].sort((a, b) => a - b).join(",");
}

function renderScan() {
  const meta = scanDocument();
  if (scanPreview.pages.length && (!meta || scanPreview.docId !== meta.docId)) {
    scanPreview.pages = [];
    scanPreview.keep = new Set();
  }
  syncScanPanel();
  const list = $("#scan-pages");
  list.replaceChildren();
  if (!scanPreview.pages.length) return;
  const pages = scanPreview.pages;
  const blankCount = pages.filter((page) => page.blank).length;
  const rotateCount = pages.filter((page) => page.orientation?.apply).length;
  const skewCount = pages.filter((page) => page.deskew).length;
  const interesting = pages.filter((page) => page.blank || page.orientation?.apply || page.deskew);
  $("#scan-summary").textContent = interesting.length
    ? t("scan.summary", { pages: pages.length, blank: blankCount, rotate: rotateCount, skew: skewCount })
    : t("scan.nothingFound");
  const reportOnly = $("#scan-report-only").checked;
  interesting.slice(0, SCAN_ROW_LIMIT).forEach((page) => {
    const row = el("li");
    const image = el("img");
    image.alt = "";
    image.loading = "lazy";
    image.src = `/api/documents/${encodeURIComponent(scanPreview.docId)}/pages/${page.page}/thumbnail?width=96`;
    const info = el("div", "scan-info");
    const title = el("span");
    title.append(el("b", "", t("scan.pageLabel", { page: page.page })), " ");
    if (page.blank) title.append(el("span", "scan-tag blank", t("scan.tagBlank")));
    if (page.orientation?.apply) title.append(el("span", "scan-tag", t("scan.tagRotate", { angle: page.orientation.angle })));
    if (page.deskew) title.append(el("span", "scan-tag", t("scan.tagSkew", { angle: page.skew })));
    info.append(title);
    if (page.blank && page.ink_percent !== null) info.append(el("small", "", t("scan.inkInfo", { ink: page.ink_percent })));
    row.append(image, info);
    if (page.blank && !reportOnly) {
      const label = el("label", "check-row");
      const box = el("input");
      box.type = "checkbox";
      box.checked = !scanPreview.keep.has(page.page);
      box.addEventListener("change", () => {
        if (box.checked) scanPreview.keep.delete(page.page);
        else scanPreview.keep.add(page.page);
      });
      label.append(box, el("span", "", t("scan.remove")));
      row.append(label);
    } else {
      row.append(el("span"));
    }
    list.append(row);
  });
}

async function runScanAnalysis() {
  const meta = scanDocument();
  if (!meta || busy || scanPreview.loading) return;
  const steps = scanSteps();
  const sensitivity = $("#scan-sensitivity").value;
  const data = new FormData();
  data.append("document_id", meta.docId);
  data.append("blank_sensitivity", sensitivity);
  data.append("auto_rotate", String(steps.rotate));
  data.append("deskew", String(steps.deskew));
  scanPreview.loading = true;
  $("#scan-analyze-status").textContent = t("scan.analyzing");
  syncScanPanel();
  try {
    const response = await api("/api/scan/analyze", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    Object.assign(scanPreview, { docId: meta.docId, sensitivity, pages: body.pages, keep: new Set() });
    $("#scan-analyze-status").textContent = "";
  } catch (error) {
    $("#scan-analyze-status").textContent = "";
    showRawMessage(error.message);
  } finally {
    scanPreview.loading = false;
    renderScan();
  }
}

$("#scan-analyze").addEventListener("click", runScanAnalysis);
["#scan-blank", "#scan-rotate", "#scan-deskew", "#scan-enhance", "#scan-report-only"].forEach((selector) => {
  $(selector).addEventListener("change", () => {
    if (selector !== "#scan-enhance" && selector !== "#scan-report-only") scanInvalidate();
    renderScan();
    updateSubmitState();
  });
});
$("#scan-sensitivity").addEventListener("change", scanInvalidate);

function scanRequestFields() {
  const steps = scanSteps();
  return {
    remove_blank: steps.blank,
    blank_sensitivity: $("#scan-sensitivity").value,
    blank_report_only: $("#scan-report-only").checked,
    auto_rotate: steps.rotate,
    deskew: steps.deskew,
    enhance: steps.enhance,
    mode: $("#scan-mode").value,
    dpi: $("#scan-dpi").value,
    sharpen: $("#scan-sharpen").checked,
  };
}

function scanDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-scan") || ""); } catch { /* no report */ }
  if (!report) return "";
  const parts = [];
  if (report.removed_count) parts.push(t("scan.resRemoved", { count: report.removed_count, pages: scanPageList(report.removed) }));
  else if (report.report_only && report.blank_count) parts.push(t("scan.resBlankFound", { count: report.blank_count, pages: scanPageList(report.blank) }));
  if (report.rotated_count) parts.push(t("scan.resRotated", { count: report.rotated_count }));
  if (report.deskewed_count) parts.push(t("scan.resDeskewed", { count: report.deskewed_count }));
  if (report.enhanced) parts.push(t("scan.resEnhanced", { count: report.enhanced, mode: t(`scan.modeName.${report.mode}`), dpi: report.dpi || "original" }));
  if (report.failed?.length) parts.push(t("scan.resFailed", { count: report.failed.length }));
  return parts.length ? parts.join(" · ") : t("scan.resNone");
}

/* ───────────── Redact sensitive data ───────────── */

// Coordinates are "displayed points": origin at the top left of the visible page (CropBox after

// /Rotate), y pointing down - the same system as /api/documents/{id}/pages/{n}/geometry and the

// thumbnails, so a box is simply (pixel / stage size) x (page size in points).

const redact = {

  docId: null,

  matches: [], // from /api/redact/preview: { id, page, kind, text, preview, boxes }

  kept: new Set(), // ids of matches that will be redacted

  areas: [], // { id, page, x0, y0, x1, y1, scope: "page" | "pages" | "all", pages: [] }

  page: 1,

  nextId: 1,

  finding: false,

  geometry: new Map(), // "docId:page" -> { width, height, rotate }

  pending: new Set(),

  warnings: [],

  truncated: false,

  searched: false,

};

const REDACT_MIN_PX = 4;

let redactDrag = null;



function redactDocument() {

  const entry = state.files[0];

  const meta = entry && state.metadata.get(entry.id);

  return meta?.status === "ready" && meta.docId ? meta : null;

}



function redactReady() {

  return redact.kept.size > 0 || redact.areas.length > 0;

}



// Matches and areas belong to one document; a different file starts over.

function syncRedactDocument(meta) {

  const id = meta ? meta.docId : null;

  if (redact.docId === id) return;

  redact.docId = id;

  redact.matches = [];

  redact.kept = new Set();

  redact.areas = [];

  redact.page = 1;

  redact.warnings = [];

  redact.truncated = false;

  redact.searched = false;

  redact.geometry.clear();

}



function parsePageList(expression, total) {

  const pages = new Set();

  for (const part of expression.split(",").map((item) => item.trim()).filter(Boolean)) {

    const match = part.match(/^(\d+)(?:\s*-\s*(\d+))?$/);

    if (!match) return null;

    const start = Number(match[1]);

    const end = Number(match[2] || match[1]);

    if (start < 1 || end < start || end > total) return null;

    for (let page = start; page <= end; page += 1) pages.add(page);

  }

  return pages.size ? [...pages].sort((a, b) => a - b) : null;

}



function areaOnPage(area, page) {

  if (area.scope === "all") return true;

  if (area.scope === "pages") return area.pages.includes(page);

  return area.page === page;

}



function areaScopeText(area) {

  if (area.scope === "all") return t("redact.scopeAll");

  if (area.scope === "pages") return t("redact.scopePages", { pages: compactPages(area.pages) });

  return t("redact.scopePage", { page: area.page });

}



function compactPages(pages) {

  const parts = [];

  let start = pages[0];

  let previous = pages[0];

  for (let index = 1; index <= pages.length; index += 1) {

    const page = pages[index];

    if (page === previous + 1) {

      previous = page;

      continue;

    }

    parts.push(start === previous ? String(start) : `${start}-${previous}`);

    start = page;

    previous = page;

  }

  return parts.join(",");

}



function syncRedactPanel() {

  document.querySelectorAll("[data-redact-only]").forEach((node) => {

    node.hidden = node.dataset.redactOnly !== state.settings.redactMode;

  });

  renderRedact();

  updateSubmitState();

}



async function loadRedactGeometry(key, docId, page) {

  if (redact.pending.has(key)) return;

  redact.pending.add(key);

  try {

    const response = await api(`/api/documents/${encodeURIComponent(docId)}/pages/${page}/geometry`);

    if (response.ok) redact.geometry.set(key, await response.json());

  } catch { /* the overlay simply stays hidden */ }

  redact.pending.delete(key);

  renderRedact();

}



function placeBox(node, geometry, rect) {

  node.style.left = `${(rect.x0 / geometry.width) * 100}%`;

  node.style.top = `${(rect.y0 / geometry.height) * 100}%`;

  node.style.width = `${((rect.x1 - rect.x0) / geometry.width) * 100}%`;

  node.style.height = `${((rect.y1 - rect.y0) / geometry.height) * 100}%`;

}



function renderRedact() {

  const meta = currentTool === "redact" ? redactDocument() : null;

  syncRedactDocument(meta);

  const viewer = $("#redact-viewer");

  viewer.hidden = !meta;

  if (!meta) {

    renderRedactLists();

    return;

  }

  const total = meta.pages || 1;

  redact.page = Math.min(Math.max(redact.page, 1), total);

  const pageInput = $("#redact-page");

  if (document.activeElement !== pageInput) pageInput.value = String(redact.page);

  pageInput.max = String(total);

  $("#redact-page-total").textContent = `/ ${total}`;

  $("#redact-prev").disabled = redact.page <= 1;

  $("#redact-next").disabled = redact.page >= total;



  const key = `${meta.docId}:${redact.page}`;

  const image = $("#redact-image");

  if (image.dataset.key !== key) {

    image.dataset.key = key;

    image.src = `/api/documents/${encodeURIComponent(meta.docId)}/pages/${redact.page}/thumbnail?width=480`;

  }

  const layer = $("#redact-layer");

  layer.replaceChildren();

  const geometry = redact.geometry.get(key);

  const matchesHere = redact.matches.filter((match) => match.page === redact.page);

  const areasHere = redact.areas.filter((area) => areaOnPage(area, redact.page));

  $("#redact-caption").textContent = state.settings.redactMode === "search" && matchesHere.length

    ? t("redact.captionSearch", { page: redact.page })

    : t("redact.caption", { page: redact.page, matches: matchesHere.length, areas: areasHere.length });

  $("#redact-stage").classList.toggle("drawing", state.settings.redactMode === "areas");

  if (!geometry) {

    loadRedactGeometry(key, meta.docId, redact.page);

    renderRedactLists();

    return;

  }

  image.style.aspectRatio = `${geometry.width} / ${geometry.height}`;

  matchesHere.forEach((match) => {

    match.boxes.forEach((box) => {

      const node = el("button", `redact-box${redact.kept.has(match.id) ? "" : " off"}`);

      node.type = "button";

      node.title = match.preview;

      node.setAttribute("aria-pressed", String(redact.kept.has(match.id)));

      node.setAttribute("aria-label", `${t("redact.matchPage", { page: match.page })}: ${match.preview}`);

      placeBox(node, geometry, box);

      node.addEventListener("click", () => toggleMatch(match.id));

      layer.append(node);

    });

  });

  areasHere.forEach((area) => {

    const node = el("div", "redact-area");

    placeBox(node, geometry, area);

    layer.append(node);

  });

  renderRedactLists();

}



function toggleMatch(id, on) {

  const next = on === undefined ? !redact.kept.has(id) : on;

  if (next) redact.kept.add(id);

  else redact.kept.delete(id);

  renderRedact();

  updateSubmitState();

}



function redactSummaryText() {

  if (!redact.searched) return "";

  if (!redact.matches.length) return t("redact.none");

  let text = t("redact.summary", { count: redact.matches.length, selected: redact.kept.size });

  if (redact.truncated) text += t("redact.truncated", { max: redact.matches.length });

  return text;

}



function renderRedactLists() {

  $("#redact-summary").textContent = redact.finding ? t("redact.finding") : redactSummaryText();

  const results = $("#redact-results");

  results.hidden = !redact.matches.length;

  $("#redact-bulk").hidden = !redact.matches.length;

  results.replaceChildren();

  redact.matches.forEach((match) => {

    const item = el("li", "redact-item");

    const label = el("label", "check-row");

    const box = el("input");

    box.type = "checkbox";

    box.checked = redact.kept.has(match.id);

    box.addEventListener("change", () => toggleMatch(match.id, box.checked));

    const text = el("span", "redact-item-text");

    text.append(el("b", "", match.preview), el("small", "", `${t("redact.matchPage", { page: match.page })} · ${t(`redact.kind.${match.kind}`)}`));

    label.append(box, text);

    const show = iconButton("open", t("redact.matchPage", { page: match.page }), () => {

      redact.page = match.page;

      renderRedact();

    });

    item.append(label, show);

    results.append(item);

  });

  if (redact.warnings.length) {

    const pages = redact.warnings.map((warning) => warning.page).join(", ");

    const warning = el("li", "redact-warn", t("redact.unlocated", { pages }));

    results.hidden = false;

    results.append(warning);

  }

  const areas = $("#redact-areas");

  areas.hidden = !redact.areas.length;

  areas.replaceChildren();

  redact.areas.forEach((area, index) => {

    const item = el("li", "redact-item");

    const text = el("span", "redact-item-text");

    text.append(el("b", "", t("redact.areaItem", { n: index + 1, scope: areaScopeText(area) })));

    const jump = iconButton("open", t("redact.matchPage", { page: area.page }), () => {

      redact.page = area.page;

      renderRedact();

    });

    const remove = iconButton("x", t("redact.remove"), () => {

      redact.areas = redact.areas.filter((other) => other.id !== area.id);

      renderRedact();

      updateSubmitState();

    }, false, "danger");

    item.append(text, jump, remove);

    areas.append(item);

  });

}



function redactPreset() {

  return [...document.querySelectorAll("[data-redact-preset]:checked")].map((box) => box.dataset.redactPreset);

}



async function findRedactMatches() {

  const meta = redactDocument();

  if (!meta || busy || redact.finding) return;

  const terms = $("#redact-terms").value;

  const presets = redactPreset();

  if (!terms.trim() && !presets.length) {

    showRawMessage(t("redact.errSearch"));

    return;

  }

  const data = new FormData();

  data.append("document_id", meta.docId);

  data.append("terms", terms);

  data.append("presets", presets.join(","));

  data.append("case_insensitive", String($("#redact-case").checked));

  data.append("whole_word", String($("#redact-word").checked));

  data.append("regex", String($("#redact-regex").checked));

  data.append("pages", $("#redact-pages").value.trim() || "all");

  hideMessage();

  redact.finding = true;

  $("#redact-find").disabled = true;

  renderRedactLists();

  try {

    const response = await api("/api/redact/preview", { method: "POST", body: data });

    const body = await response.json().catch(() => ({}));

    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));

    if (redact.docId !== meta.docId) return; // another file was chosen meanwhile

    redact.matches = body.matches;

    redact.kept = new Set(body.matches.map((match) => match.id));

    redact.warnings = body.warnings || [];

    redact.truncated = Boolean(body.truncated);

    redact.searched = true;

    const first = body.matches[0];

    if (first) redact.page = first.page;

  } catch (error) {

    showRawMessage(error.message);

  } finally {

    redact.finding = false;

    $("#redact-find").disabled = false;

    renderRedact();

    updateSubmitState();

  }

}



$("#redact-find").addEventListener("click", findRedactMatches);

$("#redact-all-on").addEventListener("click", () => {

  redact.kept = new Set(redact.matches.map((match) => match.id));

  renderRedact();

  updateSubmitState();

});

$("#redact-all-off").addEventListener("click", () => {

  redact.kept = new Set();

  renderRedact();

  updateSubmitState();

});

$("#redact-prev").addEventListener("click", () => { redact.page -= 1; renderRedact(); });

$("#redact-next").addEventListener("click", () => { redact.page += 1; renderRedact(); });

$("#redact-page").addEventListener("input", () => {

  const value = Number.parseInt($("#redact-page").value, 10);

  if (Number.isFinite(value)) {

    redact.page = value;

    renderRedact();

  }

});

$("#redact-page").addEventListener("blur", () => { $("#redact-page").value = String(redact.page); });

$("#redact-image").addEventListener("load", renderRedact);

[$("#redact-terms"), $("#redact-regex"), $("#redact-case"), $("#redact-word"), ...document.querySelectorAll("[data-redact-preset]")]

  .forEach((node) => node.addEventListener("input", () => { updateSubmitState(); }));

$("#redact-terms").addEventListener("keydown", (event) => {

  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {

    event.preventDefault();

    findRedactMatches();

  }

});



// Drawing areas: drag on the page image (mode "Alan seç").

function stagePoint(event, stage, geometry) {

  const bounds = stage.getBoundingClientRect();

  const fx = Math.min(Math.max((event.clientX - bounds.left) / bounds.width, 0), 1);

  const fy = Math.min(Math.max((event.clientY - bounds.top) / bounds.height, 0), 1);

  return { x: fx * geometry.width, y: fy * geometry.height, px: fx * bounds.width, py: fy * bounds.height };

}



function currentRedactGeometry() {

  const meta = redactDocument();

  return meta ? redact.geometry.get(`${meta.docId}:${redact.page}`) : null;

}



const redactStage = $("#redact-stage");

redactStage.addEventListener("pointerdown", (event) => {

  if (state.settings.redactMode !== "areas" || event.button > 0) return;

  const geometry = currentRedactGeometry();

  if (!geometry) return;

  event.preventDefault();

  redactStage.setPointerCapture(event.pointerId);

  const start = stagePoint(event, redactStage, geometry);

  const node = el("div", "redact-area drawing-now");

  $("#redact-layer").append(node);

  redactDrag = { start, node, geometry, id: event.pointerId };

});

redactStage.addEventListener("pointermove", (event) => {

  if (!redactDrag || event.pointerId !== redactDrag.id) return;

  const now = stagePoint(event, redactStage, redactDrag.geometry);

  const rect = { x0: Math.min(redactDrag.start.x, now.x), y0: Math.min(redactDrag.start.y, now.y), x1: Math.max(redactDrag.start.x, now.x), y1: Math.max(redactDrag.start.y, now.y) };

  placeBox(redactDrag.node, redactDrag.geometry, rect);

});

function finishRedactDrag(event, cancel) {

  if (!redactDrag || event.pointerId !== redactDrag.id) return;

  const { start, geometry, node } = redactDrag;

  redactDrag = null;

  node.remove();

  if (cancel) return;

  const now = stagePoint(event, redactStage, geometry);

  if (Math.abs(now.px - start.px) < REDACT_MIN_PX || Math.abs(now.py - start.py) < REDACT_MIN_PX) return;

  const meta = redactDocument();

  const total = meta?.pages || 1;

  const area = {

    id: redact.nextId++,

    page: redact.page,

    x0: Math.min(start.x, now.x), y0: Math.min(start.y, now.y),

    x1: Math.max(start.x, now.x), y1: Math.max(start.y, now.y),

    scope: "page",

    pages: [],

  };

  const expression = $("#redact-area-pages").value.trim();

  if ($("#redact-all-pages").checked) {

    area.scope = "all";

  } else if (expression) {

    const pages = /^(all|tümü|tumu)$/i.test(expression) ? null : parsePageList(expression, total);

    if (/^(all|tümü|tumu)$/i.test(expression)) area.scope = "all";

    else if (!pages) {

      showRawMessage(t("redact.errPages"));

      return;

    } else {

      area.scope = "pages";

      area.pages = pages;

    }

  }

  hideMessage();

  redact.areas.push(area);

  renderRedact();

  updateSubmitState();

}

redactStage.addEventListener("pointerup", (event) => finishRedactDrag(event, false));

redactStage.addEventListener("pointercancel", (event) => finishRedactDrag(event, true));



function redactBoxes() {

  const round = (value) => Math.round(value * 100) / 100;

  const boxes = [];

  redact.matches.filter((match) => redact.kept.has(match.id)).forEach((match) => {

    match.boxes.forEach((box) => boxes.push([match.page, round(box.x0), round(box.y0), round(box.x1), round(box.y1)]));

  });

  redact.areas.forEach((area) => {

    const rect = [round(area.x0), round(area.y0), round(area.x1), round(area.y1)];

    if (area.scope === "all") boxes.push(["all", ...rect]);

    else if (area.scope === "pages") area.pages.forEach((page) => boxes.push([page, ...rect]));

    else boxes.push([area.page, ...rect]);

  });

  return boxes;

}



function redactTerms() {

  return redact.matches

    .filter((match) => redact.kept.has(match.id))

    .map((match) => ({ page: match.page, text: match.text }));

}



function redactDetail(response) {

  let report = null;

  try { report = JSON.parse(response.headers.get("x-pavrelio-redact") || ""); } catch { /* no report */ }

  if (!report) return "";

  const detail = t("redact.result", {

    pages: report.pages, text: report.text_items, images: (report.images || 0) + (report.images_dropped || 0), annotations: report.annotations,

  });

  return report.fallbacks ? detail + t("redact.resultFallback", { fallbacks: report.fallbacks }) : detail;

}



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
  const date = (value) => (value ? new Date(value).toLocaleString(I18N.locale()) : t("meta.unknown"));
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
  Object.values(toolExtensions).forEach((extension) => extension.clearSecrets?.());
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

/* ───────────── Office → PDF (LibreOffice) ───────────── */
const OFFICE_INSTALL = {
  win: "winget install TheDocumentFoundation.LibreOffice",
  mac: "brew install --cask libreoffice",
  linux: "sudo apt install libreoffice\nflatpak install flathub org.libreoffice.LibreOffice",
};

function platformKey() {
  return isMac ? "mac" : /Win/.test(navigator.platform || navigator.userAgent) ? "win" : "linux";
}

async function loadOfficeStatus(refresh = false) {
  if (officeInfo && !refresh) return renderOfficeStatus();
  $("#office-status").hidden = false;
  $("#office-status p").textContent = t("office.checking");
  $("#office-missing").hidden = true;
  try {
    officeInfo = await (await api(`/api/office/status${refresh ? "?refresh=true" : ""}`)).json();
  } catch {
    officeInfo = { available: false, version: null, path: null, source: null };
  }
  renderOfficeStatus();
}

function officeFoundText() {
  const key = officeInfo.version ? "office.found" : "office.foundNoVersion";
  return t(key, { version: officeInfo.version || "", path: officeInfo.path || "" });
}

function renderOfficeStatus() {
  if (!officeInfo) return;
  const available = officeInfo.available;
  $("#office-status").hidden = !available;
  $("#office-status p").textContent = available ? officeFoundText() : "";
  $("#office-missing").hidden = available;
  $("#office-options").hidden = !available;
  $("#office-install").textContent = OFFICE_INSTALL[platformKey()];
  $("#office-install").style.whiteSpace = "pre";
  renderOfficeSetting();
  updateSubmitState();
}
$("#office-recheck").addEventListener("click", () => loadOfficeStatus(true));
$("#office-open-settings").addEventListener("click", () => openSettings("#settings-external-group"));

// The Settings dialog row: where LibreOffice was found and the path the user chose.
let officeSettingError = null;

function renderOfficeSetting() {
  const status = $("#office-setting-status");
  status.classList.toggle("ok", Boolean(officeInfo?.available) && !officeSettingError);
  status.classList.toggle("warn", Boolean(officeSettingError) || officeInfo?.available === false);
  if (officeSettingError) status.textContent = officeSettingError;
  else if (!officeInfo) status.textContent = t("office.checking");
  else if (!officeInfo.available) status.textContent = t("office.notFound");
  else status.textContent = `${officeFoundText()}${officeInfo.source ? ` · ${t(`office.source.${officeInfo.source}`)}` : ""}`;
  const input = $("#office-path");
  if (document.activeElement !== input && officeInfo && "configured_path" in officeInfo) input.value = officeInfo.configured_path || "";
}

async function loadOfficeSetting() {
  try {
    officeInfo = await (await api("/api/settings/office")).json();
  } catch { /* keep what we have */ }
  officeSettingError = null;
  renderOfficeStatus();
}

async function saveOfficePath(path) {
  const buttons = [$("#office-save"), $("#office-auto")];
  buttons.forEach((button) => { button.disabled = true; });
  const data = new FormData();
  data.append("path", path);
  try {
    const response = await api("/api/settings/office", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    officeInfo = body;
    officeSettingError = null;
    $("#office-path").value = body.configured_path || "";
  } catch (error) {
    officeSettingError = error.message; // nothing was saved
  }
  buttons.forEach((button) => { button.disabled = false; });
  renderOfficeStatus();
}
$("#office-save").addEventListener("click", () => saveOfficePath($("#office-path").value.trim()));
$("#office-auto").addEventListener("click", () => {
  $("#office-path").value = "";
  saveOfficePath("");
});
$("#office-path").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    saveOfficePath($("#office-path").value.trim());
  }
});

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
  if (enabled && currentTool === "office") enabled = Boolean(officeInfo?.available);
  if (enabled && currentTool === "crop") enabled = cropReady();
  if (enabled && currentTool === "scan") enabled = scanReady();
  if (enabled && currentTool === "redact") enabled = redactReady();
  if (enabled && toolExtensions[currentTool]?.ready) enabled = Boolean(toolExtensions[currentTool].ready());
  if (enabled && currentTool === "ocr") enabled = Boolean(ocrInfo?.available && state.ocrLanguages.size);
  enabled = syncBatch(enabled);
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
      if (state.compressCustom) {
        // Advanced fields are only sent once the user left the presets ("Özel").
        data.append("quality", $("#compress-quality").value);
        data.append("dpi", $("#compress-dpi").value);
        data.append("grayscale", String($("#compress-gray").checked));
        data.append("lossless", String($("#compress-lossless").checked));
        data.append("strip_metadata", String($("#compress-strip-metadata").checked));
        data.append("strip_extras", String($("#compress-strip-extras").checked));
      }
      break;
    case "crop": {
      const margins = cropMargins();
      data.append("mode", s.cropMode);
      Object.entries(margins).forEach(([side, value]) => data.append(side, String(value)));
      data.append("padding", String(cropPadding()));
      data.append("pages", $("#crop-pages").value.trim() || "all");
      data.append("permanent", String($("#crop-permanent").checked));
      break;
    }
    case "scan": {
      if (!scanReady()) throw new Error(t("scan.errNothing"));
      Object.entries(scanRequestFields()).forEach(([key, value]) => data.append(key, String(value)));
      const keep = scanKeepPages();
      if (keep) data.append("keep_pages", keep);
      break;
    }
    case "redact":
      if (!redactReady()) throw new Error(t("redact.errNothing"));
      data.append("boxes", JSON.stringify(redactBoxes()));
      data.append("terms", JSON.stringify(redactTerms()));
      data.append("fill", s.redactFill);
      data.append("label", String($("#redact-label").checked));
      data.append("strip_metadata", String($("#redact-strip").checked));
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
      toolExtensions.images?.build?.(data); // WebP / TIFF / BMP / GIF options (imageformats.js)
      break;
    case "fromimages":
      data.append("page_size", s.pageSize);
      data.append("orientation", s.orientation);
      data.append("margin", s.margin);
      break;
    case "office":
      data.append("merge", String($("#office-merge").checked));
      break;
    case "ocr":
      if (!state.ocrLanguages.size) throw new Error(t("ocr.errLanguage"));
      data.append("languages", [...state.ocrLanguages].join("+"));
      data.append("mode", s.ocrMode);
      break;
    default:
      toolExtensions[currentTool]?.build?.(data);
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

function compressBreakdown(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-compress") || ""); } catch { /* no report */ }
  if (!report || report.unchanged) return "";
  const images = report.images || {};
  const parts = [];
  const sizes = { images: formatBytes(images.saved_bytes || 0), structure: formatBytes(report.structure_saved_bytes || 0) };
  if (report.lossless) parts.push(t("compress.breakdownLossless", sizes));
  else parts.push(t("compress.breakdown", { recompressed: images.recompressed || 0, downsampled: images.downsampled || 0, skipped: images.skipped || 0, ...sizes }));
  if (report.merged_streams) parts.push(t("compress.merged", { count: report.merged_streams }));
  return parts.join(" · ");
}

function cropDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-crop") || ""); } catch { /* no report */ }
  if (!report) return "";
  return t(report.skipped ? "crop.resultSkipped" : "crop.result", report);
}

function resultDetail(response) {
  if (toolExtensions[currentTool]?.detail) return toolExtensions[currentTool].detail(response);
  if (currentTool === "compress") {
    const saved = Number(response.headers.get("x-saved-percent") || 0);
    const before = Number(response.headers.get("x-original-size") || 0);
    const after = Number(response.headers.get("x-output-size") || 0);
    return saved > 0
      ? [t("compress.saved", { percent: saved, before: formatBytes(before), after: formatBytes(after) }), compressBreakdown(response)].filter(Boolean).join(" · ")
      : t("compress.already");
  }
  if (currentTool === "crop") return cropDetail(response);
  if (currentTool === "scan") return scanDetail(response);
  if (currentTool === "redact") return redactDetail(response);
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
  if (currentTool === "batch") {
    startBatch();
    return;
  }
  if (toolExtensions[currentTool]?.submit) {
    toolExtensions[currentTool].submit();
    return;
  }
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
  const started = performance.now();
  const inputSize = state.files.length === 1 ? state.files[0].file.size : 0;
  try {
    const response = await api(config().endpoint, { method: "POST", body: data });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      const failure = new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
      if (Array.isArray(body.candidates)) failure.candidates = body.candidates; // HTML -> PDF: a ZIP with several pages
      throw failure;
    }
    clearPasswords();
    const filename = filenameFrom(response);
    const resultId = response.headers.get("x-result-id");
    const detail = resultDetail(response);
    const size = Number(response.headers.get("content-length")) || Infinity;
    const keep = /\.pdf$/i.test(filename) && size <= NEXT_STEP_LIMIT; // small PDF results can feed the next tool
    rememberRecent(currentTool, filename);
    const seconds = (performance.now() - started) / 1000;
    // One PDF in, one PDF out: the result card compares the sizes.
    const sizesFor = (after) => (inputSize && Number.isFinite(after) && /\.pdf$/i.test(filename) && config().queue === "single" ? { before: inputSize, after } : null);
    const sizes = sizesFor(size);
    if (desktopApi() && resultId) {
      // The desktop shell keeps its own copy: drop the body instead of loading it (GBs).
      if (keep) nextStepFile = new File([await response.blob()], filename, { type: "application/pdf" });
      else if (response.body) await response.body.cancel();
      else await response.arrayBuffer();
      showResult({ filename, detail, resultId, sizes, seconds });
      await saveDesktopResult(resultId, filename, detail);
    } else {
      const blob = await response.blob();
      if (keep) nextStepFile = new File([blob], filename, { type: "application/pdf" });
      downloadBlob(blob, filename);
      showResult({ filename, detail: [detail, t("result.downloading")].filter(Boolean).join(" · "), sizes: sizesFor(blob.size), seconds });
    }
  } catch (error) {
    showRawMessage(error.message);
    toolExtensions[currentTool]?.failed?.(error);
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
    showResult({ ...lastResult, filename: outcome.name, detail: [detail, outcome.path].filter(Boolean).join(" · "), saved: true, resultId: null });
  } else if (outcome?.error) {
    showRawMessage(outcome.error);
    showResult({ ...lastResult, filename, detail: t("result.notSaved"), resultId });
  } else {
    showResult({ ...lastResult, filename, detail: t("result.cancelled"), resultId });
  }
}

/* ───────────── Result & messages ───────────── */
function showResult(result) {
  lastResult = result;
  const { filename, detail = "", resultId = null, saved = false, sizes = null, seconds = null } = result;
  const smaller = sizes && sizes.after < sizes.before ? Math.round((1 - sizes.after / sizes.before) * 100) : 0;
  $("#result-title").textContent = smaller
    ? t("result.smaller", { pct: smaller })
    : t(saved ? "result.saved" : "result.ready", { name: filename });
  // With the size bars the details are a tooltip; the line keeps the file name.
  $("#result-detail").textContent = smaller ? filename : detail;
  $("#result-detail").title = smaller ? [filename, detail].filter(Boolean).join(" · ") : detail;
  $("#result-time").textContent = seconds === null
    ? ""
    : t("result.seconds", { n: Math.max(0.1, seconds).toLocaleString(document.documentElement.lang || undefined, { maximumFractionDigits: 1 }) });
  $("#result-sizes").hidden = !sizes;
  if (sizes) {
    const largest = Math.max(sizes.before, sizes.after) || 1;
    $("#size-before").textContent = formatBytes(sizes.before);
    $("#size-after").textContent = formatBytes(sizes.after);
    $("#size-before-bar").style.width = `${Math.max(2, (sizes.before / largest) * 100)}%`;
    $("#size-after-bar").style.width = `${Math.max(2, (sizes.after / largest) * 100)}%`;
  }
  const save = $("#result-save");
  save.hidden = !resultId;
  save.onclick = resultId ? () => saveDesktopResult(resultId, filename, "") : null;
  $("#result-reveal").hidden = !saved;
  $("#result-open").hidden = !saved;
  renderNextSteps();
  resultBox.hidden = false;
  if (nextStepFile && !viewer.result && !viewer.pending) previewResult(nextStepFile);
  resultBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

$("#result-reveal").addEventListener("click", () => lastSaved && desktopApi()?.reveal(lastSaved));
$("#result-open").addEventListener("click", () => lastSaved && desktopApi()?.open(lastSaved));

function hideResult() {
  resultBox.hidden = true;
  lastResult = null;
  nextStepFile = null;
  dropResultPreview();
}

// "Continue with the result": the output PDF goes straight into the next tool.
const NEXT_STEP_LIMIT = 200 * 1024 * 1024;
const NEXT_STEPS = {
  merge: ["compress", "organize", "protect"],
  split: ["compress", "merge", "protect"],
  organize: ["compress", "stamp", "protect"],
  compress: ["protect", "sign", "split"],
  ocr: ["compress", "redact", "word"],
  scan: ["ocr", "compress", "protect"],
  fromimages: ["ocr", "compress", "merge"],
  office: ["compress", "protect", "sign"],
  htmlpdf: ["compress", "protect", "merge"],
};
const DEFAULT_NEXT_STEPS = ["compress", "protect", "sign"];

function renderNextSteps() {
  const steps = (NEXT_STEPS[currentTool] || DEFAULT_NEXT_STEPS)
    .filter((tool) => tool !== currentTool && configs[tool] && !$(`#tool-${tool}`)?.hidden);
  $("#result-next").hidden = !nextStepFile || !steps.length;
  $("#result-next-list").replaceChildren(...steps.map((tool) => {
    const chip = el("button", "next-chip");
    chip.type = "button";
    chip.append(toolIcon(tool), el("span", "", t(`tool.${tool}`)));
    chip.addEventListener("click", () => {
      const file = nextStepFile;
      if (!file || busy) return;
      selectTool(tool);
      clearFiles(false);
      addFiles([file]);
    });
    return chip;
  }));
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
  setRail(document.documentElement.classList.contains("rail"));
  labelMaximizeButton();
  if (view === "home") renderHome();
  if (view === "recent") renderRecent();
  if (searchDialog.open) renderSearch();
  if (aboutDialog.open) {
    $("#about-version").textContent = appVersion ? t("about.version", { version: appVersion }) : "";
    renderLicenses();
  }
  if (settingsDialog.open) renderUpdateStatus();
  if (currentTool === "metadata") fillMetadataForm();
  renderOcrStatus();
  renderOfficeStatus();
  Object.values(toolExtensions).forEach((extension) => extension.language?.());
  renderAll();
}
// Language buttons (Türkçe, English and installed packs): click handling lives in langpacks.js.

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

function openSettings(sectionSelector) {
  if (aboutDialog.open) aboutDialog.close();
  renderUpdateStatus();
  settingsDialog.showModal();
  loadOfficeSetting();
  Object.values(toolExtensions).forEach((extension) => extension.settings?.());
  if (typeof sectionSelector === "string") {
    $(sectionSelector)?.scrollIntoView({ block: "start" });
    $("#office-path").focus({ preventScroll: true });
  }
}
$("#settings-open").addEventListener("click", () => openSettings());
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

/* ───────────── Window frame ───────────── */
// On Windows the desktop window has no system frame: this title bar moves it and its buttons
// minimize, maximize and close it. Moving and edge resizing run the system's own loop, so
// Snap and Win+arrow keys keep working (see winframe.py).
// The language can change while the window is maximized: the label follows the state, not the HTML.
function labelMaximizeButton() {
  const key = document.documentElement.classList.contains("window-maximized") ? "window.restore" : "window.maximize";
  const button = $("#window-maximize");
  button.title = t(key);
  button.setAttribute("aria-label", t(key));
}

async function setupWindowFrame() {
  const desktop = desktopApi();
  if (!desktop?.window_frame) return;
  const frame = await desktop.window_frame();
  if (!frame.custom) return;
  const root = document.documentElement;
  const maximizeButton = $("#window-maximize");
  const showState = (maximized) => {
    root.classList.toggle("window-maximized", maximized);
    labelMaximizeButton();
  };
  root.classList.add("custom-frame");
  $("#titlebar-controls").hidden = false;
  $("#window-edges").hidden = false;
  showState(frame.maximized);

  $("#window-minimize").addEventListener("click", () => desktop.window_minimize());
  maximizeButton.addEventListener("click", async () => showState(await desktop.window_toggle_maximize()));
  $("#window-close").addEventListener("click", () => desktop.window_close());
  $("#titlebar").addEventListener("mousedown", (event) => {
    if (event.button !== 0 || event.target.closest("button")) return;
    event.preventDefault();
    if (event.detail === 2) {
      desktop.window_toggle_maximize().then(showState);
      return;
    }
    desktop.window_move();
  });
  $("#window-edges").addEventListener("mousedown", (event) => {
    const edge = event.target.dataset.edge;
    if (event.button !== 0 || !edge) return;
    event.preventDefault();
    desktop.window_resize(edge);
  });
  // Snap, Win+arrow keys and the taskbar change the state without our buttons.
  let pending = 0;
  window.addEventListener("resize", () => {
    clearTimeout(pending);
    pending = setTimeout(async () => showState((await desktop.window_frame()).maximized), 120);
  });
}
if (window.pywebview?.api) setupWindowFrame();
else window.addEventListener("pywebviewready", setupWindowFrame, { once: true });

/* ───────────── Batch processing ───────────── */
// One operation applied to many files in a background job on the server (state: see batchState near the top). The options reuse the
// option sections of the single-file tools (visibleTools); the job is polled every 700 ms and keeps
// running while another tool is open (the sidebar badge shows its progress).
state.settings.batchRotate = "90";

// The operation that reads the uploaded files: the first workflow step, or the picked operation.
function batchInputOp() {
  return workflowState.steps[0]?.operation ?? batchState.op;
}

function toolConfig(tool) {
  if (tool === "batch" && batchInputOp() === "office") return { ...configs.batch, kind: "office" };
  if (tool === "batch" && batchInputOp() === "html") return { ...configs.batch, kind: "html" };
  return configs[tool];
}

// The option sections shown for a tool; batch shows its own plus those of the chosen operation.
function visibleTools(tool) {
  if (tool !== "batch") return [tool];
  const op = batchState.op;
  return ["batch", op === "rotate" ? "batch-rotate" : op, `batch-${op}`];
}

function applySectionVisibility(tool = currentTool) {
  const shown = visibleTools(tool);
  document.querySelectorAll("[data-tools]").forEach((section) => {
    section.hidden = !section.dataset.tools.split(" ").some((name) => shown.includes(name));
  });
}

function batchRunning() {
  const status = batchState.status;
  return batchState.starting || Boolean(status && !BATCH_FINAL.has(status.state));
}

function batchAccept() {
  const kind = toolConfig("batch").kind;
  return kind === "office" ? OFFICE_ACCEPT : kind === "html" ? HTML_ACCEPT : "application/pdf,.pdf";
}

function onBatchSelected() {
  batchState.unseenDone = false;
  batchOpSelect.value = batchState.op;
  onBatchOperation(false);
}

// Called when the operation changes (or the tool is opened): fit the file kind and extra panels.
function onBatchOperation(changed = true) {
  if (changed && state.files.length && fileInput.accept !== batchAccept()) clearFiles(false);
  fileInput.accept = batchAccept();
  applySectionVisibility("batch");
  if (batchState.op === "ocr") loadOcrStatus();
  if (batchState.op === "office") loadOfficeStatus();
  if (batchState.op === "scan") onScanSelected();
  if (batchState.op === "pdfa") toolExtensions.pdfa.select();
  if (batchState.op === "html") toolExtensions.htmlpdf.select();
  if (batchState.op === "metadata") fillMetadataForm(); // no first file here: clears the fields
  hideMessage();
  renderAll();
}
batchOpSelect.addEventListener("change", () => {
  batchState.op = batchOpSelect.value;
  onBatchOperation(true);
});

// Whether the Start button may be used; also redraws the progress panel (called from updateSubmitState).
function syncBatch(enabled) {
  renderBatch();
  if (currentTool !== "batch") return enabled;
  let ready = enabled && !batchRunning();
  if (ready && workflowState.steps.length) return toolExtensions.workflow?.ready?.() ?? true;
  if (ready) {
    switch (batchState.op) {
      case "stamp": ready = stampReady(); break;
      case "protect": ready = protectReady(); break;
      case "crop": ready = cropReady(); break;
      case "scan": ready = scanReady(); break;
      case "office": ready = Boolean(officeInfo?.available); break;
      case "pdfa": ready = Boolean(pdfa.info?.available); break;
      case "html": ready = Boolean(htmlpdf.info?.available); break;
      case "ocr": ready = Boolean(ocrInfo?.available && state.ocrLanguages.size); break;
      case "metadata": ready = metaFields.some((field) => $(`#meta-${field}`).value.trim()); break;
      default: break;
    }
  }
  return ready;
}

// The options of the chosen operation, with the field names of the single-file endpoints.
function batchOptions() {
  const s = state.settings;
  switch (batchState.op) {
    case "compress": {
      const options = { level: s.compressionLevel };
      if (state.compressCustom) {
        Object.assign(options, {
          quality: Number($("#compress-quality").value),
          dpi: $("#compress-dpi").value,
          grayscale: $("#compress-gray").checked,
          lossless: $("#compress-lossless").checked,
          strip_metadata: $("#compress-strip-metadata").checked,
          strip_extras: $("#compress-strip-extras").checked,
        });
      }
      return options;
    }
    case "protect":
      if (!protectReady()) throw new Error(t("protect.errPassword"));
      return {
        user_password: $("#protect-user").value,
        owner_password: $("#protect-owner").value,
        allow_print: $("#protect-print").checked,
        allow_copy: $("#protect-copy").checked,
        allow_modify: $("#protect-modify").checked,
      };
    case "unlock":
      return { password: $("#unlock-password").value };
    case "scan":
      if (!scanReady()) throw new Error(t("scan.errNothing"));
      return scanRequestFields();
    case "crop":
      return {
        mode: s.cropMode,
        ...cropMargins(),
        padding: cropPadding(),
        pages: $("#crop-pages").value.trim() || "all",
        permanent: $("#crop-permanent").checked,
      };
    case "stamp":
      if (!stampReady()) throw new Error(t("stamp.errNothing"));
      return {
        page_numbers: $("#stamp-numbers").checked,
        position: $("#stamp-position").value,
        number_format: $("#stamp-format").value,
        start_number: Number($("#stamp-start").value || 1),
        font_size: Number($("#stamp-size").value || 11),
        skip_first: $("#stamp-skip-first").checked,
        watermark: $("#stamp-watermark").checked ? $("#watermark-text").value : "",
        watermark_color: $("#watermark-color").value,
        watermark_opacity: Number($("#watermark-opacity").value) / 100,
        watermark_size: Number($("#watermark-size").value),
        watermark_angle: Number($("#watermark-angle").value),
        pages: $("#stamp-pages").value.trim() || "all",
      };
    case "metadata":
      return Object.fromEntries(metaFields.map((field) => [field, $(`#meta-${field}`).value]));
    case "rotate":
      return { angle: Number(s.batchRotate) };
    case "images":
      return { format: s.imageFormat, dpi: Number(s.imageDpi), pages: $("#image-pages").value.trim() || "all", ...(toolExtensions["batch:images"]?.options?.() ?? {}) };
    case "extract":
      return {
        mode: s.extractMode,
        layout: s.extractMode === "text" && $("#extract-layout").checked,
        pages: $("#extract-pages").value.trim() || "all",
      };
    case "pdfa":
      return { level: pdfa.level };
    case "ocr":
      if (!state.ocrLanguages.size) throw new Error(t("ocr.errLanguage"));
      return { languages: [...state.ocrLanguages].join("+"), mode: s.ocrMode };
    default:
      // Operations of tools that live in their own files (forms.js: flatten, powerpoint).
      return toolExtensions[`batch:${batchState.op}`]?.options?.() ?? {};
  }
}

async function startBatch() {
  let options;
  let operation = batchState.op;
  try {
    if (workflowState.steps.length) {
      operation = "pipeline";
      options = toolExtensions.workflow.requestOptions();
    } else {
      options = batchOptions();
    }
  } catch (error) {
    showRawMessage(error.message);
    return;
  }
  hideMessage();
  hideResult();
  if (batchState.jobId) await forgetBatchJob();
  const data = new FormData();
  state.files.forEach((entry) => data.append("files", entry.file));
  data.append("operation", operation);
  data.append("options", JSON.stringify(options));
  batchState.starting = true;
  batchState.status = null;
  setBusy(true);
  renderBatch();
  try {
    const response = await api("/api/batch", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("batch.errStart"));
    batchState.jobId = body.job_id;
    batchState.cancelling = false;
    clearPasswords();
    clearFiles(false); // the files now live on the server, in the job
    startBatchPolling();
  } catch (error) {
    showRawMessage(error.message || t("batch.errStart"));
  } finally {
    batchState.starting = false;
    setBusy(false);
    renderAll();
  }
}

function startBatchPolling() {
  stopBatchPolling();
  pollBatch();
  batchState.timer = window.setInterval(pollBatch, 700);
}

function stopBatchPolling() {
  if (batchState.timer) window.clearInterval(batchState.timer);
  batchState.timer = null;
}

async function pollBatch() {
  const id = batchState.jobId;
  if (!id || batchState.polling) return;
  batchState.polling = true;
  try {
    const response = await api(`/api/batch/${encodeURIComponent(id)}`);
    if (id !== batchState.jobId) return;
    if (response.status === 404) {
      batchState.status = { state: "lost", total: 0, done: 0, failed: 0, items: [] };
    } else if (response.ok) {
      batchState.status = await response.json();
    } else {
      return; // a hiccup: try again on the next tick
    }
    if (BATCH_FINAL.has(batchState.status.state)) {
      stopBatchPolling();
      batchState.cancelling = false;
      if (currentTool !== "batch") batchState.unseenDone = true;
    }
    renderBatch();
    updateSubmitState();
  } catch {
    /* offline for a moment: keep polling */
  } finally {
    batchState.polling = false;
  }
}

async function forgetBatchJob() {
  const id = batchState.jobId;
  stopBatchPolling();
  batchState.jobId = null;
  batchState.status = null;
  batchState.cancelling = false;
  batchState.unseenDone = false;
  if (id) await api(`/api/batch/${encodeURIComponent(id)}`, { method: "DELETE" }).catch(() => {});
  renderBatch();
  updateSubmitState();
}

$("#batch-cancel").addEventListener("click", async () => {
  if (!batchState.jobId || batchState.cancelling) return;
  batchState.cancelling = true;
  renderBatch();
  await api(`/api/batch/${encodeURIComponent(batchState.jobId)}/cancel`, { method: "POST" }).catch(() => {});
  pollBatch();
});
$("#batch-dismiss").addEventListener("click", () => { hideResult(); forgetBatchJob(); });
$("#batch-save").addEventListener("click", async () => {
  const id = batchState.jobId;
  if (!id) return;
  hideMessage();
  try {
    const response = await api(`/api/batch/${encodeURIComponent(id)}/result`);
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    }
    const filename = filenameFrom(response);
    const resultId = response.headers.get("x-result-id");
    const detail = batchSummary(batchState.status);
    if (desktopApi() && resultId) {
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
  }
});

function batchSummary(status) {
  if (!status) return "";
  const failed = status.failed || 0;
  const ok = (status.done || 0) - failed;
  const skipped = (status.items || []).filter((item) => item.state === "cancelled" || item.state === "queued").length;
  return t("batch.summary", { ok, failed }) + (skipped ? t("batch.summarySkipped", { skipped }) : "");
}

function batchItemNote(item) {
  if (item.state === "failed") return item.error || t("error.generic");
  if (item.state === "done") return [item.output_name, item.size ? formatBytes(item.size) : ""].filter(Boolean).join(" · ");
  return t(`batch.file.${item.state}`);
}

function renderBatchItems(items) {
  const list = $("#batch-items");
  if (list.children.length !== items.length) {
    list.replaceChildren(...items.map(() => {
      const row = el("li", "batch-item");
      row.append(el("span", "batch-icon"), el("b"), el("small"));
      return row;
    }));
  }
  items.forEach((item, index) => {
    const row = list.children[index];
    const [iconNode, name, note] = row.children;
    if (row.dataset.state !== item.state) {
      row.dataset.state = item.state;
      const glyph = { done: "check", failed: "alert", cancelled: "x" }[item.state];
      iconNode.replaceChildren(...(glyph ? [icon(glyph)] : []));
    }
    if (name.textContent !== item.name) { name.textContent = item.name; name.title = item.name; }
    const text = batchItemNote(item);
    if (note.textContent !== text) { note.textContent = text; note.title = text; }
  });
}

function renderBatch() {
  const status = batchState.status;
  const visible = currentTool === "batch" && (batchState.starting || Boolean(status));
  batchPanel.hidden = !visible;
  document.querySelectorAll("[data-no-batch]").forEach((node) => { node.hidden = currentTool === "batch"; });
  updateBatchBadge();
  if (!visible) return;
  const phase = status ? status.state : "uploading";
  batchPanel.dataset.state = phase;
  const total = status?.total || 0;
  const done = status?.done || 0;
  const active = phase === "queued" || phase === "running";
  let title = phase === "uploading" ? t("batch.uploading") : phase === "lost" ? t("batch.lost") : t(`batch.status.${phase}`);
  if (phase === "running" || (BATCH_FINAL.has(phase) && total)) title += ` · ${t("batch.progress", { done, total })}`;
  $("#batch-state").textContent = title;
  let detail = "";
  if (phase === "running" && status.current) detail = t("batch.current", { name: status.current });
  else if (phase === "queued") detail = t("batch.position", { position: Math.max(0, (status.position || 1) - 1) });
  else if (status && BATCH_FINAL.has(phase) && phase !== "lost") detail = [batchSummary(status), status.error].filter(Boolean).join(" · ");
  $("#batch-detail").textContent = detail;
  $("#batch-detail").title = detail;
  const percent = total ? Math.round((done / total) * 100) : 0;
  $("#batch-bar-fill").style.width = `${percent}%`;
  $("#batch-bar").setAttribute("aria-valuenow", String(percent));
  $("#batch-cancel").hidden = !active;
  $("#batch-cancel").disabled = batchState.cancelling;
  $("#batch-cancel-label").textContent = t(batchState.cancelling ? "batch.cancelling" : "batch.cancel");
  $("#batch-save").hidden = !(phase === "done" || phase === "cancelled");
  $("#batch-dismiss").hidden = !BATCH_FINAL.has(phase);
  renderBatchItems(status?.items || []);
}

// Sidebar badge: "12/40" while running, a check mark once a job ended behind the user's back.
function updateBatchBadge() {
  const status = batchState.status;
  let text = "";
  let done = false;
  if (batchRunning() && status) text = `${status.done}/${status.total}`;
  else if (batchRunning()) text = "…";
  else if (batchState.unseenDone) { text = "✓"; done = true; }
  batchBadge.hidden = !text;
  batchBadge.textContent = text;
  batchBadge.classList.toggle("done", done);
  const label = done ? t("batch.badge.done") : status ? t("batch.badge.running", { done: status.done, total: status.total }) : "";
  batchBadge.title = text ? label : "";
}

/* ───────────── Keyboard shortcuts ───────────── */
document.querySelectorAll(".mod-key").forEach((node) => { node.textContent = isMac ? "⌘" : "Ctrl"; });

document.addEventListener("keydown", (event) => {
  const mod = isMac ? event.metaKey : event.ctrlKey;
  if (mod && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openSearch();
  } else if (mod && event.key === ",") {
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
try { setRail(localStorage.getItem("pavrelio.rail") === "1"); } catch { setRail(false); }
applyLanguage();
showHome();
api("/api/health")
  .then((response) => response.json())
  .then((body) => {
    appVersion = body.version;
    $("#app-version").textContent = t("app.version", { version: appVersion });
    $("#foot-version").textContent = appVersion;
  })
  .catch(() => {});
if (updateToggle.checked) checkForUpdates();
loadStartupFiles();
