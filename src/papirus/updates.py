"""Check GitHub Releases for a newer version and, after the user agrees, install it.

The check is an anonymous GET for the latest release; it sends no document data or personal
information. Only when the user confirms an update in About does the app download that
release's package for this platform, verify it against the release's ``SHA256SUMS.txt`` and
start it:

* Windows (installed with the setup program): the Inno Setup installer runs silently, closes
  Papirus, replaces it and starts the new version (``/RELAUNCH``);
* macOS (``Papirus.app``): a small script waits for Papirus to quit, copies the new app from
  the disk image over the old one and opens it;
* Linux (AppImage): the same script replaces the AppImage file and starts it.

Elsewhere (portable ZIP, tarball, running from source) the release page is opened instead.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import platform
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .paths import data_dir

log = logging.getLogger("papirus.updates")

REPOSITORY = "NidusByte-Tech/papirus"
LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases/latest"
CACHE_SECONDS = 6 * 3600
DOWNLOAD_HOSTS = (
    "https://github.com/",
    "https://objects.githubusercontent.com/",
    "https://release-assets.githubusercontent.com/",
)
SUMS_NAME = "SHA256SUMS.txt"
MAX_PACKAGE_SIZE = 1024 * 1024 * 1024
CHUNK = 256 * 1024

_cache: dict[str, object] = {}
_lock = threading.Lock()
# state: idle | downloading | verifying | installing | failed;  error: a code for the page
_job: dict[str, object] = {"state": "idle", "progress": 0.0, "error": None}
_job_lock = threading.Lock()


def parse_version(text: str) -> tuple[int, ...]:
    numbers = re.findall(r"\d+", text.split("-", 1)[0].split("+", 1)[0])
    return tuple(int(number) for number in numbers[:3]) or (0,)


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current)


# ───────────── How this copy was installed ─────────────

def install_mode() -> str | None:
    """``windows`` | ``macos`` | ``appimage`` when this copy can update itself, else ``None``."""
    if not getattr(sys, "frozen", False):
        return None
    executable = Path(sys.executable)
    if sys.platform == "win32":
        # The Inno Setup uninstaller sits next to an installed app, never in the portable ZIP.
        return "windows" if any(executable.parent.glob("unins*.exe")) else None
    if sys.platform == "darwin":
        return "macos" if app_bundle() is not None else None
    appimage = os.environ.get("APPIMAGE", "")
    return "appimage" if appimage and Path(appimage).is_file() else None


def app_bundle() -> Path | None:
    for parent in Path(sys.executable).resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def asset_suffix(mode: str | None = None) -> str | None:
    """The end of the release file name for this platform (see scripts/build.py)."""
    mode = mode or install_mode()
    machine = platform.machine().lower()
    if mode == "windows":
        return "-windows-x64-setup.exe"
    if mode == "macos":
        return f"-macos-{'arm64' if machine in {'arm64', 'aarch64'} else 'x86_64'}.dmg"
    if mode == "appimage":
        return f"-linux-{'aarch64' if machine in {'arm64', 'aarch64'} else 'x86_64'}.AppImage"
    return None


def pick_assets(release: dict, suffix: str | None) -> tuple[dict | None, dict | None]:
    """(package, checksums) entries of a release's assets."""
    assets = [item for item in release.get("assets") or [] if isinstance(item, dict)]
    package = next(
        (item for item in assets if suffix and str(item.get("name", "")).endswith(suffix)), None
    )
    sums = next((item for item in assets if item.get("name") == SUMS_NAME), None)
    return package, sums


# ───────────── Checking ─────────────

def _request(url: str, accept: str = "application/octet-stream") -> urllib.request.Request:
    return urllib.request.Request(
        url, headers={"Accept": accept, "User-Agent": f"Papirus/{__version__}"}
    )


def _fetch_latest(timeout: float = 5.0) -> dict[str, object]:
    request = _request(LATEST_URL, "application/vnd.github+json")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL
        return json.loads(response.read(512 * 1024).decode("utf-8"))


def check_for_update(force: bool = False) -> dict[str, object]:
    with _lock:
        cached = _cache.get("result")
        if cached and not force and time.monotonic() - float(_cache["at"]) < CACHE_SECONDS:
            return dict(cached)  # type: ignore[arg-type]
    result: dict[str, object] = {
        "current": __version__,
        "latest": None,
        "update_available": False,
        "can_install": False,
        "url": RELEASES_PAGE,
        "error": None,
    }
    try:
        release = _fetch_latest()
        tag = str(release.get("tag_name") or "").lstrip("vV")
        if tag and not release.get("draft") and not release.get("prerelease"):
            result["latest"] = tag
            result["update_available"] = is_newer(tag)
            result["url"] = str(release.get("html_url") or RELEASES_PAGE)
            result["notes"] = str(release.get("body") or "")[:2000]
            package, sums = pick_assets(release, asset_suffix())
            if package and sums:
                result["can_install"] = bool(result["update_available"])
                result["size"] = int(package.get("size") or 0)
                with _lock:
                    _cache["assets"] = {"version": tag, "package": package, "sums": sums}
    except urllib.error.HTTPError as exc:
        if exc.code != 404:  # 404: the repository has no published release yet, so we are current
            result["error"] = type(exc).__name__
    except Exception as exc:  # offline, rate-limited, …
        result["error"] = type(exc).__name__
    with _lock:
        _cache["result"] = result
        _cache["at"] = time.monotonic()
    return dict(result)


# ───────────── Installing ─────────────

def job_status() -> dict[str, object]:
    with _job_lock:
        return dict(_job)


def _set_job(**values: object) -> None:
    with _job_lock:
        _job.update(values)


def _download_url(asset: dict) -> str:
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith(DOWNLOAD_HOSTS):
        raise ValueError("unexpected download address")
    return url


def expected_hash(sums_text: str, name: str) -> str | None:
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) != 2 or parts[1].lstrip("*") != name:
            continue
        if re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return None


def _download(asset: dict, target: Path) -> str:
    """Download to ``target``; returns its SHA-256."""
    digest = hashlib.sha256()
    total = int(asset.get("size") or 0)
    done = 0
    with urllib.request.urlopen(_request(_download_url(asset)), timeout=30) as response, \
            open(target, "wb") as sink:  # noqa: S310 - GitHub release asset (checked prefix)
        while chunk := response.read(CHUNK):
            done += len(chunk)
            if done > MAX_PACKAGE_SIZE:
                raise ValueError("package too large")
            digest.update(chunk)
            sink.write(chunk)
            if total:
                _set_job(progress=min(done / total, 1.0))
    return digest.hexdigest()


def _updates_dir() -> Path:
    folder = data_dir() / "updates"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():  # leftovers of an earlier update
        with contextlib.suppress(OSError):
            old.unlink()
    return folder


def _detached() -> dict[str, object]:
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        return {"creationflags": flags, "close_fds": True}
    return {"start_new_session": True, "close_fds": True}


def replace_script(mode: str, package: Path, pid: int) -> str:
    """A POSIX shell script that waits for Papirus to quit, puts the new version in place of
    the old one and starts it."""
    wait = f"while kill -0 {pid} 2>/dev/null; do sleep 0.5; done\n"
    if mode == "macos":
        bundle = app_bundle()
        if bundle is None:
            raise ValueError("not running from an app bundle")
        target = shlex.quote(str(bundle))
        return (
            "#!/bin/sh\nset -e\n" + wait
            + 'MOUNT="$(mktemp -d)"\n'
            + f'hdiutil attach -nobrowse -quiet -mountpoint "$MOUNT" {shlex.quote(str(package))}\n'
            + 'NEW="$(find "$MOUNT" -maxdepth 1 -name "*.app" | head -n 1)"\n'
            + f'rm -rf {target}.old\nmv {target} {target}.old\n'
            + f'ditto "$NEW" {target}\n'
            + f'hdiutil detach -quiet "$MOUNT" || true\nrm -rf {target}.old\n'
            + f"open {target}\n"
        )
    if mode == "appimage":
        target = shlex.quote(os.environ["APPIMAGE"])
        return (
            "#!/bin/sh\nset -e\n" + wait
            + f"chmod +x {shlex.quote(str(package))}\n"
            + f"mv -f {shlex.quote(str(package))} {target}\n"
            + f'nohup {target} >/dev/null 2>&1 &\n'
        )
    raise ValueError(mode)


def _launch(mode: str, package: Path) -> None:
    if mode == "windows":
        subprocess.Popen(  # noqa: S603 - the verified installer we just downloaded
            [str(package), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
             "/RELAUNCH"],
            **_detached(),
        )
        return
    script = package.with_name("apply-update.sh")
    script.write_text(replace_script(mode, package, os.getpid()), encoding="utf-8")
    subprocess.Popen(["/bin/sh", str(script)], **_detached())  # noqa: S603


def _install(mode: str, assets: dict) -> None:
    try:
        folder = _updates_dir()
        package_info, sums_info = assets["package"], assets["sums"]
        name = Path(str(package_info["name"])).name
        with urllib.request.urlopen(_request(_download_url(sums_info)), timeout=15) as response:  # noqa: S310
            expected = expected_hash(response.read(64 * 1024).decode("utf-8", "replace"), name)
        if expected is None:
            raise ValueError("checksum missing")
        package = folder / name
        actual = _download(package_info, package)
        _set_job(state="verifying", progress=1.0)
        if actual != expected:
            package.unlink(missing_ok=True)
            _set_job(state="failed", error="checksum")
            log.warning("update %s failed its checksum", name)
            return
        _set_job(state="installing")
        log.info("installing update %s (%s)", name, mode)
        _launch(mode, package)
    except Exception as exc:  # noqa: BLE001 - reported to the page as a failed update
        _set_job(state="failed", error="download")
        log.warning("update failed: %s", exc)


def start_install() -> dict[str, object]:
    """Download, verify and start the update found by the last check (in the background)."""
    mode = install_mode()
    with _lock:
        assets = _cache.get("assets")
    with _job_lock:
        if _job["state"] in {"downloading", "verifying", "installing"}:
            return dict(_job)
        if mode is None or not assets or not is_newer(str(assets["version"])):  # type: ignore[index]
            _job.update(state="failed", progress=0.0, error="unsupported")
            return dict(_job)
        _job.update(state="downloading", progress=0.0, error=None)
    threading.Thread(
        target=_install, args=(mode, assets), name="papirus-update", daemon=True
    ).start()
    return job_status()

