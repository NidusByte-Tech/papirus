"use strict";

/* ═════════════════════════ Page editor surface (PavEditor) ═════════════════════════
   A reusable, tool-agnostic page editor: page viewer (zoom, page navigation), an SVG overlay in
   which items are drawn, selected, moved and resized, undo / redo, keyboard delete and a side list
   of items. "Annotate" (annotate.js) and "Create form" (formcreate.js) are built on it; a content
   editor (add text / images / shapes, delete or replace text) is meant to be built the same way.

   Loaded after app.js (uses its globals `api`, `t`) and editor-i18n.js. No tool logic lives here.

   Coordinates: everything is in DISPLAYED POINTS - origin at the top left of the visible page after
   /Rotate (CropBox honoured), y pointing down - the system of Crop / Redact / Sign / Forms and of
   the server's `editor_core.py`. The overlay is one <svg viewBox="0 0 pageWidth pageHeight">, so a
   plugin draws in points and the browser scales it; `ctx.px` is the size of one CSS pixel in points
   (use it for line widths / handles that must not scale with the zoom).

   ── Plugin API ────────────────────────────────────────────────────────────────────────────────
   PavEditor.registerType(name, def)            item types (a type is a string in `item.type`)
     def.render(item, ctx) -> SVGElement        required; ctx = { editor, px, selected, page }
     def.bounds(item) -> [x0, y0, x1, y1]       default: from item.rect / quads / points / strokes / x,y
     def.hitTest(item, x, y, tol) -> boolean    default: inside bounds (tol in points)
     def.move(item, dx, dy)                     default: shifts rect / quads / points / strokes / x,y
     def.resize(item, rect, base)               optional; without it the item has no resize handles.
                                                `rect` = the new bounds, `base` = item before the drag
     def.movable(item) / def.resizable(item) / def.deletable(item) -> boolean   default true
     def.onDelete(item, editor) -> true         optional: handle deletion yourself (e.g. mark an existing
                                                object as "to delete" and keep it in the list)
     def.label(item) -> string                  text of the side list row (default: item.type)
     def.group                                   optional list heading: an i18n key, or a function(item) -> key
     def.serialize(item) -> JSON                default: a copy without keys that start with "_"
   Items are plain JSON objects { id, type, page, ...own data }; keys starting with "_" are runtime
   only. `id` is assigned by the editor.

   editor = PavEditor.mount(container, options)
     options.onError(message)                   shown by the host
   editor.addTool({ id, label, icon, mode, ... })   a toolbar button; modes:
     "select"  the built-in pointer tool (always first; select / move / resize)
     "rect"    drag a rectangle:  create({ rect }, editor) -> item | [items] | null;
               preview({ rect }, editor) -> item (live); click(point, editor) for a click without drag
     "line"    drag a line:       create({ points: [[x1,y1],[x2,y2]] }, editor); preview(...)
     "path"    freehand:          create({ points: [[x,y], ...] }, editor); preview(...)
     "click"   a click:           create({ point: [x, y] }, editor)
     "custom"  down(pt, ev, editor) / move(pt, ev, editor) / up(pt, ev, editor), overlay(editor) -> SVGElement
     tool.once = true  goes back to the select tool after one item; tool.cursor; tool.hint (string key);
     tool.activate(editor) / tool.deactivate(editor)
   editor.open({ docId, pages }) / editor.close()   load a registered document (/api/documents/{id})
   editor.items, editor.getItem(id), editor.addItem(item, { select }), editor.update(id, patch),
   editor.remove(id), editor.setItems(items) (resets undo), editor.serialize()
   editor.select(id|null), editor.selected (item or null), editor.setTool(id), editor.tool
   editor.page, editor.setPage(n), editor.zoom, editor.setZoom(z), editor.size ({width,height}, points)
   editor.commit()   record an undo step after changing items yourself; editor.undo() / redo()
   editor.render()   redraw the overlay and the list;  editor.refreshImage()  reload the page picture
   editor.on(event, fn): "change" (items changed), "select" (item|null), "page", "tool", "ready"
                         (a page is loaded), "render" (overlay redrawn; draw extra things in editor.extra)
   editor.optionsEl (tool options row) / editor.propsEl (properties of the selection) / editor.listEl:
                         containers the host fills.  editor.relabel() after a language change.
   Helpers: PavEditor.svg(tag, attrs, ...children), PavEditor.wrapText(text, size, width, family),
            PavEditor.rectOf(item), PavEditor.clamp(v, lo, hi).
   ════════════════════════════════════════════════════════════════════════════════════════════ */

const PavEditor = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const BASE_WIDTH = 640; // CSS pixels of a page at zoom 1
  const ZOOMS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
  const HANDLE = 9; // CSS pixels
  const HISTORY_LIMIT = 100;
  const types = new Map();

  const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

  function svg(tag, attrs = {}, ...children) {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attrs).forEach(([key, value]) => { if (value !== undefined && value !== null) node.setAttribute(key, String(value)); });
    children.flat().forEach((child) => { if (child) node.append(child); });
    return node;
  }

  function html(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  let measureContext = null;
  function wrapText(text, size, width, family = "Helvetica, Arial, sans-serif") {
    measureContext ||= document.createElement("canvas").getContext("2d");
    measureContext.font = `${size}px ${family}`;
    const lines = [];
    String(text).replace(/\r\n?/g, "\n").split("\n").forEach((paragraph) => {
      let current = "";
      paragraph.split(" ").forEach((word) => {
        const trial = current ? `${current} ${word}` : word;
        if (current && measureContext.measureText(trial).width > width) {
          lines.push(current);
          current = word;
        } else current = trial;
      });
      lines.push(current);
    });
    return lines;
  }

  /* ── Geometry helpers shared by the default type behaviour ── */
  const pairs = (list) => list.filter((entry) => Array.isArray(entry) && entry.length === 2);

  function boundsOfPoints(points, pad = 0) {
    const list = pairs(points);
    if (!list.length) return null;
    return [
      Math.min(...list.map((p) => p[0])) - pad, Math.min(...list.map((p) => p[1])) - pad,
      Math.max(...list.map((p) => p[0])) + pad, Math.max(...list.map((p) => p[1])) + pad,
    ];
  }

  function rectOf(item) {
    if (Array.isArray(item.rect)) return [...item.rect];
    if (Array.isArray(item.quads) && item.quads.length) {
      return [
        Math.min(...item.quads.map((q) => q[0])), Math.min(...item.quads.map((q) => q[1])),
        Math.max(...item.quads.map((q) => q[2])), Math.max(...item.quads.map((q) => q[3])),
      ];
    }
    if (Array.isArray(item.points)) return boundsOfPoints(item.points, (item.width || 0) / 2);
    if (Array.isArray(item.strokes)) return boundsOfPoints(item.strokes.flat(), (item.width || 0) / 2);
    if (typeof item.x === "number" && typeof item.y === "number") return [item.x, item.y, item.x + (item.size || 20), item.y + (item.size || 20)];
    return null;
  }

  function moveGeneric(item, dx, dy) {
    if (Array.isArray(item.rect)) item.rect = [item.rect[0] + dx, item.rect[1] + dy, item.rect[2] + dx, item.rect[3] + dy];
    if (Array.isArray(item.quads)) item.quads = item.quads.map((q) => [q[0] + dx, q[1] + dy, q[2] + dx, q[3] + dy]);
    if (Array.isArray(item.points)) item.points = item.points.map((p) => [p[0] + dx, p[1] + dy]);
    if (Array.isArray(item.strokes)) item.strokes = item.strokes.map((s) => s.map((p) => [p[0] + dx, p[1] + dy]));
    if (typeof item.x === "number" && typeof item.y === "number") { item.x += dx; item.y += dy; }
  }

  function registerType(name, def) {
    if (typeof def.render !== "function") throw new Error(`PavEditor type "${name}" needs render()`);
    types.set(name, def);
  }

  const typeOf = (item) => types.get(item.type) || null;
  const boundsOf = (item) => { const def = typeOf(item); return (def?.bounds ? def.bounds(item) : rectOf(item)); };
  const allowed = (def, key, item) => (typeof def?.[key] === "function" ? def[key](item) : true);

  function hitItem(item, x, y, tol) {
    const def = typeOf(item);
    if (def?.hitTest) return def.hitTest(item, x, y, tol);
    const b = boundsOf(item);
    return Boolean(b) && x >= b[0] - tol && x <= b[2] + tol && y >= b[1] - tol && y <= b[3] + tol;
  }

  /* ───────────── The editor ───────────── */
  function mount(container, options = {}) {
    const editor = {
      items: [], page: 1, pages: 0, zoom: 1, size: { width: 612, height: 792 }, docId: null,
      tool: "select", selectedId: null, tools: new Map(), listeners: {},
      get selected() { return this.items.find((item) => item.id === this.selectedId) || null; },
    };
    let nextId = 1;
    let geometry = new Map();
    let token = 0;
    let drag = null;
    let history = [];
    let cursor = -1;
    let imageTimer = 0;

    /* DOM */
    const root = html("div", "ed");
    root.tabIndex = -1;
    const toolbar = html("div", "ed-toolbar");
    const toolsEl = html("div", "ed-tools");
    toolsEl.setAttribute("role", "toolbar");
    const navEl = html("div", "ed-nav");
    toolbar.append(toolsEl, navEl);
    const body = html("div", "ed-body");
    const viewer = html("div", "ed-viewer");
    const stage = html("div", "ed-stage");
    const image = html("img");
    image.alt = "";
    image.draggable = false;
    const overlay = svg("svg", { class: "ed-overlay", viewBox: "0 0 612 792", preserveAspectRatio: "none" });
    const itemsLayer = svg("g");
    const extra = svg("g", { class: "ed-extra" });
    const handlesLayer = svg("g", { class: "ed-handles" });
    overlay.append(itemsLayer, extra, handlesLayer);
    stage.append(image, overlay);
    viewer.append(stage);
    const side = html("aside", "ed-side");
    const optionsEl = html("div", "ed-options");
    const propsEl = html("div", "ed-props");
    const listHead = html("h3", "ed-list-head");
    const listEl = html("ul", "ed-list");
    side.append(optionsEl, propsEl, listHead, listEl);
    body.append(viewer, side);
    const hint = html("p", "ed-hint muted");
    hint.setAttribute("role", "status");
    root.append(toolbar, body, hint);
    container.replaceChildren(root);
    editor.root = root;
    editor.optionsEl = optionsEl;
    editor.propsEl = propsEl;
    editor.listEl = listEl;
    editor.extra = extra;
    editor.overlay = overlay;
    editor.stage = stage;

    /* nav controls */
    const button = (cls, labelKey, glyph, handler) => {
      const node = html("button", cls);
      node.type = "button";
      node.dataset.labelKey = labelKey;
      node.append(glyphIcon(glyph));
      node.addEventListener("click", handler);
      return node;
    };
    const undoButton = button("icon-button", "editor.undo", "<path d='M9 14 4 9l5-5'/><path d='M4 9h10a6 6 0 0 1 0 12h-3'/>", () => editor.undo());
    const redoButton = button("icon-button", "editor.redo", "<path d='m15 14 5-5-5-5'/><path d='M20 9H10a6 6 0 0 0 0 12h3'/>", () => editor.redo());
    const zoomOut = button("icon-button", "editor.zoomOut", "<path d='M5 12h14'/>", () => editor.setZoom(stepZoom(-1)));
    const zoomIn = button("icon-button", "editor.zoomIn", "<path d='M12 5v14M5 12h14'/>", () => editor.setZoom(stepZoom(1)));
    const zoomLabel = html("button", "ed-zoom");
    zoomLabel.type = "button";
    zoomLabel.addEventListener("click", () => editor.setZoom(1));
    const prev = button("icon-button", "editor.prev", "<path d='m6 15 6-6 6 6'/>", () => editor.setPage(editor.page - 1));
    const next = button("icon-button", "editor.next", "<path d='m6 9 6 6 6-6'/>", () => editor.setPage(editor.page + 1));
    const pageInput = html("input");
    pageInput.type = "number";
    pageInput.min = "1";
    pageInput.value = "1";
    pageInput.inputMode = "numeric";
    pageInput.addEventListener("change", () => editor.setPage(Number(pageInput.value) || 1));
    const total = html("span", "ed-total");
    const pageLabel = html("label", "ed-page");
    const pageText = html("span");
    pageLabel.append(pageText, pageInput, total);
    navEl.append(undoButton, redoButton, html("span", "ed-sep"), zoomOut, zoomLabel, zoomIn, html("span", "ed-sep"), prev, pageLabel, next);

    function glyphIcon(inner) {
      const node = svg("svg", { class: "i", viewBox: "0 0 24 24", "aria-hidden": "true" });
      node.innerHTML = inner;
      return node;
    }

    function stepZoom(direction) {
      const index = ZOOMS.findIndex((value) => value >= editor.zoom - 1e-6);
      return ZOOMS[clamp((index < 0 ? ZOOMS.length - 1 : index) + direction, 0, ZOOMS.length - 1)];
    }

    /* events */
    editor.on = (name, handler) => { (editor.listeners[name] ||= []).push(handler); return editor; };
    const emit = (name, ...args) => (editor.listeners[name] || []).forEach((handler) => handler(...args));

    /* history */
    function snapshot() { return JSON.stringify(editor.items); }
    function resetHistory() { history = [snapshot()]; cursor = 0; syncHistoryButtons(); }
    function syncHistoryButtons() { undoButton.disabled = cursor <= 0; redoButton.disabled = cursor >= history.length - 1; }
    editor.commit = () => {
      const current = snapshot();
      if (history[cursor] === current) return;
      history = history.slice(0, cursor + 1);
      history.push(current);
      if (history.length > HISTORY_LIMIT) history.shift();
      cursor = history.length - 1;
      syncHistoryButtons();
      emit("change");
    };
    const restore = (index) => {
      cursor = index;
      editor.items = JSON.parse(history[cursor]);
      if (!editor.selected) editor.selectedId = null;
      syncHistoryButtons();
      emit("select", editor.selected);
      editor.render();
      emit("change");
    };
    editor.undo = () => { if (cursor > 0) restore(cursor - 1); };
    editor.redo = () => { if (cursor < history.length - 1) restore(cursor + 1); };

    /* items */
    editor.getItem = (id) => editor.items.find((item) => item.id === id) || null;
    editor.addItem = (item, { select = true, record = true } = {}) => {
      item.id ||= `e${nextId++}`;
      item.page ||= editor.page;
      editor.items.push(item);
      if (select) { editor.selectedId = item.id; emit("select", item); }
      if (record) editor.commit();
      editor.render();
      return item;
    };
    editor.update = (id, patch, { record = true } = {}) => {
      const item = editor.getItem(id);
      if (!item) return null;
      Object.assign(item, patch);
      if (record) editor.commit();
      editor.render();
      return item;
    };
    editor.remove = (id, { record = true } = {}) => {
      const item = editor.getItem(id);
      if (!item) return;
      const def = typeOf(item);
      if (!allowed(def, "deletable", item)) return;
      if (def?.onDelete?.(item, editor)) { if (record) editor.commit(); editor.render(); return; }
      editor.items = editor.items.filter((entry) => entry.id !== id);
      if (editor.selectedId === id) { editor.selectedId = null; emit("select", null); }
      if (record) editor.commit();
      editor.render();
    };
    editor.setItems = (items) => {
      editor.items = items.map((item) => ({ ...item, id: item.id || `e${nextId++}` }));
      const used = editor.items.map((item) => Number(String(item.id).replace(/^e/, ""))).filter(Number.isFinite);
      nextId = Math.max(nextId, ...used, 0) + 1;
      editor.selectedId = null;
      resetHistory();
      emit("select", null);
      editor.render();
    };
    editor.serialize = () => editor.items.map((item) => {
      const def = typeOf(item);
      if (def?.serialize) return def.serialize(item);
      return Object.fromEntries(Object.entries(item).filter(([key]) => !key.startsWith("_")));
    });
    editor.select = (id) => {
      const target = id ? editor.getItem(id) : null;
      editor.selectedId = target ? target.id : null;
      if (target && target.page !== editor.page) editor.setPage(target.page);
      emit("select", target);
      editor.render();
    };

    /* tools */
    editor.addTool = (tool) => {
      editor.tools.set(tool.id, tool);
      const node = html("button", "ed-tool");
      node.type = "button";
      node.dataset.tool = tool.id;
      node.dataset.labelKey = tool.label;
      node.setAttribute("aria-pressed", "false");
      node.append(glyphIcon(tool.icon || "<circle cx='12' cy='12' r='4'/>"), html("span", "", ""));
      node.addEventListener("click", () => editor.setTool(tool.id));
      toolsEl.append(node);
      relabelTools();
      return tool;
    };
    editor.setTool = (id) => {
      if (!editor.tools.has(id) || editor.tool === id) return;
      const old = editor.tools.get(editor.tool);
      old?.deactivate?.(editor);
      editor.tool = id;
      editor.tools.get(id)?.activate?.(editor);
      toolsEl.querySelectorAll(".ed-tool").forEach((node) => {
        const on = node.dataset.tool === id;
        node.classList.toggle("active", on);
        node.setAttribute("aria-pressed", String(on));
      });
      overlay.style.cursor = editor.tools.get(id)?.cursor || (id === "select" ? "default" : "crosshair");
      hint.textContent = editor.tools.get(id)?.hint ? t(editor.tools.get(id).hint) : "";
      emit("tool", id);
      editor.render();
    };
    editor.addTool({ id: "select", label: "editor.select", mode: "select", hint: "editor.hintSelect", icon: "<path d='m5 3 14 8-6 2-3 6z'/>" });
    toolsEl.querySelector(".ed-tool").classList.add("active");

    function relabelTools() {
      toolsEl.querySelectorAll(".ed-tool").forEach((node) => {
        const label = t(node.dataset.labelKey);
        node.title = label;
        node.setAttribute("aria-label", label);
        node.lastChild.textContent = label;
      });
    }
    editor.relabel = () => {
      relabelTools();
      root.querySelectorAll("[data-label-key]").forEach((node) => {
        if (node.classList.contains("ed-tool")) return;
        const label = t(node.dataset.labelKey);
        node.title = label;
        node.setAttribute("aria-label", label);
      });
      pageText.textContent = t("editor.page");
      listHead.textContent = t("editor.items");
      hint.textContent = editor.tools.get(editor.tool)?.hint ? t(editor.tools.get(editor.tool).hint) : "";
      editor.render();
    };

    /* document, pages, zoom */
    const geometryKey = () => `${editor.docId}:${editor.page}`;
    editor.open = ({ docId, pages }) => {
      token += 1;
      editor.docId = docId;
      editor.pages = pages || 1;
      editor.page = 1;
      geometry = new Map();
      loadPage();
    };
    editor.close = () => {
      token += 1;
      editor.docId = null;
      image.removeAttribute("src");
      image.dataset.key = "";
      editor.setItems([]);
    };
    async function loadPage() {
      if (!editor.docId) return;
      const mine = token;
      const key = geometryKey();
      if (!geometry.has(key)) {
        try {
          const response = await api(`/api/documents/${encodeURIComponent(editor.docId)}/pages/${editor.page}/geometry`);
          if (mine !== token) return;
          if (response.ok) geometry.set(key, await response.json());
        } catch { /* keep the previous size */ }
      }
      const found = geometry.get(key);
      if (found) {
        editor.size = { width: found.width, height: found.height, rotate: found.rotate };
        overlay.setAttribute("viewBox", `0 0 ${found.width} ${found.height}`);
      }
      applyZoom();
      loadImage();
      emit("page", editor.page);
      emit("ready");
      editor.render();
    }
    function applyZoom() {
      const cssWidth = BASE_WIDTH * editor.zoom;
      stage.style.width = `${cssWidth}px`;
      stage.style.aspectRatio = `${editor.size.width} / ${editor.size.height}`;
      zoomLabel.textContent = `${Math.round(editor.zoom * 100)}%`;
      zoomOut.disabled = editor.zoom <= ZOOMS[0];
      zoomIn.disabled = editor.zoom >= ZOOMS[ZOOMS.length - 1];
    }
    function loadImage() {
      if (!editor.docId) return;
      const wanted = clamp(Math.ceil((BASE_WIDTH * editor.zoom * (window.devicePixelRatio || 1)) / 160) * 160, 480, 2400);
      const key = `${editor.docId}:${editor.page}:${wanted}:${editor.imageVersion || 0}`;
      if (image.dataset.key === key) return;
      image.dataset.key = key;
      image.src = `/api/documents/${encodeURIComponent(editor.docId)}/pages/${editor.page}/image?width=${wanted}&v=${editor.imageVersion || 0}`;
    }
    editor.refreshImage = () => { editor.imageVersion = (editor.imageVersion || 0) + 1; loadImage(); };
    editor.setPage = (number) => {
      const target = clamp(Math.round(number) || 1, 1, editor.pages || 1);
      pageInput.value = String(target);
      if (target === editor.page && geometry.has(geometryKey())) return;
      editor.page = target;
      drag = null;
      loadPage();
    };
    editor.setZoom = (value) => {
      editor.zoom = clamp(value, ZOOMS[0], ZOOMS[ZOOMS.length - 1]);
      applyZoom();
      editor.render();
      window.clearTimeout(imageTimer);
      imageTimer = window.setTimeout(loadImage, 180);
    };
    viewer.addEventListener("wheel", (event) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      editor.setZoom(stepZoom(event.deltaY < 0 ? 1 : -1));
    }, { passive: false });

    /* pointer handling */
    const px = () => {
      const box = overlay.getBoundingClientRect();
      return box.width ? editor.size.width / box.width : 1;
    };
    function point(event) {
      const box = overlay.getBoundingClientRect();
      const scaleX = editor.size.width / (box.width || 1);
      const scaleY = editor.size.height / (box.height || 1);
      return [clamp((event.clientX - box.left) * scaleX, 0, editor.size.width), clamp((event.clientY - box.top) * scaleY, 0, editor.size.height)];
    }
    const handlePoints = (b) => {
      const [x0, y0, x1, y1] = b;
      const mx = (x0 + x1) / 2;
      const my = (y0 + y1) / 2;
      return { nw: [x0, y0], n: [mx, y0], ne: [x1, y0], e: [x1, my], se: [x1, y1], s: [mx, y1], sw: [x0, y1], w: [x0, my] };
    };
    function hitHandle(item, x, y) {
      const def = typeOf(item);
      if (!def?.resize || !allowed(def, "resizable", item) || !allowed(def, "movable", item)) return null;
      const b = boundsOf(item);
      if (!b) return null;
      const reach = (HANDLE / 2 + 2) * px();
      return Object.entries(handlePoints(b)).find(([, p]) => Math.abs(p[0] - x) <= reach && Math.abs(p[1] - y) <= reach)?.[0] || null;
    }
    function resizedRect(base, handle, dx, dy) {
      let [x0, y0, x1, y1] = base;
      if (handle.includes("w")) x0 += dx;
      if (handle.includes("e")) x1 += dx;
      if (handle.includes("n")) y0 += dy;
      if (handle.includes("s")) y1 += dy;
      const min = 4;
      if (x1 - x0 < min) { if (handle.includes("w")) x0 = x1 - min; else x1 = x0 + min; }
      if (y1 - y0 < min) { if (handle.includes("n")) y0 = y1 - min; else y1 = y0 + min; }
      const { width, height } = editor.size;
      return [clamp(x0, 0, width), clamp(y0, 0, height), clamp(x1, 0, width), clamp(y1, 0, height)];
    }
    function pageItems() { return editor.items.filter((item) => item.page === editor.page); }

    overlay.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || !editor.docId) return;
      root.focus({ preventScroll: true });
      const [x, y] = point(event);
      const tool = editor.tools.get(editor.tool);
      overlay.setPointerCapture(event.pointerId);
      if (editor.tool === "select" || !tool) {
        const current = editor.selected;
        const handle = current && current.page === editor.page ? hitHandle(current, x, y) : null;
        if (handle) {
          drag = { kind: "resize", id: current.id, handle, start: [x, y], base: structuredClone(current), moved: false };
          return;
        }
        const tol = 4 * px();
        const hit = [...pageItems()].reverse().find((item) => hitItem(item, x, y, tol));
        if (!hit) { if (editor.selectedId) editor.select(null); drag = null; return; }
        if (hit.id !== editor.selectedId) editor.select(hit.id);
        const def = typeOf(hit);
        drag = allowed(def, "movable", hit) ? { kind: "move", id: hit.id, start: [x, y], base: structuredClone(hit), moved: false } : null;
        return;
      }
      if (tool.mode === "custom") {
        drag = { kind: "custom" };
        tool.down?.([x, y], event, editor);
        return;
      }
      drag = { kind: "create", start: [x, y], current: [x, y], points: [[x, y]], moved: false };
    });

    overlay.addEventListener("pointermove", (event) => {
      if (!drag) return;
      const [x, y] = point(event);
      const tool = editor.tools.get(editor.tool);
      if (drag.kind === "custom") { tool.move?.([x, y], event, editor); return; }
      if (drag.kind === "create") {
        drag.current = [x, y];
        if (Math.hypot(x - drag.start[0], y - drag.start[1]) > 3 * px()) drag.moved = true;
        if (tool.mode === "path") drag.points.push([x, y]);
        editor.render();
        return;
      }
      const item = editor.getItem(drag.id);
      if (!item) return;
      let dx = x - drag.start[0];
      let dy = y - drag.start[1];
      if (Math.hypot(dx, dy) > 2 * px()) drag.moved = true;
      if (!drag.moved) return;
      const def = typeOf(item);
      const clean = structuredClone(drag.base);
      Object.keys(item).forEach((key) => { if (!(key in clean)) delete item[key]; });
      Object.assign(item, clean);
      if (drag.kind === "move") {
        const b = boundsOf(clean);
        if (b) {
          dx = clamp(dx, -b[0], editor.size.width - b[2]);
          dy = clamp(dy, -b[1], editor.size.height - b[3]);
        }
        (def?.move || moveGeneric)(item, dx, dy);
      } else {
        const rect = resizedRect(boundsOf(clean), drag.handle, dx, dy);
        def.resize(item, rect, clean);
      }
      editor.render();
    });

    function finish(event) {
      if (!drag) return;
      const finished = drag;
      drag = null;
      const tool = editor.tools.get(editor.tool);
      const [x, y] = event ? point(event) : finished.current || [0, 0];
      if (finished.kind === "custom") { tool.up?.([x, y], event, editor); editor.render(); return; }
      if (finished.kind === "create") {
        let made = null;
        if (tool.mode === "click" || (tool.mode === "rect" && !finished.moved && tool.click)) {
          made = tool.mode === "click" ? tool.create({ point: [x, y] }, editor) : tool.click([x, y], editor);
        } else if (finished.moved) {
          const [sx, sy] = finished.start;
          if (tool.mode === "rect") {
            const rect = [Math.min(sx, x), Math.min(sy, y), Math.max(sx, x), Math.max(sy, y)];
            if (rect[2] - rect[0] >= (tool.minSize || 4) && rect[3] - rect[1] >= (tool.minSize || 4)) made = tool.create({ rect }, editor);
          } else if (tool.mode === "line") made = tool.create({ points: [[sx, sy], [x, y]] }, editor);
          else if (tool.mode === "path") made = tool.create({ points: [...finished.points, [x, y]] }, editor);
        } else if (tool.mode === "path") made = tool.create({ points: [[x, y]] }, editor);
        const list = [made].flat().filter(Boolean);
        list.forEach((item, index) => {
          item.page ||= editor.page;
          editor.addItem(item, { select: index === list.length - 1, record: index === list.length - 1 });
        });
        if (list.length && tool.once) editor.setTool("select");
        editor.render();
        return;
      }
      if (finished.moved) editor.commit();
      editor.render();
    }
    overlay.addEventListener("pointerup", finish);
    overlay.addEventListener("pointercancel", () => { drag = null; editor.render(); });

    /* keyboard */
    root.addEventListener("keydown", (event) => {
      const target = event.target;
      if (target instanceof HTMLElement && (target.closest("input, textarea, select") || target.isContentEditable)) return;
      const modifier = event.ctrlKey || event.metaKey;
      if (modifier && event.key.toLowerCase() === "z") { event.preventDefault(); if (event.shiftKey) editor.redo(); else editor.undo(); return; }
      if (modifier && event.key.toLowerCase() === "y") { event.preventDefault(); editor.redo(); return; }
      const item = editor.selected;
      if ((event.key === "Delete" || event.key === "Backspace") && item) { event.preventDefault(); editor.remove(item.id); return; }
      if (event.key === "Escape") {
        if (drag) { drag = null; editor.render(); return; }
        if (editor.tool !== "select") editor.setTool("select"); else if (item) editor.select(null);
        return;
      }
      if (item && event.key.startsWith("Arrow") && item.page === editor.page) {
        const def = typeOf(item);
        if (!allowed(def, "movable", item)) return;
        event.preventDefault();
        const step = event.shiftKey ? 10 : 1;
        const dx = event.key === "ArrowLeft" ? -step : event.key === "ArrowRight" ? step : 0;
        const dy = event.key === "ArrowUp" ? -step : event.key === "ArrowDown" ? step : 0;
        (def?.move || moveGeneric)(item, dx, dy);
        editor.commit();
        editor.render();
      }
    });

    /* rendering */
    function renderItems() {
      itemsLayer.replaceChildren();
      const scale = px();
      pageItems().forEach((item) => {
        const def = typeOf(item);
        if (!def) return;
        let node;
        try { node = def.render(item, { editor, px: scale, selected: item.id === editor.selectedId, page: editor.page }); } catch { node = null; }
        if (!node) return;
        const group = svg("g", { "data-id": item.id, class: `ed-item${item.id === editor.selectedId ? " selected" : ""}` });
        group.append(node);
        itemsLayer.append(group);
      });
      const current = editor.tools.get(editor.tool);
      if (drag?.kind === "create" && current?.preview) {
        const [sx, sy] = drag.start;
        const [x, y] = drag.current;
        const argument = current.mode === "rect" ? { rect: [Math.min(sx, x), Math.min(sy, y), Math.max(sx, x), Math.max(sy, y)] }
          : current.mode === "line" ? { points: [[sx, sy], [x, y]] } : { points: drag.points };
        const ghost = current.preview(argument, editor);
        const def = ghost && typeOf(ghost);
        if (def) itemsLayer.append(svg("g", { class: "ed-ghost" }, def.render({ page: editor.page, ...ghost }, { editor, px: scale, selected: false, page: editor.page })));
      }
      if (current?.overlay) { const extraNode = current.overlay(editor); if (extraNode) itemsLayer.append(extraNode); }
    }
    function renderHandles() {
      handlesLayer.replaceChildren();
      const item = editor.selected;
      if (!item || item.page !== editor.page || editor.tool !== "select") return;
      const b = boundsOf(item);
      if (!b) return;
      const scale = px();
      handlesLayer.append(svg("rect", { x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1], class: "ed-frame", "stroke-width": 1.2 * scale, "stroke-dasharray": `${4 * scale} ${3 * scale}`, fill: "none" }));
      const def = typeOf(item);
      if (def?.resize && allowed(def, "resizable", item) && allowed(def, "movable", item)) {
        const size = HANDLE * scale;
        Object.values(handlePoints(b)).forEach(([hx, hy]) => {
          handlesLayer.append(svg("rect", { x: hx - size / 2, y: hy - size / 2, width: size, height: size, class: "ed-handle", "stroke-width": scale }));
        });
      }
    }
    function renderList() {
      listHead.textContent = t("editor.items");
      listEl.replaceChildren();
      if (!editor.items.length) {
        const empty = html("li", "ed-empty muted", t("editor.empty"));
        listEl.append(empty);
        return;
      }
      let lastPage = 0;
      let lastGroup = "";
      [...editor.items].sort((a, b) => a.page - b.page).forEach((item) => {
        const def = typeOf(item);
        const groupKey = typeof def?.group === "function" ? def.group(item) : def?.group;
        const group = groupKey ? t(groupKey) : "";
        if (item.page !== lastPage || group !== lastGroup) {
          lastPage = item.page;
          lastGroup = group;
          listEl.append(html("li", "ed-list-page", `${t("editor.pageN", { page: item.page })}${group ? ` · ${group}` : ""}`));
        }
        const row = html("li", `ed-row${item.id === editor.selectedId ? " selected" : ""}`);
        row.dataset.id = item.id;
        const label = html("button", "ed-row-label", def?.label ? def.label(item) : item.type);
        label.type = "button";
        label.addEventListener("click", () => editor.select(item.id));
        row.append(label);
        if (allowed(def, "deletable", item)) {
          const remove = html("button", "icon-button danger");
          remove.type = "button";
          remove.title = t("editor.delete");
          remove.setAttribute("aria-label", t("editor.delete"));
          remove.append(glyphIcon("<path d='M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3'/>"));
          remove.addEventListener("click", () => editor.remove(item.id));
          row.append(remove);
        }
        listEl.append(row);
      });
    }
    editor.render = () => {
      renderItems();
      renderHandles();
      renderList();
      total.textContent = `/ ${editor.pages || 1}`;
      pageInput.max = String(editor.pages || 1);
      if (document.activeElement !== pageInput) pageInput.value = String(editor.page);
      prev.disabled = editor.page <= 1;
      next.disabled = editor.page >= (editor.pages || 1);
      stage.classList.toggle("empty", !editor.docId);
      emit("render");
    };
    if (typeof ResizeObserver === "function") new ResizeObserver(() => { if (editor.docId) renderHandles(); }).observe(stage);

    resetHistory();
    editor.relabel();
    return editor;
  }

  /* After a successful save the tool continues on the SAVED file: the response body is read from a
     clone (the app downloads the original), the current file entry is replaced by it and registered
     as a new document, so the editor reloads with what was just saved as "existing" and the pending
     items are gone - saving again can never send them twice. Call from a tool's `detail` hook. */
  function continueOnResult(response) {
    const clone = response.clone();
    const name = filenameFrom(response);
    clone.blob().then((blob) => {
      const entry = state.files[0];
      if (!entry) return;
      const old = state.metadata.get(entry.id);
      if (old?.docId) api(`/api/documents/${old.docId}`, { method: "DELETE" }).catch(() => {});
      entry.file = new File([blob], name, { type: "application/pdf" });
      loadDocument(entry);
    }).catch(() => { /* the editor simply keeps its state */ });
  }

  return { mount, registerType, continueOnResult, svg, html, wrapText, rectOf, clamp, moveGeneric, boundsOfPoints, types };
})();
