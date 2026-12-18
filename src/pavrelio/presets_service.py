"""Ready-made processing presets (#39): workflows that ship with the app.

The presets live in ``data/presets.json`` (``{"format": "pavrelio-presets", "version": 1,
"presets": [...]}``). Each preset has an ``id``, a ``name`` and ``description`` in every UI
language and ``steps`` in the workflow format of ``batch_service.prepare_pipeline``. An option
value may be ``{"tr": ..., "en": ...}`` when it is text the user sees in the output (a watermark).
Presets never carry passwords: a step that needs one (protect) gets it from the user.

``GET /api/presets`` sends them localized, with ``available`` / ``missing`` for steps whose
external engine (Tesseract, LibreOffice, Ghostscript, a browser) is not installed. The UI loads
a preset into the workflow editor, where it can still be changed before it runs.
"""

from __future__ import annotations

import functools
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .batch_service import MAX_STEPS, OPERATIONS
from .errors import PdfToolError
from .i18n import SUPPORTED, translate

PRESETS_FILE = Path(__file__).parent / "data" / "presets.json"
if getattr(sys, "frozen", False):  # PyInstaller one-folder layout
    PRESETS_FILE = Path(getattr(sys, "_MEIPASS", ".")) / "pavrelio" / "data" / "presets.json"

FORMAT = "pavrelio-presets"
SECRET_KEYS = {"protect": {"user_password", "owner_password"}, "unlock": {"password"}}
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


@dataclass(frozen=True)
class Preset:
    id: str
    name: dict[str, str]
    description: dict[str, str]
    steps: tuple[dict[str, Any], ...]


def _texts(value: Any, where: str) -> dict[str, str]:
    if not isinstance(value, dict) or set(value) != SUPPORTED:
        raise ValueError(f"{where}: needs exactly the languages {sorted(SUPPORTED)}")
    if not all(isinstance(text, str) and text.strip() for text in value.values()):
        raise ValueError(f"{where}: empty text")
    return dict(value)


def _option(value: Any, where: str) -> Any:
    if isinstance(value, dict):
        return _texts(value, where)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    raise ValueError(f"{where}: unsupported option value")


def parse(data: Any) -> list[Preset]:
    """Check a presets document; raises ``ValueError`` naming the first problem."""
    if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1:
        raise ValueError("not a pavrelio-presets document (version 1)")
    raw = data.get("presets")
    if not isinstance(raw, list):
        raise ValueError("presets must be a list")
    presets: list[Preset] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"preset {index}: not an object")
        preset_id = entry.get("id")
        if not isinstance(preset_id, str) or not _ID.fullmatch(preset_id) or preset_id in seen:
            raise ValueError(f"preset {index}: invalid or duplicate id")
        seen.add(preset_id)
        steps = entry.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
            raise ValueError(f"{preset_id}: needs 1 to {MAX_STEPS} steps")
        clean: list[dict[str, Any]] = []
        for number, step in enumerate(steps, 1):
            where = f"{preset_id} step {number}"
            if not isinstance(step, dict) or step.get("operation") not in OPERATIONS:
                raise ValueError(f"{where}: unknown operation")
            operation = step["operation"]
            options = step.get("options", {})
            if not isinstance(options, dict):
                raise ValueError(f"{where}: options must be an object")
            if set(options) & SECRET_KEYS.get(operation, set()):
                raise ValueError(f"{where}: presets must not contain passwords")
            unknown = set(options) - OPERATIONS[operation].options
            if unknown:
                raise ValueError(f"{where}: unknown options {sorted(unknown)}")
            clean.append({
                "operation": operation,
                "options": {
                    key: _option(value, f"{where} {key}") for key, value in options.items()
                },
            })
        presets.append(Preset(
            preset_id, _texts(entry.get("name"), f"{preset_id} name"),
            _texts(entry.get("description"), f"{preset_id} description"), tuple(clean),
        ))
    return presets


@functools.cache
def load() -> tuple[Preset, ...]:
    return tuple(parse(json.loads(PRESETS_FILE.read_text(encoding="utf-8"))))


def _localize(value: Any, language: str) -> Any:
    return value[language] if isinstance(value, dict) else value


def localized_steps(preset: Preset, language: str) -> list[dict[str, Any]]:
    """The preset's steps as ``prepare_pipeline`` takes them, texts in ``language``."""
    return [
        {
            "operation": step["operation"],
            "options": {key: _localize(value, language) for key, value in step["options"].items()},
        }
        for step in preset.steps
    ]


def _missing_engines(preset: Preset, language: str) -> list[str]:
    messages: list[str] = []
    for step in preset.steps:
        check = OPERATIONS[step["operation"]].check
        if check is None:
            continue
        try:
            check()
        except PdfToolError as exc:
            message = translate(str(exc), language)
            if message not in messages:
                messages.append(message)
    return messages


def describe(language: str) -> list[dict[str, Any]]:
    """All presets for the UI, in ``language``."""
    language = language if language in SUPPORTED else "tr"
    result = []
    for preset in load():
        missing = _missing_engines(preset, language)
        result.append({
            "id": preset.id,
            "name": preset.name[language],
            "description": preset.description[language],
            "steps": localized_steps(preset, language),
            "needs_password": any(step["operation"] == "protect" for step in preset.steps),
            "kind": OPERATIONS[preset.steps[0]["operation"]].kind,
            "available": not missing,
            "missing": missing,
        })
    return result
