"""Find a Unicode TrueType font on the system for text drawn into PDFs.

Helvetica (the PDF base font) cannot draw Turkish letters such as ğ, ş or ı,
so page numbers and watermarks use a system font when one is available.
"""

from __future__ import annotations

import os
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

_CANDIDATES = {
    "win32": [
        "%WINDIR%/Fonts/segoeui.ttf",
        "%WINDIR%/Fonts/arial.ttf",
        "%WINDIR%/Fonts/calibri.ttf",
    ],
    "darwin": [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Verdana.ttf",
    ],
    "linux": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/liberation-sans/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    ],
}

FONT_NAME = "PAV-Sans"
FALLBACK_FONT = "Helvetica"


@lru_cache(maxsize=1)
def unicode_font() -> str:
    """Register and return the name of a Unicode font, or Helvetica as a fallback."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    platform_key = "linux" if sys.platform.startswith("linux") else sys.platform
    for candidate in _CANDIDATES.get(platform_key, []):
        path = Path(os.path.expandvars(candidate.replace("%WINDIR%", "%SystemRoot%")))
        if not path.is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont(FONT_NAME, str(path)))
        except Exception:  # unreadable or unsupported font file: try the next one
            continue
        return FONT_NAME
    return FALLBACK_FONT


def drawable_text(text: str, font: str) -> str:
    """Strip characters the fallback font cannot draw (e.g. ğ → g)."""
    if font != FALLBACK_FONT:
        return text
    text = text.replace("ı", "i").replace("İ", "I")
    return "".join(
        char for char in unicodedata.normalize("NFKD", text) if ord(char) < 256
    )
