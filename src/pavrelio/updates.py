"""Check GitHub Releases for a newer version.

This is the only network request the app makes. It sends no document data or
personal information: just an anonymous GET for the latest release tag.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request

from . import __version__

REPOSITORY = "berksemerci/pavrelio"
LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases/latest"
CACHE_SECONDS = 6 * 3600

_cache: dict[str, object] = {}
_lock = threading.Lock()


def parse_version(text: str) -> tuple[int, ...]:
    numbers = re.findall(r"\d+", text.split("-", 1)[0].split("+", 1)[0])
    return tuple(int(number) for number in numbers[:3]) or (0,)


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current)


def _fetch_latest(timeout: float = 5.0) -> dict[str, object]:
    request = urllib.request.Request(
        LATEST_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Pavrelio/{__version__}",
        },
    )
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
    except urllib.error.HTTPError as exc:
        if exc.code != 404:  # 404: the repository has no published release yet, so we are current
            result["error"] = type(exc).__name__
    except Exception as exc:  # offline, rate-limited, …
        result["error"] = type(exc).__name__
    with _lock:
        _cache["result"] = result
        _cache["at"] = time.monotonic()
    return dict(result)
