"use strict";

/* ───────────── Bookmarks ─────────────
   Edit the outline (bookmark tree) of a PDF. Loaded after app.js: it shares app.js's globals
   (state, api, t, el, $, icon, ...) and plugs into it through `toolExtensions`.

   The tree is a list of nested nodes (the shape of /api/bookmarks/list):
   { title, page (1-based or null), view, top, left, zoom, open, bold, italic, color, external,
     action_ref, children } plus a `uid` that only lives in this page. The tree is rebuilt as a
   flat list of rows; rows are draggable (before / inside / after the row they are dropped on) and
   every move also has a button and a keyboard shortcut (Alt + arrows). Saving sends the whole tree
   to /api/bookmarks/save, which replaces the outline. */

const bm = {
  docId: null,
  token: 0,
  loading: false,
  error: null,
  data: null, // answer of /api/bookmarks/list
  tree: [],
  initial: "", // serialized tree as loaded
  initialShow: false,
  selected: null, // uid
  focus: null, // uid to focus after the next render
  editing: null, // uid being renamed inline
  drag: null, // uid being dragged
  nextUid: 1,
  page: 1, // the page picked in the page picker
  pickerKey: "",
  proposal: null, // { mode, nodes, count } waiting for review
  busy: false,
};

const BM_VIEWS = ["top", "fit", "fit-width", "xyz"];

/* ───────────── Model ───────────── */
function bmNode(raw) {
  return {
    uid: bm.nextUid++,
    title: String(raw.title ?? ""),
    page: raw.page ?? null,
    view: BM_VIEWS.includes(raw.view) ? raw.view : raw.view === "fit-height" ? "fit-height" : "top",
    top: raw.top ?? null,
    left: raw.left ?? null,
    zoom: raw.zoom ?? null,
    open: Boolean(raw.open),
    bold: Boolean(raw.bold),
    italic: Boolean(raw.italic),
    color: raw.color || null,
    external: raw.external || null,
    action_ref: raw.action_ref || null,
    children: (raw.children || []).map(bmNode),
  };
}

function bmSerialize(nodes) {
  return nodes.map((node) => ({
    title: node.title.trim(),
    page: node.page,
    view: node.view,
    top: node.top,
    left: node.left,
    zoom: node.zoom,
    open: node.open && node.children.length > 0,
    bold: node.bold,
    italic: node.italic,
    color: node.color,
    external: node.external,
    action_ref: node.action_ref,
    children: bmSerialize(node.children),
  }));
}

function bmFind(uid, list = bm.tree, parent = null) {
  for (let index = 0; index < list.length; index += 1) {
    if (list[index].uid === uid) return { node: list[index], list, index, parent };
    const inner = bmFind(uid, list[index].children, list[index]);
    if (inner) return inner;
  }
  return null;
}

function bmWalk(nodes, visit) {
  nodes.forEach((node) => { visit(node); bmWalk(node.children, visit); });
}

function bmCount(nodes = bm.tree) {
  let count = 0;
  bmWalk(nodes, () => { count += 1; });
  return count;
}

// Rows in display order (children of collapsed nodes are not shown).
function bmVisible(nodes = bm.tree, level = 1, rows = []) {
  nodes.forEach((node) => {
    rows.push({ node, level });
    if (node.open && node.children.length) bmVisible(node.children, level + 1, rows);
  });
  return rows;
}

const bmSelectedNode = () => (bm.selected ? bmFind(bm.selected)?.node || null : null);
const bmChanged = () => JSON.stringify(bmSerialize(bm.tree)) !== bm.initial || $("#bm-show").checked !== bm.initialShow;
const bmHasEmptyTitle = () => { let empty = false; bmWalk(bm.tree, (node) => { if (!node.title.trim()) empty = true; }); return empty; };

function bmDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

function bmReset() {
  bm.token += 1;
  Object.assign(bm, {
    docId: null, loading: false, error: null, data: null, tree: [], initial: "", selected: null,
    focus: null, editing: null, drag: null, pickerKey: "", proposal: null, page: 1,
  });
}

async function bmLoad(meta) {
  const token = ++bm.token;
  bm.docId = meta.docId;
  bm.loading = true;
  bm.error = null;
  bm.data = null;
  renderBookmarks();
  try {
    const body = new FormData();
    body.append("document_id", meta.docId);
    const response = await api("/api/bookmarks/list", { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    if (token !== bm.token) return;
    bm.data = data;
    bm.tree = data.bookmarks.map(bmNode);
    bm.initial = JSON.stringify(bmSerialize(bm.tree));
    bm.initialShow = Boolean(data.show_on_open);
    $("#bm-show").checked = bm.initialShow;
    bm.selected = bm.tree[0]?.uid ?? null;
    bm.page = 1;
  } catch (error) {
    if (token === bm.token) bm.error = error.message;
  } finally {
    if (token === bm.token) {
      bm.loading = false;
      renderBookmarks();
      updateSubmitState();
    }
  }
}

function bmSyncDocument() {
  const meta = currentTool === "bookmarks" ? bmDocument() : null;
  if (!meta) {
    if (bm.docId !== null) bmReset();
    return null;
  }
  if (bm.docId !== meta.docId) bmLoad(meta);
  return meta;
}

/* ───────────── Editing operations ───────────── */
function bmChange(select = bm.selected) {
  bm.selected = select;
  renderBookmarks();
  updateSubmitState();
}

function bmAdd(asChild = false) {
  const created = bmNode({ title: t("bookmarks.untitled"), page: bm.data ? bm.page : null, view: "top" });
  const current = bmFind(bm.selected);
  if (current && asChild) {
    current.node.children.push(created);
    current.node.open = true;
  } else if (current) {
    current.list.splice(current.index + 1, 0, created);
  } else {
    bm.tree.push(created);
  }
  bm.editing = created.uid;
  bm.focus = created.uid;
  bmChange(created.uid);
}

function bmDelete() {
  const current = bmFind(bm.selected);
  if (!current) return;
  current.list.splice(current.index, 1);
  const next = current.list[current.index] || current.list[current.index - 1] || current.parent;
  bm.focus = next?.uid ?? null;
  bmChange(next?.uid ?? null);
}

function bmMoveBy(offset) {
  const current = bmFind(bm.selected);
  const target = current ? current.index + offset : -1;
  if (!current || target < 0 || target >= current.list.length) return;
  const [node] = current.list.splice(current.index, 1);
  current.list.splice(target, 0, node);
  bm.focus = node.uid;
  bmChange();
}

function bmIndent() {
  const current = bmFind(bm.selected);
  if (!current || current.index === 0) return;
  const [node] = current.list.splice(current.index, 1);
  const previous = current.list[current.index - 1];
  previous.children.push(node);
  previous.open = true;
  bm.focus = node.uid;
  bmChange();
}

function bmOutdent() {
  const current = bmFind(bm.selected);
  if (!current || !current.parent) return;
  const parent = bmFind(current.parent.uid);
  const [node] = current.list.splice(current.index, 1);
  parent.list.splice(parent.index + 1, 0, node);
  bm.focus = node.uid;
  bmChange();
}

function bmSetOpenAll(open) {
  bmWalk(bm.tree, (node) => { if (node.children.length) node.open = open; });
  bmChange();
}

// Drag and drop: `zone` is where on the target row the node was dropped.
function bmMove(uid, targetUid, zone) {
  if (uid === targetUid) return;
  const source = bmFind(uid);
  const target = bmFind(targetUid);
  if (!source || !target || bmFind(targetUid, source.node.children)) return; // not into itself
  source.list.splice(source.index, 1);
  const where = bmFind(targetUid); // indexes may have shifted
  if (zone === "inside") {
    where.node.children.push(source.node);
    where.node.open = true;
  } else {
    where.list.splice(where.index + (zone === "after" ? 1 : 0), 0, source.node);
  }
  bm.focus = uid;
  bmChange(uid);
}

/* ───────────── Tree ───────────── */
function bmPageLabel(node) {
  if (node.page) return t("bookmarks.pageShort", { page: node.page });
  if (node.external) return node.external.type === "uri" ? "↗" : "⚙";
  return t("bookmarks.noTarget");
}

function bmRow(node, level) {
  const row = el("li", "bm-row");
  row.setAttribute("role", "treeitem");
  row.setAttribute("aria-level", String(level));
  row.setAttribute("aria-selected", String(node.uid === bm.selected));
  if (node.children.length) row.setAttribute("aria-expanded", String(node.open));
  row.dataset.uid = String(node.uid);
  row.tabIndex = node.uid === bm.selected ? 0 : -1;
  row.draggable = bm.editing !== node.uid;
  row.style.setProperty("--level", String(level - 1));
  row.classList.toggle("selected", node.uid === bm.selected);

  const toggle = el("button", "bm-toggle");
  toggle.type = "button";
  toggle.tabIndex = -1;
  if (node.children.length) {
    toggle.textContent = "›";
    toggle.classList.toggle("open", node.open);
    toggle.setAttribute("aria-label", t("bookmarks.toggle"));
    toggle.addEventListener("click", (event) => {
      event.stopPropagation();
      node.open = !node.open;
      bmChange(bm.selected);
    });
  } else {
    toggle.disabled = true;
    toggle.classList.add("empty");
  }
  const grip = el("span", "bm-grip");
  grip.append(icon("grip"));
  grip.title = t("bookmarks.dragHelp");

  let label;
  if (bm.editing === node.uid) {
    label = el("input", "bm-rename");
    label.type = "text";
    label.value = node.title;
    label.maxLength = 500;
    label.setAttribute("aria-label", t("bookmarks.title.field"));
    let finished = false;
    const finish = (commit) => {
      if (finished) return;
      finished = true;
      if (commit && label.value.trim()) node.title = label.value;
      bm.editing = null;
      bm.focus = node.uid;
      bmChange(node.uid);
    };
    label.addEventListener("keydown", (event) => {
      event.stopPropagation();
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      if (event.key === "Escape") { event.preventDefault(); finish(false); }
    });
    label.addEventListener("blur", () => finish(true));
    label.addEventListener("click", (event) => event.stopPropagation());
    window.setTimeout(() => { label.focus(); label.select(); }, 0);
  } else {
    label = el("span", "bm-title", node.title || t("bookmarks.untitled"));
    if (node.bold) label.style.fontWeight = "700";
    if (node.italic) label.style.fontStyle = "italic";
    if (node.color) label.style.color = node.color;
    label.addEventListener("dblclick", () => { bm.editing = node.uid; bmChange(node.uid); });
  }
  const chip = el("small", `bm-chip${node.page ? "" : " none"}`, bmPageLabel(node));
  row.append(toggle, grip, label, chip);

  row.addEventListener("click", () => {
    if (bm.selected === node.uid) return;
    bm.selected = node.uid;
    bm.focus = node.uid;
    renderBookmarks();
  });
  row.addEventListener("keydown", (event) => bmKeydown(event, node));
  row.addEventListener("dragstart", (event) => {
    bm.drag = node.uid;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", String(node.uid));
    row.classList.add("dragging");
  });
  row.addEventListener("dragend", () => {
    bm.drag = null;
    document.querySelectorAll(".bm-row").forEach((item) => item.classList.remove("dragging", "drop-before", "drop-after", "drop-inside"));
  });
  row.addEventListener("dragover", (event) => {
    if (bm.drag === null) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    const zone = bmZone(event, row);
    ["before", "after", "inside"].forEach((name) => row.classList.toggle(`drop-${name}`, name === zone));
  });
  row.addEventListener("dragleave", () => row.classList.remove("drop-before", "drop-after", "drop-inside"));
  row.addEventListener("drop", (event) => {
    if (bm.drag === null) return;
    event.preventDefault();
    const zone = bmZone(event, row);
    const dragged = bm.drag;
    bm.drag = null;
    bmMove(dragged, node.uid, zone);
  });
  return row;
}

function bmZone(event, row) {
  const box = row.getBoundingClientRect();
  const ratio = (event.clientY - box.top) / Math.max(box.height, 1);
  return ratio < 0.3 ? "before" : ratio > 0.7 ? "after" : "inside";
}

function bmKeydown(event, node) {
  if (event.target.tagName === "INPUT") return;
  const rows = bmVisible();
  const at = rows.findIndex((item) => item.node.uid === node.uid);
  const focusRow = (target) => {
    if (!target) return;
    bm.selected = target.uid;
    bm.focus = target.uid;
    renderBookmarks();
  };
  let handled = true;
  if (event.altKey) {
    if (event.key === "ArrowUp") bmMoveBy(-1);
    else if (event.key === "ArrowDown") bmMoveBy(1);
    else if (event.key === "ArrowRight") bmIndent();
    else if (event.key === "ArrowLeft") bmOutdent();
    else handled = false;
  } else if (event.key === "ArrowDown") focusRow(rows[at + 1]?.node);
  else if (event.key === "ArrowUp") focusRow(rows[at - 1]?.node);
  else if (event.key === "ArrowRight") {
    if (node.children.length && !node.open) { node.open = true; bmChange(node.uid); } else focusRow(node.children[0]);
  } else if (event.key === "ArrowLeft") {
    if (node.children.length && node.open) { node.open = false; bmChange(node.uid); } else focusRow(bmFind(node.uid)?.parent);
  } else if (event.key === "Enter" || event.key === "F2") {
    bm.editing = node.uid;
    bmChange(node.uid);
  } else if (event.key === "Delete") bmDelete();
  else handled = false;
  if (handled) event.preventDefault();
}

function renderBmTree() {
  const list = $("#bm-tree");
  list.replaceChildren();
  bmVisible().forEach(({ node, level }) => list.append(bmRow(node, level)));
  if (bm.focus !== null) {
    list.querySelector(`.bm-row[data-uid="${bm.focus}"]`)?.focus({ preventScroll: false });
    bm.focus = null;
  }
}

/* ───────────── Detail panel ───────────── */
function renderBmDetail() {
  const node = bmSelectedNode();
  const panel = $("#bm-detail");
  panel.hidden = !node;
  if (!node) return;
  const set = (selector, value) => { const input = $(selector); if (document.activeElement !== input) input.value = value; };
  set("#bm-title", node.title);
  set("#bm-page", node.page ?? "");
  $("#bm-page").max = String(bm.data?.pages || "");
  $("#bm-view").value = node.view === "fit-height" ? "xyz" : node.view;
  $("#bm-top-field").hidden = !["fit-width", "xyz"].includes($("#bm-view").value);
  set("#bm-top", node.top ?? "");
  $("#bm-bold").checked = node.bold;
  $("#bm-italic").checked = node.italic;
  $("#bm-color-on").checked = Boolean(node.color);
  $("#bm-color").value = node.color || "#cf3427";
  $("#bm-color").disabled = !node.color;
  const external = $("#bm-external");
  external.hidden = !node.external || Boolean(node.page);
  if (node.external) {
    external.textContent = node.external.type === "uri"
      ? t("bookmarks.external", { uri: node.external.uri })
      : t("bookmarks.externalOther", { type: node.external.subtype || "" });
  }
}

function bmEdit(update) {
  const node = bmSelectedNode();
  if (!node) return;
  update(node);
  renderBmTree();
  bmUpdateStatus();
  updateSubmitState();
}

$("#bm-title").addEventListener("input", () => bmEdit((node) => { node.title = $("#bm-title").value; }));
$("#bm-page").addEventListener("input", () => bmEdit((node) => {
  const value = Number($("#bm-page").value);
  const total = bm.data?.pages || Infinity;
  node.page = Number.isInteger(value) && value >= 1 && value <= total ? value : null;
  if (node.page) node.external = null;
}));
$("#bm-use-picker").addEventListener("click", () => {
  bmEdit((node) => { node.page = bm.page; node.external = null; });
  renderBmDetail();
});
$("#bm-view").addEventListener("change", () => {
  bmEdit((node) => {
    node.view = $("#bm-view").value;
    if (node.view !== "xyz" && node.view !== "fit-width") node.top = null;
    if (node.view !== "xyz") { node.left = null; node.zoom = null; }
  });
  renderBmDetail();
});
$("#bm-top").addEventListener("input", () => bmEdit((node) => {
  const value = $("#bm-top").value;
  node.top = value === "" ? null : Number(value);
}));
$("#bm-bold").addEventListener("change", () => bmEdit((node) => { node.bold = $("#bm-bold").checked; }));
$("#bm-italic").addEventListener("change", () => bmEdit((node) => { node.italic = $("#bm-italic").checked; }));
$("#bm-color-on").addEventListener("change", () => {
  bmEdit((node) => { node.color = $("#bm-color-on").checked ? $("#bm-color").value : null; });
  renderBmDetail();
});
$("#bm-color").addEventListener("input", () => bmEdit((node) => { if (node.color) node.color = $("#bm-color").value; }));

/* ───────────── Page picker ───────────── */
function renderBmPicker() {
  const box = $("#bm-picker");
  const total = bm.data?.pages || 0;
  const key = `${bm.docId}:${total}`;
  if (bm.pickerKey !== key) {
    bm.pickerKey = key;
    box.replaceChildren();
    for (let page = 1; page <= total; page += 1) {
      const button = el("button", "bm-thumb");
      button.type = "button";
      button.dataset.page = String(page);
      button.setAttribute("role", "option");
      button.setAttribute("aria-label", t("bookmarks.pickerPageLabel", { page }));
      const image = new Image();
      image.alt = "";
      image.loading = "lazy";
      image.decoding = "async";
      image.draggable = false;
      image.src = `/api/documents/${encodeURIComponent(bm.docId)}/pages/${page}/thumbnail?width=208`;
      button.append(image, el("span", "", String(page)));
      button.addEventListener("click", () => { bm.page = page; renderBmPickerMarks(); });
      button.addEventListener("dblclick", () => {
        bm.page = page;
        bmEdit((node) => { node.page = page; node.external = null; });
        renderBmPickerMarks();
        renderBmDetail();
      });
      box.append(button);
    }
  }
  renderBmPickerMarks();
}

function renderBmPickerMarks() {
  document.querySelectorAll("#bm-picker .bm-thumb").forEach((button) => {
    const active = Number(button.dataset.page) === bm.page;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  $("#bm-picker-page").textContent = t("bookmarks.pickerPage", { page: bm.page });
}

/* ───────────── Generate: headings and page numbers ───────────── */
async function bmPropose(mode) {
  const meta = bmDocument();
  if (!meta || bm.busy) return;
  bm.busy = true;
  hideMessage();
  $("#bm-status").textContent = t("bookmarks.detecting");
  try {
    const body = new FormData();
    body.append("document_id", meta.docId);
    body.append("mode", mode);
    body.append("max_levels", $("#bm-levels").value);
    body.append("every", $("#bm-every").value || "1");
    const response = await api("/api/bookmarks/detect", { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    const nodes = data.bookmarks.map(bmNode);
    bmWalk(nodes, (node) => { node.include = true; });
    bm.proposal = { mode, nodes, count: data.count };
    $("#bm-replace").checked = false;
  } catch (error) {
    bm.proposal = null;
    showRawMessage(error.message);
  } finally {
    bm.busy = false;
    renderBookmarks();
  }
}

function renderBmProposal() {
  const box = $("#bm-proposal");
  const proposal = bm.proposal;
  box.hidden = !proposal;
  if (!proposal) return;
  $("#bm-proposal-title").textContent = t(proposal.mode === "headings" ? "bookmarks.proposalHeadings" : "bookmarks.proposalPages", { count: proposal.count });
  $("#bm-replace-row").hidden = bm.tree.length === 0;
  const list = $("#bm-proposal-list");
  list.replaceChildren();
  const build = (nodes, parent, depth) => nodes.forEach((node) => {
    const item = el("li", "bm-proposal-item");
    item.style.setProperty("--level", String(depth));
    const label = el("label", "check-row");
    const box_ = el("input");
    box_.type = "checkbox";
    box_.checked = node.include;
    box_.addEventListener("change", () => { node.include = box_.checked; });
    label.append(box_, el("span", "bm-title", node.title), el("small", "bm-chip", t("bookmarks.pageShort", { page: node.page })));
    item.append(label);
    parent.append(item);
    build(node.children, parent, depth + 1);
  });
  build(proposal.nodes, list, 0);
}

function bmApplyProposal() {
  const proposal = bm.proposal;
  if (!proposal) return;
  const keep = (nodes) => nodes.filter((node) => node.include).map((node) => ({ ...node, children: keep(node.children) }));
  const nodes = keep(proposal.nodes);
  if ($("#bm-replace").checked || !bm.tree.length) bm.tree = nodes;
  else bm.tree.push(...nodes);
  bm.proposal = null;
  bm.focus = nodes[0]?.uid ?? null;
  bmChange(nodes[0]?.uid ?? bm.selected);
}

/* ───────────── Panel ───────────── */
function bmNotice(kind, key, params = {}) {
  const box = el("div", `notice ${kind}`);
  box.append(icon(kind === "warn" ? "alert" : "info"), el("p", "", t(key, params)));
  return box;
}

function bmUpdateStatus() {
  const validation = $("#bm-validation");
  const empty = bmHasEmptyTitle();
  validation.classList.toggle("invalid", empty);
  if (empty) validation.textContent = t("bookmarks.emptyTitle");
  else validation.textContent = bmChanged() ? t("bookmarks.changed") : t("bookmarks.unchanged");
  if (bm.data && !bm.loading) {
    const count = bmCount();
    $("#bm-status").textContent = count ? t("bookmarks.count", { count }) : t("bookmarks.none");
  }
}

function renderBookmarks() {
  const active = currentTool === "bookmarks";
  const meta = bmSyncDocument();
  const notices = $("#bm-notices");
  notices.replaceChildren();
  const ready = Boolean(active && meta && bm.data && !bm.loading);
  $("#bm-editor").hidden = !ready;
  if (!active) return;
  const status = $("#bm-status");
  if (!meta) { status.textContent = ""; return; }
  if (bm.loading) status.textContent = t("bookmarks.loading");
  else if (bm.error) status.textContent = bm.error;
  if (!ready) return;
  if (bm.data.signatures) notices.append(bmNotice("warn", "bookmarks.signed", { count: bm.data.signatures }));
  $("#bm-allow-row").hidden = !bm.data.signatures;
  $("#bm-add-child").disabled = !bm.selected;
  const current = bmFind(bm.selected);
  $("#bm-up").disabled = !current || current.index === 0;
  $("#bm-down").disabled = !current || current.index >= current.list.length - 1;
  $("#bm-indent").disabled = !current || current.index === 0;
  $("#bm-outdent").disabled = !current || !current.parent;
  $("#bm-delete").disabled = !current;
  $("#bm-clear").disabled = bm.tree.length === 0;
  renderBmTree();
  renderBmDetail();
  renderBmProposal();
  renderBmPicker();
  bmUpdateStatus();
}

function bookmarksReady() {
  if (!bmDocument() || bm.loading || !bm.data) return false;
  if (bmHasEmptyTitle() || !bmChanged()) return false;
  if (bm.data.signatures && !$("#bm-allow-sig").checked) return false;
  return true;
}

function bookmarksBuild(data) {
  data.append("tree", JSON.stringify(bmSerialize(bm.tree)));
  data.append("show_on_open", String($("#bm-show").checked));
  data.append("allow_breaking_signatures", String($("#bm-allow-sig").checked));
}

function bookmarksDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-bookmarks") || ""); } catch { /* no report */ }
  if (!report) return "";
  const parts = [report.bookmarks ? t("bookmarks.result", { count: report.bookmarks }) : t("bookmarks.resultNone")];
  if (report.bookmarks && $("#bm-show").checked) parts.push(t("bookmarks.resultOpen"));
  return parts.join(" · ");
}

$("#bm-add").addEventListener("click", () => bmAdd(false));
$("#bm-add-child").addEventListener("click", () => bmAdd(true));
$("#bm-up").addEventListener("click", () => bmMoveBy(-1));
$("#bm-down").addEventListener("click", () => bmMoveBy(1));
$("#bm-indent").addEventListener("click", bmIndent);
$("#bm-outdent").addEventListener("click", bmOutdent);
$("#bm-delete").addEventListener("click", bmDelete);
$("#bm-expand").addEventListener("click", () => bmSetOpenAll(true));
$("#bm-collapse").addEventListener("click", () => bmSetOpenAll(false));
$("#bm-clear").addEventListener("click", () => { bm.tree = []; bm.proposal = null; bmChange(null); });
$("#bm-detect").addEventListener("click", () => bmPropose("headings"));
$("#bm-by-page").addEventListener("click", () => bmPropose("pages"));
$("#bm-apply").addEventListener("click", bmApplyProposal);
$("#bm-cancel").addEventListener("click", () => { bm.proposal = null; renderBookmarks(); });
$("#bm-show").addEventListener("change", () => { bmUpdateStatus(); updateSubmitState(); });
$("#bm-allow-sig").addEventListener("change", updateSubmitState);

toolExtensions.bookmarks = {
  select: () => { renderBookmarks(); },
  render: renderBookmarks,
  ready: bookmarksReady,
  build: bookmarksBuild,
  detail: bookmarksDetail,
  language: () => { bm.pickerKey = ""; renderBookmarks(); },
};

/* ───────────── Batch options ───────────── */
toolExtensions["batch:bookmarks-auto"] = {
  options: () => ({
    max_levels: Number($("#bbm-levels").value),
    replace: $("#bbm-replace").checked,
    show_on_open: $("#bbm-show").checked,
    allow_breaking_signatures: $("#bbm-sig").checked,
  }),
};
toolExtensions["batch:bookmarks-remove"] = {
  options: () => ({ allow_breaking_signatures: $("#bbmr-sig").checked }),
};
