"""Signature images: clean up an uploaded or drawn picture and render a typed name.

The result is always a PNG with transparency, trimmed to the ink, that the visual signature
(``sign_visual.py``) and the visible appearance of a digital signature (``sign_digital.py``) stamp
onto pages. Nothing here touches PDFs.

* ``upload``: a photo or scan of a handwritten signature. A near-white (or light grey paper)
  background becomes transparent; pictures that already have transparency are kept as they are.
* ``draw``: the PNG made on the drawing canvas (already transparent); only trimmed.
* ``text``: a typed name drawn in an oblique Unicode system font (no font is bundled).
"""

from __future__ import annotations

import io
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from . import fonts
from .errors import PdfToolError

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 40_000_000  # decompression-bomb guard (a 12 MB PNG can hold far more)
MAX_SIDE = 1600  # longest side of the stored signature; plenty for any placement on a page
MAX_NAME_LENGTH = 80
PADDING_FRACTION = 0.03

UNREADABLE = "İmza görseli okunamadı. PNG veya JPG kullanın."
EMPTY = "Görselde imza bulunamadı."
INVALID_COLOUR = "Geçersiz imza rengi."
NAME_REQUIRED = "İmza için bir ad yazın."
NAME_TOO_LONG = "İmza adı en fazla 80 karakter olabilir."
INVALID_MODE = "Geçersiz imza kaynağı."

# Oblique/italic faces to try first; the regular face from ``fonts.py`` is sheared when none exists.
_ITALIC_CANDIDATES = {
    "win32": ["%WINDIR%/Fonts/segoeuii.ttf", "%WINDIR%/Fonts/ariali.ttf",
              "%WINDIR%/Fonts/calibrii.ttf"],
    "darwin": ["/System/Library/Fonts/Supplemental/Arial Italic.ttf",
               "/Library/Fonts/Arial Italic.ttf"],
    "linux": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
        "/usr/share/fonts/liberation-sans/LiberationSans-Italic.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Italic.ttf",
    ],
}
SHEAR = 0.22  # slant applied to an upright face


def _expand(candidate: str) -> Path:
    return Path(os.path.expandvars(candidate.replace("%WINDIR%", "%SystemRoot%")))


def _platform_key() -> str:
    return "linux" if sys.platform.startswith("linux") else sys.platform


@lru_cache(maxsize=1)
def _font_file() -> tuple[str | None, bool]:
    """``(path, is_italic)`` of a Unicode font for typed names, or ``(None, False)``."""
    key = _platform_key()
    for candidate in _ITALIC_CANDIDATES.get(key, []):
        if _expand(candidate).is_file():
            return str(_expand(candidate)), True
    for candidate in fonts._CANDIDATES.get(key, []):
        if _expand(candidate).is_file():
            return str(_expand(candidate)), False
    return None, False


# ───────────── Loading ─────────────

def _load(data: bytes) -> Image.Image:
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise PdfToolError(UNREADABLE)
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in {"PNG", "JPEG"}:
                raise PdfToolError(UNREADABLE)
            if probe.width * probe.height > MAX_PIXELS:
                raise PdfToolError(UNREADABLE)
            image = probe.copy() if probe.format == "PNG" else probe.convert("RGB")
        image.load()
        return image.convert("RGBA")
    except PdfToolError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError) as exc:
        raise PdfToolError(UNREADABLE) from exc


def _has_transparency(image: Image.Image) -> bool:
    low, _high = image.getchannel("A").getextrema()
    return low < 250


# ───────────── Background removal ─────────────

def remove_light_background(image: Image.Image) -> Image.Image:
    """Make the paper transparent. The paper brightness is estimated from the picture itself
    (a high percentile of the darkest channel), so grey scans work as well as pure white."""
    rgba = image.convert("RGBA")
    # Work at the minimum channel: ink is dark in at least one channel, paper in all of them.
    darkest = ImageChops.darker(ImageChops.darker(rgba.getchannel("R"), rgba.getchannel("G")),
                                rgba.getchannel("B"))
    histogram = darkest.histogram()
    total = sum(histogram) or 1
    running = 0
    paper = 255
    for level in range(255, -1, -1):  # level above which the brightest 40% of the pixels lie
        running += histogram[level]
        if running >= total * 0.4:
            paper = level
            break
    paper = max(paper, 160)
    # Fully transparent at 92% of the paper brightness and above, fully opaque below 60%.
    high, low = paper * 0.92, paper * 0.60
    scale = 255.0 / max(high - low, 1.0)
    lookup = [
        0 if level >= high else 255 if level <= low else int(round((high - level) * scale))
        for level in range(256)
    ]
    alpha = darkest.point(lookup)
    existing = rgba.getchannel("A")
    rgba.putalpha(ImageChops.multiply(alpha, existing))
    return rgba


def trim(image: Image.Image) -> Image.Image:
    """Crop to the visible ink with a small margin; raise if nothing is visible."""
    alpha = image.getchannel("A").point(lambda value: 255 if value > 8 else 0)
    box = alpha.getbbox()
    if box is None:
        raise PdfToolError(EMPTY)
    pad = max(2, int(round(max(box[2] - box[0], box[3] - box[1]) * PADDING_FRACTION)))
    left, top = max(0, box[0] - pad), max(0, box[1] - pad)
    right, bottom = min(image.width, box[2] + pad), min(image.height, box[3] + pad)
    return image.crop((left, top, right, bottom))


def _finish(image: Image.Image) -> bytes:
    image = trim(image)
    longest = max(image.size)
    if longest > MAX_SIDE:
        factor = MAX_SIDE / longest
        image = image.resize(
            (max(1, round(image.width * factor)), max(1, round(image.height * factor))),
            Image.Resampling.LANCZOS,
        )
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


# ───────────── Typed names ─────────────

_COLOUR = re.compile(r"#?([0-9a-fA-F]{6})")


def parse_colour(value: str | None, default: str = "#14213d") -> tuple[int, int, int]:
    text = (value or default).strip()
    match = _COLOUR.fullmatch(text)
    if not match:
        raise PdfToolError(INVALID_COLOUR)
    digits = match.group(1)
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def render_name(name: str, colour: str | None = None) -> bytes:
    """A typed name as a transparent PNG, drawn in an oblique Unicode font."""
    text = " ".join((name or "").split())
    if not text:
        raise PdfToolError(NAME_REQUIRED)
    if len(text) > MAX_NAME_LENGTH:
        raise PdfToolError(NAME_TOO_LONG)
    red, green, blue = parse_colour(colour)
    path, italic = _font_file()
    size = 200
    if path:
        try:
            font = ImageFont.truetype(path, size)
        except OSError:
            font, italic = ImageFont.load_default(size), False
            text = fonts.drawable_text(text, fonts.FALLBACK_FONT)
    else:
        font, italic = ImageFont.load_default(size), False
        text = fonts.drawable_text(text, fonts.FALLBACK_FONT)
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    left, top, right, bottom = probe.textbbox((0, 0), text, font=font)
    margin = size // 2  # room for the slant and long descenders
    canvas = Image.new("RGBA", (right - left + 2 * margin, bottom - top + 2 * margin), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).text(
        (margin - left, margin - top), text, font=font, fill=(red, green, blue, 255)
    )
    if not italic:  # slant an upright face: the top moves right by SHEAR * height
        height = canvas.height
        shift = int(height * SHEAR) + 1
        canvas = canvas.transform(
            (canvas.width + shift, height), Image.Transform.AFFINE,
            (1, SHEAR, -SHEAR * height, 0, 1, 0), resample=Image.Resampling.BICUBIC,
        )
    return _finish(canvas)


# ───────────── Public entry point ─────────────

def prepare(
    mode: str, data: bytes | None = None, name: str = "", colour: str | None = None
) -> bytes:
    """The final transparent PNG for ``mode`` in ``upload`` | ``draw`` | ``text``."""
    if mode == "text":
        return render_name(name, colour)
    if mode not in {"upload", "draw"}:
        raise PdfToolError(INVALID_MODE)
    image = _load(data or b"")
    if not _has_transparency(image):  # also a canvas that was exported with a white background
        image = remove_light_background(image)
    return _finish(image)


def load_png(data: bytes) -> Image.Image:
    """The stored PNG again (for stamping); validates that it really is a readable image."""
    return _load(data)
