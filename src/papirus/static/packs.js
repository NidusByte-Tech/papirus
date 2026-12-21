"use strict";

/* PDF/A conversion (Ghostscript) and downloadable OCR language packs. Plugs into app.js through
   `toolExtensions` (see sign.js) and uses its helpers: api, t, el, $, openSettings, ... */

/* ───────────── PDF/A tool ───────────── */
const pdfa = { info: null, level: "2b" };

async function pdfaLoadStatus(refresh = false) {
  if (pdfa.info && !refresh) return pdfaRender();
  $("#pdfa-status").hidden = false;
  $("#pdfa-status p").textContent = t("pdfa.checking");
  $("#pdfa-missing").hidden = true;
  try {
    pdfa.info = await (await api(`/api/pdfa/status${refresh ? "?refresh=true" : ""}`)).json();
  } catch {
    pdfa.info = { available: false, too_old: null, min_version: "9.55" };
  }
  pdfaRender();
}

function pdfaRender() {
  const info = pdfa.info;
  if (!info) return;
  const available = Boolean(info.available);
  $("#pdfa-status").hidden = !available;
  $("#pdfa-status p").textContent = available ? t("pdfa.found", { version: info.version }) : "";
  $("#pdfa-missing").hidden = available;
  $("#pdfa-options").hidden = !available;
  $("#pdfa-missing-note").textContent = info.too_old ? t("pdfa.tooOld", { version: info.too_old, min: info.min_version }) : "";
  $("#pdfa-missing-note").hidden = !info.too_old;
  document.querySelectorAll("[data-pdfa-level]").forEach((button) => {
    const active = button.dataset.pdfaLevel === pdfa.level;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  updateSubmitState();
}

document.querySelectorAll("[data-pdfa-level]").forEach((button) => {
  button.addEventListener("click", () => {
    pdfa.level = button.dataset.pdfaLevel;
    pdfaRender();
  });
});
$("#pdfa-recheck").addEventListener("click", () => pdfaLoadStatus(true));

function pdfaDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-papirus-pdfa") || ""); } catch { /* no report */ }
  if (!report) return "";
  let text = t("pdfa.result", { label: report.label });
  if (report.unembedded_fonts) text += t("pdfa.resultFonts", { count: report.unembedded_fonts });
  return text;
}

toolExtensions.pdfa = {
  select: () => { pdfaRender(); pdfaLoadStatus(); },
  ready: () => Boolean(pdfa.info?.available),
  build: (data) => data.append("level", pdfa.level),
  detail: pdfaDetail,
  render: () => { if (currentTool === "pdfa" || (currentTool === "batch" && batchState.op === "pdfa")) pdfaRender(); },
  language: () => { pdfaRender(); olRender(); },
  settings: () => olLoad(),
};

/* ───────────── Settings: OCR language packs ───────────── */
let olInfo = null;
let olTimer = null;
let olError = null;

async function olLoad() {
  try {
    const response = await api("/api/ocr/languages");
    if (!response.ok) throw new Error();
    olInfo = await response.json();
    olError = null;
  } catch {
    olError = t("ocrlang.failed");
  }
  olRender();
  olSchedule();
}

function olSchedule() {
  clearTimeout(olTimer);
  const running = olInfo?.languages.some((language) => language.state === "downloading");
  if (running && settingsDialog.open) olTimer = setTimeout(olLoad, 800);
  else if (olInfo && olWasRunning) olRefreshOcr();
}

let olWasRunning = false;

function olRefreshOcr() {
  // A language was installed or removed: the OCR tool's language chips must be re-read.
  olWasRunning = false;
  ocrInfo = null;
  if (currentTool === "ocr" || (currentTool === "batch" && batchState.op === "ocr")) loadOcrStatus();
}

function olRender() {
  const list = $("#ocrlang-list");
  if (!list) return;
  list.replaceChildren();
  if (olError) { list.append(el("p", "muted", olError)); return; }
  if (!olInfo) { list.append(el("p", "muted", t("ocrlang.loading"))); return; }
  const query = $("#ocrlang-search").value.trim().toLocaleLowerCase();
  const rows = olInfo.languages.filter((language) => !query
    || [language.name_tr, language.name_en, language.code].some((text) => text.toLocaleLowerCase().includes(query)));
  if (olInfo.languages.some((language) => language.state === "downloading")) olWasRunning = true;
  if (!rows.length) { list.append(el("p", "muted", t("ocrlang.none"))); return; }
  rows.forEach((language) => {
    const row = el("div", "ocrlang-row");
    const info = el("div", "ocrlang-info");
    info.append(el("strong", "", language.name), el("small", "", `${language.code} · ${formatBytes(language.size)}`));
    row.append(info);
    if (language.installed) row.append(el("span", "ocrlang-badge", t("ocrlang.installed")));
    if (language.state === "downloading") {
      const bar = el("progress");
      bar.max = 100;
      bar.value = Math.round(language.progress * 100);
      bar.setAttribute("aria-label", t("ocrlang.progress", { name: language.name }));
      row.append(bar);
    }
    const button = el("button", "ghost-button");
    button.type = "button";
    if (language.state === "downloading") {
      button.textContent = t("ocrlang.cancel");
      button.addEventListener("click", () => olAct("DELETE", language.code));
    } else if (language.installed) {
      button.textContent = t("ocrlang.remove");
      button.addEventListener("click", () => olAct("DELETE", language.code));
    } else {
      button.textContent = t("ocrlang.download");
      button.addEventListener("click", () => olAct("POST", language.code));
    }
    row.append(button);
    if (language.state === "error" && language.error) row.append(el("small", "warn ocrlang-error", language.error));
    list.append(row);
  });
}

async function olAct(method, code) {
  olWasRunning = true;
  try { await api(`/api/ocr/languages/${encodeURIComponent(code)}`, { method }); } catch { /* shown by the next refresh */ }
  await olLoad();
}
$("#ocrlang-search").addEventListener("input", olRender);
