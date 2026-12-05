"""Appearance streams for form widgets, drawn with ReportLab.

``NeedAppearances`` alone is not enough (many viewers and PDFium ignore it), so every text and
choice widget we touch gets a real /AP /N stream. One multi-page PDF (a page per widget) is drawn,
so all widgets share a single font subset; each page is then imported as a Form XObject.

Fonts: when the field's own font is one of the PDF base fonts and the text fits WinAnsi it is used
as is (it is not embedded). Anything else (Turkish ğ ş ı İ, other scripts) is drawn with the
system Unicode font of ``fonts.py`` and embedded as a subset, with a ToUnicode map.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas

from . import fonts

Color = tuple[float, float, float]


@dataclass
class WidgetLook:
    kind: str  # text | multiline | combo | list
    width: float
    height: float
    text: str = ""
    options: list[str] = field(default_factory=list)  # list boxes: labels
    selected: set[int] = field(default_factory=set)
    align: int = 0  # 0 left, 1 centre, 2 right
    size: float = 0.0  # 0 = automatic
    base: str = "Helvetica"
    color: Color = (0.0, 0.0, 0.0)
    background: Color | None = None
    border: Color | None = None
    border_width: float = 1.0
    max_length: int = 0
    comb: bool = False
    password: bool = False
    rotation: int = 0  # /MK /R


def standard_font(base: str) -> str:
    """The base-14 font that best matches a /BaseFont name."""
    name = base.lower()
    bold = "bold" in name or "black" in name or "heavy" in name
    italic = "italic" in name or "oblique" in name
    if "courier" in name or "mono" in name or "consolas" in name:
        family = ("Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique")
    elif "times" in name or "serif" in name and "sans" not in name or "georgia" in name:
        family = ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic")
    else:
        family = ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique")
    return family[(1 if bold else 0) + (2 if italic else 0)]


def _winansi(text: str) -> bool:
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return not any(ord(char) < 32 and char not in "\n\r\t" for char in text)


def choose_font(look: WidgetLook) -> str:
    sample = look.text + "".join(look.options)
    if _winansi(sample):
        return standard_font(look.base)
    return fonts.unicode_font()


def _clean(text: str, font: str) -> str:
    text = text.replace("\t", " ")
    return fonts.drawable_text(text, font) if font == fonts.FALLBACK_FONT else text


def _width(text: str, font: str, size: float) -> float:
    return pdfmetrics.stringWidth(text, font, size)


def wrap(text: str, font: str, size: float, limit: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        current = ""
        for word in paragraph.split(" "):
            trial = f"{current} {word}" if current else word
            if current and _width(trial, font, size) > limit:
                lines.append(current)
                current = word
            else:
                current = trial
            while _width(current, font, size) > limit and len(current) > 1:
                cut = len(current) - 1
                while cut > 1 and _width(current[:cut], font, size) > limit:
                    cut -= 1
                lines.append(current[:cut])
                current = current[cut:]
        lines.append(current)
    return lines


def _font_metrics(font: str, size: float) -> tuple[float, float]:
    ascent = pdfmetrics.getAscent(font, size)
    descent = pdfmetrics.getDescent(font, size)  # negative
    return ascent, descent


def _draw(sheet: canvas.Canvas, look: WidgetLook) -> None:
    if look.rotation in (90, 270):
        width, height = look.height, look.width
    else:
        width, height = look.width, look.height
    sheet.setPageSize((width, height))
    border = look.border_width if look.border is not None else 0.0
    if look.background is not None:
        sheet.setFillColorRGB(*look.background)
        sheet.rect(0, 0, width, height, fill=1, stroke=0)
    if look.border is not None and border > 0:
        sheet.setStrokeColorRGB(*look.border)
        sheet.setLineWidth(border)
        sheet.rect(border / 2, border / 2, width - border, height - border, fill=0, stroke=1)

    font = choose_font(look)
    inner_x, inner_y = border + 1.0, border + 1.0
    inner_w = max(width - 2 * inner_x, 1.0)
    sheet.saveState()
    clip = sheet.beginPath()
    clip.rect(border, border, max(width - 2 * border, 1.0), max(height - 2 * border, 1.0))
    sheet.clipPath(clip, stroke=0, fill=0)
    sheet.setFillColorRGB(*look.color)

    if look.kind == "list":
        size = look.size or 12.0
        sheet.setFont(font, size)
        row = size * 1.2
        top = height - inner_y
        for number, label in enumerate(look.options):
            y = top - row * (number + 1)
            if y < -row:
                break
            if number in look.selected:
                sheet.setFillColorRGB(0.6, 0.75, 0.85)
                sheet.rect(inner_x, y, inner_w, row, fill=1, stroke=0)
                sheet.setFillColorRGB(*look.color)
            sheet.drawString(inner_x + 1, y + (row - size) * 0.6 + abs(
                _font_metrics(font, size)[1]) * 0.2, _clean(label, font))
        sheet.restoreState()
        return

    text = _clean(look.text, font)
    if look.password:
        text = "*" * len(text)
    if look.kind == "multiline":
        size = look.size or 12.0
        if look.size == 0 and height < 16:
            size = max(6.0, height - 4)
        lines = wrap(text, font, size, inner_w - 2)
        ascent, descent = _font_metrics(font, size)
        leading = size * 1.15
        sheet.setFont(font, size)
        y = height - inner_y - ascent
        for line in lines:
            x = inner_x + 1
            line_width = _width(line, font, size)
            if look.align == 1:
                x = inner_x + (inner_w - line_width) / 2
            elif look.align == 2:
                x = inner_x + inner_w - line_width - 1
            sheet.drawString(x, y, line)
            y -= leading
            if y < -leading:
                break
        sheet.restoreState()
        return

    size = look.size
    if not size:
        size = min(12.0, max(4.0, (height - 2 * border) * 0.7))
        if text:
            wide = _width(text, font, size)
            if wide > inner_w - 2:
                size = max(4.0, size * (inner_w - 2) / wide)
    ascent, descent = _font_metrics(font, size)
    baseline = (height - (ascent + descent)) / 2 - descent
    sheet.setFont(font, size)
    if look.comb and look.max_length > 0:
        cell = inner_w / look.max_length
        for number, char in enumerate(text[: look.max_length]):
            centre = inner_x + cell * (number + 0.5)
            sheet.drawCentredString(centre, baseline, char)
    else:
        line_width = _width(text, font, size)
        if look.align == 1:
            x = inner_x + (inner_w - line_width) / 2
        elif look.align == 2:
            x = inner_x + inner_w - line_width - 1
        else:
            x = inner_x + 1
        sheet.drawString(x, baseline, text)
    sheet.restoreState()


def render(looks: list[WidgetLook]) -> bytes:
    """A PDF with one page per look (page size = the widget's drawing frame)."""
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(100, 100), pageCompression=1)
    for look in looks:
        _draw(sheet, look)
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()
