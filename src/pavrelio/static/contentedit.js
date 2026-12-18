"use strict";

/* ───────────── Edit content ("İçeriği düzenle") ─────────────
   Built on the shared page editor (editor.js). The editor's items are
     existing objects of the PDF, listed by POST /api/edit/objects page by page:
       "ce_line"       a text line: click it and type to replace it, Delete removes it
       "ce_image_old"  an image placement   (deletable)
       "ce_path"       a group of vector paths (deletable)
     and new objects:
       "ce_text" (text box), "ce_image" (PNG / JPEG), "ce_shape" (rectangle / ellipse / line)
   which can be moved and resized. Existing objects are never moved (v1). `build()` sends them all as
   `items` to POST /api/edit/apply: add_text / add_image / add_shape / delete / replace_text.
   Coordinates are displayed points, like everywhere else in the editor. */

const ce = {
  editor: null,
  docId: null,
  token: 0,
  loading: 0,
  error: null,
  info: null, // { signatures }
  loaded: new Set(), // pages whose objects were requested
  registry: new Map(), // key -> pristine item of an existing object
  images: [], // uploaded pictures: { file, url }
  chosen: -1, // index in `images` used by the image tool
  hoverId: null,
  inline: null, // { id, input, original }
  results: null,
  ui: {},
};

const ceSvg = PavEditor.svg;
const CE_LAYER = { ce_path: 0, ce_image_old: 1, ce_line: 2 };
const CE_FAMILIES = { sans: "Helvetica, Arial, sans-serif", serif: "'Times New Roman', Times, serif", mono: "'Courier New', Courier, monospace" };
const CE_CP1252_EXTRA = new Set("€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ");

function ceDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

const ceShort = (text, length = 34) => { const value = String(text || "").replace(/\s+/g, " ").trim(); return value.length > length ? `${value.slice(0, length - 1)}…` : value; };
const ceIsExisting = (item) => item.type === "ce_line" || item.type === "ce_image_old" || item.type === "ce_path";
const ceIsNew = (item) => item.type === "ce_text" || item.type === "ce_image" || item.type === "ce_shape";

/* ───────────── Prediction of the replacement method (the server decides; this only warns) ───────────── */
function ceWinAnsi(char) {
  const code = char.codePointAt(0);
  return code >= 32 && code <= 255 ? code !== 127 : CE_CP1252_EXTRA.has(char);
}

function cePredict(item) {
  const text = item.text;
  if (!text.trim()) return "delete";
  if (text.includes("\n") || item.encoding === "none") return "new_font";
  const chars = new Set(item.charset || "");
  for (const char of text) {
    if (char === " ") continue;
    if (item.encoding === "full" ? !ceWinAnsi(char) : !chars.has(char)) return "new_font";
  }
  return "in_place";
}

const ceEdited = (item) => item.type === "ce_line" && !item.deleted && item.text !== item.orig;

/* ───────────── Item types ───────────── */
function ceOutline(item, ctx, color, extra = {}) {
  const [x0, y0, x1, y1] = item.rect;
  const hover = ce.hoverId === item.id;
  const show = ce.ui.outlines?.checked !== false || hover || ctx.selected;
  return ceSvg("rect", {
    x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: hover ? `${color}33` : "transparent", stroke: color,
    "stroke-opacity": show ? (hover ? 0.95 : 0.45) : 0, "stroke-width": (hover ? 1.6 : 1) * ctx.px, "stroke-dasharray": `${3 * ctx.px} ${2 * ctx.px}`, ...extra,
  });
}

function ceStrike(item, ctx) {
  const [x0, y0, x1, y1] = item.rect;
  const red = "#cf3427";
  return ceSvg("g", {},
    ceSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: "rgba(207,52,39,.14)", stroke: red, "stroke-width": ctx.px }),
    ceSvg("path", { d: `M${x0} ${y0}L${x1} ${y1}M${x1} ${y0}L${x0} ${y1}`, stroke: red, "stroke-width": ctx.px, fill: "none" }));
}

PavEditor.registerType("ce_line", {
  group: "ce.group.text",
  movable: () => false,
  label(item) {
    const mark = item.deleted ? "✕ " : ceEdited(item) ? "✎ " : "";
    return `${mark}${ceShort(item.deleted ? item.orig : item.text)}`;
  },
  onDelete(item) { item.deleted = true; if (ce.inline?.id === item.id) ceCloseInline(false); return true; },
  render(item, ctx) {
    const group = ceSvg("g", {}, ceOutline(item, ctx, "#2563eb"));
    if (item.deleted) return ceSvg("g", {}, ceStrike(item, ctx));
    if (ceEdited(item) && ce.inline?.id !== item.id) {
      const [x0, y0, x1, y1] = item.rect;
      const [bx, by] = item.baseline;
      const text = ceSvg("text", {
        x: bx, y: by, "font-size": item.size, "font-family": CE_FAMILIES[item.family] || CE_FAMILIES.sans, "font-weight": item.bold ? 700 : 400, "font-style": item.italic ? "italic" : "normal",
        fill: item.color, "pointer-events": "none", transform: item.angle ? `rotate(${-item.angle} ${bx} ${by})` : null, "xml:space": "preserve",
      });
      text.textContent = item.text.replace(/\n/g, " ");
      group.prepend(ceSvg("rect", { x: x0 - 1, y: y0 - 1, width: Math.max(x1 - x0, 4) + 2, height: y1 - y0 + 2, fill: "#fff" }));
      group.append(text);
    }
    return group;
  },
});

PavEditor.registerType("ce_image_old", {
  group: "ce.group.image",
  movable: () => false,
  label: (item) => `${item.deleted ? "✕ " : ""}${t("ce.kind.image")} · ${t("ce.imageSize", { width: item.pixels[0], height: item.pixels[1] })}`,
  onDelete(item) { item.deleted = true; return true; },
  render: (item, ctx) => (item.deleted ? ceStrike(item, ctx) : ceOutline(item, ctx, "#16a34a")),
});

PavEditor.registerType("ce_path", {
  group: "ce.group.path",
  movable: () => false,
  label: (item) => `${item.deleted ? "✕ " : ""}${t("ce.kind.path")} · ${t("ce.pathCount", { count: item.count })}`,
  onDelete(item) { item.deleted = true; return true; },
  hitTest(item, x, y, tol) {
    const [x0, y0, x1, y1] = item.rect;
    if (x < x0 - tol || x > x1 + tol || y < y0 - tol || y > y1 + tol) return false;
    if ((x1 - x0) * (y1 - y0) < 4000) return true; // a small group is grabbed anywhere, a big one near its edge
    const band = 5 + tol;
    return x < x0 + band || x > x1 - band || y < y0 + band || y > y1 - band;
  },
  render: (item, ctx) => (item.deleted ? ceStrike(item, ctx) : ceOutline(item, ctx, "#d97706", { fill: ce.hoverId === item.id ? "#d9770633" : "none" })),
});

PavEditor.registerType("ce_text", {
  group: "ce.group.new",
  label: (item) => `${t("ce.tool.text")} · ${ceShort(item.text, 24)}`,
  resize(item, rect) { item.rect = rect; },
  render(item, ctx) {
    const [x0, y0, x1, y1] = item.rect;
    const family = CE_FAMILIES[item.font] || CE_FAMILIES.sans;
    const lines = PavEditor.wrapText(item.text, item.size, Math.max(x1 - x0, 1), family);
    const anchor = item.align === "center" ? "middle" : item.align === "right" ? "end" : "start";
    const x = item.align === "center" ? (x0 + x1) / 2 : item.align === "right" ? x1 : x0;
    const group = ceSvg("g", {}, ceSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: "transparent", stroke: "#1a7f70", "stroke-opacity": ctx.selected ? 0 : 0.5, "stroke-dasharray": `${3 * ctx.px} ${2 * ctx.px}`, "stroke-width": ctx.px }));
    lines.forEach((line, index) => {
      const node = ceSvg("text", { x, y: y0 + item.size * (0.9 + index * 1.2), "font-size": item.size, "font-family": family, "font-weight": item.bold ? 700 : 400, "font-style": item.italic ? "italic" : "normal", "text-anchor": anchor, fill: item.color, "pointer-events": "none", "xml:space": "preserve" });
      node.textContent = line;
      group.append(node);
    });
    return group;
  },
});

PavEditor.registerType("ce_image", {
  group: "ce.group.new",
  label: (item) => `${t("ce.tool.image")} · ${ceShort(ce.images[item.imageKey]?.file.name || "", 24)}`,
  resize(item, rect) { item.rect = rect; },
  render(item) {
    const [x0, y0, x1, y1] = item.rect;
    const picture = ce.images[item.imageKey];
    return ceSvg("g", {}, ceSvg("image", { href: picture?.url || "", x: x0, y: y0, width: x1 - x0, height: y1 - y0, preserveAspectRatio: item.keep_aspect ? "xMidYMid meet" : "none", opacity: item.opacity }),
      ceSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: "transparent" }));
  },
});

PavEditor.registerType("ce_shape", {
  group: "ce.group.new",
  label: (item) => t(`ce.tool.${item.shape}`),
  bounds: (item) => (item.shape === "line" ? PavEditor.boundsOfPoints(item.points, item.width / 2) : item.rect),
  hitTest(item, x, y, tol) {
    if (item.shape === "line") {
      const [a, b] = item.points;
      const dx = b[0] - a[0];
      const dy = b[1] - a[1];
      const length = dx * dx + dy * dy;
      const u = length ? PavEditor.clamp(((x - a[0]) * dx + (y - a[1]) * dy) / length, 0, 1) : 0;
      return Math.hypot(x - (a[0] + u * dx), y - (a[1] + u * dy)) <= item.width / 2 + tol + 2;
    }
    const [x0, y0, x1, y1] = item.rect;
    if (x < x0 - tol || x > x1 + tol || y < y0 - tol || y > y1 + tol) return false;
    if (item.fill) return true;
    const band = item.width + tol + 3;
    return x < x0 + band || x > x1 - band || y < y0 + band || y > y1 - band;
  },
  resize(item, rect, base) {
    if (item.shape !== "line") { item.rect = rect; return; }
    const from = PavEditor.boundsOfPoints(base.points);
    const mapPoint = (value, a0, a1, b0, b1) => (a1 - a0 > 1e-6 ? b0 + ((value - a0) / (a1 - a0)) * (b1 - b0) : (b0 + b1) / 2);
    item.points = base.points.map((p) => [mapPoint(p[0], from[0], from[2], rect[0], rect[2]), mapPoint(p[1], from[1], from[3], rect[1], rect[3])]);
  },
  render(item) {
    const dash = item.dash === "dashed" ? `${item.width * 3} ${item.width * 1.5}` : item.dash === "dotted" ? `${item.width * 0.1} ${item.width * 2}` : null;
    const common = { stroke: item.stroke || "none", fill: item.fill || "none", "stroke-width": item.width, opacity: item.opacity, "stroke-dasharray": dash, "stroke-linecap": item.dash === "dotted" ? "round" : "butt" };
    if (item.shape === "line") return ceSvg("line", { x1: item.points[0][0], y1: item.points[0][1], x2: item.points[1][0], y2: item.points[1][1], ...common, fill: "none" });
    const [x0, y0, x1, y1] = item.rect;
    return item.shape === "rect"
      ? ceSvg("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, ...common })
      : ceSvg("ellipse", { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, rx: (x1 - x0) / 2, ry: (y1 - y0) / 2, ...common });
  },
});

/* ───────────── Tools and their options ───────────── */
function ceField(labelKey, control, id) {
  const label = PavEditor.html("label", "ed-opt");
  label.append(PavEditor.html("span", "", t(labelKey)), control);
  label.dataset.labelKey = labelKey;
  if (id) ce.ui[id] = control;
  return label;
}

function ceInput(type, value, attrs = {}) {
  const input = PavEditor.html("input");
  input.type = type;
  if (type === "checkbox") input.checked = Boolean(value);
  else input.value = value ?? "";
  Object.entries(attrs).forEach(([key, val]) => { input[key] = val; });
  return input;
}

function ceSelect(options, current, id) {
  const node = PavEditor.html("select");
  options.forEach(([value, key]) => { const option = PavEditor.html("option", "", t(key)); option.value = value; option.dataset.key = key; node.append(option); });
  node.value = current;
  if (id) ce.ui[id] = node;
  return node;
}

const ceNumber = (id, fallback) => { const value = Number(ce.ui[id]?.value); return Number.isFinite(value) && value > 0 ? value : fallback; };
const ceValue = (id, fallback) => ce.ui[id]?.value || fallback;

function ceBuildOptions(editor) {
  const box = editor.optionsEl;
  const group = (tools, ...fields) => {
    const wrap = PavEditor.html("div", "ed-opt-group");
    wrap.dataset.for = tools;
    wrap.append(...fields);
    box.append(wrap);
    return wrap;
  };
  const fonts = [["sans", "ce.font.sans"], ["serif", "ce.font.serif"], ["mono", "ce.font.mono"]];
  const outline = ceInput("checkbox", true);
  ce.ui.outlines = outline;
  const outlineRow = PavEditor.html("label", "check-row");
  outlineRow.dataset.labelKey = "ce.showOutlines";
  outlineRow.append(outline, PavEditor.html("span", "", t("ce.showOutlines")));
  outline.addEventListener("change", () => editor.render());
  group("select", outlineRow);
  group("ce_text", ceField("ce.font", ceSelect(fonts, "sans", "text-font")), ceField("ce.size", ceInput("number", "14", { min: "3", max: "400", step: "1" }), "text-size"),
    ceField("ce.color", ceInput("color", "#000000"), "text-color"), ceField("ce.align", ceSelect([["left", "ce.align.left"], ["center", "ce.align.center"], ["right", "ce.align.right"]], "left", "text-align")),
    ceCheck("ce.bold", "text-bold"), ceCheck("ce.italic", "text-italic"));
  const choose = PavEditor.html("button", "ghost-button", t("ce.imageChoose"));
  choose.type = "button";
  choose.dataset.labelKey = "ce.imageChoose";
  choose.addEventListener("click", () => ceChooseImage());
  const chosen = PavEditor.html("p", "muted ed-opt-hint");
  ce.ui.chosen = chosen;
  group("ce_image", choose, chosen, ceCheck("ce.keepAspect", "image-aspect", true), ceField("ce.opacity", ceInput("range", "1", { min: "0.1", max: "1", step: "0.05" }), "image-opacity"));
  const shapeFields = (suffix) => [ceField("ce.stroke", ceInput("color", "#d32f2f"), `stroke-${suffix}`), ceField("ce.width", ceInput("number", "2", { min: "0.5", max: "30", step: "0.5" }), `width-${suffix}`),
    ceField("ce.opacity", ceInput("range", "1", { min: "0.1", max: "1", step: "0.05" }), `opacity-${suffix}`), ceField("ce.dash", ceSelect([["solid", "ce.dash.solid"], ["dashed", "ce.dash.dashed"], ["dotted", "ce.dash.dotted"]], "solid", `dash-${suffix}`))];
  group("ce_rect ce_ellipse", ...shapeFields("shape"), ceField("ce.fill", ceInput("color", "#ffeb3b"), "fill-shape"), ceCheck("ce.fillOn", "fill-on-shape"));
  group("ce_line", ...shapeFields("line"));
}

function ceCheck(labelKey, id, checked = false) {
  const row = PavEditor.html("label", "check-row");
  row.dataset.labelKey = labelKey;
  const input = ceInput("checkbox", checked);
  ce.ui[id] = input;
  row.append(input, PavEditor.html("span", "", t(labelKey)));
  return row;
}

function ceSyncOptions() {
  const tool = ce.editor?.tool;
  ce.editor?.optionsEl.querySelectorAll(".ed-opt-group").forEach((group) => { group.hidden = !(group.dataset.for || "").split(" ").includes(tool); });
  if (ce.ui.chosen) ce.ui.chosen.textContent = ce.chosen >= 0 ? t("ce.imageChosen", { name: ce.images[ce.chosen].file.name }) : t("ce.imageNone");
}

function ceChooseImage() {
  const picker = document.createElement("input");
  picker.type = "file";
  picker.accept = "image/png,image/jpeg,.png,.jpg,.jpeg";
  picker.addEventListener("change", () => {
    const file = picker.files[0];
    if (!file) return;
    ce.images.push({ file, url: URL.createObjectURL(file) });
    ce.chosen = ce.images.length - 1;
    ceSyncOptions();
  });
  picker.click();
}

function ceTextDefaults() {
  return { font: ceValue("text-font", "sans"), size: ceNumber("text-size", 14), color: ceValue("text-color", "#000000"), align: ceValue("text-align", "left"), bold: Boolean(ce.ui["text-bold"]?.checked), italic: Boolean(ce.ui["text-italic"]?.checked) };
}

function ceShapeItem(shape, geometry) {
  const suffix = shape === "line" ? "line" : "shape";
  const filled = shape !== "line" && ce.ui["fill-on-shape"]?.checked;
  return { type: "ce_shape", shape, ...geometry, stroke: ceValue(`stroke-${suffix}`, "#d32f2f"), fill: filled ? ceValue("fill-shape", "#ffeb3b") : "", width: ceNumber(`width-${suffix}`, 2), opacity: Number(ce.ui[`opacity-${suffix}`]?.value) || 1, dash: ceValue(`dash-${suffix}`, "solid") };
}

function ceRegisterTools(editor) {
  const textItem = (rect, extra = {}) => ({ type: "ce_text", rect, text: t("ce.defaultText"), ...ceTextDefaults(), ...extra });
  editor.addTool({
    id: "ce_text", label: "ce.tool.text", mode: "rect", icon: "<path d='M5 6V4h14v2M12 4v16M9 20h6'/>", hint: "ce.hintText", once: true, minSize: 10,
    preview: ({ rect }) => textItem(rect), create: ({ rect }) => textItem(rect, { _focus: true }),
    click: ([x, y]) => textItem([x, y, Math.min(x + 160, editor.size.width), Math.min(y + 40, editor.size.height)], { _focus: true }),
  });
  const imageItem = (rect, extra = {}) => ({ type: "ce_image", rect, imageKey: ce.chosen, keep_aspect: Boolean(ce.ui["image-aspect"]?.checked), opacity: Number(ce.ui["image-opacity"]?.value) || 1, ...extra });
  editor.addTool({
    id: "ce_image", label: "ce.tool.image", mode: "rect", icon: "<path d='M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M9 9.5v.01'/>", hint: "ce.hintImage", once: true, minSize: 8,
    activate: () => { ceSyncOptions(); if (ce.chosen < 0) ceChooseImage(); },
    preview: ({ rect }) => (ce.chosen >= 0 ? imageItem(rect) : null),
    create: ({ rect }) => { if (ce.chosen < 0) { ceChooseImage(); return null; } return imageItem(rect); },
    click: ([x, y]) => {
      if (ce.chosen < 0) { ceChooseImage(); return null; }
      return imageItem([x, y, Math.min(x + 120, editor.size.width), Math.min(y + 90, editor.size.height)]);
    },
  });
  ["rect", "ellipse"].forEach((shape) => editor.addTool({
    id: `ce_${shape}`, label: `ce.tool.${shape}`, mode: "rect", icon: shape === "rect" ? "<rect x='4' y='6' width='16' height='12'/>" : "<ellipse cx='12' cy='12' rx='8' ry='6'/>", hint: "ce.hintShape", once: true, minSize: 4,
    preview: ({ rect }) => ceShapeItem(shape, { rect }), create: ({ rect }) => ceShapeItem(shape, { rect }),
  }));
  editor.addTool({
    id: "ce_line", label: "ce.tool.line", mode: "line", icon: "<path d='M5 19 19 5'/>", hint: "ce.hintShape", once: true,
    preview: ({ points }) => ceShapeItem("line", { points }), create: ({ points }) => ceShapeItem("line", { points }),
  });
  // the select tool needs its option group too
  editor.tools.get("select").hint = "ce.hintSelect";
}

/* ───────────── Properties of the selection ───────────── */
function ceProp(labelKey, control) {
  const row = PavEditor.html("label", "ed-opt");
  row.append(PavEditor.html("span", "", t(labelKey)), control);
  return row;
}

function ceButton(labelKey, handler, danger = false) {
  const node = PavEditor.html("button", `ghost-button${danger ? " danger" : ""}`, t(labelKey));
  node.type = "button";
  node.addEventListener("click", handler);
  return node;
}

function ceRenderProps(item) {
  const box = ce.editor.propsEl;
  box.replaceChildren();
  if (!item) return;
  const editor = ce.editor;
  const live = (control, patch, { numeric = false, event = "input" } = {}) => {
    control.addEventListener(event, () => {
      const value = numeric ? Number(control.value) : control.type === "checkbox" ? control.checked : control.value;
      if (numeric && !Number.isFinite(value)) return;
      editor.update(item.id, patch(value), { record: false });
      if (item.type === "ce_line") ceRefreshPrediction(item);
    });
    control.addEventListener("change", () => { editor.commit(); updateSubmitState(); ceSummary(); });
    return control;
  };
  box.append(PavEditor.html("h3", "ed-list-head", t("ce.properties")));
  let focus = null;
  if (ceIsExisting(item)) {
    const kind = item.type === "ce_line" ? "ce.kind.line" : item.type === "ce_image_old" ? "ce.kind.image" : "ce.kind.path";
    box.append(PavEditor.html("p", "muted", t(kind)));
    if (item.deleted) {
      box.append(ceButton("ce.restore", () => { editor.update(item.id, { deleted: false }); ceRenderProps(editor.getItem(item.id)); updateSubmitState(); ceSummary(); }));
      return;
    }
    if (item.type === "ce_line") {
      box.append(PavEditor.html("p", "muted", t("ce.lineFont", { font: item.font, size: item.size, encoding: t(`ce.enc.${item.encoding}`) })));
      focus = PavEditor.html("input");
      focus.type = "text";
      focus.value = item.text;
      focus.setAttribute("aria-label", t("ce.inline"));
      ce.ui.propText = focus;
      box.append(ceProp("ce.text", live(focus, (v) => ({ text: v }))));
      const predict = PavEditor.html("p", "muted");
      predict.id = "ce-predict";
      box.append(predict);
      ceRefreshPrediction(item);
      if (item.text !== item.orig) box.append(ceButton("ce.revert", () => { editor.update(item.id, { text: item.orig }); ceRenderProps(editor.getItem(item.id)); updateSubmitState(); ceSummary(); }));
    }
    box.append(ceButton("ce.deleteObject", () => { editor.remove(item.id); ceRenderProps(editor.getItem(item.id)); updateSubmitState(); ceSummary(); }, true));
    return;
  }
  if (item.type === "ce_text") {
    const area = PavEditor.html("textarea");
    area.rows = 4;
    area.value = item.text;
    focus = area;
    box.append(ceProp("ce.text", live(area, (v) => ({ text: v }))));
    box.append(ceProp("ce.font", live(ceSelect([["sans", "ce.font.sans"], ["serif", "ce.font.serif"], ["mono", "ce.font.mono"]], item.font), (v) => ({ font: v }), { event: "change" })));
    box.append(ceProp("ce.size", live(ceInput("number", item.size, { min: "3", max: "400" }), (v) => ({ size: v }), { numeric: true })));
    box.append(ceProp("ce.color", live(ceInput("color", item.color), (v) => ({ color: v }))));
    box.append(ceProp("ce.align", live(ceSelect([["left", "ce.align.left"], ["center", "ce.align.center"], ["right", "ce.align.right"]], item.align), (v) => ({ align: v }), { event: "change" })));
    const flags = PavEditor.html("div", "ed-flags");
    [["ce.bold", "bold"], ["ce.italic", "italic"]].forEach(([key, field]) => {
      const row = PavEditor.html("label", "check-row");
      row.append(live(ceInput("checkbox", item[field]), (v) => ({ [field]: v }), { event: "change" }), PavEditor.html("span", "", t(key)));
      flags.append(row);
    });
    box.append(flags);
  } else if (item.type === "ce_image") {
    const keep = PavEditor.html("label", "check-row");
    keep.append(live(ceInput("checkbox", item.keep_aspect), (v) => ({ keep_aspect: v }), { event: "change" }), PavEditor.html("span", "", t("ce.keepAspect")));
    box.append(keep);
    box.append(ceProp("ce.opacity", live(ceInput("range", item.opacity, { min: "0.1", max: "1", step: "0.05" }), (v) => ({ opacity: v }), { numeric: true })));
  } else if (item.type === "ce_shape") {
    box.append(ceProp("ce.stroke", live(ceInput("color", item.stroke || "#d32f2f"), (v) => ({ stroke: v }))));
    if (item.shape !== "line") {
      const none = ceInput("checkbox", !item.fill);
      const fill = ceInput("color", item.fill || "#ffeb3b");
      live(fill, (v) => ({ fill: v }));
      fill.addEventListener("input", () => { none.checked = false; });
      none.addEventListener("change", () => { editor.update(item.id, { fill: none.checked ? "" : fill.value }); });
      const row = ceProp("ce.fill", fill);
      const noFill = PavEditor.html("label", "check-row");
      noFill.append(none, PavEditor.html("span", "", "—"));
      row.append(noFill);
      box.append(row);
    }
    box.append(ceProp("ce.width", live(ceInput("number", item.width, { min: "0.5", max: "30", step: "0.5" }), (v) => ({ width: v }), { numeric: true })));
    box.append(ceProp("ce.opacity", live(ceInput("range", item.opacity, { min: "0.1", max: "1", step: "0.05" }), (v) => ({ opacity: v }), { numeric: true })));
    box.append(ceProp("ce.dash", live(ceSelect([["solid", "ce.dash.solid"], ["dashed", "ce.dash.dashed"], ["dotted", "ce.dash.dotted"]], item.dash), (v) => ({ dash: v }), { event: "change" })));
  }
  if (item._focus && focus) {
    delete item._focus;
    window.setTimeout(() => { focus.focus({ preventScroll: true }); focus.select?.(); }, 30);
  }
}

function ceRefreshPrediction(item) {
  const node = $("#ce-predict");
  if (!node || item.type !== "ce_line") return;
  node.textContent = item.text === item.orig ? "" : t(`ce.predict.${cePredict(item)}`);
}

/* ───────────── Inline editor of a text line ───────────── */
function ceCloseInline(commit = true) {
  const inline = ce.inline;
  if (!inline) return;
  ce.inline = null;
  const item = ce.editor?.getItem(inline.id);
  if (item) {
    if (commit) ce.editor.update(item.id, { text: inline.input.value }, { record: false });
    else ce.editor.update(item.id, { text: inline.original }, { record: false });
    ce.editor.commit();
  }
  inline.input.remove();
  ce.editor?.root.focus({ preventScroll: true });
  if (item) { ceRenderProps(ce.editor.getItem(item.id)); ceSummary(); updateSubmitState(); }
  ce.editor?.render();
}

function cePlaceInline() {
  const inline = ce.inline;
  if (!inline) return;
  const item = ce.editor.getItem(inline.id);
  if (!item || item.page !== ce.editor.page) { ceCloseInline(false); return; }
  const stage = ce.editor.stage;
  const scale = stage.clientWidth / ce.editor.size.width;
  const [x0, y0, x1, y1] = item.rect;
  const style = inline.input.style;
  style.left = `${x0 * scale - 3}px`;
  style.top = `${y0 * scale - 2}px`;
  style.minWidth = `${Math.max((x1 - x0) * scale + 12, 90)}px`;
  style.height = `${(y1 - y0) * scale + 4}px`;
  style.fontSize = `${Math.max(item.size * scale, 8)}px`;
  style.fontFamily = CE_FAMILIES[item.family] || CE_FAMILIES.sans;
  style.fontWeight = item.bold ? "700" : "400";
  style.fontStyle = item.italic ? "italic" : "normal";
  style.color = item.color;
}

function ceOpenInline(item) {
  if (!item || item.type !== "ce_line" || item.deleted) return;
  if (ce.inline?.id === item.id) return;
  ceCloseInline(true);
  const input = PavEditor.html("input", "ce-inline");
  input.type = "text";
  input.value = item.text;
  input.setAttribute("aria-label", t("ce.inline"));
  input.spellcheck = false;
  ce.inline = { id: item.id, input, original: item.text };
  input.addEventListener("input", () => {
    ce.editor.update(item.id, { text: input.value }, { record: false });
    if (ce.ui.propText?.isConnected) ce.ui.propText.value = input.value;
    ceRefreshPrediction(ce.editor.getItem(item.id));
    ceSummary();
    updateSubmitState();
  });
  input.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Enter") { event.preventDefault(); ceCloseInline(true); }
    else if (event.key === "Escape") { event.preventDefault(); ceCloseInline(event.shiftKey ? false : true); }
  });
  input.addEventListener("blur", () => window.setTimeout(() => { if (ce.inline?.input === input) ceCloseInline(true); }, 0));
  ce.editor.stage.append(input);
  ce.editor.render();
  cePlaceInline();
  input.focus({ preventScroll: true });
  input.select();
}

/* ───────────── Pointer: hover highlight, click to edit ───────────── */
function cePoint(event) {
  const box = ce.editor.overlay.getBoundingClientRect();
  return [(event.clientX - box.left) * (ce.editor.size.width / (box.width || 1)), (event.clientY - box.top) * (ce.editor.size.height / (box.height || 1))];
}

function ceHit(x, y) {
  const editor = ce.editor;
  const tol = 3 * (editor.size.width / (editor.overlay.getBoundingClientRect().width || 1));
  const items = editor.items.filter((item) => item.page === editor.page);
  return [...items].reverse().find((item) => {
    if (item.deleted && !ceIsExisting(item)) return false;
    const def = PavEditor.types.get(item.type);
    if (def?.hitTest) return def.hitTest(item, x, y, tol);
    const rect = PavEditor.rectOf(item);
    return rect && x >= rect[0] - tol && x <= rect[2] + tol && y >= rect[1] - tol && y <= rect[3] + tol;
  }) || null;
}

function ceBindPointer(editor) {
  editor.overlay.addEventListener("pointermove", (event) => {
    if (editor.tool !== "select" || event.buttons) return;
    const [x, y] = cePoint(event);
    const hit = ceHit(x, y);
    const id = hit ? hit.id : null;
    if (id !== ce.hoverId) { ce.hoverId = id; editor.render(); }
  });
  editor.overlay.addEventListener("pointerleave", () => { if (ce.hoverId) { ce.hoverId = null; editor.render(); } });
  // a click (press and release without moving) on a text line opens the inline editor; `click` itself
  // is not used because the editor captures the pointer and re-renders on press
  let press = null;
  editor.overlay.addEventListener("pointerdown", (event) => { press = event.button === 0 ? [event.clientX, event.clientY] : null; });
  editor.overlay.addEventListener("pointerup", (event) => {
    const start = press;
    press = null;
    if (!start || editor.tool !== "select" || Math.hypot(event.clientX - start[0], event.clientY - start[1]) > 4) return;
    const selected = editor.selected;
    if (!selected || selected.type !== "ce_line" || selected.deleted) return;
    const [x, y] = cePoint(event);
    const [x0, y0, x1, y1] = selected.rect;
    if (x >= x0 - 2 && x <= x1 + 2 && y >= y0 - 2 && y <= y1 + 2) window.setTimeout(() => ceOpenInline(selected), 0);
  });
  editor.root.addEventListener("keydown", (event) => {
    const item = editor.selected;
    if ((event.key === "Enter" || event.key === "F2") && item?.type === "ce_line" && !(event.target instanceof HTMLElement && event.target.closest("input, textarea, select"))) {
      event.preventDefault();
      ceOpenInline(item);
    }
  });
}

/* ───────────── Loading objects ───────────── */
const ceKey = (page, id) => `${page}:${id}`;

function ceFromObjects(page, data) {
  const items = [];
  data.paths.forEach((entry) => items.push({ type: "ce_path", key: ceKey(page, entry.id), objId: entry.id, page, rect: entry.box, count: entry.count, deleted: false }));
  data.images.forEach((entry) => items.push({ type: "ce_image_old", key: ceKey(page, entry.id), objId: entry.id, page, rect: entry.box, pixels: entry.pixels, deleted: false }));
  data.texts.forEach((entry) => items.push({
    type: "ce_line", key: ceKey(page, entry.id), objId: entry.id, page, rect: entry.box, baseline: entry.baseline, text: entry.text, orig: entry.text, size: entry.size, angle: entry.angle,
    font: entry.font, family: entry.family, bold: entry.bold, italic: entry.italic, color: entry.color, encoding: entry.encoding, charset: entry.charset || "", deleted: false,
  }));
  return items;
}

function ceInject() {
  const editor = ce.editor;
  if (!editor) return;
  const present = new Set(editor.items.filter((item) => item.key).map((item) => item.key));
  let added = false;
  ce.registry.forEach((pristine, key) => {
    if (present.has(key)) return;
    editor.addItem(structuredClone(pristine), { select: false, record: false });
    added = true;
  });
  if (added || editor.items.some((item, index, list) => index && ceLayer(list[index - 1]) > ceLayer(item))) {
    editor.items.sort((a, b) => ceLayer(a) - ceLayer(b));
    editor.render();
  }
}

const ceLayer = (item) => (item.type in CE_LAYER ? CE_LAYER[item.type] : 3);

async function ceLoadPage(page) {
  if (!ce.docId || ce.loaded.has(page)) return;
  ce.loaded.add(page);
  const token = ce.token;
  ce.loading += 1;
  ceStatus();
  try {
    const body = new FormData();
    body.append("document_id", ce.docId);
    body.append("page", String(page));
    const response = await api("/api/edit/objects", { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    if (token !== ce.token) return;
    if (!ce.info) ce.info = { signatures: data.signatures || 0 };
    ceFromObjects(page, data).forEach((item) => ce.registry.set(item.key, item));
    ceInject();
  } catch (error) {
    if (token === ce.token) { ce.error = error.message; ce.loaded.delete(page); }
  } finally {
    if (token === ce.token) { ce.loading -= 1; ceStatus(); updateSubmitState(); }
  }
}

function ceLoad(meta) {
  ce.token += 1;
  ce.docId = meta.docId;
  ce.error = null;
  ce.info = null;
  ce.loading = 0;
  ce.loaded.clear();
  ce.registry.clear();
  ce.hoverId = null;
  ce.inline = null;
  ce.editor.close();
  ce.editor.open({ docId: meta.docId, pages: meta.pages });
  ceStatus();
}

/* ───────────── Status, summary, results ───────────── */
function cePending() {
  const items = ce.editor ? ce.editor.items : [];
  return items.filter((item) => (ceIsExisting(item) ? (item.deleted || ceEdited(item)) : ceIsNew(item))).length;
}

function ceSummary() {
  const node = $("#ce-summary");
  if (!node) return;
  const count = cePending();
  node.textContent = count ? t("ce.count", { count }) : t("ce.none");
  if (count && ce.results) { ce.results = null; ceRenderResults(); }
}

function ceStatus() {
  const status = $("#ce-status");
  const notices = $("#ce-notices");
  if (!status || !notices) return;
  notices.replaceChildren();
  status.textContent = "";
  if (!ceDocument()) return;
  if (ce.error) status.textContent = ce.error;
  else if (ce.loading) status.textContent = t("ce.loading");
  if (ce.info?.signatures) {
    const box = el("div", "notice warn");
    box.append(icon("alert"), el("p", "", t("ce.signed", { count: ce.info.signatures })));
    notices.append(box);
  }
  $("#ce-allow-row").hidden = !ce.info?.signatures;
  ceSummary();
}

function ceRenderResults() {
  const box = $("#ce-results");
  if (!box) return;
  box.replaceChildren();
  box.hidden = !ce.results;
  if (!ce.results) return;
  box.append(el("h3", "ed-list-head", t("ce.resultsTitle")));
  const list = el("ul", "ce-result-list");
  ce.results.results.forEach((entry) => {
    const replaced = ["in_place", "replaced_with_new_font"].includes(entry.method);
    const boxOverflow = entry.method === "added" && entry.overflow;
    if (!replaced && !boxOverflow && !entry.substituted) return;
    const row = el("li", "");
    row.append(el("span", `ce-badge ${entry.method}`, t(`ce.method.${entry.method}`)));
    const notes = [];
    if (entry.font) notes.push(entry.font);
    if (replaced && entry.overflow) notes.push(t("ce.overflow", { points: entry.extra_points }));
    if (boxOverflow) notes.push(t("ce.boxOverflow"));
    if (entry.off_page) notes.push(t("ce.offPage"));
    if (entry.substituted) notes.push(t("ce.substituted"));
    row.append(el("span", "muted", ` ${t("editor.pageN", { page: entry.page })} · ${notes.join(" · ")}`));
    list.append(row);
  });
  if (list.children.length) box.append(list);
  else box.hidden = true;
}

/* ───────────── Editor, sync ───────────── */
function ceEnsureEditor() {
  if (ce.editor) return;
  const editor = PavEditor.mount($("#ce-editor"));
  ce.editor = editor;
  ceBuildOptions(editor);
  ceRegisterTools(editor);
  ceBindPointer(editor);
  editor.on("tool", () => { ceCloseInline(true); ceSyncOptions(); });
  editor.on("select", (item) => { if (ce.inline && ce.inline.id !== item?.id) ceCloseInline(true); ceRenderProps(item); });
  editor.on("change", () => { ceInject(); ceSummary(); updateSubmitState(); });
  editor.on("page", (page) => { ceCloseInline(true); ceLoadPage(page); });
  editor.on("ready", () => ceLoadPage(editor.page));
  editor.on("render", () => { cePlaceInline(); });
  editor.relabel();
  ceSyncOptions();
}

function ceSync() {
  if (currentTool !== "contentedit") return;
  ceEnsureEditor();
  const meta = ceDocument();
  $("#ce-editor").hidden = !meta;
  $("#ce-options").hidden = !meta;
  if (!meta) {
    if (ce.docId !== null) { ce.docId = null; ce.token += 1; ce.info = null; ce.results = null; ceRenderResults(); ce.editor.close(); }
    ceStatus();
    return;
  }
  if (ce.docId !== meta.docId) ceLoad(meta);
  ceStatus();
}

/* ───────────── Submit ───────────── */
function ceItems() {
  const items = [];
  const used = [];
  const imageIndex = (key) => { if (!used.includes(key)) used.push(key); return used.indexOf(key); };
  (ce.editor ? ce.editor.items : []).forEach((item) => {
    if (item.type === "ce_line") {
      if (item.deleted || !item.text.trim()) items.push({ type: "delete", page: item.page, target: "text", id: item.objId, expect: item.orig });
      else if (item.text !== item.orig) items.push({ type: "replace_text", page: item.page, id: item.objId, text: item.text, expect: item.orig });
    } else if (item.type === "ce_image_old" && item.deleted) items.push({ type: "delete", page: item.page, target: "image", id: item.objId });
    else if (item.type === "ce_path" && item.deleted) items.push({ type: "delete", page: item.page, target: "path", id: item.objId });
    else if (item.type === "ce_text") {
      if (item.text.trim()) items.push({ type: "add_text", page: item.page, rect: item.rect, text: item.text, font: item.font, bold: item.bold, italic: item.italic, size: item.size, color: item.color, align: item.align });
    } else if (item.type === "ce_image") items.push({ type: "add_image", page: item.page, rect: item.rect, image: imageIndex(item.imageKey), keep_aspect: item.keep_aspect, opacity: item.opacity });
    else if (item.type === "ce_shape") {
      items.push({ type: "add_shape", page: item.page, shape: item.shape, ...(item.shape === "line" ? { points: item.points } : { rect: item.rect }), stroke: item.stroke || null, fill: item.fill || null, width: item.width, opacity: item.opacity, dash: item.dash });
    }
  });
  return { items, images: used.map((key) => ce.images[key]) };
}

function ceReady() {
  if (!ceDocument() || ce.error || !ce.editor || ce.loading) return false;
  if (ce.info?.signatures && !$("#ce-allow-sig").checked) return false;
  return ceItems().items.length > 0;
}

function ceBuild(data) {
  const { items, images } = ceItems();
  data.append("items", JSON.stringify(items));
  images.forEach((entry) => data.append("images", entry.file, entry.file.name));
  data.append("allow_breaking_signatures", String($("#ce-allow-sig").checked));
}

function ceDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-edit") || ""); } catch { /* no report */ }
  if (!report) return "";
  PavEditor.continueOnResult(response);
  ce.results = report;
  ceRenderResults();
  const parts = [];
  if (report.added) parts.push(t("ce.resultAdded", { count: report.added }));
  if (report.deleted) parts.push(t("ce.resultDeleted", { count: report.deleted }));
  if (report.in_place) parts.push(t("ce.resultInPlace", { count: report.in_place }));
  if (report.new_font) parts.push(t("ce.resultNewFont", { count: report.new_font }));
  if (report.overflow) parts.push(t("ce.resultOverflow", { count: report.overflow }));
  return parts.join(" · ");
}

$("#ce-allow-sig").addEventListener("change", () => { ceStatus(); updateSubmitState(); });

toolExtensions.contentedit = {
  select: ceSync,
  render: ceSync,
  ready: ceReady,
  build: ceBuild,
  detail: ceDetail,
  language: () => {
    if (!ce.editor) return;
    ce.editor.relabel();
    ce.editor.optionsEl.querySelectorAll("[data-label-key]").forEach((label) => {
      const node = label.classList.contains("check-row") || label.tagName === "BUTTON" ? label.querySelector("span") || label : label.firstChild;
      if (node) node.textContent = t(label.dataset.labelKey);
    });
    ce.editor.optionsEl.querySelectorAll("option[data-key]").forEach((option) => { option.textContent = t(option.dataset.key); });
    ceSyncOptions();
    ceRenderProps(ce.editor.selected);
    ceRenderResults();
    ceStatus();
  },
};
