"""Finding an already installed Chromium-based browser (Edge, Chrome, Chromium, Brave).

Used only for HTML -> PDF (see ``html_service``). A browser is never bundled or downloaded:
Pavrelio uses the one the user already has (or the one they point to in Settings), started
headless with a private throw-away profile.

Finding it (first usable wins; a candidate must be a real Chromium of version 112 or newer):
settings (``browser_path``) -> ``PAVRELIO_BROWSER`` -> platform defaults.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from . import settings, spool
from .errors import PdfToolError
from .office import _run  # process-tree kill, output to a file, no shell

log = logging.getLogger("pavrelio.browser")

SETTING_KEY = "browser_path"
MIN_MAJOR = 112  # --headless=new and --print-to-pdf with --no-pdf-header-footer
PROBE_TIMEOUT = 20.0

# File names a user may point Pavrelio at (compared in lower case).
ALLOWED_NAMES = {
    "chrome", "chrome.exe", "msedge", "msedge.exe", "chromium", "chromium.exe",
    "chromium-browser", "google-chrome", "google-chrome-stable", "microsoft-edge",
    "microsoft-edge-stable", "brave", "brave.exe", "brave-browser", "brave-browser-stable",
    "google chrome", "microsoft edge", "brave browser",
    "org.chromium.chromium", "com.google.chrome", "com.microsoft.edge",
    "com.brave.browser",
}
VERSION_RE = re.compile(
    r"(?:Chromium|Google\s+Chrome|Chrome|Microsoft\s+Edge|Edge|Brave(?:\s+Browser)?)"
    r"[^\d\r\n]{0,40}?(\d+)\.(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
_VERSION_DIR = re.compile(r"\d+\.\d+\.\d+\.\d+")
_VERSION_IN_TEXT = re.compile(r"\b(\d+\.\d+\.\d+\.\d+)\b")

MISSING_MESSAGE = (
    "HTML dosyalarını PDF'e çevirmek için Chrome, Edge veya Chromium gibi bir tarayıcı gerekir "
    "ve bu bilgisayarda bulunamadı."
)
BAD_PATH_MESSAGE = "Bu dosya Chrome, Edge veya Chromium tarayıcısı gibi görünmüyor."
NOT_FOUND_MESSAGE = "Belirtilen dosya bulunamadı. Tam dosya yolunu yazın."
NOT_RUNNABLE_MESSAGE = (
    "Bu dosya çalıştırılamadı veya desteklenen (112 ve üzeri) bir Chromium sürümü değil."
)
NOT_SAVED_MESSAGE = "Ayar kaydedilemedi."


@dataclass(frozen=True)
class Browser:
    path: str
    version: str  # empty when it could not be determined
    major: int | None
    source: str  # "settings" | "env" | "auto"


# ───────────── Detection ─────────────

def _windows_candidates() -> list[str]:
    found: list[str] = []
    roots = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432")]
    local = os.environ.get("LOCALAPPDATA")
    for root in roots:
        if root:
            found.append(str(Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
    for root in [*roots, local]:
        if root:
            found.append(str(Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"))
    try:  # read-only look at the registered application paths
        import winreg

        for exe in ("msedge.exe", "chrome.exe"):
            subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                    try:
                        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as key:
                            value, _kind = winreg.QueryValueEx(key, "")
                    except OSError:
                        continue
                    if isinstance(value, str) and value.strip():
                        found.append(value.strip().strip('"'))
    except Exception:  # noqa: BLE001 - never let a registry quirk break detection
        pass
    return found


def _auto_candidates() -> list[str]:
    home = Path.home()
    if sys.platform == "win32":
        return _windows_candidates()
    if sys.platform == "darwin":
        apps = (
            "Google Chrome.app/Contents/MacOS/Google Chrome",
            "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "Chromium.app/Contents/MacOS/Chromium",
            "Brave Browser.app/Contents/MacOS/Brave Browser",
        )
        return [f"/Applications/{app}" for app in apps] + [
            str(home / "Applications" / app) for app in apps
        ]
    names = (
        "chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
        "microsoft-edge", "microsoft-edge-stable", "brave-browser",
    )
    found = [path for name in names if (path := shutil.which(name))]
    found += [
        "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
        "/opt/google/chrome/chrome", "/opt/microsoft/msedge/msedge",
        "/snap/bin/chromium",
    ]
    for flatpak in ("org.chromium.Chromium", "com.google.Chrome", "com.microsoft.Edge"):
        found += [
            f"/var/lib/flatpak/exports/bin/{flatpak}",
            str(home / f".local/share/flatpak/exports/bin/{flatpak}"),
        ]
    return found


def _candidates() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    try:
        configured = settings.get(SETTING_KEY)
    except OSError:
        configured = None
    if configured:
        found.append((configured, "settings"))
    override = os.environ.get("PAVRELIO_BROWSER", "").strip()
    if override:
        found.append((override, "env"))
    found += [(path, "auto") for path in _auto_candidates()]
    seen: set[str] = set()
    unique = []
    for path, source in found:
        key = os.path.normcase(path)
        if key not in seen:
            seen.add(key)
            unique.append((path, source))
    return unique


def parse_version(output: str) -> tuple[str, int] | None:
    """``("158.0.4370.61", 158)`` from a ``--version`` line such as ``Microsoft Edge 158.0...``."""
    match = VERSION_RE.search(output)
    if not match:
        return None
    return f"{match.group(1)}.{match.group(2)}", int(match.group(1))


def file_version(program: Path) -> str | None:
    """The version of a browser that prints nothing for ``--version`` (the Windows GUI exes):
    the ``158.0.x.y`` folder next to chrome.exe / msedge.exe, or the version mentioned in the
    ``*.VisualElementsManifest.xml`` beside it."""
    folder = program.parent
    with contextlib.suppress(OSError):
        versions = [
            p.name for p in folder.iterdir() if p.is_dir() and _VERSION_DIR.fullmatch(p.name)
        ]
        if versions:
            return max(versions, key=lambda v: tuple(int(n) for n in v.split(".")))
    with contextlib.suppress(OSError):
        for manifest in folder.glob("*.VisualElementsManifest.xml"):
            found = _VERSION_IN_TEXT.search(manifest.read_text("utf-8", "replace"))
            if found:
                return found.group(1)
    return None


def _probe(path: str) -> tuple[str, int | None] | None:
    """Run ``--version``: ``(version, major)`` of a usable browser, else ``None``. The version
    may be unknown (``("", None)``) only for a known Windows browser exe that prints nothing."""
    program = Path(path)
    if not program.is_file():
        return None
    try:
        with spool.workdir() as scratch:
            result = _run([str(program), "--version"], PROBE_TIMEOUT, scratch)
    except OSError:
        return None
    if result.timed_out or result.returncode != 0:
        return None
    parsed = parse_version(result.output)
    if parsed is None and not result.output.strip():
        found = file_version(program)
        if found:
            parsed = (found, int(found.split(".")[0]))
        elif sys.platform == "win32" and program.name.lower() in {"msedge.exe", "chrome.exe"}:
            return ("", None)
    if parsed is None:
        return None
    version, major = parsed
    return (version, major) if major >= MIN_MAJOR else None


_UNSET = object()
_found: object = _UNSET
_found_lock = threading.Lock()


def find_browser(refresh: bool = False) -> Browser | None:
    """The browser to use, cached until ``refresh`` (or a settings change)."""
    global _found
    with _found_lock:
        if refresh or _found is _UNSET:
            _found = None
            for path, source in _candidates():
                probed = _probe(path)
                if probed is not None:
                    _found = Browser(path, probed[0], probed[1], source)
                    break
        return _found  # type: ignore[return-value]


def browser_status(refresh: bool = False) -> dict[str, object]:
    found = find_browser(refresh)
    if found is None:
        return {"available": False, "version": None, "path": None, "source": None}
    return {
        "available": True,
        "version": found.version or None,
        "path": found.path,
        "source": found.source,
    }


def configured_path() -> str | None:
    try:
        return settings.get(SETTING_KEY)
    except OSError:
        return None


def set_browser_path(value: str) -> dict[str, object]:
    """Validate and save the user's browser path (empty clears it -> auto-detect); returns the
    new status. Nothing is saved when validation fails."""
    text = value.strip().strip('"').strip()
    if len(text) > settings.MAX_VALUE_LENGTH or "\x00" in text:
        raise PdfToolError(NOT_FOUND_MESSAGE)
    if text:
        path = Path(text)
        if sys.platform == "darwin" and path.suffix == ".app" and path.is_dir():
            executables = sorted((path / "Contents" / "MacOS").glob("*"))
            path = executables[0] if executables else path
        if not path.is_absolute() or not path.is_file():
            raise PdfToolError(NOT_FOUND_MESSAGE)
        if path.name.lower() not in ALLOWED_NAMES:
            raise PdfToolError(BAD_PATH_MESSAGE)
        if _probe(str(path)) is None:
            raise PdfToolError(NOT_RUNNABLE_MESSAGE)
        text = str(path)
    try:
        settings.set_value(SETTING_KEY, text or None)
    except OSError as exc:
        raise PdfToolError(NOT_SAVED_MESSAGE) from exc
    return browser_status(refresh=True)
