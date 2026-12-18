"""Optional Rust accelerators (#41): the ``pavrelio_native`` extension module (``native/``).

Release packages include it; a source install gets it with ``pip install ./native`` (or
``uv sync --extra native``), which needs a Rust toolchain. Without it every function below falls
back to pure Python, so the module is never required. ``PAVRELIO_NATIVE=0`` turns it off (for
troubleshooting and for testing the fallbacks).
"""

from __future__ import annotations

import difflib
import os
from collections.abc import Sequence
from typing import Any

try:  # pragma: no cover - depends on the installation
    import pavrelio_native as _module
except ImportError:  # pragma: no cover
    _module = None

DIFF_TIMEOUT = 10.0  # seconds before the Rust diff stops refining (the result stays valid)
# difflib's exact matching is quadratic: ~1 s at 3 000 + 3 000 words, ~45 s at 20 000 + 20 000.
# Above this many words in total the fallback uses difflib's "autojunk" heuristic (fast, but it
# ignores very frequent words when anchoring, so the alignment is coarser).
FALLBACK_EXACT_WORDS = 8_000

Opcode = tuple[str, int, int, int, int]


def _module_or_none() -> Any:
    if os.environ.get("PAVRELIO_NATIVE", "").strip() == "0":
        return None
    return _module


def available() -> bool:
    return _module_or_none() is not None


def status() -> dict[str, object]:
    """For /api/health: lets packaged-app smoke tests prove the module was bundled."""
    module = _module_or_none()
    return {"available": module is not None,
            "version": getattr(module, "__version__", None) if module else None}


def diff_opcodes(a: Sequence[int], b: Sequence[int]) -> list[Opcode]:
    """``difflib.SequenceMatcher(None, a, b).get_opcodes()`` for sequences of integer ids."""
    module = _module_or_none()
    if module is not None:
        return [tuple(op) for op in module.diff_opcodes(list(a), list(b), DIFF_TIMEOUT)]
    matcher = difflib.SequenceMatcher(
        None, a, b, autojunk=len(a) + len(b) > FALLBACK_EXACT_WORDS
    )
    return matcher.get_opcodes()
