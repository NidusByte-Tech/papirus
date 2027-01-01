"use strict";

/* ───────────── Signatures ─────────────
   "Add signature" (a picture stamp), "Digital signature" (PKCS#12, PAdES) and "Verify signatures",
   plus the trusted-certificates list in Settings. Loaded after app.js: it shares app.js's globals
   (state, api, t, el, $, placeBox, parsePageList, ...) and plugs into it through `toolExtensions`.

   Placement coordinates are "displayed points", exactly like Redact and Crop: origin at the top
   left of the visible page (CropBox after /Rotate), y pointing down. A box is {x, y, w, h}. */

const SIG_MIN_PT = 24; // smallest signature box (points)
const SIG_DRAG_PX = 4; // a click that moves less than this places a box
const SIG_TOOLS = ["sign", "digisign"];

state.settings.signSource ||= "draw";
state.settings.digiType ||= "approval";
state.settings.digiLook ||= "text";

const sig = {
  image: null, // { blob, url, width, height }: the prepared signature picture
  nextToken: 0, // the newest preparation request wins
  working: false,
  uploadFile: null,
  strokes: [],
  stroke: null,
  timer: 0,
  docId: null,
  page: 1,
  geometry: new Map(), // "docId:page" -> { width, height, rotate }
  pending: new Set(),
  boxes: [], // { id, page, x, y, w, h, scope: "page" | "all" | "pages", pages: [] }
  selected: null,
  nextId: 1,
  drag: null,
  existing: new Map(), // docId -> number of digital signatures already in the file
  verify: null, // report of /api/verify
  verifyFile: null, // id of the file the report belongs to
  verifying: false,
  trust: null, // last answer of /api/settings/trust
  trustStatus: null, // { key, params, warn }
};

const isSignTool = () => SIG_TOOLS.includes(currentTool);
const digitalVisible = () => currentTool === "digisign" && $("#dsig-visible").checked;
const sigNeedsImage = () => currentTool === "sign" || (digitalVisible() && state.settings.digiLook === "image");
const sigNeedsPlacement = () => currentTool === "sign" || digitalVisible();

function sigDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

/* ───────────── Panel visibility ───────────── */
function syncSignPanels() {
  $("#dsig-look").hidden = !$("#dsig-visible").checked;
  $("#dsig-tsa-fields").hidden = !$("#dsig-tsa-on").checked;
  $("#sig-maker").hidden = !isSignTool() || !sigNeedsImage();
  $("#sig-place").hidden = !isSignTool() || !sigNeedsPlacement();
  document.querySelectorAll("[data-sig-source]").forEach((pane) => {
    pane.hidden = pane.dataset.sigSource !== state.settings.signSource;
  });
  document.querySelectorAll("[data-sign-only]").forEach((node) => {
    node.hidden = node.dataset.signOnly !== currentTool;
  });
  document.querySelectorAll("[data-dsig-only]").forEach((node) => {
    node.hidden = node.dataset.dsigOnly !== state.settings.digiType;
  });
  $("#sig-caption-field").hidden = !$("#sig-caption-on").checked;
  $("#sig-hint").textContent = t(currentTool === "sign" ? "sigplace.hint" : "sigplace.hintOne");
}

/* ───────────── Signature picture: drawing ───────────── */
const sigCanvas = $("#sig-canvas");
const sigCtx = sigCanvas.getContext("2d");

function sigPoint(event) {
  const bounds = sigCanvas.getBoundingClientRect();
  return {
    x: ((event.clientX - bounds.left) * sigCanvas.width) / bounds.width,
    y: ((event.clientY - bounds.top) * sigCanvas.height) / bounds.height,
    p: event.pointerType === "pen" && event.pressure > 0 ? event.pressure : 0.5,
  };
}

const sigMid = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });

// Pen pressure thickens the line a little; a mouse draws one steady width.
function sigWidth(stroke, point) {
  return stroke.pen ? stroke.width * (0.45 + 1.1 * point.p) : stroke.width;
}

// Smooth strokes: quadratic curves through the midpoints of consecutive points.
function sigPaint(stroke) {
  const points = stroke.points;
  sigCtx.strokeStyle = stroke.color;
  sigCtx.fillStyle = stroke.color;
  sigCtx.lineCap = "round";
  sigCtx.lineJoin = "round";
  if (points.length === 1) {
    sigCtx.beginPath();
    sigCtx.arc(points[0].x, points[0].y, sigWidth(stroke, points[0]) / 2, 0, Math.PI * 2);
    sigCtx.fill();
    return;
  }
  for (let index = 1; index < points.length; index += 1) {
    const from = index === 1 ? points[0] : sigMid(points[index - 2], points[index - 1]);
    const to = sigMid(points[index - 1], points[index]);
    sigCtx.lineWidth = sigWidth(stroke, points[index]);
    sigCtx.beginPath();
    sigCtx.moveTo(from.x, from.y);
    sigCtx.quadraticCurveTo(points[index - 1].x, points[index - 1].y, to.x, to.y);
    sigCtx.stroke();
  }
  const last = points[points.length - 1];
  const before = sigMid(points[points.length - 2], last);
  sigCtx.lineWidth = sigWidth(stroke, last);
  sigCtx.beginPath();
  sigCtx.moveTo(before.x, before.y);
  sigCtx.lineTo(last.x, last.y);
  sigCtx.stroke();
}

function sigRedraw() {
  sigCtx.clearRect(0, 0, sigCanvas.width, sigCanvas.height);
  sig.strokes.forEach(sigPaint);
  if (sig.stroke) sigPaint(sig.stroke);
  const empty = !sig.strokes.length && !sig.stroke;
  $("#sig-canvas-hint").hidden = !empty;
  $("#sig-undo").disabled = !sig.strokes.length;
  $("#sig-clear").disabled = !sig.strokes.length;
}

sigCanvas.addEventListener("pointerdown", (event) => {
  if (event.button > 0 || sig.stroke) return;
  event.preventDefault();
  sigCanvas.setPointerCapture(event.pointerId);
  sig.stroke = {
    id: event.pointerId,
    color: $("#sig-color").value,
    width: Number($("#sig-width").value) || 6,
    pen: event.pointerType === "pen",
    points: [sigPoint(event)],
  };
  sigRedraw();
});
sigCanvas.addEventListener("pointermove", (event) => {
  if (!sig.stroke || event.pointerId !== sig.stroke.id) return;
  const events = event.getCoalescedEvents ? event.getCoalescedEvents() : [event];
  (events.length ? events : [event]).forEach((item) => {
    const point = sigPoint(item);
    const last = sig.stroke.points[sig.stroke.points.length - 1];
    if (Math.hypot(point.x - last.x, point.y - last.y) >= 1.5) sig.stroke.points.push(point);
  });
  sigRedraw();
});
function sigFinishStroke(event, cancel) {
  if (!sig.stroke || event.pointerId !== sig.stroke.id) return;
  if (!cancel) sig.strokes.push(sig.stroke);
  sig.stroke = null;
  sigRedraw();
  sigSchedule(300);
}
sigCanvas.addEventListener("pointerup", (event) => sigFinishStroke(event, false));
sigCanvas.addEventListener("pointercancel", (event) => sigFinishStroke(event, true));
$("#sig-undo").addEventListener("click", () => {
  sig.strokes.pop();
  sigRedraw();
  sigSchedule(0);
});
$("#sig-clear").addEventListener("click", () => {
  sig.strokes = [];
  sigRedraw();
  sigSchedule(0);
});

/* ───────────── Signature picture: preparing the PNG ───────────── */
function sigStatus() {
  const text = $("#sig-status");
  if (sig.working) text.textContent = t("sigmaker.working");
  else text.textContent = sig.image ? t("sigmaker.ready") : t("sigmaker.empty");
  const preview = $("#sig-preview");
  preview.hidden = !sig.image;
  if (sig.image) preview.src = sig.image.url;
}

function sigSetImage(image) {
  sig.working = false;
  if (sig.image) URL.revokeObjectURL(sig.image.url);
  sig.image = image;
  sigStatus();
  renderSigPlace();
  updateSubmitState();
}

async function sigPrepare() {
  const mine = ++sig.nextToken; // an older request still in flight is ignored from now on
  const source = state.settings.signSource;
  const mode = source === "type" ? "text" : source;
  const data = new FormData();
  data.append("mode", mode);
  if (mode === "draw") {
    if (!sig.strokes.length) return sigSetImage(null);
    const blob = await new Promise((resolve) => sigCanvas.toBlob(resolve, "image/png"));
    data.append("file", blob, "signature.png");
  } else if (mode === "text") {
    const name = $("#sig-name-text").value.trim();
    if (!name) return sigSetImage(null);
    data.append("name", name);
    data.append("color", $("#sig-type-color").value);
  } else {
    if (!sig.uploadFile) return sigSetImage(null);
    data.append("file", sig.uploadFile);
  }
  sig.working = true;
  sigStatus();
  try {
    const response = await api("/api/sign/image", { method: "POST", body: data });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    }
    const blob = await response.blob();
    if (mine !== sig.nextToken) return undefined;
    const url = URL.createObjectURL(blob);
    const size = await new Promise((resolve) => {
      const probe = new Image();
      probe.onload = () => resolve({ width: probe.naturalWidth || 3, height: probe.naturalHeight || 1 });
      probe.onerror = () => resolve({ width: 3, height: 1 });
      probe.src = url;
    });
    if (mine !== sig.nextToken) {
      URL.revokeObjectURL(url);
      return undefined;
    }
    hideMessage();
    return sigSetImage({ blob, url, ...size });
  } catch (error) {
    if (mine !== sig.nextToken) return undefined;
    showRawMessage(error.message);
    return sigSetImage(null);
  }
}
function sigSchedule(delay) {
  window.clearTimeout(sig.timer);
  sig.timer = window.setTimeout(sigPrepare, delay);
}

$("#sig-name-text").addEventListener("input", () => sigSchedule(350));
$("#sig-type-color").addEventListener("input", () => sigSchedule(350));
$("#sig-upload").addEventListener("change", () => {
  sig.uploadFile = $("#sig-upload").files[0] || null;
  sigSchedule(0);
});

document.querySelectorAll('[data-setting="signSource"] [data-value]').forEach((button) => {
  button.addEventListener("click", () => sigSchedule(0));
});

/* ───────────── Placement on the page ───────────── */
function sigSyncDocument(meta) {
  const id = meta ? meta.docId : null;
  if (sig.docId === id) return;
  sig.docId = id;
  sig.boxes = [];
  sig.selected = null;
  sig.page = 1;
  sig.geometry.clear();
}

function sigVisibleOn(box, page) {
  if (box.scope === "all") return true;
  if (box.scope === "pages") return box.pages.includes(page);
  return box.page === page;
}

function sigScopeText(box) {
  if (box.scope === "all") return t("sigplace.scopeShortAll");
  if (box.scope === "pages") return t("sigplace.scopeShortPages", { pages: compactPages(box.pages) });
  return t("sigplace.scopeShortPage", { page: box.page });
}

async function loadSigGeometry(key, docId, page) {
  if (sig.pending.has(key)) return;
  sig.pending.add(key);
  try {
    const response = await api(`/api/documents/${encodeURIComponent(docId)}/pages/${page}/geometry`);
    if (response.ok) sig.geometry.set(key, await response.json());
  } catch { /* the page stays without an overlay */ }
  sig.pending.delete(key);
  renderSigPlace();
}

const sigBox = (id) => sig.boxes.find((box) => box.id === id);

function sigBoxNode(box, geometry, index) {
  const node = el("div", `sig-box${box.id === sig.selected ? " selected" : ""}`);
  node.tabIndex = 0;
  node.dataset.id = String(box.id);
  node.setAttribute("role", "button");
  node.setAttribute("aria-label", t("sigplace.box", { n: index + 1 }));
  placeBox(node, geometry, { x0: box.x, y0: box.y, x1: box.x + box.w, y1: box.y + box.h });
  if (sig.image) {
    const picture = el("img");
    picture.src = sig.image.url;
    picture.alt = "";
    picture.draggable = false;
    node.append(picture);
  } else if (currentTool === "digisign") {
    node.append(el("span", "sig-box-text", t("digisign.lookText")));
  }
  node.append(el("span", "sig-handle"));
  return node;
}

function renderSigPlace() {
  const meta = isSignTool() && sigNeedsPlacement() ? sigDocument() : null;
  sigSyncDocument(meta);
  const viewer = $("#sig-viewer");
  viewer.hidden = !meta;
  const single = currentTool === "digisign";
  let note = "";
  if (!meta) note = "";
  else if (sigNeedsImage() && !sig.image) note = t("sigplace.needImage");
  else if (!sig.boxes.length) note = t("sigplace.needBox");
  $("#sig-none").textContent = note;
  renderSigList(single);
  if (!meta) return;

  const total = meta.pages || 1;
  sig.page = Math.min(Math.max(sig.page, 1), total);
  const pageInput = $("#sig-page");
  if (document.activeElement !== pageInput) pageInput.value = String(sig.page);
  pageInput.max = String(total);
  $("#sig-page-total").textContent = `/ ${total}`;
  $("#sig-prev").disabled = sig.page <= 1;
  $("#sig-next").disabled = sig.page >= total;
  const key = `${meta.docId}:${sig.page}`;
  const image = $("#sig-page-image");
  if (image.dataset.key !== key) {
    image.dataset.key = key;
    image.src = `/api/documents/${encodeURIComponent(meta.docId)}/pages/${sig.page}/thumbnail?width=640`;
  }
  const layer = $("#sig-layer");
  layer.replaceChildren();
  const here = sig.boxes.filter((box) => sigVisibleOn(box, sig.page));
  $("#sig-caption").textContent = t("sigplace.caption", { page: sig.page, count: here.length });
  const geometry = sig.geometry.get(key);
  if (!geometry) {
    loadSigGeometry(key, meta.docId, sig.page);
    return;
  }
  image.style.aspectRatio = `${geometry.width} / ${geometry.height}`;
  here.forEach((box) => layer.append(sigBoxNode(box, geometry, sig.boxes.indexOf(box))));
}

function renderSigList(single) {
  const list = $("#sig-boxes");
  list.replaceChildren();
  list.hidden = single || !sig.boxes.length;
  const selected = sigBox(sig.selected);
  $("#sig-scope-box").hidden = currentTool !== "sign" || !selected;
  if (selected) {
    $("#sig-scope").value = selected.scope;
    $("#sig-scope-pages-field").hidden = selected.scope !== "pages";
    const input = $("#sig-scope-pages");
    if (document.activeElement !== input) input.value = selected.pages.length ? compactPages(selected.pages) : input.value;
  }
  if (single) return;
  sig.boxes.forEach((box, index) => {
    const item = el("li", `redact-item${box.id === sig.selected ? " selected" : ""}`);
    const text = el("button", "sig-item-text");
    text.type = "button";
    text.append(el("b", "", t("sigplace.item", { n: index + 1, scope: sigScopeText(box) })));
    text.addEventListener("click", () => {
      sig.selected = box.id;
      sig.page = box.page;
      renderSigPlace();
    });
    const remove = iconButton("x", t("sigplace.remove"), () => {
      sig.boxes = sig.boxes.filter((other) => other.id !== box.id);
      if (sig.selected === box.id) sig.selected = null;
      renderSigPlace();
      updateSubmitState();
    }, false, "danger");
    item.append(text, remove);
    list.append(item);
  });
}

const sigStage = $("#sig-stage");

function sigGeometry() {
  const meta = sigDocument();
  return meta ? sig.geometry.get(`${meta.docId}:${sig.page}`) : null;
}

function sigStagePoint(event, geometry) {
  const bounds = sigStage.getBoundingClientRect();
  return {
    x: Math.min(Math.max((event.clientX - bounds.left) / bounds.width, 0), 1) * geometry.width,
    y: Math.min(Math.max((event.clientY - bounds.top) / bounds.height, 0), 1) * geometry.height,
    px: event.clientX,
    py: event.clientY,
  };
}

function sigAddBox(point, geometry) {
  const lines = currentTool === "sign"
    ? ($("#sig-caption-on").checked && $("#sig-caption-text").value.trim() ? 1 : 0) + ($("#sig-caption-date").checked ? 1 : 0)
    : (sigNeedsImage() ? Number($("#dsig-show-name").checked) + Number($("#dsig-show-date").checked) : 0);
  const aspect = sig.image ? sig.image.width / sig.image.height : 3;
  let width = Math.min(Math.max(geometry.width * 0.38, 90), geometry.width - 4);
  let height = (width / aspect) * (1 + 0.3 * lines);
  if (height > geometry.height * 0.5) {
    height = geometry.height * 0.5;
    width = (height / (1 + 0.3 * lines)) * aspect;
  }
  const box = {
    id: sig.nextId++,
    page: sig.page,
    x: Math.min(Math.max(point.x - width / 2, 0), geometry.width - width),
    y: Math.min(Math.max(point.y - height / 2, 0), geometry.height - height),
    w: width,
    h: height,
    scope: "page",
    pages: [],
  };
  if (currentTool === "digisign") sig.boxes = [box];
  else sig.boxes.push(box);
  sig.selected = box.id;
  hideMessage();
}

sigStage.addEventListener("pointerdown", (event) => {
  if (event.button > 0) return;
  const geometry = sigGeometry();
  if (!geometry) return;
  const node = event.target.closest(".sig-box");
  const start = sigStagePoint(event, geometry);
  const box = node ? sigBox(Number(node.dataset.id)) : null;
  event.preventDefault();
  sigStage.setPointerCapture(event.pointerId);
  if (box) {
    sig.selected = box.id;
    node.focus({ preventScroll: true });
    const mode = event.target.classList.contains("sig-handle") ? "resize" : "move";
    sig.drag = { mode, id: event.pointerId, box, node, geometry, start, origin: { x: box.x, y: box.y, w: box.w, h: box.h } };
  } else {
    sig.drag = { mode: "create", id: event.pointerId, geometry, start };
  }
});
sigStage.addEventListener("pointermove", (event) => {
  const drag = sig.drag;
  if (!drag || event.pointerId !== drag.id || drag.mode === "create") return;
  const bounds = sigStage.getBoundingClientRect();
  const scale = drag.geometry.width / bounds.width;
  const dx = (event.clientX - drag.start.px) * scale;
  const dy = (event.clientY - drag.start.py) * scale;
  const { box, origin, geometry } = drag;
  if (drag.mode === "move") {
    box.x = Math.min(Math.max(origin.x + dx, 0), geometry.width - box.w);
    box.y = Math.min(Math.max(origin.y + dy, 0), geometry.height - box.h);
  } else {
    const ratio = origin.w / origin.h;
    let width = Math.max(origin.w + dx, SIG_MIN_PT);
    width = Math.min(width, geometry.width - box.x, (geometry.height - box.y) * ratio);
    box.w = Math.max(width, SIG_MIN_PT);
    box.h = box.w / ratio;
  }
  placeBox(drag.node, geometry, { x0: box.x, y0: box.y, x1: box.x + box.w, y1: box.y + box.h });
});
function sigFinishDrag(event, cancel) {
  const drag = sig.drag;
  if (!drag || event.pointerId !== drag.id) return;
  sig.drag = null;
  if (!cancel && drag.mode === "create") {
    const moved = Math.hypot(event.clientX - drag.start.px, event.clientY - drag.start.py);
    if (moved < SIG_DRAG_PX) sigAddBox(drag.start, drag.geometry);
  }
  renderSigPlace();
  updateSubmitState();
}
sigStage.addEventListener("pointerup", (event) => sigFinishDrag(event, false));
sigStage.addEventListener("pointercancel", (event) => sigFinishDrag(event, true));
sigStage.addEventListener("keydown", (event) => {
  const node = event.target.closest?.(".sig-box");
  const box = node ? sigBox(Number(node.dataset.id)) : null;
  const geometry = sigGeometry();
  if (!box || !geometry) return;
  const step = event.shiftKey ? 10 : 1;
  const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
  if (moves[event.key]) {
    event.preventDefault();
    box.x = Math.min(Math.max(box.x + moves[event.key][0], 0), geometry.width - box.w);
    box.y = Math.min(Math.max(box.y + moves[event.key][1], 0), geometry.height - box.h);
  } else if (event.key === "Delete" || event.key === "Backspace") {
    event.preventDefault();
    sig.boxes = sig.boxes.filter((other) => other.id !== box.id);
    sig.selected = null;
  } else {
    return;
  }
  renderSigPlace();
  updateSubmitState();
  sigStage.querySelector(`.sig-box[data-id="${sig.selected}"]`)?.focus({ preventScroll: true });
});

$("#sig-prev").addEventListener("click", () => { sig.page -= 1; renderSigPlace(); });
$("#sig-next").addEventListener("click", () => { sig.page += 1; renderSigPlace(); });
$("#sig-page").addEventListener("input", () => {
  const value = Number.parseInt($("#sig-page").value, 10);
  if (Number.isFinite(value)) {
    sig.page = value;
    renderSigPlace();
  }
});
$("#sig-page").addEventListener("blur", () => { $("#sig-page").value = String(sig.page); });
$("#sig-page-image").addEventListener("load", renderSigPlace);

$("#sig-scope").addEventListener("change", () => {
  const box = sigBox(sig.selected);
  if (!box) return;
  box.scope = $("#sig-scope").value;
  if (box.scope === "pages") {
    $("#sig-scope-pages").value = box.pages.length ? compactPages(box.pages) : String(box.page);
    $("#sig-scope-pages").dispatchEvent(new Event("input"));
  }
  renderSigPlace();
  updateSubmitState();
});
$("#sig-scope-pages").addEventListener("input", () => {
  const box = sigBox(sig.selected);
  if (!box || box.scope !== "pages") return;
  const total = sigDocument()?.pages || 1;
  box.pages = parsePageList($("#sig-scope-pages").value, total) || [];
  $("#sig-scope-pages").setAttribute("aria-invalid", String(!box.pages.length));
  updateSubmitState();
});

/* ───────────── Existing signatures warning (visual signature) ───────────── */
async function sigCheckExisting() {
  const warning = $("#sig-replaces");
  const meta = currentTool === "sign" ? sigDocument() : null;
  if (!meta) {
    warning.hidden = true;
    return;
  }
  if (!sig.existing.has(meta.docId)) {
    sig.existing.set(meta.docId, 0);
    try {
      const response = await api(`/api/verify?document_id=${encodeURIComponent(meta.docId)}`);
      if (response.ok) sig.existing.set(meta.docId, (await response.json()).count || 0);
    } catch { /* no warning then */ }
  }
  const count = sig.existing.get(meta.docId) || 0;
  warning.hidden = !count;
  $("#sig-replaces-text").textContent = t("sigmaker.replaces", { count });
}

/* ───────────── Request building ───────────── */
function sigPlacements() {
  const round = (value) => Math.round(value * 100) / 100;
  const out = [];
  sig.boxes.forEach((box) => {
    const rect = { x: round(box.x), y: round(box.y), w: round(box.w), h: round(box.h) };
    if (box.scope === "all") out.push({ page: "all", ...rect });
    else if (box.scope === "pages") box.pages.forEach((page) => out.push({ page, ...rect }));
    else out.push({ page: box.page, ...rect });
  });
  return out;
}

function signReady() {
  const placed = sig.boxes.length > 0 && sig.boxes.every((box) => box.scope !== "pages" || box.pages.length);
  if (currentTool === "sign") return Boolean(sig.image) && placed;
  const hasCert = Boolean($("#dsig-cert").files[0]);
  const tsaOk = !$("#dsig-tsa-on").checked || Boolean($("#dsig-tsa-url").value.trim());
  const lookOk = !digitalVisible() || (placed && (!sigNeedsImage() || Boolean(sig.image)));
  return hasCert && tsaOk && lookOk;
}

function signBuild(data) {
  if (currentTool === "sign") {
    data.append("image", sig.image.blob, "signature.png");
    data.append("placements", JSON.stringify(sigPlacements()));
    if ($("#sig-caption-on").checked && $("#sig-caption-text").value.trim()) data.append("name", $("#sig-caption-text").value.trim());
    data.append("show_date", String($("#sig-caption-date").checked));
    return;
  }
  const certificate = $("#dsig-cert").files[0];
  if (!certificate) throw new Error(t("digisign.errCert"));
  if ($("#dsig-tsa-on").checked && !$("#dsig-tsa-url").value.trim()) throw new Error(t("digisign.errTsa"));
  data.append("certificate", certificate);
  data.append("password", $("#dsig-password").value);
  data.append("reason", $("#dsig-reason").value);
  data.append("location", $("#dsig-location").value);
  data.append("contact", $("#dsig-contact").value);
  data.append("certify", String(state.settings.digiType === "certify"));
  data.append("permission", $("#dsig-permission").value);
  if ($("#dsig-tsa-on").checked) data.append("timestamp_url", $("#dsig-tsa-url").value.trim());
  if (digitalVisible()) {
    const [placement] = sigPlacements();
    data.append("placement", JSON.stringify(placement));
    if (sigNeedsImage()) data.append("image", sig.image.blob, "signature.png");
    data.append("show_name", String($("#dsig-show-name").checked));
    data.append("show_date", String($("#dsig-show-date").checked));
  }
  // The request now holds the password; the field is emptied right away, whatever happens next.
  signClearSecrets(false);
}

// The password (and, after a successful run, the certificate file) never stays on screen.
function signClearSecrets(withFile = true) {
  const password = $("#dsig-password");
  password.value = "";
  password.type = "password";
  if (withFile) {
    $("#dsig-cert").value = "";
    syncFilePick($("#dsig-cert"));
  }
  updateSubmitState();
}

function signDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-papirus-sign") || ""); } catch { /* no report */ }
  if (!report) return "";
  if (currentTool === "sign") {
    return t("sign.result", { count: report.placements, pages: report.pages })
      + (report.replaced_signatures ? t("sign.replaced", { count: report.replaced_signatures }) : "");
  }
  return t("digisign.result", {
    field: report.field,
    kind: report.certified ? t("digisign.resultCertified") : "",
    visible: report.visible ? t("digisign.resultVisible") : "",
    stamp: report.timestamped ? t("digisign.resultStamp") : "",
  });
}

function signSelect(previous) {
  if (previous !== currentTool && SIG_TOOLS.includes(previous)) {
    sig.boxes = [];
    sig.selected = null;
  }
  syncSignPanels();
  sigRedraw();
  sigStatus();
  sigCheckExisting();
}

function signRender() {
  syncSignPanels();
  renderSigPlace();
  sigCheckExisting();
}

function signSync() {
  syncSignPanels();
  renderSigPlace();
  updateSubmitState();
}

function signLanguage() {
  syncSignPanels();
  sigStatus();
  renderVerify();
  renderTrust();
  sigCheckExisting();
}

["#dsig-visible", "#dsig-tsa-on"].forEach((selector) => $(selector).addEventListener("change", signSync));
["#dsig-cert", "#dsig-tsa-url"].forEach((selector) => $(selector).addEventListener("input", updateSubmitState));
$("#dsig-cert").addEventListener("change", updateSubmitState);
["#sig-caption-on", "#sig-caption-date", "#dsig-show-name", "#dsig-show-date"].forEach((selector) => $(selector).addEventListener("change", signSync));

/* ───────────── Verify signatures ───────────── */
function verifyDate(iso) {
  const moment = iso ? new Date(iso) : null;
  if (!moment || Number.isNaN(moment.getTime())) return "";
  return moment.toLocaleString(I18N.locale(), { dateStyle: "medium", timeStyle: "short" });
}

function verifyRow(label, value, className = "") {
  const row = el("div", `verify-row ${className}`.trim());
  row.append(el("dt", "", label), el("dd", "", value));
  return row;
}

function verifyParty(party) {
  const parts = [party.cn, party.o].filter(Boolean);
  return parts.length ? parts.join(" · ") : party.subject || "";
}

function verifyCard(item) {
  const card = el("article", `verify-card ${item.verdict}`);
  const head = el("header", "verify-card-head");
  head.append(el("strong", "verify-verdict", t(`verify.verdict.${item.verdict}`)));
  const title = item.type === "timestamp" ? t("verify.timestampCard") : item.signer.name || t("verify.unknownSigner");
  const sub = [item.field, t(`verify.kind.${item.kind}`)].filter(Boolean).join(" · ");
  head.append(el("h3", "", title), el("small", "muted", sub));
  card.append(head);

  const rows = el("dl", "verify-rows");
  rows.append(verifyRow(t("verify.row.signer"), verifyParty(item.signer) || "—"));
  rows.append(verifyRow(t("verify.row.issuer"), verifyParty(item.issuer) || "—"));
  if (item.signing_time) rows.append(verifyRow(t("verify.row.signingTime"), verifyDate(item.signing_time)));
  if (item.timestamp_time) {
    const stamp = verifyDate(item.timestamp_time);
    rows.append(verifyRow(t("verify.row.timestamp"), item.timestamp_trusted === false ? `${stamp} (${t("verify.note.timestamp_untrusted")})` : stamp));
  }
  rows.append(verifyRow(t("verify.row.integrity"), t(`verify.integrity.${item.integrity}`), item.integrity === "valid" ? "ok" : "bad"));
  const coverage = [t(`verify.coverage.${item.coverage}`)];
  if (item.coverage === "revision") {
    const later = t(`verify.later.${item.later_changes}`);
    if (later) coverage.push(later);
    if (item.docmdp_ok === true && item.later_changes !== "none") coverage.push(t("verify.docmdpOk"));
    if (item.docmdp_ok === false) coverage.push(t("verify.docmdpBad"));
  }
  rows.append(verifyRow(t("verify.row.coverage"), coverage.join(" ")));
  let kind = t(`verify.kind.${item.kind}`);
  if (item.docmdp_level) kind += ` · ${t(`verify.level.${item.docmdp_level}`)}`;
  rows.append(verifyRow(t("verify.row.kind"), kind));
  const trustText = item.trusted ? t("verify.trust.trusted") : t(`verify.trust.${item.trust_problem || "not_trusted"}`);
  rows.append(verifyRow(t("verify.row.trust"), trustText, item.trusted ? "ok" : "warn"));
  rows.append(verifyRow(t("verify.row.revocation"), t(`verify.revocation.${item.revocation}`)));
  if (item.certificate_valid_from) {
    rows.append(verifyRow(t("verify.row.certificate"), `${verifyDate(item.certificate_valid_from)} – ${verifyDate(item.certificate_valid_to)}`));
  }
  rows.append(verifyRow(t("verify.row.technical"), [item.profile, item.digest].filter(Boolean).join(" · ") || "—"));
  card.append(rows);

  const problems = item.reasons.map((reason) => t(`verify.reason.${reason}`));
  if (item.notes.includes("later_unchecked")) problems.push(t("verify.note.later_unchecked"));
  if (problems.length) {
    const list = el("ul", "verify-problems");
    problems.forEach((text) => list.append(el("li", "", text)));
    card.append(list);
  }
  return card;
}

function renderVerify() {
  const results = $("#verify-results");
  results.replaceChildren();
  const summary = $("#verify-summary");
  const trustNote = $("#verify-trust-note");
  const report = currentFileMatchesVerify() ? sig.verify : null;
  $("#verify-save").hidden = !report || Boolean(desktopApi());
  trustNote.hidden = !report;
  if (sig.verifying) {
    summary.textContent = t("verify.running");
    return;
  }
  if (!report) {
    summary.textContent = t("verify.empty");
    return;
  }
  trustNote.textContent = t("verify.trustStore", { mozilla: report.trust.mozilla_roots, user: report.trust.user_roots });
  if (!report.signatures.length) {
    summary.textContent = report.message || t("verify.empty");
    return;
  }
  summary.textContent = t("verify.summary", { count: report.signatures.length })
    + (report.truncated ? t("verify.truncated", { max: report.signatures.length }) : "");
  report.signatures.forEach((item) => results.append(verifyCard(item)));
}

function currentFileMatchesVerify() {
  const entry = state.files[0];
  return Boolean(entry && sig.verify && sig.verifyFile === entry.id);
}

async function verifySubmit() {
  const entry = state.files[0];
  if (!entry) return;
  const data = new FormData();
  data.append("file", entry.file);
  hideMessage();
  hideResult();
  sig.verifying = true;
  setBusy(true);
  renderVerify();
  try {
    const response = await api("/api/verify", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    sig.verify = body;
    sig.verifyFile = entry.id;
  } catch (error) {
    sig.verify = null;
    showRawMessage(error.message);
  } finally {
    sig.verifying = false;
    setBusy(false);
    renderVerify();
  }
}

$("#verify-save").addEventListener("click", () => {
  if (!sig.verify) return;
  downloadBlob(new Blob([JSON.stringify(sig.verify, null, 2)], { type: "application/json" }), t("verify.reportName"));
});
$("#verify-trust").addEventListener("click", () => {
  openSettings();
  window.setTimeout(() => $("#settings-trust-group").scrollIntoView({ block: "start" }), 60);
});

/* ───────────── Trusted certificates (Settings) ───────────── */
function setTrustStatus(key, params = {}, warn = false) {
  sig.trustStatus = key ? { key, params, warn } : null;
  renderTrustStatus();
}

function renderTrustStatus() {
  const node = $("#trust-status");
  node.textContent = sig.trustStatus ? t(sig.trustStatus.key, sig.trustStatus.params) : "";
  node.classList.toggle("warn", Boolean(sig.trustStatus?.warn));
  node.classList.toggle("ok", Boolean(sig.trustStatus && !sig.trustStatus.warn));
}

function renderTrust() {
  const list = $("#trust-list");
  list.replaceChildren();
  const data = sig.trust;
  $("#trust-builtin").textContent = data ? t("trust.builtin", { count: data.mozilla_roots }) : "";
  renderTrustStatus();
  if (!data) return;
  if (!data.certificates.length) {
    list.append(el("li", "trust-empty muted", t("trust.none")));
    return;
  }
  data.certificates.forEach((certificate) => {
    const item = el("li", "trust-item");
    const text = el("div", "trust-text");
    const detail = [certificate.self_signed ? t("trust.selfSigned") : t("trust.issuedBy", { issuer: certificate.issuer }), t("trust.validTo", { date: verifyDate(certificate.not_after) })];
    text.append(el("b", "", certificate.subject), el("small", "", detail.join(" · ")));
    text.title = certificate.subject_full || certificate.subject;
    const remove = el("button", "ghost-button danger", t("trust.remove"));
    remove.type = "button";
    remove.addEventListener("click", () => removeTrust(certificate.id));
    item.append(text, remove);
    list.append(item);
  });
}

async function loadTrust() {
  try {
    const response = await api("/api/settings/trust");
    if (response.ok) sig.trust = await response.json();
  } catch { /* the list stays as it was */ }
  renderTrust();
}

async function trustRequest(options, url = "/api/settings/trust") {
  const response = await api(url, options);
  if (response.status === 204) return {};
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
  return body;
}

async function removeTrust(identifier) {
  try {
    await trustRequest({ method: "DELETE" }, `/api/settings/trust/${encodeURIComponent(identifier)}`);
    setTrustStatus(null);
  } catch (error) {
    sig.trustStatus = null;
    $("#trust-status").textContent = error.message;
    $("#trust-status").classList.add("warn");
  }
  await loadTrust();
}

$("#trust-add").addEventListener("click", () => $("#trust-file").click());
$("#trust-file").addEventListener("change", async () => {
  const file = $("#trust-file").files[0];
  $("#trust-file").value = "";
  if (!file) return;
  const data = new FormData();
  data.append("file", file);
  try {
    const body = await trustRequest({ method: "POST", body: data });
    sig.trust = { ...(sig.trust || {}), certificates: body.certificates };
    if (body.added.length) setTrustStatus("trust.added", { count: body.added.length });
    else setTrustStatus("trust.alreadyThere");
    await loadTrust();
  } catch (error) {
    sig.trustStatus = null;
    $("#trust-status").textContent = error.message;
    $("#trust-status").classList.add("warn");
  }
});

/* ───────────── Registration ───────────── */
const signHooks = { select: signSelect, ready: signReady, build: signBuild, detail: signDetail };
toolExtensions.sign = { ...signHooks, render: signRender, sync: signSync, language: signLanguage, clearSecrets: () => signClearSecrets(true) };
toolExtensions.digisign = { ...signHooks };
toolExtensions.verify = {
  select: () => { signSelect(); renderVerify(); },
  render: () => { if (currentTool === "verify") renderVerify(); },
  ready: () => Boolean(state.files.length) && !sig.verifying,
  submit: verifySubmit,
  settings: loadTrust,
};

sigRedraw();
sigStatus();
syncSettings();
