"use strict";

/* ───────────── Annotate & markup ("Açıklama ekle") ─────────────
   Built on the shared page editor (editor.js). Items are the annotations to add (highlight,
   underline, strikeout, sticky note, text box, ink, rectangle, ellipse, line, arrow, stamp) plus
   the annotations already in the PDF ("existing": outline only, the picture shows them; they can
   be deleted and their comment edited). `build()` sends new items, deleted ids and edited
   comments to POST /api/annotate, which writes real PDF annotations with appearance streams.
   Coordinates are displayed points, the same system as Crop / Redact / Sign. */

const ANN_AUTHOR_KEY = "pav-annot-author";
const ann = {
  editor: null,
  docId: null,
  token: 0,
  loading: false,
  error: null,
  info: null, // answer of /api/annotations
  words: new Map(), // page -> [{ text, box, line }]
  wordsLoading: new Set(),
  selection: null, // { page, from, to } while dragging with a text tool
  ui: {},
};

const annSvg = PavEditor.svg;
const annColor = (id) => ann.ui[id]?.value || "#d32f2f";
const annNumber = (id, fallback) => {
  const value = Number(ann.ui[id]?.value);
  return Number.isFinite(value) && value > 0 ? value : fallback;
};

function annDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

function annAuthor() {
  const input = $("#ann-author");
  return (input?.value || "").trim();
}

/* ───────────── Geometry helpers ───────────── */
function annSegmentDistance(p, a, b) {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const length = dx * dx + dy * dy;
  const t0 = length ? PavEditor.clamp(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length, 0, 1) : 0;
  return Math.hypot(p[0] - (a[0] + t0 * dx), p[1] - (a[1] + t0 * dy));
}

function annPolylineHit(points, x, y, reach) {
  if (points.length === 1) return Math.hypot(points[0][0] - x, points[0][1] - y) <= reach;
  return points.some((point, index) => index && annSegmentDistance([x, y], points[index - 1], point) <= reach);
}

function annSmooth(points, level) {
  let list = [];
  points.forEach((point) => {
    const last = list[list.length - 1];
    if (!last || Math.hypot(point[0] - last[0], point[1] - last[1]) >= 1) list.push(point);
  });
  for (let pass = 0; pass < level && list.length > 2; pass += 1) {
    const out = [list[0]];
    for (let i = 0; i < list.length - 1; i += 1) {
      const [a, b] = [list[i], list[i + 1]];
      out.push([a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25], [a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75]);
    }
    out.push(list[list.length - 1]);
    list = out;
  }
  return list.map((p) => [Math.round(p[0] * 100) / 100, Math.round(p[1] * 100) / 100]);
}

const annPathData = (points) => points.map((p, i) => `${i ? "L" : "M"}${p[0]} ${p[1]}`).join(" ") + (points.length === 1 ? ` L${points[0][0] + 0.01} ${points[0][1]}` : "");

function annMapRect(points, from, to) {
  const sx = from[2] - from[0] || 1;
  const sy = from[3] - from[1] || 1;
  return points.map((p) => [to[0] + ((p[0] - from[0]) / sx) * (to[2] - to[0]), to[1] + ((p[1] - from[1]) / sy) * (to[3] - to[1])]);
}

const annShort = (text, max = 36) => {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
};

/* ───────────── Item types ───────────── */
const annMarkup = (kind) => ({
  movable: () => false,
  label: (item) => `${t(`annotate.tool.${kind}`)}${item.contents ? ` · ${annShort(item.contents)}` : ""}`,
  group: "annotate.groupNew",
  render(item, ctx) {
    const group = annSvg("g");
    item.quads.forEach(([x0, y0, x1, y1]) => {
      if (kind === "highlight") {
        group.append(annSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: item.color, "fill-opacity": item.opacity ?? 0.5, style: "mix-blend-mode:multiply" }));
      } else {
        const y = kind === "underline" ? y1 - 0.6 : (y0 + y1) / 2;
        group.append(annSvg("line", { x1: x0, y1: y, x2: x1, y2: y, stroke: item.color, "stroke-width": Math.max(0.8, Math.min(2, (y1 - y0) * 0.07)) }));
      }
      if (ctx.selected) group.append(annSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: "none", stroke: "#1a7f70", "stroke-width": ctx.px, "stroke-dasharray": `${3 * ctx.px} ${2 * ctx.px}` }));
    });
    return group;
  },
  hitTest: (item, x, y, tol) => item.quads.some((q) => x >= q[0] - tol && x <= q[2] + tol && y >= q[1] - tol && y <= q[3] + tol),
  serialize: (item) => ({ type: item.type, page: item.page, quads: item.quads, color: item.color, opacity: item.opacity ?? 0.5, contents: item.contents || "", author: annAuthor() }),
});
["highlight", "underline", "strikeout"].forEach((kind) => PavEditor.registerType(kind, annMarkup(kind)));

PavEditor.registerType("note", {
  group: "annotate.groupNew",
  label: (item) => `${t("annotate.tool.note")}${item.contents ? ` · ${annShort(item.contents)}` : ""}`,
  bounds: (item) => [item.x, item.y, item.x + 20, item.y + 20],
  render(item) {
    return annSvg("g", {},
      annSvg("rect", { x: item.x + 1.5, y: item.y + 1.5, width: 17, height: 17, rx: 2, fill: item.color, stroke: "#4d4000", "stroke-width": 1 }),
      annSvg("path", { d: `M${item.x + 4.5} ${item.y + 6}H${item.x + 15.5}M${item.x + 4.5} ${item.y + 9.5}H${item.x + 15.5}M${item.x + 4.5} ${item.y + 13}H${item.x + 11}`, stroke: "#4d4000", "stroke-width": 0.9, fill: "none" }));
  },
  serialize: (item) => ({ type: "note", page: item.page, x: item.x, y: item.y, contents: item.contents || "", color: item.color, author: annAuthor() }),
});

PavEditor.registerType("freetext", {
  group: "annotate.groupNew",
  label: (item) => `${t("annotate.tool.freetext")} · ${annShort(item.text)}`,
  resize(item, rect) { item.rect = rect; },
  render(item) {
    const [x0, y0, x1, y1] = item.rect;
    const size = item.font_size || 12;
    const group = annSvg("g");
    group.append(annSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: item.fill || "none", stroke: item.border || "rgba(0,0,0,.25)", "stroke-width": item.border ? 1 : 0.6, "stroke-dasharray": item.border ? "" : "3 2" }));
    const lines = PavEditor.wrapText(item.text || "", size, x1 - x0 - 4);
    const text = annSvg("text", { x: x0 + 2, y: y0 + 1 + size * 0.9, "font-size": size, "font-family": "Helvetica, Arial, sans-serif", fill: item.color });
    lines.forEach((line, index) => {
      const span = annSvg("tspan", { x: x0 + 2, dy: index ? size * 1.15 : 0 });
      span.textContent = line || " ";
      text.append(span);
    });
    group.append(annSvg("clipPath", { id: `ann-clip-${item.id}` }, annSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0 })));
    text.setAttribute("clip-path", `url(#ann-clip-${item.id})`);
    group.append(text);
    return group;
  },
  serialize: (item) => ({ type: "freetext", page: item.page, rect: item.rect, text: item.text, font_size: item.font_size, color: item.color, fill: item.fill || "", border: item.border || "", align: item.align || 0, author: annAuthor() }),
});

PavEditor.registerType("ink", {
  group: "annotate.groupNew",
  label: (item) => `${t("annotate.tool.ink")} · ${item.strokes.length}`,
  render: (item) => annSvg("g", {}, ...item.strokes.map((stroke) => annSvg("path", { d: annPathData(stroke), fill: "none", stroke: item.color, "stroke-opacity": item.opacity ?? 1, "stroke-width": item.width, "stroke-linecap": "round", "stroke-linejoin": "round" }))),
  hitTest: (item, x, y, tol) => item.strokes.some((stroke) => annPolylineHit(stroke, x, y, item.width / 2 + tol)),
  resize(item, rect, base) {
    const from = PavEditor.rectOf(base);
    item.strokes = base.strokes.map((stroke) => annMapRect(stroke, from, rect));
  },
  serialize: (item) => ({ type: "ink", page: item.page, strokes: item.strokes, color: item.color, width: item.width, opacity: item.opacity ?? 1, author: annAuthor() }),
});

["rect", "ellipse"].forEach((kind) => PavEditor.registerType(kind, {
  group: "annotate.groupNew",
  label: () => t(`annotate.tool.${kind}`),
  resize(item, rect) { item.rect = rect; },
  render(item) {
    const [x0, y0, x1, y1] = item.rect;
    const common = { fill: item.fill || "none", "fill-opacity": item.opacity ?? 1, stroke: item.stroke || "none", "stroke-opacity": item.opacity ?? 1, "stroke-width": item.width };
    const inset = item.width / 2;
    return kind === "rect"
      ? annSvg("rect", { x: x0 + inset, y: y0 + inset, width: Math.max(x1 - x0 - item.width, 0.5), height: Math.max(y1 - y0 - item.width, 0.5), ...common })
      : annSvg("ellipse", { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, rx: Math.max((x1 - x0 - item.width) / 2, 0.5), ry: Math.max((y1 - y0 - item.width) / 2, 0.5), ...common });
  },
  hitTest(item, x, y, tol) {
    const [x0, y0, x1, y1] = item.rect;
    if (x < x0 - tol || x > x1 + tol || y < y0 - tol || y > y1 + tol) return false;
    if (item.fill) return true; // a filled shape is grabbed anywhere, an outline only near its edge
    const band = item.width + tol + 3;
    return x < x0 + band || x > x1 - band || y < y0 + band || y > y1 - band;
  },
  serialize: (item) => ({ type: kind, page: item.page, rect: item.rect, stroke: item.stroke || "none", fill: item.fill || "", width: item.width, opacity: item.opacity ?? 1, author: annAuthor() }),
}));

["line", "arrow"].forEach((kind) => PavEditor.registerType(kind, {
  group: "annotate.groupNew",
  label: () => t(`annotate.tool.${kind}`),
  bounds: (item) => PavEditor.boundsOfPoints(item.points, item.width / 2),
  hitTest: (item, x, y, tol) => annPolylineHit(item.points, x, y, item.width / 2 + tol),
  resize(item, rect, base) { item.points = annMapRect(base.points, PavEditor.boundsOfPoints(base.points), rect); },
  render(item) {
    const [a, b] = item.points;
    const group = annSvg("g");
    const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const head = kind === "arrow" ? Math.max(8, item.width * 4) : 0;
    let end = b;
    if (kind === "arrow" && length > 1e-6) {
      const ux = (b[0] - a[0]) / length;
      const uy = (b[1] - a[1]) / length;
      end = [b[0] - ux * head * 0.8, b[1] - uy * head * 0.8];
      const base = [b[0] - ux * head, b[1] - uy * head];
      const spread = head * 0.4;
      group.append(annSvg("path", { d: `M${b[0]} ${b[1]}L${base[0] - uy * spread} ${base[1] + ux * spread}L${base[0] + uy * spread} ${base[1] - ux * spread}Z`, fill: item.stroke, "fill-opacity": item.opacity ?? 1 }));
    }
    group.append(annSvg("line", { x1: a[0], y1: a[1], x2: end[0], y2: end[1], stroke: item.stroke, "stroke-opacity": item.opacity ?? 1, "stroke-width": item.width, "stroke-linecap": "round" }));
    return group;
  },
  serialize: (item) => ({ type: kind, page: item.page, points: [...item.points[0], ...item.points[1]], stroke: item.stroke, width: item.width, opacity: item.opacity ?? 1, author: annAuthor() }),
}));

PavEditor.registerType("stamp", {
  group: "annotate.groupNew",
  label: (item) => `${t("annotate.tool.stamp")} · ${annShort(item.text, 24)}`,
  resize(item, rect) { item.rect = rect; },
  render(item) {
    const [x0, y0, x1, y1] = item.rect;
    const frame = Math.max(1.5, Math.min(4, (y1 - y0) * 0.08));
    const group = annSvg("g", {}, annSvg("rect", { x: x0 + frame / 2, y: y0 + frame / 2, width: x1 - x0 - frame, height: y1 - y0 - frame, fill: "none", stroke: item.color, "stroke-width": frame }));
    const text = annSvg("text", { x: (x0 + x1) / 2, y: (y0 + y1) / 2, "text-anchor": "middle", "dominant-baseline": "central", "font-weight": 700, "font-family": "Helvetica, Arial, sans-serif", fill: item.color, "font-size": Math.max(4, Math.min((y1 - y0) * 0.55, (x1 - x0 - 4 * frame - 4) / Math.max(String(item.text).length * 0.62, 1))) });
    text.textContent = item.text;
    group.append(text);
    return group;
  },
  serialize: (item) => ({ type: "stamp", page: item.page, rect: item.rect, text: item.text, color: item.color, author: annAuthor() }),
});

PavEditor.registerType("existing", {
  group: "annotate.groupExisting",
  movable: () => false,
  label(item) {
    const parts = [item.subtype, item.author, annShort(item.contents, 30)].filter(Boolean);
    return `${item.deleted ? "✕ " : ""}${parts.join(" · ")}`;
  },
  onDelete(item) { item.deleted = true; return true; },
  render(item, ctx) {
    const [x0, y0, x1, y1] = item.rect;
    const colour = item.deleted ? "#cf3427" : "#2563eb";
    const group = annSvg("g", {}, annSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: item.deleted ? "rgba(207,52,39,.12)" : "rgba(37,99,235,.06)", stroke: colour, "stroke-width": 1.2 * ctx.px, "stroke-dasharray": `${4 * ctx.px} ${3 * ctx.px}` }));
    if (item.deleted) group.append(annSvg("path", { d: `M${x0} ${y0}L${x1} ${y1}M${x1} ${y0}L${x0} ${y1}`, stroke: colour, "stroke-width": ctx.px }));
    return group;
  },
});

/* ───────────── Text selection tool (highlight / underline / strikeout) ───────────── */
async function annLoadWords(page) {
  if (ann.words.has(page) || ann.wordsLoading.has(page) || !ann.docId) return;
  ann.wordsLoading.add(page);
  const docId = ann.docId;
  try {
    const body = new FormData();
    body.append("document_id", docId);
    body.append("page", String(page));
    const response = await api("/api/annotate/words", { method: "POST", body });
    if (response.ok && docId === ann.docId) ann.words.set(page, (await response.json()).words || []);
  } catch { /* the tool simply finds no text */ }
  ann.wordsLoading.delete(page);
  annUpdateHints();
  ann.editor?.render();
}

function annNearestWord(page, x, y, limit) {
  const words = ann.words.get(page) || [];
  let best = -1;
  let bestDistance = limit;
  words.forEach((word, index) => {
    const [x0, y0, x1, y1] = word.box;
    const dx = Math.max(x0 - x, 0, x - x1);
    const dy = Math.max(y0 - y, 0, y - y1);
    const distance = Math.hypot(dx, dy);
    if (distance < bestDistance) { best = index; bestDistance = distance; }
  });
  return best;
}

function annSelectedBoxes() {
  const selection = ann.selection;
  if (!selection) return [];
  const words = ann.words.get(selection.page) || [];
  const [from, to] = [Math.min(selection.from, selection.to), Math.max(selection.from, selection.to)];
  const lines = new Map();
  words.slice(from, to + 1).forEach((word) => {
    const box = lines.get(word.line);
    if (!box) lines.set(word.line, [...word.box]);
    else { box[0] = Math.min(box[0], word.box[0]); box[1] = Math.min(box[1], word.box[1]); box[2] = Math.max(box[2], word.box[2]); box[3] = Math.max(box[3], word.box[3]); }
  });
  return [...lines.values()];
}

function annMarkupTool(kind, glyph) {
  return {
    id: kind, label: `annotate.tool.${kind}`, mode: "custom", icon: glyph, cursor: "text", hint: "annotate.hintText",
    activate(editor) { annLoadWords(editor.page); },
    down(pt, event, editor) {
      annLoadWords(editor.page);
      const index = annNearestWord(editor.page, pt[0], pt[1], 14);
      ann.selection = index < 0 ? null : { page: editor.page, from: index, to: index };
      editor.render();
    },
    move(pt, event, editor) {
      if (!ann.selection) return;
      const index = annNearestWord(editor.page, pt[0], pt[1], 60);
      if (index >= 0 && index !== ann.selection.to) { ann.selection.to = index; editor.render(); }
    },
    up(pt, event, editor) {
      const quads = annSelectedBoxes();
      const page = ann.selection?.page;
      ann.selection = null;
      if (!quads.length) return;
      editor.addItem({ type: kind, page, quads, color: annColor(`color-${kind}`), opacity: kind === "highlight" ? annNumber("opacity-highlight", 0.5) : 1, contents: "" });
    },
    overlay(editor) {
      const boxes = annSelectedBoxes();
      if (!boxes.length) return null;
      return annSvg("g", { "pointer-events": "none" }, ...boxes.map((b) => annSvg("rect", { x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1], fill: annColor(`color-${kind}`), "fill-opacity": 0.35 })));
    },
  };
}

/* ───────────── Other tools ───────────── */
const ANN_GLYPHS = {
  highlight: "<path d='m9 11 6 6-5 3H6v-3zM14 6l4 4M3 21h18'/>",
  underline: "<path d='M7 4v7a5 5 0 0 0 10 0V4M5 21h14'/>",
  strikeout: "<path d='M5 12h14M16 7a4 4 0 0 0-4-2c-2.2 0-4 1-4 3 0 4 8 2 8 6 0 2-1.8 3-4 3a4 4 0 0 1-4-2'/>",
  note: "<path d='M5 4h14v12l-4 4H5zM15 20v-4h4M8 9h8M8 13h5'/>",
  freetext: "<path d='M5 6V4h14v2M12 4v16M9 20h6'/>",
  ink: "<path d='M4 20c3-1 4-5 7-8s5-5 8-8l1 1c-3 3-5 5-8 8s-4 7-7 8z'/>",
  rect: "<rect x='4' y='6' width='16' height='12' rx='1'/>",
  ellipse: "<ellipse cx='12' cy='12' rx='8' ry='6'/>",
  line: "<path d='M5 19 19 5'/>",
  arrow: "<path d='M5 19 19 5M10 5h9v9'/>",
  stamp: "<path d='M8 3h8v6l3 4v2H5v-2l3-4zM4 20h16'/>",
};

const annStampText = () => {
  const preset = ann.ui["stamp-preset"]?.value || "approved";
  if (preset === "custom") return (ann.ui["stamp-text"]?.value || "").trim() || "STAMP";
  return t(`annotate.stamp.${preset}`);
};

function annRegisterTools(editor) {
  editor.addTool(annMarkupTool("highlight", ANN_GLYPHS.highlight));
  editor.addTool(annMarkupTool("underline", ANN_GLYPHS.underline));
  editor.addTool(annMarkupTool("strikeout", ANN_GLYPHS.strikeout));
  editor.addTool({
    id: "note", label: "annotate.tool.note", mode: "click", icon: ANN_GLYPHS.note, hint: "annotate.hintNote",
    create: ({ point }) => ({ type: "note", x: Math.min(point[0], editor.size.width - 20), y: Math.min(point[1], editor.size.height - 20), color: annColor("color-note"), contents: "", _focus: true }),
  });
  editor.addTool({
    id: "freetext", label: "annotate.tool.freetext", mode: "rect", icon: ANN_GLYPHS.freetext, hint: "annotate.hintBox", minSize: 12,
    preview: ({ rect }) => ({ type: "freetext", rect, text: t("annotate.defaultText"), font_size: annNumber("size-freetext", 14), color: annColor("color-freetext"), fill: ann.ui["fill-on-freetext"]?.checked ? annColor("fill-freetext") : "" }),
    create: ({ rect }) => ({ type: "freetext", rect, text: t("annotate.defaultText"), font_size: annNumber("size-freetext", 14), color: annColor("color-freetext"), fill: ann.ui["fill-on-freetext"]?.checked ? annColor("fill-freetext") : "", _focus: true }),
    click: ([x, y]) => ({ type: "freetext", rect: [x, y, Math.min(x + 170, editor.size.width), Math.min(y + 44, editor.size.height)], text: t("annotate.defaultText"), font_size: annNumber("size-freetext", 14), color: annColor("color-freetext"), fill: ann.ui["fill-on-freetext"]?.checked ? annColor("fill-freetext") : "", _focus: true }),
  });
  editor.addTool({
    id: "ink", label: "annotate.tool.ink", mode: "path", icon: ANN_GLYPHS.ink, hint: "annotate.hintInk",
    preview: ({ points }) => ({ type: "ink", strokes: [points], color: annColor("color-ink"), width: annNumber("width-ink", 2), opacity: 1 }),
    create: ({ points }) => ({ type: "ink", strokes: [annSmooth(points, Number(ann.ui["smooth-ink"]?.value || 1))], color: annColor("color-ink"), width: annNumber("width-ink", 2), opacity: 1 }),
  });
  ["rect", "ellipse"].forEach((kind) => {
    const make = (rect) => ({ type: kind, rect, stroke: annColor("stroke-shape"), fill: ann.ui["fill-on-shape"]?.checked ? annColor("fill-shape") : "", width: annNumber("width-shape", 2), opacity: annNumber("opacity-shape", 1) });
    editor.addTool({ id: kind, label: `annotate.tool.${kind}`, mode: "rect", icon: ANN_GLYPHS[kind], hint: "annotate.hintShape", preview: ({ rect }) => make(rect), create: ({ rect }) => make(rect) });
  });
  ["line", "arrow"].forEach((kind) => {
    const make = (points) => ({ type: kind, points, stroke: annColor("stroke-line"), width: annNumber("width-line", 2), opacity: annNumber("opacity-line", 1) });
    editor.addTool({ id: kind, label: `annotate.tool.${kind}`, mode: "line", icon: ANN_GLYPHS[kind], hint: "annotate.hintLine", preview: ({ points }) => make(points), create: ({ points }) => make(points) });
  });
  const stamp = (rect) => ({ type: "stamp", rect, text: annStampText(), color: annColor("color-stamp") });
  editor.addTool({
    id: "stamp", label: "annotate.tool.stamp", mode: "rect", icon: ANN_GLYPHS.stamp, hint: "annotate.hintBox", minSize: 12,
    preview: ({ rect }) => stamp(rect), create: ({ rect }) => stamp(rect),
    click: ([x, y]) => stamp([x, y, Math.min(x + 170, editor.size.width), Math.min(y + 48, editor.size.height)]),
  });
}

/* ───────────── Tool options (above the side list) ───────────── */
function annField(labelKey, input, id) {
  const label = PavEditor.html("label", "ed-opt");
  label.append(PavEditor.html("span", "", t(labelKey)), input);
  label.dataset.labelKey = labelKey;
  if (id) ann.ui[id] = input;
  return label;
}

function annInput(type, value, attrs = {}) {
  const input = PavEditor.html("input");
  input.type = type;
  input.value = value;
  Object.entries(attrs).forEach(([key, val]) => { input[key] = val; });
  return input;
}

function annBuildOptions(editor) {
  const box = editor.optionsEl;
  const group = (tools, ...fields) => {
    const wrap = PavEditor.html("div", "ed-opt-group");
    wrap.dataset.for = tools;
    wrap.append(...fields);
    box.append(wrap);
  };
  const select = (values, current, id) => {
    const node = PavEditor.html("select");
    values.forEach(([value, key]) => { const option = PavEditor.html("option", "", t(key)); option.value = value; option.dataset.key = key; node.append(option); });
    node.value = current;
    ann.ui[id] = node;
    return node;
  };
  group("highlight", annField("annotate.color", annInput("color", "#ffeb3b"), "color-highlight"), annField("annotate.opacity", annInput("range", "0.5", { min: "0.1", max: "1", step: "0.05" }), "opacity-highlight"));
  group("underline", annField("annotate.color", annInput("color", "#2e7d32"), "color-underline"));
  group("strikeout", annField("annotate.color", annInput("color", "#d32f2f"), "color-strikeout"));
  group("note", annField("annotate.color", annInput("color", "#ffd54f"), "color-note"));
  group("freetext", annField("annotate.fontSize", annInput("number", "14", { min: "4", max: "200", step: "1" }), "size-freetext"), annField("annotate.color", annInput("color", "#000000"), "color-freetext"),
    annField("annotate.fillColor", annInput("color", "#ffffa8"), "fill-freetext"), annField("annotate.fillOn", annInput("checkbox", ""), "fill-on-freetext"));
  group("ink", annField("annotate.width", annInput("number", "2", { min: "0.5", max: "30", step: "0.5" }), "width-ink"), annField("annotate.color", annInput("color", "#1565c0"), "color-ink"),
    annField("annotate.smoothing", select([["0", "annotate.smoothOff"], ["1", "annotate.smoothLow"], ["2", "annotate.smoothHigh"]], "1", "smooth-ink")));
  group("rect ellipse", annField("annotate.strokeColor", annInput("color", "#d32f2f"), "stroke-shape"), annField("annotate.fillColor", annInput("color", "#ffeb3b"), "fill-shape"), annField("annotate.fillOn", annInput("checkbox", ""), "fill-on-shape"),
    annField("annotate.width", annInput("number", "2", { min: "0", max: "30", step: "0.5" }), "width-shape"), annField("annotate.opacity", annInput("range", "1", { min: "0.1", max: "1", step: "0.05" }), "opacity-shape"));
  group("line arrow", annField("annotate.strokeColor", annInput("color", "#d32f2f"), "stroke-line"), annField("annotate.width", annInput("number", "2", { min: "0.5", max: "30", step: "0.5" }), "width-line"),
    annField("annotate.opacity", annInput("range", "1", { min: "0.1", max: "1", step: "0.05" }), "opacity-line"));
  const preset = select([["approved", "annotate.stamp.approved"], ["draft", "annotate.stamp.draft"], ["confidential", "annotate.stamp.confidential"], ["copy", "annotate.stamp.copy"], ["custom", "annotate.stamp.custom"]], "approved", "stamp-preset");
  const custom = annInput("text", "", { maxLength: 60 });
  group("stamp", annField("annotate.stampText", preset), annField("annotate.stampCustom", custom, "stamp-text"), annField("annotate.color", annInput("color", "#d32f2f"), "color-stamp"));
  const hint = PavEditor.html("p", "muted ed-opt-hint");
  hint.id = "ann-text-hint";
  box.append(hint);
}

function annSyncOptions() {
  const tool = ann.editor?.tool;
  ann.editor?.optionsEl.querySelectorAll(".ed-opt-group").forEach((group) => {
    group.hidden = !(group.dataset.for || "").split(" ").includes(tool);
  });
  annUpdateHints();
}

function annUpdateHints() {
  const node = $("#ann-text-hint");
  if (!node || !ann.editor) return;
  const textTool = ["highlight", "underline", "strikeout"].includes(ann.editor.tool);
  const words = ann.words.get(ann.editor.page);
  node.hidden = !(textTool && words && !words.length);
  node.textContent = t("annotate.noText");
}

/* ───────────── Properties of the selection ───────────── */
function annProp(labelKey, control) {
  const row = PavEditor.html("label", "ed-opt");
  row.append(PavEditor.html("span", "", t(labelKey)), control);
  return row;
}

function annRenderProps(item) {
  const box = ann.editor.propsEl;
  box.replaceChildren();
  if (!item) return;
  box.append(PavEditor.html("h3", "ed-list-head", t("annotate.properties")));
  const live = (control, patch, { numeric = false, event = "input" } = {}) => {
    control.addEventListener(event, () => {
      const value = numeric ? Number(control.value) : control.type === "checkbox" ? control.checked : control.value;
      if (numeric && !Number.isFinite(value)) return;
      ann.editor.update(item.id, patch(value), { record: false });
    });
    control.addEventListener("change", () => ann.editor.commit());
    return control;
  };
  const textArea = (value, key, labelKey) => {
    const area = PavEditor.html("textarea");
    area.rows = 3;
    area.value = value || "";
    live(area, (v) => ({ [key]: v }));
    box.append(annProp(labelKey, area));
    return area;
  };
  let focus = null;
  if (item.type === "existing") {
    const info = PavEditor.html("p", "muted", [item.subtype, item.author, item.date].filter(Boolean).join(" · "));
    box.append(info);
    if (item.deleted) {
      const restore = PavEditor.html("button", "ghost-button", t("annotate.restore"));
      restore.type = "button";
      restore.addEventListener("click", () => { ann.editor.update(item.id, { deleted: false }); annRenderProps(ann.editor.getItem(item.id)); });
      box.append(restore);
    } else {
      focus = textArea(item.contents, "contents", "annotate.contents");
    }
  } else if (["highlight", "underline", "strikeout", "note"].includes(item.type)) {
    focus = textArea(item.contents, "contents", "annotate.comment");
    box.append(annProp("annotate.color", live(annInput("color", item.color), (v) => ({ color: v }))));
  } else if (item.type === "freetext") {
    focus = textArea(item.text, "text", "annotate.text");
    box.append(annProp("annotate.fontSize", live(annInput("number", item.font_size, { min: "4", max: "200" }), (v) => ({ font_size: v }), { numeric: true })));
    box.append(annProp("annotate.color", live(annInput("color", item.color), (v) => ({ color: v }))));
  } else if (item.type === "stamp") {
    focus = annInput("text", item.text, { maxLength: 60 });
    box.append(annProp("annotate.stampText", live(focus, (v) => ({ text: v }))));
    box.append(annProp("annotate.color", live(annInput("color", item.color), (v) => ({ color: v }))));
  } else if (["ink", "rect", "ellipse", "line", "arrow"].includes(item.type)) {
    const colorKey = ["rect", "ellipse", "line", "arrow"].includes(item.type) ? "stroke" : "color";
    box.append(annProp("annotate.strokeColor", live(annInput("color", item[colorKey] && item[colorKey] !== "none" ? item[colorKey] : "#d32f2f"), (v) => ({ [colorKey]: v }))));
    box.append(annProp("annotate.width", live(annInput("number", item.width, { min: "0", max: "30", step: "0.5" }), (v) => ({ width: v }), { numeric: true })));
  }
  if (item._focus && focus) {
    delete item._focus;
    window.setTimeout(() => focus.focus({ preventScroll: true }), 30);
  }
}

/* ───────────── Document loading ───────────── */
async function annLoad(meta) {
  const token = ++ann.token;
  ann.docId = meta.docId;
  ann.loading = true;
  ann.error = null;
  ann.info = null;
  ann.words.clear();
  ann.editor.close();
  ann.editor.open({ docId: meta.docId, pages: meta.pages });
  annStatus();
  try {
    const body = new FormData();
    body.append("document_id", meta.docId);
    const response = await api("/api/annotations", { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    if (token !== ann.token) return;
    ann.info = data;
    ann.editor.setItems(data.annotations.map((entry) => ({
      type: "existing", annId: entry.id, page: entry.page, rect: entry.rect, subtype: entry.type, author: entry.author, contents: entry.contents,
      original: entry.contents, date: entry.date, deleted: false,
    })));
  } catch (error) {
    if (token === ann.token) ann.error = error.message;
  } finally {
    if (token === ann.token) { ann.loading = false; annStatus(); updateSubmitState(); }
  }
}

function annStatus() {
  const status = $("#ann-status");
  const notices = $("#ann-notices");
  if (!status || !notices) return;
  notices.replaceChildren();
  status.textContent = "";
  if (!annDocument()) return;
  if (ann.loading) status.textContent = t("annotate.loading");
  else if (ann.error) status.textContent = ann.error;
  else if (ann.info?.signatures) {
    const box = el("div", "notice warn");
    box.append(icon("alert"), el("p", "", t("annotate.signed", { count: ann.info.signatures })));
    notices.append(box);
  }
  $("#ann-allow-row").hidden = !ann.info?.signatures;
  $("#ann-flatten-all-row").hidden = !$("#ann-flatten").checked;
}

function annEnsureEditor() {
  if (ann.editor) return;
  const editor = PavEditor.mount($("#ann-editor"));
  ann.editor = editor;
  annBuildOptions(editor);
  annRegisterTools(editor);
  editor.on("tool", () => { ann.selection = null; annSyncOptions(); });
  editor.on("select", annRenderProps);
  editor.on("change", () => { annStatus(); updateSubmitState(); });
  editor.on("page", (page) => { if (["highlight", "underline", "strikeout"].includes(editor.tool)) annLoadWords(page); annUpdateHints(); });
  editor.on("render", annUpdateHints);
  editor.relabel();
  annSyncOptions();
}

function annSync() {
  const active = currentTool === "annotate";
  const meta = active ? annDocument() : null;
  if (!active) return;
  annEnsureEditor();
  $("#ann-editor").hidden = !meta;
  $("#ann-options").hidden = !meta;
  if (!meta) {
    if (ann.docId !== null) { ann.docId = null; ann.token += 1; ann.info = null; ann.editor.close(); }
    annStatus();
    return;
  }
  if (ann.docId !== meta.docId) annLoad(meta);
  annStatus();
}

/* ───────────── Submit ───────────── */
const annNewItems = () => (ann.editor ? ann.editor.items.filter((item) => item.type !== "existing") : []);
const annDeleted = () => (ann.editor ? ann.editor.items.filter((item) => item.type === "existing" && item.deleted) : []);
const annEdited = () => (ann.editor ? ann.editor.items.filter((item) => item.type === "existing" && !item.deleted && item.contents !== item.original) : []);

function annReady() {
  if (!annDocument() || ann.loading || ann.error || !ann.editor) return false;
  if (ann.info?.signatures && !$("#ann-allow-sig").checked) return false;
  return annNewItems().length > 0 || annDeleted().length > 0 || annEdited().length > 0 || $("#ann-flatten").checked;
}

function annBuild(data) {
  const serialized = ann.editor.serialize().filter((_, index) => ann.editor.items[index].type !== "existing");
  data.append("items", JSON.stringify(serialized));
  data.append("delete", JSON.stringify(annDeleted().map((item) => item.annId)));
  const edits = {};
  annEdited().forEach((item) => { edits[item.annId] = { contents: item.contents }; });
  data.append("edits", JSON.stringify(edits));
  data.append("author", annAuthor());
  const flatten = $("#ann-flatten").checked;
  data.append("flatten", String(flatten));
  data.append("flatten_all", String(flatten && $("#ann-flatten-all").checked));
  data.append("allow_breaking_signatures", String($("#ann-allow-sig").checked));
}

function annDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-annotate") || ""); } catch { /* no report */ }
  if (!report) return "";
  PavEditor.continueOnResult(response);
  const parts = [];
  if (report.added) parts.push(t("annotate.resultAdded", { count: report.added }));
  if (report.deleted) parts.push(t("annotate.resultDeleted", { count: report.deleted }));
  if (report.edited) parts.push(t("annotate.resultEdited", { count: report.edited }));
  if (report.flattened) parts.push(t("annotate.resultFlattened", { count: report.flattened }));
  return parts.join(" · ");
}

$("#ann-author").value = (() => { try { return localStorage.getItem(ANN_AUTHOR_KEY) || ""; } catch { return ""; } })();
$("#ann-author").addEventListener("change", () => {
  try { localStorage.setItem(ANN_AUTHOR_KEY, $("#ann-author").value.trim()); } catch { /* not persisted */ }
});
["#ann-flatten", "#ann-flatten-all", "#ann-allow-sig"].forEach((selector) => {
  $(selector).addEventListener("change", () => { annStatus(); updateSubmitState(); });
});

toolExtensions.annotate = {
  select: annSync,
  render: annSync,
  ready: annReady,
  build: annBuild,
  detail: annDetail,
  language: () => { ann.editor?.relabel(); annBuildLanguage(); annStatus(); },
};

function annBuildLanguage() {
  if (!ann.editor) return;
  ann.editor.optionsEl.querySelectorAll("[data-label-key]").forEach((label) => { label.firstChild.textContent = t(label.dataset.labelKey); });
  ann.editor.optionsEl.querySelectorAll("option[data-key]").forEach((option) => { option.textContent = t(option.dataset.key); });
  annRenderProps(ann.editor.selected);
  annUpdateHints();
}
