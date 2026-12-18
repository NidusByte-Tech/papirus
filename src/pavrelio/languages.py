"""Interface language packs (#40).

Turkish and English are built into the code (``static/*i18n*.js`` and ``i18n.py``). Every other
language is a JSON *language pack*:

    {"format": "pavrelio-language", "version": 1, "code": "de", "name": "Deutsch",
     "english_name": "German",
     "ui":       {"<UI key>": "<text>", ...},     # static/*i18n*.js keys, {name} placeholders
     "errors":   {"<English template>": "<text>"},  # i18n.py replacements, \\1 group refs
     "suffixes": {"<Turkish tag>": "<file-name part>"},  # output names: rapor-sikistirilmis.pdf
     "server":   {"step": "Schritt {n}: {message}"}}     # other server texts

Anything a pack leaves out falls back to English. Packs that ship with the app live in
``data/languages``; packs the user imports (Settings → Language packs) are stored in
``<data_dir>/languages`` and override a built-in pack with the same code. A pack is data only:
texts are checked (no ``<``, no control characters, bounded length, placeholders of the English
original) and the UI only ever puts them into ``textContent``.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import PdfToolError
from .paths import data_dir

BUILTIN_DIR = Path(__file__).parent / "data" / "languages"
if getattr(sys, "frozen", False):  # PyInstaller one-folder layout
    BUILTIN_DIR = Path(getattr(sys, "_MEIPASS", ".")) / "pavrelio" / "data" / "languages"
DIRECTORY = "languages"

FORMAT = "pavrelio-language"
CORE = ("tr", "en")  # built into the code, never a pack
MAX_PACK_BYTES = 4 * 1024 * 1024
MAX_TEXT = 4000
MAX_KEYS = 20000
SERVER_KEYS = {"step": {"n", "message"}}

INVALID_PACK = "Bu dosya geçerli bir Pavrelio dil paketi değil."
RESERVED_CODE = "Türkçe ve İngilizce uygulamanın içinde; bu kodla dil paketi eklenemez."
BUILTIN_PACK = "Bu dil paketi uygulamayla birlikte gelir; silinemez."
NOT_FOUND = "Dil paketi bulunamadı."
TOO_BIG = "Dil paketi en fazla 4 MB olabilir."

_CODE = re.compile(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})?")
_KEY = re.compile(r"[A-Za-z0-9_.\-]{1,120}")
_SUFFIX = re.compile(r"[^\W_][\w-]{0,39}")
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_GROUP = re.compile(r"\\(\d+)")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class Pack:
    code: str
    name: str
    english_name: str
    ui: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    suffixes: dict[str, str] = field(default_factory=dict)
    server: dict[str, str] = field(default_factory=dict)
    builtin: bool = False

    def summary(self) -> dict[str, Any]:
        return {
            "code": self.code, "name": self.name, "english_name": self.english_name,
            "builtin": self.builtin, "ui": len(self.ui), "errors": len(self.errors),
        }

    def document(self) -> dict[str, Any]:
        return {
            "format": FORMAT, "version": 1, "code": self.code, "name": self.name,
            "english_name": self.english_name, "ui": self.ui, "errors": self.errors,
            "suffixes": self.suffixes, "server": self.server,
        }


# ───────────── Checking ─────────────

def _clean_text(value: Any) -> str | None:
    """A translation, or None when it is not acceptable (the entry is then dropped)."""
    if not isinstance(value, str):
        return None
    value = value.strip("\r")
    if not value.strip() or len(value) > MAX_TEXT or "<" in value or _CONTROL.search(value):
        return None
    return value


def _name(value: Any) -> str:
    text = _clean_text(value)
    if text is None or len(text) > 60 or "\n" in text:
        raise ValueError("name")
    return text.strip()


def parse(data: Any, *, builtin: bool = False) -> Pack:
    """Check a pack document. Structural problems raise ``ValueError``; single entries that are
    unknown or unsafe are dropped, so a pack made for another app version still loads."""
    from . import i18n  # i18n imports this module lazily

    if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1:
        raise ValueError("format")
    code = data.get("code")
    if not isinstance(code, str) or not _CODE.fullmatch(code):
        raise ValueError("code")
    if code in CORE:
        raise ValueError("reserved")
    sections = {key: data.get(key, {}) for key in ("ui", "errors", "suffixes", "server")}
    if not all(isinstance(section, dict) for section in sections.values()):
        raise ValueError("sections")
    if sum(len(section) for section in sections.values()) > MAX_KEYS:
        raise ValueError("size")

    ui: dict[str, str] = {}
    for key, value in sections["ui"].items():
        text = _clean_text(value)
        if _KEY.fullmatch(key) and text is not None:
            ui[key] = text

    templates = set(i18n.english_templates())
    errors: dict[str, str] = {}
    for key, value in sections["errors"].items():
        text = _clean_text(value)
        if key in templates and text is not None and "\\" not in _GROUP.sub("", text) and (
            set(_GROUP.findall(text)) <= set(_GROUP.findall(key))
        ):
            errors[key] = text

    tags = i18n.suffix_tags()
    suffixes = {
        key: value for key, value in sections["suffixes"].items()
        if key in tags and isinstance(value, str) and _SUFFIX.fullmatch(value)
    }

    server: dict[str, str] = {}
    for key, value in sections["server"].items():
        text = _clean_text(value)
        if key in SERVER_KEYS and text is not None and (
            set(_PLACEHOLDER.findall(text)) == SERVER_KEYS[key]
        ):
            server[key] = text

    return Pack(
        code, _name(data.get("name")), _name(data.get("english_name")), ui, errors, suffixes,
        server, builtin,
    )


# ───────────── Registry ─────────────

_lock = threading.RLock()
_packs: dict[str, Pack] | None = None


def directory() -> Path:
    return data_dir() / DIRECTORY


def _read(path: Path, builtin: bool) -> Pack | None:
    try:
        if path.stat().st_size > MAX_PACK_BYTES:
            return None
        pack = parse(json.loads(path.read_text(encoding="utf-8")), builtin=builtin)
    except (OSError, ValueError):
        return None
    return pack if path.stem == pack.code else None


def _scan() -> dict[str, Pack]:
    found: dict[str, Pack] = {}
    for folder, builtin in ((BUILTIN_DIR, True), (directory(), False)):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            pack = _read(path, builtin)
            if pack is not None:
                found[pack.code] = pack  # a user pack overrides the built-in one
    return found


def packs() -> dict[str, Pack]:
    global _packs
    with _lock:
        if _packs is None:
            _packs = _scan()
        return _packs


def reload() -> None:
    global _packs
    with _lock:
        _packs = None


def get(code: str) -> Pack | None:
    return packs().get(code)


def listing() -> list[dict[str, Any]]:
    builtin_codes = (
        {path.stem for path in BUILTIN_DIR.glob("*.json")} if BUILTIN_DIR.is_dir() else set()
    )
    result = []
    for pack in sorted(packs().values(), key=lambda item: item.english_name.lower()):
        entry = pack.summary()
        entry["removable"] = not pack.builtin
        entry["overrides_builtin"] = not pack.builtin and pack.code in builtin_codes
        result.append(entry)
    return result


def install(raw: bytes) -> Pack:
    """Check and store an imported pack (raises PdfToolError with a user message)."""
    if len(raw) > MAX_PACK_BYTES:
        raise PdfToolError(TOO_BIG)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise PdfToolError(INVALID_PACK) from None
    if isinstance(data, dict) and data.get("code") in CORE:
        raise PdfToolError(RESERVED_CODE)
    try:
        pack = parse(data)
    except ValueError:
        raise PdfToolError(INVALID_PACK) from None
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{pack.code}.json"
    temporary = folder / f".{pack.code}.json.tmp"
    temporary.write_text(json.dumps(pack.document(), ensure_ascii=False, indent=1), "utf-8")
    temporary.replace(target)
    reload()
    return get(pack.code) or pack


def remove(code: str) -> None:
    if not _CODE.fullmatch(code or ""):
        raise PdfToolError(NOT_FOUND)
    path = directory() / f"{code}.json"
    if not path.is_file():
        raise PdfToolError(BUILTIN_PACK if code in packs() else NOT_FOUND)
    path.unlink()
    reload()


def template(code: str | None = None) -> dict[str, Any]:
    """The server part of a pack for translators: English texts, or ``code``'s where it has one
    (the UI part comes from the browser, which holds the UI strings)."""
    from . import i18n

    pack = get(code) if code else None
    errors = {key: key for key in i18n.english_templates()}
    suffixes = {tag: i18n.suffix(tag, "en") for tag in sorted(i18n.suffix_tags())}
    server = {"step": "Step {n}: {message}"}
    if pack is not None:
        errors.update(pack.errors)
        suffixes.update(pack.suffixes)
        server.update(pack.server)
    return {
        "format": FORMAT, "version": 1,
        "code": pack.code if pack else "", "name": pack.name if pack else "",
        "english_name": pack.english_name if pack else "",
        "errors": errors, "suffixes": suffixes, "server": server,
    }
