"use strict";

/* System features outside the tools:
   - automatic installation of the external programs some tools need (dependencies.py), with a
     notification while it runs and a status list under Settings → External programs;
   - the update section of About: check, confirm, download, verify and install (updates.py).
   Plugs into app.js through `toolExtensions` and uses its helpers: api, t, el, $, desktopApi, ... */

/* ───────────── External programs ───────────── */
const deps = { info: null, timer: 0, watching: new Set(), hideTimer: 0 };
const DEPS_RETRY_MS = 24 * 3600 * 1000; // automatic retries after a failure: at most once a day

function depsAttempts() {
  try { return JSON.parse(localStorage.getItem("papirus.deps.attempts") || "{}"); } catch { return {}; }
}

function depsRemember(ids) {
  const attempts = depsAttempts();
  ids.forEach((id) => { attempts[id] = Date.now(); });
  try { localStorage.setItem("papirus.deps.attempts", JSON.stringify(attempts)); } catch { /* ignore */ }
}

function depsStateText(item) {
  if (item.state === "failed") return t(`deps.error.${item.error || "install-failed"}`);
  if (item.state === "missing" && !deps.info?.installer) return t("deps.error.no-installer");
  return t(`deps.state.${item.state}`);
}

function depsRow(item) {
  const row = el("li", `deps-row is-${item.state}`);
  const text = el("div", "deps-text");
  text.append(el("strong", "", item.name), el("small", "", t(`deps.purpose.${item.id}`)));
  const state = el("span", "deps-badge", depsStateText(item));
  if (item.state === "installing" || item.state === "pending") state.prepend(el("span", "spinner small"));
  row.append(text, state);
  return row;
}

function depsRender() {
  const info = deps.info;
  const items = info?.items || [];
  const list = $("#deps-list");
  list.replaceChildren(...(items.length ? items.map(depsRow) : [el("li", "muted", t("deps.loading"))]));
  const failed = items.some((item) => item.state === "failed" || (item.state === "missing" && info.installer));
  $("#deps-retry").hidden = !failed || Boolean(info?.running) || !info?.installer;
  // Tool notices: what is happening with the program this tool needs.
  document.querySelectorAll("[data-dep-state]").forEach((node) => {
    const item = items.find((entry) => entry.id === node.dataset.depState);
    node.textContent = item && !item.available ? depsStateText(item) : "";
    node.classList.toggle("is-failed", item?.state === "failed" || (item?.state === "missing" && !info?.installer));
    node.hidden = !node.textContent;
  });
  document.querySelectorAll("[data-dep-install]").forEach((button) => {
    const item = items.find((entry) => entry.id === button.dataset.depInstall);
    button.hidden = !item || item.available || !info?.installer || ["pending", "installing"].includes(item.state);
    button.disabled = Boolean(info?.running);
  });
  depsRenderToast();
}

async function depsLoad() {
  try {
    const response = await api("/api/dependencies");
    if (!response.ok) throw new Error();
    deps.info = await response.json();
  } catch { return; }
  depsRender();
  depsSchedule();
}

function depsSchedule() {
  clearTimeout(deps.timer);
  if (deps.info?.running) deps.timer = setTimeout(depsLoad, 1500);
  else if (deps.watching.size) depsFinished();
}

async function depsInstall(ids) {
  const data = new FormData();
  if (ids?.length) data.append("ids", ids.join(","));
  try {
    const response = await api("/api/dependencies/install", { method: "POST", body: data });
    if (!response.ok) throw new Error();
    deps.info = await response.json();
  } catch { return; }
  const started = deps.info.items.filter((item) => ["pending", "installing"].includes(item.state)).map((item) => item.id);
  started.forEach((id) => deps.watching.add(id));
  depsRemember(started);
  if (started.length) depsShowToast();
  depsRender();
  depsSchedule();
}

// When the run ends: tell the user, and let the affected tools look for their program again.
function depsFinished() {
  const ids = [...deps.watching];
  deps.watching.clear();
  const involved = deps.info.items.filter((item) => ids.includes(item.id));
  const failed = involved.filter((item) => !item.available);
  deps.toast = { done: true, failed: failed.length > 0, ids };
  depsRenderToast();
  clearTimeout(deps.hideTimer);
  if (!failed.length) deps.hideTimer = setTimeout(() => { $("#deps-toast").hidden = true; }, 9000);
  if (ids.includes("libreoffice")) { officeInfo = null; if (currentTool === "office") loadOfficeStatus(true); }
  if (ids.includes("tesseract")) { ocrInfo = null; if (currentTool === "ocr") loadOcrStatus(true); }
  if (ids.includes("ghostscript") && typeof pdfa !== "undefined") { pdfa.info = null; if (currentTool === "pdfa") pdfaLoadStatus(true); }
  if (ids.includes("browser") && typeof htmlpdf !== "undefined") { htmlpdf.info = null; if (currentTool === "htmlpdf") htmlLoadStatus(true); }
}

function depsShowToast() {
  clearTimeout(deps.hideTimer);
  deps.toast = { done: false, failed: false, ids: [...deps.watching] };
  $("#deps-toast").hidden = false;
  depsRenderToast();
}

function depsRenderToast() {
  const toast = $("#deps-toast");
  if (toast.hidden || !deps.toast || !deps.info) return;
  const { done, failed, ids } = deps.toast;
  const key = !done ? "installing" : failed ? "failed" : "done";
  toast.classList.toggle("is-failed", done && failed);
  toast.classList.toggle("is-done", done && !failed);
  $("#deps-toast-title").textContent = t(`deps.toast.${key}`);
  $("#deps-toast-body").textContent = t(`deps.toast.${key}Body`, { installer: t(`deps.installer.${deps.info.installer || "none"}`) });
  $("#deps-toast-list").replaceChildren(...deps.info.items.filter((item) => ids.includes(item.id)).map(depsRow));
}

$("#deps-toast-close").addEventListener("click", () => { $("#deps-toast").hidden = true; });
$("#deps-retry").addEventListener("click", () => depsInstall());
document.querySelectorAll("[data-dep-install]").forEach((button) => {
  button.addEventListener("click", () => depsInstall([button.dataset.depInstall]));
});

// At start-up: install what is missing (each program at most once a day automatically).
async function depsAutoInstall() {
  await depsLoad();
  if (!deps.info?.installer || deps.info.running) return;
  const attempts = depsAttempts();
  const due = deps.info.items
    .filter((item) => item.state === "missing" && Date.now() - (attempts[item.id] || 0) > DEPS_RETRY_MS)
    .map((item) => item.id);
  if (due.length) depsInstall(due);
}

/* ───────────── Updates (About) ───────────── */
const upd = { info: null, status: null, job: null, timer: 0, confirming: false };
const updateToggle = $("#update-toggle");
try { updateToggle.checked = localStorage.getItem("pav-updates") !== "off"; } catch { /* default on */ }
updateToggle.addEventListener("change", () => {
  try { localStorage.setItem("pav-updates", updateToggle.checked ? "on" : "off"); } catch { /* ignore */ }
  if (updateToggle.checked) checkForUpdates();
  else $("#update-banner").hidden = true;
});

async function checkForUpdates(force = false) {
  try {
    upd.info = await (await api(`/api/update-check${force ? "?force=true" : ""}`)).json();
  } catch {
    upd.info = { update_available: false, error: "network" };
  }
  $("#update-banner").hidden = !upd.info.update_available;
  renderUpdate();
  return upd.info;
}

function updateJobActive() {
  return ["downloading", "verifying", "installing"].includes(upd.job?.state);
}

function updateStatusText() {
  const job = upd.job;
  if (job?.state === "downloading") return t("updates.downloading", { percent: Math.round((job.progress || 0) * 100) });
  if (job?.state === "verifying") return t("updates.verifying");
  if (job?.state === "installing") return t("updates.installing");
  if (job?.state === "failed") return t(`updates.installFailed.${job.error || "download"}`);
  if (upd.status) return t(upd.status.key, upd.status.params);
  if (upd.info?.update_available && !upd.info.can_install) return t("updates.manualOnly");
  if (upd.info?.update_available) return t("updates.readyHelp");
  return t("updates.manualHelp");
}

function renderUpdate() {
  const info = upd.info;
  const available = Boolean(info?.update_available);
  const version = appVersion || "";
  $("#update-text").textContent = available ? t("updates.available", { version: info.latest }) : "";
  $("#update-headline").textContent = available
    ? t("updates.headlineAvailable", { version: info.latest })
    : t("updates.headlineCurrent", { version });
  const status = $("#update-status");
  status.textContent = updateStatusText();
  status.classList.toggle("ok", upd.status?.key === "updates.upToDate");
  status.classList.toggle("warn", upd.status?.key === "updates.failed" || upd.job?.state === "failed");
  const progress = $("#update-progress");
  progress.hidden = upd.job?.state !== "downloading";
  progress.value = Math.round((upd.job?.progress || 0) * 100);
  const install = $("#update-install");
  const canInstall = available && info.can_install && Boolean(desktopApi());
  install.hidden = !available || updateJobActive() || upd.confirming;
  install.querySelector("span").textContent = t(canInstall ? "updates.install" : "updates.openPage");
  $("#update-check-now").disabled = updateJobActive();
  $("#update-confirm").hidden = !upd.confirming;
  if (upd.confirming) $("#update-confirm-text").textContent = t("updates.confirmText", { version: info?.latest || "" });
  $("#about-fact-version").textContent = version || "—";
  $("#about-update").classList.toggle("has-update", available);
}

$("#update-check-now").addEventListener("click", async () => {
  const button = $("#update-check-now");
  button.disabled = true;
  if (!updateJobActive()) upd.job = null;
  upd.status = { key: "updates.checking" };
  renderUpdate();
  const info = await checkForUpdates(true);
  if (info.error) upd.status = { key: "updates.failed" };
  else if (info.update_available) upd.status = null;
  else upd.status = { key: "updates.upToDate", params: { version: appVersion || "" } };
  renderUpdate();
});

$("#update-install").addEventListener("click", () => {
  const info = upd.info;
  if (!info?.update_available) return;
  if (!info.can_install || !desktopApi()) {
    // Portable copy, source run or browser tab: the release page has the packages.
    const desktop = desktopApi();
    if (desktop?.open_external) desktop.open_external(info.url);
    else window.open(info.url, "_blank", "noopener");
    return;
  }
  upd.confirming = true;
  renderUpdate();
  $("#update-confirm-ok").focus();
});

$("#update-confirm-cancel").addEventListener("click", () => {
  upd.confirming = false;
  renderUpdate();
  $("#update-install").focus();
});

$("#update-confirm-ok").addEventListener("click", async () => {
  upd.confirming = false;
  upd.status = null;
  upd.job = { state: "downloading", progress: 0 };
  renderUpdate();
  try {
    const response = await api("/api/update/install", { method: "POST" });
    upd.job = await response.json();
    if (!response.ok) upd.job = { state: "failed", error: "download" };
  } catch {
    upd.job = { state: "failed", error: "download" };
  }
  renderUpdate();
  updatePoll();
});

async function updatePoll() {
  clearTimeout(upd.timer);
  if (upd.job?.state === "installing") {
    // The installer (or the replace script) is running: quit so it can swap the files.
    setTimeout(() => desktopApi()?.window_close?.(), 1500);
    return;
  }
  if (!updateJobActive()) return;
  upd.timer = setTimeout(async () => {
    try { upd.job = await (await api("/api/update/status")).json(); } catch { /* try again */ }
    renderUpdate();
    updatePoll();
  }, 600);
}

function aboutFacts() {
  const platform = isMac ? "macOS" : /Win/.test(navigator.platform || navigator.userAgent) ? "Windows" : "Linux";
  $("#about-fact-platform").textContent = platform;
  renderUpdate();
}

$("#about-open").addEventListener("click", aboutFacts);
$("#update-banner").addEventListener("click", () => {
  openAbout(); // shows the dialog at once; the license list fills in later
  aboutFacts();
  requestAnimationFrame(() => $("#about-update").scrollIntoView({ block: "start" }));
});

toolExtensions.system = {
  language: () => { depsRender(); renderUpdate(); },
  settings: () => depsLoad(),
};

depsAutoInstall();
if (updateToggle.checked) checkForUpdates();
