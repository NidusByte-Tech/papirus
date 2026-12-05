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
  const install = isMac ? "brew install ghostscript" : /Win/.test(navigator.platform || navigator.userAgent) ? "winget install ArtifexSoftware.GhostScript" : "sudo apt install ghostscript";
  $("#pdfa-install").textContent = install;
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
$("#pdfa-open-settings").addEventListener("click", () => openSettings("#settings-external-group"));

function pdfaDetail(response) {
  let report = null;
  try { report = JSON.parse(response.headers.get("x-pavrelio-pdfa") || ""); } catch { /* no report */ }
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
  language: () => { pdfaRender(); gsRenderSetting(); olRender(); },
  settings: () => { gsLoadSetting(); olLoad(); },
};

/* ───────────── Settings: Ghostscript path ───────────── */
let gsInfo = null;
let gsError = null;

function gsRenderSetting() {
  const status = $("#gs-setting-status");
  if (!status) return;
  status.classList.toggle("ok", Boolean(gsInfo?.available) && !gsError);
  status.classList.toggle("warn", Boolean(gsError) || gsInfo?.available === false);
  if (gsError) status.textContent = gsError;
  else if (!gsInfo) status.textContent = t("pdfa.checking");
  else if (gsInfo.too_old) status.textContent = t("pdfa.tooOld", { version: gsInfo.too_old, min: gsInfo.min_version });
  else if (!gsInfo.available) status.textContent = t("gs.notFound");
  else status.textContent = `${t("gs.found", { version: gsInfo.version, path: gsInfo.path })} · ${t(`gs.source.${gsInfo.source}`)}`;
  const input = $("#gs-path");
  if (document.activeElement !== input && gsInfo && "configured_path" in gsInfo) input.value = gsInfo.configured_path || "";
}

async function gsLoadSetting() {
  try { gsInfo = await (await api("/api/settings/ghostscript")).json(); } catch { /* keep what we have */ }
  gsError = null;
  gsRenderSetting();
}

async function gsSave(path) {
  const buttons = [$("#gs-save"), $("#gs-auto")];
  buttons.forEach((button) => { button.disabled = true; });
  const data = new FormData();
  data.append("path", path);
  try {
    const response = await api("/api/settings/ghostscript", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    gsInfo = body;
    gsError = null;
    pdfa.info = null;
    if (currentTool === "pdfa" || (currentTool === "batch" && batchState.op === "pdfa")) pdfaLoadStatus();
  } catch (error) {
    gsError = error.message; // nothing was saved
  }
  buttons.forEach((button) => { button.disabled = false; });
  gsRenderSetting();
}
$("#gs-save").addEventListener("click", () => gsSave($("#gs-path").value.trim()));
$("#gs-auto").addEventListener("click", () => { $("#gs-path").value = ""; gsSave(""); });
$("#gs-path").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); gsSave($("#gs-path").value.trim()); }
});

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
