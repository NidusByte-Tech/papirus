"use strict";

/* HTML -> PDF through an installed Chromium-based browser (Edge, Chrome, Chromium). Plugs into
   app.js through `toolExtensions` (see sign.js) and uses its helpers: api, t, el, $, openSettings, ... */

const htmlpdf = { info: null, entryKey: "", settingError: null };
const HTML_INSTALL = {
  win: "winget install Microsoft.Edge",
  mac: "brew install --cask google-chrome",
  linux: "sudo apt install chromium\nflatpak install flathub org.chromium.Chromium",
};

function htmlActive() {
  return currentTool === "htmlpdf" || (currentTool === "batch" && batchState.op === "html");
}

function htmlFoundText() {
  const info = htmlpdf.info;
  if (info.version) return t("html.found", { version: info.version, path: info.path || "" });
  return t("html.foundNoVersion", { path: info.path || "" });
}

async function htmlLoadStatus(refresh = false) {
  if (htmlpdf.info && !refresh) return htmlRender();
  $("#html-status").hidden = false;
  $("#html-status p").textContent = t("html.checking");
  $("#html-missing").hidden = true;
  try {
    htmlpdf.info = await (await api(`/api/html/status${refresh ? "?refresh=true" : ""}`)).json();
  } catch {
    htmlpdf.info = { available: false, version: null, path: null, source: null };
  }
  htmlRender();
}

function htmlRender() {
  const info = htmlpdf.info;
  if (!info) return;
  const available = Boolean(info.available);
  $("#html-status").hidden = !available;
  $("#html-status p").textContent = available ? htmlFoundText() : "";
  $("#html-missing").hidden = available;
  $("#html-options").hidden = !available;
  $("#html-install").textContent = HTML_INSTALL[platformKey()];
  $("#html-install").style.whiteSpace = "pre";
  htmlRenderSetting();
  updateSubmitState();
}

$("#html-recheck").addEventListener("click", () => htmlLoadStatus(true));
$("#html-open-settings").addEventListener("click", () => openSettings("#settings-external-group"));

/* The options a request carries (single tool and batch use the same field names). */
function htmlOptions() {
  const scale = Number($("#html-scale").value);
  return {
    paper: $("#html-paper").value,
    orientation: $("#html-orientation").value,
    margins: $("#html-margins").value,
    background: $("#html-background").checked,
    scale: Number.isFinite(scale) && scale >= 25 && scale <= 200 ? scale : 100,
    javascript: $("#html-javascript").checked,
  };
}

/* A ZIP with several pages: the server answers 409 with the list; the user picks one. */
function htmlShowEntries(candidates) {
  const select = $("#html-entry");
  select.replaceChildren(...candidates.map((path) => {
    const option = el("option", "", path);
    option.value = path;
    return option;
  }));
  $("#html-entry-field").hidden = false;
  select.focus({ preventScroll: false });
}

function htmlResetEntries() {
  $("#html-entry-field").hidden = true;
  $("#html-entry").replaceChildren();
}

toolExtensions.htmlpdf = {
  select: () => { htmlRender(); htmlLoadStatus(); },
  ready: () => Boolean(htmlpdf.info?.available),
  build: (data) => {
    const options = htmlOptions();
    Object.entries(options).forEach(([key, value]) => data.append(key, String(value)));
    data.append("merge", String($("#html-merge").checked));
    if (!$("#html-entry-field").hidden && $("#html-entry").value) data.append("entry", $("#html-entry").value);
  },
  failed: (error) => {
    if (Array.isArray(error.candidates) && error.candidates.length) htmlShowEntries(error.candidates);
  },
  // A different set of files starts without the old page choice.
  sync: () => {
    const key = state.files.map((entry) => `${entry.id}:${entry.file.name}`).join("|");
    if (key !== htmlpdf.entryKey) {
      htmlpdf.entryKey = key;
      htmlResetEntries();
    }
  },
  render: () => { if (htmlActive()) htmlRender(); },
  language: () => htmlRenderSetting(),
  settings: () => htmlLoadSetting(),
};
toolExtensions["batch:html"] = { options: htmlOptions };

/* ───────────── Settings: browser path ───────────── */
function htmlRenderSetting() {
  const status = $("#browser-setting-status");
  if (!status) return;
  const info = htmlpdf.info;
  status.classList.toggle("ok", Boolean(info?.available) && !htmlpdf.settingError);
  status.classList.toggle("warn", Boolean(htmlpdf.settingError) || info?.available === false);
  if (htmlpdf.settingError) status.textContent = htmlpdf.settingError;
  else if (!info) status.textContent = t("html.checking");
  else if (!info.available) status.textContent = t("html.notFound");
  else status.textContent = `${htmlFoundText()}${info.source ? ` · ${t(`html.source.${info.source}`)}` : ""}`;
  const input = $("#browser-path");
  if (document.activeElement !== input && info && "configured_path" in info) input.value = info.configured_path || "";
}

async function htmlLoadSetting() {
  try { htmlpdf.info = await (await api("/api/settings/browser")).json(); } catch { /* keep what we have */ }
  htmlpdf.settingError = null;
  htmlRender();
}

async function htmlSavePath(path) {
  const buttons = [$("#browser-save"), $("#browser-auto")];
  buttons.forEach((button) => { button.disabled = true; });
  const data = new FormData();
  data.append("path", path);
  try {
    const response = await api("/api/settings/browser", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("error.generic"));
    htmlpdf.info = body;
    htmlpdf.settingError = null;
    $("#browser-path").value = body.configured_path || "";
  } catch (error) {
    htmlpdf.settingError = error.message; // nothing was saved
  }
  buttons.forEach((button) => { button.disabled = false; });
  htmlRender();
}
$("#browser-save").addEventListener("click", () => htmlSavePath($("#browser-path").value.trim()));
$("#browser-auto").addEventListener("click", () => {
  $("#browser-path").value = "";
  htmlSavePath("");
});
$("#browser-path").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    htmlSavePath($("#browser-path").value.trim());
  }
});
