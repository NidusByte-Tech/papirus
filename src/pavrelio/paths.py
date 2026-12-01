from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    """Per-user folder for webview storage and the log file."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        path = base / "Pavrelio"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "Pavrelio"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        path = base / "pavrelio"
    path.mkdir(parents=True, exist_ok=True)
    return path
