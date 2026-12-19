"""Small per-user settings file (``settings.json`` in the data folder).

Only a few known string keys are kept. A missing, unreadable or corrupt file is treated as
"no settings" and is replaced by a valid one on the next save (written atomically).
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
from pathlib import Path

from .paths import data_dir

KNOWN_KEYS = {"libreoffice_path", "ghostscript_path", "browser_path"}
MAX_VALUE_LENGTH = 1024
_lock = threading.Lock()


def settings_path() -> Path:
    return data_dir() / "settings.json"


def _read() -> dict[str, str]:
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        key: value
        for key, value in raw.items()
        if key in KNOWN_KEYS and isinstance(value, str) and 0 < len(value) <= MAX_VALUE_LENGTH
    }


def load() -> dict[str, str]:
    with _lock:
        return _read()


def get(key: str) -> str | None:
    return load().get(key)


def set_value(key: str, value: str | None) -> None:
    """Store ``value`` (``None`` or empty removes the key). Raises ``OSError`` if not writable."""
    if key not in KNOWN_KEYS:
        raise KeyError(key)
    with _lock:
        values = _read()
        if value:
            values[key] = value[:MAX_VALUE_LENGTH]
        else:
            values.pop(key, None)
        target = settings_path()
        handle, temp_name = tempfile.mkstemp(prefix="settings-", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(values, stream, ensure_ascii=False, indent=2)
            os.replace(temp_name, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temp_name)
            raise
