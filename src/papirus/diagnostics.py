"""Local diagnostics: a small log file and a plain-text report for bug reports.

Nothing here leaves the computer. The log (``<data_dir>/logs/papirus.log``, two rotating files
of 512 KB) records what the app itself does outside the tools: installing external programs,
updates, start-up problems. It never contains document names or contents. The report
(About → Copy diagnostic info) is copied to the clipboard by the user, who decides where to
paste it; the home folder in paths is shortened to ``~``.
"""

from __future__ import annotations

import logging
import platform
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__, dependencies, native, updates
from .paths import data_dir

LOG_LINES = 120
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def log_file() -> Path:
    return data_dir() / "logs" / "papirus.log"


def setup_logging() -> None:
    """Send the ``papirus.*`` loggers to the log file (called once, at start-up)."""
    logger = logging.getLogger("papirus")
    if any(isinstance(handler, RotatingFileHandler) for handler in logger.handlers):
        return
    try:
        path = log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=512 * 1024, backupCount=1, encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter(_FORMAT, "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.info("Papirus %s started (%s)", __version__, platform.platform())


def _tail(path: Path, lines: int) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []


def _private(text: str) -> str:
    home = str(Path.home())
    return text.replace(home, "~").replace(home.replace("\\", "/"), "~")


def report(desktop: bool) -> str:
    """Version, platform, external programs, update state and the end of the log."""
    status = dependencies.status()
    job = updates.job_status()
    mode = updates.install_mode()
    lines = [
        f"Papirus {__version__}",
        f"Mode: {'desktop' if desktop else 'browser'}"
        f"{', packaged' if getattr(sys, 'frozen', False) else ', from source'}"
        f"{f', self-update: {mode}' if mode else ''}",
        f"System: {platform.platform()} ({platform.machine()})",
        f"Python: {platform.python_version()}",
        f"Native module: {'yes' if native.available() else 'no'}",
        f"Package manager: {status['installer'] or 'none'}",
        "",
        "External programs:",
    ]
    for item in status["items"]:
        detail = f" ({item['error']})" if item.get("error") else ""
        lines.append(f"  {item['name']}: {item['state']}{detail}")
    failure = f" ({job['error']})" if job.get("error") else ""
    lines += ["", f"Update job: {job.get('state')}{failure}"]
    tail = _tail(log_file(), LOG_LINES)
    lines += ["", f"Log (last {len(tail)} lines):", *(tail or ["  (empty)"])]
    return _private("\n".join(lines))
