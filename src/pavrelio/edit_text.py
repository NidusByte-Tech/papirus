"""Text for the content editor (roadmap #33): real, selectable text added to a page.

Added text is drawn with ReportLab into one small PDF (a page per text box) and every page is
imported as a Form XObject, like the appearances of form fields; the form is then placed in the page
content with a ``cm`` that maps the box from the displayed frame to user space, so text stays
upright on pages with /Rotate or a CropBox.

Fonts: when every character fits WinAnsi (cp1252) the Standard-14 face of the requested family
(sans = Helvetica, serif = Times, mono = Courier, with bold / italic) is used and nothing is
embedded. Anything else (Turkish ğ ş ı İ, other scripts) uses a system TrueType face of the same
family and style, embedded as a subset with a ToUnicode map by ReportLab, so the text stays
searchable. No font is bundled; without a system face the Unicode font of ``fonts.py`` is the
last resort and characters no face can draw become "?" (reported to the caller).
"""

from __future__ import annotations

import io
import math
import os
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pikepdf
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from . import fonts
from .errors import PdfToolError

Color = tuple[float, float, float]

STANDARD = {
    ("sans", False, False): "Helvetica", ("sans", True, False): "Helvetica-Bold",
    ("sans", False, True): "Helvetica-Oblique", ("sans", True, True): "Helvetica-BoldOblique",
    ("serif", False, False): "Times-Roman", ("serif", True, False): "Times-Bold",
    ("serif", False, True): "Times-Italic", ("serif", True, True): "Times-BoldItalic",
    ("mono", False, False): "Courier", ("mono", True, False): "Courier-Bold",
    ("mono", False, True): "Courier-Oblique", ("mono", True, True): "Courier-BoldOblique",
}
FAMILIES = ("sans", "serif", "mono")
MAX_LINES = 400
PAD_TOP, PAD_BOTTOM = 0.3, 0.12  # of the font size: accents and descenders are never clipped

# system faces: (regular, bold, italic, bold italic) per family and platform
_FACES = {
    "win32": {
        "sans": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
        "serif": ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
        "mono": ("cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"),
    },
    "darwin": {
        "sans": ("Arial.ttf", "Arial Bold.ttf", "Arial Italic.ttf", "Arial Bold Italic.ttf"),
        "serif": ("Times New Roman.ttf", "Times New Roman Bold.ttf",
                  "Times New Roman Italic.ttf", "Times New Roman Bold Italic.ttf"),
        "mono": ("Courier New.ttf", "Courier New Bold.ttf", "Courier New Italic.ttf",
                 "Courier New Bold Italic.ttf"),
    },
    "linux": {
        "sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf",
                 "DejaVuSans-BoldOblique.ttf"),
        "serif": ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf", "DejaVuSerif-Italic.ttf",
                  "DejaVuSerif-BoldItalic.ttf"),
        "mono": ("DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf", "DejaVuSansMono-Oblique.ttf",
                 "DejaVuSansMono-BoldOblique.ttf"),
    },
}
_LINUX_DIRS = (
    "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/share/fonts/TTF",
    "/usr/share/fonts/dejavu-sans-fonts", "/usr/share/fonts/truetype/liberation",
    "/usr/share/fonts/liberation-sans", "/usr/share/fonts/truetype/noto",
)
_MAC_DIRS = ("/System/Library/Fonts/Supplemental", "/Library/Fonts")
_LIBERATION = {
    "sans": ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf", "LiberationSans-Italic.ttf",
             "LiberationSans-BoldItalic.ttf"),
    "serif": ("LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf",
              "LiberationSerif-Italic.ttf", "LiberationSerif-BoldItalic.ttf"),
    "mono": ("LiberationMono-Regular.ttf", "LiberationMono-Bold.ttf",
             "LiberationMono-Italic.ttf", "LiberationMono-BoldItalic.ttf"),
}


def _directories() -> list[Path]:
    if sys.platform == "win32":
        return [Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "Fonts"]
    if sys.platform == "darwin":
        return [Path(path) for path in _MAC_DIRS]
    return [Path(path) for path in _LINUX_DIRS]


def _platform() -> str:
    return "linux" if sys.platform.startswith("linux") else sys.platform


@lru_cache(maxsize=32)
def system_face(family: str, bold: bool, italic: bool) -> str | None:
    """The registered ReportLab name of a system TrueType face of this family and style, or
    ``None`` (then the caller uses the Unicode font of ``fonts.py``)."""
    index = (1 if bold else 0) + (2 if italic else 0)
    names = [_FACES.get(_platform(), {}).get(family), _LIBERATION.get(family)]
    for group in names:
        if not group:
            continue
        for directory in _directories():
            path = directory / group[index]
            if not path.is_file():
                continue
            name = f"PAV-{family}-{index}"
            try:
                pdfmetrics.registerFont(TTFont(name, str(path)))
            except Exception:  # unreadable font file: try the next one
                continue
            return name
    return None


def standard_name(family: str, bold: bool, italic: bool) -> str:
    return STANDARD[(family if family in FAMILIES else "sans", bool(bold), bool(italic))]


def winansi(text: str) -> bool:
    """Whether ``text`` can be written with a Standard-14 font (cp1252, no control characters)."""
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return not any(ord(char) < 32 and char not in "\n\t" for char in text)


def can_draw(font: str, char: str) -> bool:
    """Whether a registered font has a glyph for ``char`` (Standard-14 faces: cp1252 only)."""
    try:
        face = pdfmetrics.getFont(font)
    except Exception:
        return False
    table = getattr(getattr(face, "face", None), "charToGlyph", None)
    if table is None:
        try:
            char.encode("cp1252")
        except UnicodeEncodeError:
            return False
        return True
    return ord(char) in table


@dataclass
class TextSpec:
    """One text box to draw. ``width`` > 0 wraps lines to it (the box of ``add_text``);
    ``width`` 0 keeps the lines as typed (a replaced line)."""

    text: str
    size: float
    color: Color = (0.0, 0.0, 0.0)
    family: str = "sans"
    bold: bool = False
    italic: bool = False
    align: str = "left"
    width: float = 0.0
    leading: float = 1.2


@dataclass
class TextForm:
    form: pikepdf.Stream
    width: float
    height: float
    baseline: float  # distance of the first baseline from the bottom of the form
    font: str
    embedded: bool
    lines: list[str] = field(default_factory=list)
    substituted: str = ""  # characters no face could draw (drawn as "?")
    text_width: float = 0.0  # widest line, points
    ascent_px: float = 0.0  # ascent of the first line (top of the text to its baseline)
    content_height: float = 0.0  # height the lines need, without the padding of the form


def choose_font(spec: TextSpec) -> tuple[str, bool, str]:
    """``(registered font name, embedded?, characters that cannot be drawn)``."""
    text = spec.text.replace("\r", "")
    if winansi(text):
        return standard_name(spec.family, spec.bold, spec.italic), False, ""
    candidates = [system_face(spec.family, spec.bold, spec.italic)]
    candidates.append(system_face(spec.family, False, False))
    candidates.append(fonts.unicode_font())
    seen: list[str] = []
    for name in candidates:
        if name and name != fonts.FALLBACK_FONT and name not in seen:
            seen.append(name)
    for name in seen:
        if all(char in "\n\t" or can_draw(name, char) for char in text):
            return name, True, ""
    if seen:
        best = seen[0]
        missing = "".join(sorted({c for c in text if c not in "\n\t" and not can_draw(best, c)}))
        return best, True, missing
    return standard_name(spec.family, spec.bold, spec.italic), False, "".join(
        sorted({c for c in text if not winansi(c)})
    )


def _text_width(text: str, font: str, size: float) -> float:
    return pdfmetrics.stringWidth(text, font, size)


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """Break ``text`` into lines (``\\n`` always breaks; with ``width`` > 0 words wrap and an
    over-long word is cut)."""
    lines: list[str] = []
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    for paragraph in text.split("\n"):
        if width <= 0:
            lines.append(paragraph)
            continue
        current = ""
        for word in paragraph.split(" "):
            trial = f"{current} {word}" if current else word
            if current and _text_width(trial, font, size) > width:
                lines.append(current)
                current = word
            else:
                current = trial
            while _text_width(current, font, size) > width and len(current) > 1:
                cut = len(current) - 1
                while cut > 1 and _text_width(current[:cut], font, size) > width:
                    cut -= 1
                lines.append(current[:cut])
                current = current[cut:]
        lines.append(current)
        if len(lines) > MAX_LINES:
            raise PdfToolError("Metin çok uzun.")
    return lines


def _metrics(font: str) -> tuple[float, float]:
    """(ascent, descent) of a font in em units (descent positive)."""
    try:
        ascent, descent = pdfmetrics.getAscentDescent(font, 1000.0)
    except Exception:
        ascent, descent = 800.0, -200.0
    ascent = ascent / 1000.0 if ascent else 0.8
    descent = abs(descent) / 1000.0 if descent else 0.2
    return min(max(ascent, 0.6), 1.2), min(max(descent, 0.1), 0.5)


def render(pdf: pikepdf.Pdf, specs: list[TextSpec]) -> list[TextForm]:
    """Form XObjects for the specs (one ReportLab page each, sharing one document so a font is
    embedded once)."""
    prepared = []
    for spec in specs:
        font, embedded, missing = choose_font(spec)
        text = spec.text.replace("\r\n", "\n").replace("\r", "\n")
        if missing:
            text = "".join("?" if c in missing else c for c in text)
        lines = wrap(text, font, spec.size, spec.width)
        ascent, descent = _metrics(font)
        leading = spec.size * spec.leading
        widest = max((_text_width(line, font, spec.size) for line in lines), default=0.0)
        width = spec.width if spec.width > 0 else widest + 1.0
        content = (len(lines) - 1) * leading + spec.size * (ascent + descent)
        height = content + PAD_TOP * spec.size + PAD_BOTTOM * spec.size  # room for accents
        prepared.append(
            (spec, font, embedded, missing, lines, ascent, leading, width, height, widest)
        )
    output = io.BytesIO()
    page = canvas.Canvas(output, pageCompression=0, invariant=1)
    for spec, font, _emb, _miss, lines, ascent, leading, width, height, _widest in prepared:
        page.setPageSize((max(width, 1.0), max(height, 1.0)))
        page.setFillColorRGB(*spec.color)
        page.setFont(font, spec.size)
        baseline = height - PAD_TOP * spec.size - ascent * spec.size
        for index, line in enumerate(lines):
            line_width = _text_width(line, font, spec.size)
            if spec.align == "center":
                x = (width - line_width) / 2.0
            elif spec.align == "right":
                x = width - line_width
            else:
                x = 0.0
            if line:
                page.drawString(x, baseline - index * leading, line)
        page.showPage()
    page.save()
    forms: list[TextForm] = []
    with pikepdf.open(io.BytesIO(output.getvalue())) as source:
        for index, (spec, font, embedded, missing, lines, ascent, _leading, width, height,
                    widest) in enumerate(prepared):
            form = pdf.copy_foreign(pikepdf.Page(source.pages[index]).as_form_xobject())
            for key in ("/Matrix",):
                if key in form:
                    del form[key]
            forms.append(TextForm(
                form=form, width=max(width, 1.0), height=max(height, 1.0),
                baseline=height - (PAD_TOP + ascent) * spec.size, font=font, embedded=embedded,
                ascent_px=ascent * spec.size,
                content_height=height - (PAD_TOP + PAD_BOTTOM) * spec.size,
                lines=lines, substituted=missing, text_width=widest,
            ))
    return forms


def measure(text: str, spec: TextSpec) -> float:
    """Width in points of ``text`` (one line) as it would be drawn for ``spec``."""
    font, _emb, missing = choose_font(TextSpec(**{**spec.__dict__, "text": text}))
    if missing:
        text = "".join("?" if c in missing else c for c in text)
    return _text_width(text, font, spec.size)


def angle_of(dx: float, dy_up: float) -> float:
    return math.degrees(math.atan2(dy_up, dx))
