"use strict";

/* HTML -> PDF through an installed Chromium-based browser (Edge, Chrome, Chromium). Plugs into
   app.js through `toolExtensions` (see sign.js) and uses its helpers: api, t, el, $, openSettings, ... */

const htmlpdf = { info: null, entryKey: "" };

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
  updateSubmitState();
}

$("#html-recheck").addEventListener("click", () => htmlLoadStatus(true));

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
};
toolExtensions["batch:html"] = { options: htmlOptions };
