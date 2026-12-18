"use strict";

/* Language packs (#40): the language buttons (Türkçe, English and every installed pack) and the
   Settings → Language packs list (import, delete, translation template). Packs are fetched by
   I18N (i18n.js); this file only drives the UI. */

const langpacks = { status: null };
const LANGPACK_CORE = [
  { code: "tr", name: "Türkçe" },
  { code: "en", name: "English" },
];

function langpackUiKeys() {
  // Empty English texts (a deliberately blank line) need no translation.
  return Object.keys(MESSAGES.en).filter((key) => MESSAGES.en[key] !== "");
}

// Share of the English UI texts a pack translates (0–100); null while its texts are not loaded.
function langpackCoverage(code) {
  const table = MESSAGES[code];
  if (!table) return null;
  const keys = langpackUiKeys();
  const done = keys.filter((key) => Object.prototype.hasOwnProperty.call(table, key)).length;
  return Math.floor((done / Math.max(1, keys.length)) * 100);
}

function langpackRenderChoices() {
  const box = $("#lang-choices");
  const choices = [...LANGPACK_CORE, ...I18N.available.map((pack) => ({ code: pack.code, name: pack.name, title: pack.english_name }))];
  box.replaceChildren(...choices.map((choice) => {
    const button = el("button", "", choice.name);
    button.type = "button";
    button.dataset.langChoice = choice.code;
    button.setAttribute("role", "radio");
    button.setAttribute("aria-checked", String(choice.code === I18N.lang));
    button.lang = choice.code;
    if (choice.title) button.title = choice.title;
    return button;
  }));
}

async function langpackChoose(code) {
  try {
    await I18N.load(code);
  } catch {
    langpackStatus("langpack.error", {}, true);
    return;
  }
  I18N.set(code);
  applyLanguage();
}

$("#lang-choices").addEventListener("click", (event) => {
  const button = event.target.closest("[data-lang-choice]");
  if (button) langpackChoose(button.dataset.langChoice);
});

function langpackStatus(key, params = {}, warn = false, raw = null) {
  langpacks.status = key || raw ? { key, params, warn, raw } : null;
  langpackRenderStatus();
}

function langpackRenderStatus() {
  const node = $("#langpack-status");
  const status = langpacks.status;
  node.textContent = status ? (status.raw ?? t(status.key, status.params)) : "";
  node.classList.toggle("warn", Boolean(status?.warn));
  node.classList.toggle("ok", Boolean(status && !status.warn));
}

function langpackRenderList() {
  const list = $("#langpack-list");
  const packs = I18N.available;
  if (!packs.length) {
    list.replaceChildren(el("li", "trust-empty muted", t("langpack.none")));
    return;
  }
  list.replaceChildren(...packs.map((pack) => {
    const item = el("li", "trust-item");
    const text = el("div", "trust-text");
    const origin = pack.builtin ? t("langpack.builtin") : pack.overrides_builtin ? t("langpack.overrides") : t("langpack.user");
    const coverage = langpackCoverage(pack.code);
    const detail = [pack.english_name, origin];
    if (coverage !== null) detail.push(t("langpack.coverage", { percent: coverage }));
    const title = el("b", "", pack.name);
    title.lang = pack.code;
    text.append(title, el("small", "", detail.join(" · ")));
    item.append(text);
    if (pack.removable) {
      const remove = el("button", "ghost-button danger", t("langpack.remove"));
      remove.type = "button";
      remove.addEventListener("click", () => langpackRemove(pack.code));
      item.append(remove);
    }
    return item;
  }));
}

async function langpackRefresh() {
  const changed = await I18N.refresh();
  // Load every pack's texts so the list can show how complete it is (they are small).
  await Promise.all(I18N.available.map((pack) => I18N.load(pack.code).catch(() => {})));
  langpackRenderChoices();
  langpackRenderList();
  if (changed) applyLanguage();
}

async function langpackRemove(code) {
  try {
    const response = await api(`/api/languages/${encodeURIComponent(code)}`, { method: "DELETE" });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : t("langpack.error"));
    }
    delete MESSAGES[code];
    langpackStatus("langpack.removed");
  } catch (error) {
    langpackStatus(null, {}, true, error.message);
  }
  await langpackRefresh();
  if (I18N.available.some((pack) => pack.code === code)) await I18N.load(code, true).catch(() => {}); // the built-in pack is back
  langpackRenderList();
}

$("#langpack-add").addEventListener("click", () => $("#langpack-file").click());
$("#langpack-file").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (!file) return;
  const data = new FormData();
  data.append("file", file);
  try {
    const response = await api("/api/languages", { method: "POST", body: data });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : t("langpack.error"));
    await I18N.load(body.installed, true);
    await langpackRefresh();
    const pack = I18N.available.find((item) => item.code === body.installed);
    langpackStatus("langpack.installed", { name: pack ? pack.name : body.installed });
    if (I18N.lang === body.installed) applyLanguage(); // new texts for the language in use
  } catch (error) {
    langpackStatus(null, {}, true, error.message);
  }
});

// A pack skeleton for translators: every English UI text (or the current pack's translation where
// it has one) plus the server texts. Translate the values, set code and names, then import it.
$("#langpack-template").addEventListener("click", async () => {
  const code = CORE_LANGUAGES.includes(I18N.lang) ? "" : I18N.lang;
  let server;
  try {
    const response = await api(`/api/languages/template${code ? `?code=${encodeURIComponent(code)}` : ""}`);
    if (!response.ok) throw new Error(String(response.status));
    server = await response.json();
  } catch {
    langpackStatus("langpack.error", {}, true);
    return;
  }
  const ui = {};
  langpackUiKeys().sort().forEach((key) => {
    ui[key] = (code && MESSAGES[code]?.[key]) || MESSAGES.en[key];
  });
  const body = {
    format: server.format, version: server.version, code: server.code, name: server.name, english_name: server.english_name,
    ui, errors: server.errors, suffixes: server.suffixes, server: server.server,
  };
  downloadBlob(new Blob([JSON.stringify(body, null, 1)], { type: "application/json" }), `${t("langpack.templateName")}${code ? `-${code}` : ""}.json`);
});

toolExtensions.langpacks = {
  settings() { langpackRefresh(); },
  language() {
    langpackRenderChoices();
    langpackRenderList();
    langpackRenderStatus();
  },
};

langpackRenderChoices();
langpackRefresh();
