"use strict";

/* ───────────── Attachments ─────────────
   List, extract, delete, rename and add the files embedded in a PDF. Loaded after app.js: it shares
   app.js's globals (state, api, t, el, $, icon, formatBytes, ...) and plugs into it through
   `toolExtensions`.

   Listing and extracting go straight to /api/attachments/list and /extract (the document is already
   registered on the server). Everything else (delete, rename, add) is collected here and sent
   together by the main button to /api/attachments/save, which writes a new PDF. Attachments are never
   opened: extracting only saves them, and types that can run code ask for a second click first. */

const ATT_RELATIONSHIPS = ["Source", "Data", "Alternative", "Supplement", "Unspecified"];

const att = {
  docId: null,
  token: 0,
  loading: false,
  error: null,
  data: null, // answer of /api/attachments/list
  deleted: new Set(), // ids
  renames: new Map(), // id -> new name
  renaming: null, // id being renamed inline
  confirm: null, // id waiting for the "dangerous type" confirmation
  added: [], // { key, file, description, relationship }
  nextKey: 1,
  busy: false,
};

function attDocument() {
  const entry = state.files[0];
  const meta = entry && state.metadata.get(entry.id);
  return meta?.status === "ready" && meta.docId ? meta : null;
}

function attReset() {
  att.token += 1;
  Object.assign(att, {
    docId: null, loading: false, error: null, data: null, renaming: null, confirm: null, added: [],
  });
  att.deleted.clear();
  att.renames.clear();
}

async function attLoad(meta) {
  const token = ++att.token;
  att.docId = meta.docId;
  att.loading = true;
  att.error = null;
  att.data = null;
  att.deleted.clear();
  att.renames.clear();
  att.added = [];
  renderAttachments();
  try {
    const body = new FormData();
    body.append("document_id", meta.docId);
    const response = await api("/api/attachments/list", { method: "POST", body });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    if (token !== att.token) return;
    att.data = data;
  } catch (error) {
    if (token === att.token) att.error = error.message;
  } finally {
    if (token === att.token) {
      att.loading = false;
      renderAttachments();
      updateSubmitState();
    }
  }
}

function attSyncDocument() {
  const meta = currentTool === "attachments" ? attDocument() : null;
  if (!meta) {
    if (att.docId !== null) attReset();
    return null;
  }
  if (att.docId !== meta.docId) attLoad(meta);
  return meta;
}

/* ───────────── Helpers ───────────── */
const attChanges = () => att.added.length + att.deleted.size + att.renames.size;
const attExtension = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : "");
const ATT_DANGEROUS = new Set(["exe", "js", "bat", "cmd", "ps1", "vbs", "scr", "lnk", "hta", "jar", "msi", "com", "dll", "vbe", "jse", "wsf", "reg", "pif", "cpl"]);

function attDate(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(I18N.lang === "tr" ? "tr-TR" : "en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function attButton(label, handler, className = "ghost-button") {
  const button = el("button", className, label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function attErrors() {
  const errors = [];
  const files = att.data?.max_files || 50;
  const size = att.data?.max_file_mb || 100;
  if (att.added.length > files) errors.push(t("attachments.errTooMany", { files }));
  att.added.forEach((item) => {
    if (item.file.size > size * 1048576) errors.push(t("attachments.errTooBig", { name: item.file.name, size }));
  });
  return errors;
}

/* ───────────── Extract ───────────── */
async function attExtract(names, all = false) {
  const meta = attDocument();
  if (!meta || att.busy) return;
  att.busy = true;
  hideMessage();
  try {
    const body = new FormData();
    body.append("document_id", meta.docId);
    body.append("names", JSON.stringify(names));
    body.append("all", String(all));
    const response = await api("/api/attachments/extract", { method: "POST", body });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(typeof data.detail === "string" ? data.detail : t("error.generic"));
    }
    const filename = filenameFrom(response);
    const resultId = response.headers.get("x-result-id");
    if (desktopApi() && resultId) {
      if (response.body) await response.body.cancel();
      else await response.arrayBuffer();
      showResult({ filename, resultId });
      await saveDesktopResult(resultId, filename, "");
    } else {
      downloadBlob(await response.blob(), filename);
      showResult({ filename, detail: t("result.downloading") });
    }
  } catch (error) {
    showRawMessage(error.message);
  } finally {
    att.busy = false;
    att.confirm = null;
    renderAttachments();
  }
}

/* ───────────── List ───────────── */
function attRow(item) {
  const deleted = att.deleted.has(item.id);
  const renamed = att.renames.get(item.id);
  const row = el("li", `att-item${deleted ? " deleted" : ""}${item.dangerous ? " dangerous" : ""}`);
  row.dataset.id = item.id;
  const head = el("div", "att-head");
  head.append(icon("clip"));
  if (att.renaming === item.id) {
    const input = el("input", "att-rename");
    input.type = "text";
    input.value = renamed ?? item.name;
    input.maxLength = 150;
    input.setAttribute("aria-label", t("attachments.renameTo"));
    let finished = false;
    const finish = (commit) => {
      if (finished) return;
      finished = true;
      const value = input.value.trim();
      if (commit && value && value !== item.name) att.renames.set(item.id, value);
      else if (commit) att.renames.delete(item.id);
      att.renaming = null;
      renderAttachments();
      updateSubmitState();
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      if (event.key === "Escape") { event.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", () => finish(true));
    head.append(input);
    window.setTimeout(() => { input.focus(); input.select(); }, 0);
  } else {
    head.append(el("strong", "att-name", renamed ?? item.name));
  }
  const tags = el("span", "att-tags");
  if (item.dangerous) tags.append(el("small", "att-tag danger", t("attachments.dangerous")));
  if (item.relationship) tags.append(el("small", "att-tag", t(`attachments.relationship.${item.relationship}`)));
  tags.append(el("small", "att-tag", item.source === "annotation" ? t("attachments.annotation", { page: item.page }) : t("attachments.embedded")));
  if (renamed) tags.append(el("small", "att-tag", t("attachments.renamed")));
  if (deleted) tags.append(el("small", "att-tag danger", t("attachments.willDelete")));
  head.append(tags);
  row.append(head);

  if (item.description) row.append(el("p", "att-desc", item.description));
  const facts = [];
  if (item.size !== null && item.size !== undefined) facts.push(formatBytes(item.size));
  if (item.mime) facts.push(item.mime);
  if (item.created) facts.push(`${t("attachments.created")}: ${attDate(item.created)}`);
  if (item.modified && item.modified !== item.created) facts.push(`${t("attachments.modified")}: ${attDate(item.modified)}`);
  if (item.checksum) facts.push(`${t("attachments.checksum")} ${item.checksum.slice(0, 8)}…`);
  const meta = el("p", "att-meta", facts.join(" · "));
  if (item.checksum) meta.title = `MD5 ${item.checksum}`;
  row.append(meta);

  if (att.confirm === item.id) {
    const warning = el("div", "notice warn att-confirm");
    warning.append(icon("alert"), el("p", "", t("attachments.dangerousHelp", { type: `.${attExtension(item.safe_name)}` })));
    const actions = el("div", "att-actions");
    actions.append(
      attButton(t("attachments.extractAnyway"), () => attExtract([item.id]), "ghost-button danger"),
      attButton(t("attachments.cancel"), () => { att.confirm = null; renderAttachments(); }),
    );
    warning.append(actions);
    row.append(warning);
  } else {
    const actions = el("div", "att-actions");
    const extract = attButton(t("attachments.extract"), () => {
      if (item.dangerous) { att.confirm = item.id; renderAttachments(); } else attExtract([item.id]);
    });
    extract.disabled = !item.readable || deleted;
    const rename = attButton(t("attachments.rename"), () => { att.renaming = item.id; renderAttachments(); });
    rename.disabled = deleted;
    const remove = deleted
      ? attButton(t("attachments.undo"), () => { att.deleted.delete(item.id); renderAttachments(); updateSubmitState(); })
      : attButton(t("attachments.remove"), () => { att.deleted.add(item.id); renderAttachments(); updateSubmitState(); }, "ghost-button danger");
    actions.append(extract, rename, remove);
    row.append(actions);
  }
  return row;
}

function attNewRow(entry) {
  const row = el("li", "att-item");
  const head = el("div", "att-head");
  head.append(icon("plus"), el("strong", "att-name", entry.file.name));
  const tags = el("span", "att-tags");
  tags.append(el("small", "att-tag", formatBytes(entry.file.size)));
  if (ATT_DANGEROUS.has(attExtension(entry.file.name))) tags.append(el("small", "att-tag danger", t("attachments.dangerous")));
  head.append(tags);
  const fields = el("div", "att-new-fields");
  const description = el("input");
  description.type = "text";
  description.maxLength = 500;
  description.value = entry.description;
  description.placeholder = t("attachments.descriptionPlaceholder");
  description.setAttribute("aria-label", t("attachments.description.field"));
  description.addEventListener("input", () => { entry.description = description.value; });
  const relation = el("select");
  relation.setAttribute("aria-label", t("attachments.relationship"));
  const none = el("option", "", t("attachments.relationshipNone"));
  none.value = "";
  relation.append(none);
  ATT_RELATIONSHIPS.forEach((value) => {
    const option = el("option", "", t(`attachments.relationship.${value}`));
    option.value = value;
    relation.append(option);
  });
  relation.value = entry.relationship;
  relation.addEventListener("change", () => { entry.relationship = relation.value; });
  fields.append(description, relation);
  const actions = el("div", "att-actions");
  actions.append(attButton(t("attachments.removeNew"), () => {
    att.added = att.added.filter((item) => item.key !== entry.key);
    renderAttachments();
    updateSubmitState();
  }, "ghost-button danger"));
  row.append(head, fields, actions);
  return row;
}

function attNotice(kind, key, params = {}) {
  const box = el("div", `notice ${kind}`);
  box.append(icon(kind === "warn" ? "alert" : "info"), el("p", "", t(key, params)));
  return box;
}

function renderAttachments() {
  const active = currentTool === "attachments";
  const meta = attSyncDocument();
  const notices = $("#att-notices");
  notices.replaceChildren();
  const ready = Boolean(active && meta && att.data && !att.loading);
  $("#att-edit").hidden = !ready;
  $("#att-extract-all").hidden = !(ready && att.data.attachments.length > 1);
  if (!active) return;
  const status = $("#att-status");
  const list = $("#att-list");
  if (!meta) { status.textContent = ""; list.replaceChildren(); return; }
  if (att.loading) status.textContent = t("attachments.loading");
  else if (att.error) status.textContent = att.error;
  if (!ready) { list.replaceChildren(); return; }

  const items = att.data.attachments;
  status.textContent = items.length ? t("attachments.count", { count: items.length }) : t("attachments.none");
  if (att.data.signatures) notices.append(attNotice("warn", "attachments.signed", { count: att.data.signatures }));
  if (att.data.pdfa) {
    const old = "12".includes(att.data.pdfa[0]);
    notices.append(attNotice(old ? "warn" : "neutral", old ? "attachments.pdfa" : "attachments.pdfaInfo", { level: att.data.pdfa }));
  }
  list.replaceChildren(...items.map(attRow));
  $("#att-new").replaceChildren(...att.added.map(attNewRow));
  $("#att-add-help").textContent = t("attachments.addHelp", { files: att.data.max_files, size: att.data.max_file_mb });
  $("#att-allow-row").hidden = !att.data.signatures;
  const errors = attErrors();
  const validation = $("#att-validation");
  validation.classList.toggle("invalid", errors.length > 0);
  if (errors.length) validation.textContent = errors.join(" ");
  else if (attChanges()) validation.textContent = t("attachments.changed", { added: att.added.length, deleted: att.deleted.size, renamed: att.renames.size });
  else validation.textContent = t("attachments.unchanged");
}

function attachmentsReady() {
  if (!attDocument() || att.loading || !att.data || att.busy) return false;
  if (!attChanges() || attErrors().length) return false;
  if (att.data.signatures && !$("#att-allow-sig").checked) return false;
  return true;
}

function attachmentsBuild(data) {
  att.added.forEach((item) => data.append("files", item.file, item.file.name));
  data.append("metadata", JSON.stringify(att.added.map((item) => ({ description: item.description.trim(), relationship: item.relationship }))));
  data.append("delete", JSON.stringify([...att.deleted]));
  data.append("renames", JSON.stringify(Object.fromEntries(att.renames)));
  data.append("allow_breaking_signatures", String($("#att-allow-sig").checked));
}

function attachmentsDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-attachments") || ""); } catch { /* no report */ }
  if (!report) return "";
  const parts = [t("attachments.result", { added: report.added, deleted: report.deleted, renamed: report.renamed })];
  if (report.pdfa_broken) parts.push(t("attachments.resultPdfa"));
  return parts.join(" · ");
}

$("#att-add").addEventListener("click", () => $("#att-file-input").click());
$("#att-file-input").addEventListener("change", () => {
  [...$("#att-file-input").files].forEach((file) => {
    att.added.push({ key: att.nextKey++, file, description: "", relationship: "" });
  });
  $("#att-file-input").value = "";
  renderAttachments();
  updateSubmitState();
});
$("#att-extract-all").addEventListener("click", () => {
  const dangerous = att.data?.attachments.some((item) => item.dangerous);
  if (dangerous && att.confirm !== "all") {
    att.confirm = "all";
    $("#att-notices").append(attNotice("warn", "attachments.dangerousHelp", { type: ".exe, .js, .bat …" }));
    const again = attButton(t("attachments.extractAnyway"), () => attExtract([], true), "ghost-button danger");
    $("#att-notices").append(again);
    return;
  }
  attExtract([], true);
});
$("#att-allow-sig").addEventListener("change", updateSubmitState);

toolExtensions.attachments = {
  select: () => { renderAttachments(); },
  render: renderAttachments,
  ready: attachmentsReady,
  build: attachmentsBuild,
  detail: attachmentsDetail,
  language: renderAttachments,
};

toolExtensions["batch:attachments-remove"] = {
  options: () => ({ allow_breaking_signatures: $("#batt-sig").checked }),
};
