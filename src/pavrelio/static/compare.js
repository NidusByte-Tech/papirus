"use strict";

/* ───────────── Compare PDFs ─────────────
   Two files (the first is the old version, the second the new one) are compared on the server
   (`/api/compare`); this file shows the answer: a summary, a clickable list of changes and the two
   pages side by side with the changes outlined (red = deleted, green = inserted, yellow = visual
   difference). Boxes are in "displayed points" like Redact, Crop and Sign, so `placeBox` positions
   them over the page pictures. Loaded after app.js; it plugs in through `toolExtensions`. */

state.settings.compareMode ||= "both";
state.settings.compareSens ||= "40";

const cmp = {
  report: null,
  key: "",
  running: false,
  pair: 0, // index in report.pairs
  selected: null, // change id
  geometry: new Map(), // "docId:page" -> { width, height, rotate }
  pending: new Set(),
};

function cmpMetas() {
  const metas = state.files.slice(0, 2).map((entry) => state.metadata.get(entry.id));
  if (metas.length < 2 || metas.some((meta) => meta?.status !== "ready")) return null;
  return { old: metas[0], new: metas[1] };
}

function cmpKey() {
  const ids = state.files.slice(0, 2).map((entry) => entry.id).join(",");
  return `${ids}|${state.settings.compareMode}|${$("#cmp-pages").value.trim()}|${state.settings.compareSens}`;
}

function cmpRequest() {
  const data = new FormData();
  state.files.slice(0, 2).forEach((entry, index) => {
    const meta = state.metadata.get(entry.id);
    const side = index === 0 ? "old" : "new";
    if (meta?.docId) data.append(`${side}_id`, meta.docId);
    else data.append(side, entry.file);
  });
  data.append("mode", state.settings.compareMode);
  data.append("pages", $("#cmp-pages").value.trim() || "all");
  data.append("tolerance", state.settings.compareSens);
  return data;
}

async function cmpRun() {
  hideMessage();
  hideResult();
  cmp.running = true;
  setBusy(true);
  showMessage("compare.working");
  try {
    const key = cmpKey();
    const response = await api("/api/compare", { method: "POST", body: cmpRequest() });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    cmp.report = body;
    cmp.key = key;
    cmp.selected = null;
    const first = body.pairs.findIndex((pair) => pair.status !== "same");
    cmp.pair = Math.max(first, 0);
    hideMessage();
  } catch (error) {
    cmp.report = null;
    showRawMessage(error.message);
  } finally {
    cmp.running = false;
    setBusy(false);
    renderCompare();
  }
}

/* ───────────── Result ───────────── */
function cmpChip(kind, key, count) {
  return el("span", `cmp-chip ${kind}`, t(key, { count }));
}

function cmpSnippet(change) {
  const text = (parts) => parts.map((part) => part.text).filter(Boolean).join(" ");
  const old = text(change.old);
  const now = text(change.new);
  if (change.kind === "inserted") return `+ ${now}`;
  if (change.kind === "deleted") return `− ${old}`;
  if (change.kind === "changed") return `− ${old}  →  + ${now}`;
  if (change.kind === "size") return `${old} → ${now}`;
  return "";
}

function cmpPairIndex(change) {
  const pairs = cmp.report.pairs;
  const found = pairs.findIndex((pair) => (change.page_old && pair.old === change.page_old) || (change.page_new && pair.new === change.page_new));
  return Math.max(found, 0);
}

function cmpSelect(id) {
  const change = cmp.report?.changes.find((item) => item.id === id);
  if (!change) return;
  cmp.selected = id;
  cmp.pair = cmpPairIndex(change);
  renderCompareView();
  document.querySelector(`#cmp-list [data-id="${id}"]`)?.scrollIntoView({ block: "nearest" });
}

function renderCmpSummary() {
  const report = cmp.report;
  const box = $("#cmp-summary");
  box.replaceChildren();
  const s = report.summary;
  if (report.identical) {
    box.append(el("p", "notice neutral cmp-identical", t("compare.identical")));
    return;
  }
  const chips = [
    ["deleted", "compare.deleted", s.deleted],
    ["inserted", "compare.inserted", s.inserted],
    ["changed", "compare.changed", s.changed],
    ["visual", "compare.visual", s.visual],
    ["inserted", "compare.pagesAdded", s.pages_added],
    ["deleted", "compare.pagesRemoved", s.pages_removed],
    ["visual", "compare.pagesResized", s.pages_resized],
  ];
  chips.filter(([, , count]) => count > 0).forEach(([kind, key, count]) => box.append(cmpChip(kind, key, count)));
  if (s.truncated) box.append(el("p", "muted", t("compare.truncated")));
}

function renderCmpList() {
  const list = $("#cmp-list");
  list.replaceChildren();
  cmp.report.changes.forEach((change) => {
    const item = el("li", `cmp-change ${change.kind}${change.id === cmp.selected ? " selected" : ""}`);
    item.dataset.id = String(change.id);
    const button = el("button", "cmp-change-button");
    button.type = "button";
    const where = [];
    if (change.page_old) where.push(`${t("compare.old")} ${change.page_old}`);
    if (change.page_new) where.push(`${t("compare.new")} ${change.page_new}`);
    button.append(el("b", "", t(`compare.kind.${change.kind}`)), el("small", "", where.join(" · ")), el("span", "cmp-snippet", cmpSnippet(change)));
    button.addEventListener("click", () => cmpSelect(change.id));
    item.append(button);
    list.append(item);
  });
}

/* ───────────── Side-by-side viewer ───────────── */
async function loadCmpGeometry(key, docId, page) {
  if (cmp.pending.has(key)) return;
  cmp.pending.add(key);
  try {
    const response = await api(`/api/documents/${encodeURIComponent(docId)}/pages/${page}/geometry`);
    if (response.ok) cmp.geometry.set(key, await response.json());
  } catch { /* no overlay for this page */ }
  cmp.pending.delete(key);
  renderCompareView();
}

function cmpBoxClass(kind, side) {
  if (kind === "visual") return "vis";
  if (kind === "inserted") return side === "new" ? "ins" : "";
  if (kind === "deleted") return side === "old" ? "del" : "";
  if (kind === "changed") return side === "new" ? "ins" : "del";
  return "";
}

function renderCmpSide(side, pageNumber, meta, pair) {
  const image = $(`#cmp-image-${side}`);
  const layer = $(`#cmp-layer-${side}`);
  const stage = $(`#cmp-stage-${side}`);
  const missing = $(`#cmp-missing-${side}`);
  layer.replaceChildren();
  missing.hidden = Boolean(pageNumber);
  image.hidden = !pageNumber;
  stage.classList.toggle("page-added", side === "new" && pair.status === "added");
  stage.classList.toggle("page-removed", side === "old" && pair.status === "removed");
  if (!pageNumber) return;
  const key = `${meta.docId}:${pageNumber}`;
  if (image.dataset.key !== key) {
    image.dataset.key = key;
    image.src = `/api/documents/${encodeURIComponent(meta.docId)}/pages/${pageNumber}/thumbnail?width=640`;
  }
  const geometry = cmp.geometry.get(key);
  if (!geometry) {
    loadCmpGeometry(key, meta.docId, pageNumber);
    return;
  }
  image.style.aspectRatio = `${geometry.width} / ${geometry.height}`;
  cmp.report.changes.forEach((change) => {
    const kindClass = cmpBoxClass(change.kind, side);
    if (!kindClass) return;
    change[side].filter((part) => part.page === pageNumber).forEach((part) => {
      part.boxes.forEach((box) => {
        const node = el("div", `cmp-box ${kindClass}${change.id === cmp.selected ? " selected" : ""}`);
        placeBox(node, geometry, { x0: box[0], y0: box[1], x1: box[2], y1: box[3] });
        node.addEventListener("click", () => cmpSelect(change.id));
        layer.append(node);
      });
    });
  });
}

function renderCompareView() {
  const metas = cmpMetas();
  if (!cmp.report || !metas) return;
  const pairs = cmp.report.pairs;
  cmp.pair = Math.min(Math.max(cmp.pair, 0), Math.max(pairs.length - 1, 0));
  const pair = pairs[cmp.pair];
  if (!pair) return;
  const status = { same: "compare.statusSame", changed: "compare.statusChanged", added: "compare.statusAdded", removed: "compare.statusRemoved" }[pair.status];
  $("#cmp-pair").textContent = `${t("compare.pair", { old: pair.old ?? t("compare.pairNone"), new: pair.new ?? t("compare.pairNone") })} · ${t(status)}`;
  $("#cmp-prev").disabled = cmp.pair <= 0;
  $("#cmp-next").disabled = cmp.pair >= pairs.length - 1;
  renderCmpSide("old", pair.old, metas.old, pair);
  renderCmpSide("new", pair.new, metas.new, pair);
  document.querySelectorAll("#cmp-list .cmp-change").forEach((item) => {
    item.classList.toggle("selected", Number(item.dataset.id) === cmp.selected);
  });
}

function renderCompare() {
  const active = currentTool === "compare";
  $("#cmp-output").hidden = !(active && cmp.report);
  document.querySelectorAll("[data-cmp-visual]").forEach((node) => { node.hidden = state.settings.compareMode === "text"; });
  if (!active) return;
  if (cmp.report && cmp.key !== cmpKey()) cmp.report = null; // another pair of files or other settings
  $("#cmp-output").hidden = !cmp.report;
  if (!cmp.report) return;
  $("#cmp-legend").textContent = t("compare.legend");
  renderCmpSummary();
  renderCmpList();
  renderCompareView();
}

$("#cmp-prev").addEventListener("click", () => { cmp.pair -= 1; cmp.selected = null; renderCompareView(); });
$("#cmp-next").addEventListener("click", () => { cmp.pair += 1; cmp.selected = null; renderCompareView(); });
$("#cmp-pages").addEventListener("input", () => { renderCompare(); updateSubmitState(); });

$("#cmp-report").addEventListener("click", async () => {
  if (cmp.running || !cmp.report) return;
  hideMessage();
  cmp.running = true;
  setBusy(true);
  try {
    const response = await api("/api/compare/report", { method: "POST", body: cmpRequest() });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    }
    const filename = filenameFrom(response);
    const resultId = response.headers.get("x-result-id");
    if (desktopApi() && resultId) {
      if (response.body) await response.body.cancel();
      else await response.arrayBuffer();
      showResult({ filename, detail: "", resultId });
      await saveDesktopResult(resultId, filename, "");
    } else {
      downloadBlob(await response.blob(), filename);
      showResult({ filename, detail: t("result.downloading") });
    }
  } catch (error) {
    showRawMessage(error.message);
  } finally {
    cmp.running = false;
    setBusy(false);
    renderCompare();
  }
});

toolExtensions.compare = {
  select: () => { renderCompare(); },
  render: renderCompare,
  sync: renderCompare,
  language: renderCompare,
  ready: () => Boolean(cmpMetas()) && !cmp.running,
  submit: cmpRun,
};

syncSettings();
