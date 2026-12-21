"""Automatic installation of the external programs some tools need.

LibreOffice (Office -> PDF), Ghostscript (PDF/A), a Chromium-based browser (HTML -> PDF) and
Tesseract (OCR; bundled in the release packages) are separate programs that Papirus does not
ship. When one is missing, the app installs it with the operating system's own package
manager and tells the user what it is doing:

* Windows: ``winget`` (App Installer, part of Windows 10 1809+ and 11). Ghostscript is not in
  winget's catalogue: its official installer is taken from Artifex's GitHub releases, checked
  against the SHA-256 digest GitHub publishes for it, and run silently (Windows asks for
  administrator permission);
* macOS: Homebrew, when it is installed;
* Linux: ``apt-get`` or ``dnf`` through ``pkexec`` (the desktop asks for the password).

Packages come from the package manager's own catalogue; apart from the Ghostscript installer on
Windows, Papirus downloads nothing itself.
Nothing is installed without the user's consent: the desktop app asks once (or the user turns
"install automatically" on in Settings), and the browser mode never installs anything.
One installation runs at a time, in a background thread; the page polls :func:`status`.
A program counts as installed only when the tool's own detection finds it afterwards.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__, browser, ghostscript, ocr, office
from .paths import data_dir

log = logging.getLogger("papirus.dependencies")

INSTALL_TIMEOUT = 30 * 60  # seconds; LibreOffice is a large download
# winget: "already installed" / "no applicable upgrade" still mean the program is there.
WINGET_OK = {0, -1978335189, -1978335135}


@dataclass(frozen=True)
class Dependency:
    id: str
    name: str
    detect: Callable[[bool], bool]  # refresh -> found
    winget: str
    brew: tuple[str, ...]
    apt: tuple[str, ...]  # alternatives, tried in order
    dnf: tuple[str, ...]
    # Windows without a winget package: (GitHub repository, installer asset name pattern).
    github_installer: tuple[str, str] | None = None
    # The program's own download page, offered when it cannot be installed automatically.
    url: str = ""


def _office(refresh: bool) -> bool:
    return office.find_soffice(refresh) is not None


def _ghostscript(refresh: bool) -> bool:
    return ghostscript.find_ghostscript(refresh) is not None


def _browser(refresh: bool) -> bool:
    return browser.find_browser(refresh) is not None


def _tesseract(refresh: bool) -> bool:
    if refresh:
        ocr.find_tesseract.cache_clear()
    return ocr.find_tesseract() is not None


DEPENDENCIES: tuple[Dependency, ...] = (
    Dependency("libreoffice", "LibreOffice", _office, "TheDocumentFoundation.LibreOffice",
               ("--cask", "libreoffice"), ("libreoffice",), ("libreoffice",),
               url="https://www.libreoffice.org/download/download-libreoffice/"),
    Dependency("ghostscript", "Ghostscript", _ghostscript, "",
               ("ghostscript",), ("ghostscript",), ("ghostscript",),
               ("ArtifexSoftware/ghostpdl-downloads", r"gs\d+w64\.exe"),
               url="https://ghostscript.com/releases/gsdnld.html"),
    Dependency("browser", "Chromium", _browser, "Microsoft.Edge",
               ("--cask", "google-chrome"), ("chromium", "chromium-browser"), ("chromium",),
               url="https://www.google.com/chrome/"),
    Dependency("tesseract", "Tesseract OCR", _tesseract, "UB-Mannheim.TesseractOCR",
               ("tesseract",), ("tesseract-ocr",), ("tesseract",),
               url="https://tesseract-ocr.github.io/tessdoc/Installation.html"),
)
BY_ID = {dependency.id: dependency for dependency in DEPENDENCIES}

# Per dependency: "ready" | "missing" | "pending" | "installing" | "installed" | "failed".
# error (failed only): "no-installer" | "install-failed" | "not-detected" | "timeout".
_states: dict[str, dict[str, object]] = {}
_lock = threading.Lock()
_worker: threading.Thread | None = None


# ───────────── Package managers ─────────────

def _first_file(*candidates: str | None) -> str | None:
    return next((path for path in candidates if path and Path(path).is_file()), None)


def installer() -> str | None:
    """The package manager Papirus can use here, or ``None``."""
    if sys.platform == "win32":
        return "winget" if _winget() else None
    if sys.platform == "darwin":
        return "brew" if _brew() else None
    if shutil.which("pkexec"):
        if shutil.which("apt-get"):
            return "apt"
        if shutil.which("dnf"):
            return "dnf"
    return None


def _winget() -> str | None:
    local = os.environ.get("LOCALAPPDATA")
    return _first_file(
        shutil.which("winget"),
        str(Path(local) / "Microsoft" / "WindowsApps" / "winget.exe") if local else None,
    )


def _brew() -> str | None:
    return _first_file("/opt/homebrew/bin/brew", "/usr/local/bin/brew", shutil.which("brew"))


def commands(dependency: Dependency, manager: str) -> list[list[str]]:
    """The command lines to try, in order, until one succeeds (no shell is involved)."""
    if manager == "winget":
        return [[
            _winget() or "winget", "install", "--id", dependency.winget, "--exact",
            "--source", "winget", "--silent", "--disable-interactivity",
            "--accept-package-agreements", "--accept-source-agreements",
        ]]
    if manager == "brew":
        return [[_brew() or "brew", "install", *dependency.brew]]
    if manager == "apt":
        return [["pkexec", "apt-get", "install", "-y", package] for package in dependency.apt]
    if manager == "dnf":
        return [["pkexec", "dnf", "install", "-y", package] for package in dependency.dnf]
    return []


def _run(argv: list[str], manager: str) -> str | None:
    """Run one installer command: ``None`` on success, else an error code."""
    env = dict(os.environ)
    if manager == "brew":
        env.update(HOMEBREW_NO_AUTO_UPDATE="1", NONINTERACTIVE="1")
    if manager in {"apt", "dnf"}:
        env["DEBIAN_FRONTEND"] = "noninteractive"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        result = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=INSTALL_TIMEOUT,
            env=env, creationflags=flags, check=False,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    except OSError as exc:
        log.warning("installer could not start: %s", exc)
        return "install-failed"
    code = result.returncode
    if code == 0 or (manager == "winget" and code in WINGET_OK):
        return None
    tail = (result.stdout or b"")[-800:] + (result.stderr or b"")[-800:]
    log.warning("installer exited with %s: %s", code, tail.decode("utf-8", "replace"))
    return "install-failed"


# ───────────── Windows: official installer from GitHub ─────────────

GITHUB_API = "https://api.github.com/repos/{repo}/releases/latest"
MAX_INSTALLER_SIZE = 512 * 1024 * 1024


def _get_json(url: str) -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": f"Papirus/{__version__}"}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - fixed https URL
        return json.loads(response.read(1024 * 1024).decode("utf-8"))


def pick_installer(release: dict, pattern: str) -> tuple[str, str, str] | None:
    """(name, download URL, sha256) of the release asset whose name matches ``pattern``.

    Only assets that GitHub publishes a SHA-256 digest for and that download from github.com
    are accepted."""
    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        digest = str(asset.get("digest") or "")
        if not re.fullmatch(pattern, name) or not url.startswith("https://github.com/"):
            continue
        if re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
            return name, url, digest.split(":", 1)[1].lower()
    return None


def _download_verified(url: str, target: Path, expected: str) -> bool:
    digest = hashlib.sha256()
    size = 0
    request = urllib.request.Request(url, headers={"User-Agent": f"Papirus/{__version__}"})
    with urllib.request.urlopen(request, timeout=30) as response, open(target, "wb") as sink:  # noqa: S310
        while chunk := response.read(256 * 1024):
            size += len(chunk)
            if size > MAX_INSTALLER_SIZE:
                return False
            digest.update(chunk)
            sink.write(chunk)
    return digest.hexdigest() == expected


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p),
        ("lpParameters", ctypes.c_wchar_p), ("lpDirectory", ctypes.c_wchar_p),
        ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p), ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_ulong), ("hIconOrMonitor", ctypes.c_void_p),
        ("hProcess", ctypes.c_void_p),
    ]


def _run_elevated(program: Path, parameters: str) -> str | None:
    """Start ``program`` with administrator rights (Windows asks the user) and wait for it."""
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile, info.lpParameters, info.nShow = "runas", str(program), parameters, 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return "install-failed"  # includes the user declining the permission prompt
    kernel32 = ctypes.windll.kernel32
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    try:
        if kernel32.WaitForSingleObject(info.hProcess, INSTALL_TIMEOUT * 1000) != 0:
            return "timeout"
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return None if code.value == 0 else "install-failed"
    finally:
        kernel32.CloseHandle(info.hProcess)


def _install_from_github(repo: str, pattern: str) -> str | None:
    """Download, verify and silently run the latest official installer (NSIS ``/S``)."""
    try:
        found = pick_installer(_get_json(GITHUB_API.format(repo=repo)), pattern)
        if found is None:
            return "install-failed"
        name, url, expected = found
        folder = data_dir() / "installers"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / Path(name).name
        try:
            if not _download_verified(url, target, expected):
                log.warning("installer %s failed its checksum", name)
                return "install-failed"
            return _run_elevated(target, "/S")
        finally:
            target.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 - offline, rate-limited, …
        log.warning("installer download failed: %s", exc)
        return "install-failed"


# ───────────── State ─────────────

def _set(dependency_id: str, state: str, error: str | None = None) -> None:
    with _lock:
        _states[dependency_id] = {"state": state, "error": error}


def _row(dependency: Dependency) -> dict[str, object]:
    with _lock:
        current = dict(_states.get(dependency.id) or {})
    state = current.get("state")
    if state not in {"pending", "installing", "installed", "failed"}:
        state = "ready" if dependency.detect(False) else "missing"
    return {
        "id": dependency.id,
        "name": dependency.name,
        "available": state in {"ready", "installed"},
        "state": state,
        "error": current.get("error") if state == "failed" else None,
        "url": dependency.url,
    }


def running() -> bool:
    return _worker is not None and _worker.is_alive()


def status() -> dict[str, object]:
    return {
        "installer": installer(),
        "running": running(),
        "items": [_row(dependency) for dependency in DEPENDENCIES],
    }


def _install_all(queue: list[Dependency], manager: str | None) -> None:
    for dependency in queue:
        if dependency.detect(True):  # appeared meanwhile (installed by hand, another run)
            _set(dependency.id, "installed")
            continue
        if manager is None:
            _set(dependency.id, "failed", "no-installer")
            continue
        _set(dependency.id, "installing")
        error: str | None = "install-failed"
        if manager == "winget" and not dependency.winget and dependency.github_installer:
            error = _install_from_github(*dependency.github_installer)
        else:
            for argv in commands(dependency, manager):
                error = _run(argv, manager)
                if error is None:
                    break
        if dependency.detect(True):
            _set(dependency.id, "installed")
            log.info("%s installed with %s", dependency.name, manager)
        else:
            _set(dependency.id, "failed", error or "not-detected")
            log.warning("%s was not installed with %s: %s", dependency.name, manager,
                        error or "not-detected")


def start(ids: list[str] | None = None) -> dict[str, object]:
    """Install the missing programs (all, or the given ones) in the background."""
    global _worker
    with _lock:
        busy = _worker is not None and _worker.is_alive()
    if not busy:
        wanted = [BY_ID[item] for item in ids or BY_ID if item in BY_ID]
        queue = [dependency for dependency in wanted if not dependency.detect(False)]
        if queue:
            for dependency in queue:
                _set(dependency.id, "pending")
            worker = threading.Thread(
                target=_install_all, args=(queue, installer()), name="papirus-install",
                daemon=True,
            )
            with _lock:
                _worker = worker
            worker.start()
    return status()
