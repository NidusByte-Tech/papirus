"""Annotations and markup (roadmap #34): list, add, edit, delete and flatten PDF annotations.

Everything the editor sends is in *displayed points* (origin top left of the visible page after
/Rotate, CropBox honoured); ``editor_core`` converts to user space. Every annotation is written
with a real appearance stream (/AP /N) so all viewers (and PDFium here) draw it identically:

* ``highlight`` / ``underline`` / ``strikeout`` - /QuadPoints (top-left, top-right, bottom-left,
  bottom-right of every line box); the highlight is drawn with the Multiply blend mode.
* ``note`` - /Text sticky note (/Name /Comment) with an indirect /Popup.
* ``freetext`` - /FreeText with /DA, /Q and an appearance drawn with the Unicode font when the text
  needs one (Turkish ğ ş ı İ).
* ``ink`` - /Ink with /InkList.
* ``rect`` / ``ellipse`` - /Square, /Circle (/IC fill, /BS width, /CA opacity).
* ``line`` / ``arrow`` - /Line with /L and /LE (arrow head at the end).
* ``stamp`` - /Stamp whose appearance is a framed text ("ONAYLANDI", "TASLAK", custom).

Appearances are drawn upright in the displayed frame and given a /Matrix for pages with /Rotate.
Digital signatures: changing a signed file invalidates them, so it is refused unless
``allow_breaking_signatures``. ``flatten`` burns the new annotations into the page (every
annotation with ``flatten_all``) using QPDF's flattener, like the forms tool.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
import uuid
from dataclasses import dataclass

import pikepdf

from . import engine
from .editor_core import (
    INVALID_ITEMS,
    Rect,
    clean_point,
    clean_rect,
    color,
    form_xobject,
    frame_of,
    number,
    pdf_date,
    rg,
    text_forms,
    to_display_rect,
    to_user_point,
    to_user_rect,
)
from .errors import PdfToolError
from .forms_appearance import WidgetLook
from .forms_core import acroform, text_of
from .forms_service import SIGNED
from .redact_engine import (
    FontCache,
    build_text,
    collect_page,
    user_to_display,
)
from .sign_visual import count_signatures
from .spool import Source

NOTHING_TO_DO = "Kaydedilecek bir değişiklik yok."
UNKNOWN_ID = "Açıklama bulunamadı: {id}"
UNKNOWN_TYPE = "Desteklenmeyen açıklama türü: {type}"
MAX_ITEMS = 2000
MAX_QUADS = 5000
MAX_STROKES = 500
MAX_POINTS = 200_000
MAX_TEXT = 20_000
SKIPPED_SUBTYPES = {"/Widget", "/Link", "/Popup"}
NOTE_SIZE = 20.0
POPUP_WIDTH, POPUP_HEIGHT = 200.0, 120.0
DEFAULT_COLORS = {
    "highlight": "#ffeb3b", "underline": "#2e7d32", "strikeout": "#d32f2f", "note": "#ffd54f",
    "freetext": "#000000", "ink": "#1565c0", "rect": "#d32f2f", "ellipse": "#d32f2f",
    "line": "#d32f2f", "arrow": "#d32f2f", "stamp": "#d32f2f",
}


# ───────────── Listing ─────────────

def _text(value) -> str:
    return text_of(value) if value is not None else ""


def _hex(value) -> str:
    try:
        parts = [float(entry) for entry in value]
    except (TypeError, ValueError, pikepdf.PdfError):
        return ""
    if len(parts) == 1:
        parts = parts * 3
    if len(parts) != 3:
        return ""
    return "#" + "".join(f"{round(min(max(p, 0.0), 1.0) * 255):02x}" for p in parts)


_DATE = re.compile(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?")


def _date(value) -> str:
    match = _DATE.match(_text(value))
    if not match:
        return ""
    year, month, day, hour, minute, _sec = (match.group(i) for i in range(1, 7))
    date = f"{year}-{month or '01'}-{day or '01'}"
    return f"{date} {hour}:{minute or '00'}" if hour else date


def annotation_id(page_number: int, index: int) -> str:
    return f"{page_number}:{index}"


def list_annotations(source: Source) -> dict:
    """Every annotation except widgets, links and popups: id, page, type, author, contents, date and
    displayed rectangle. The id (``page:index``) is what ``annotate_pdf`` takes to delete / edit."""
    with engine.open_pdf(source) as pdf:
        result = []
        for number_, page in enumerate(pdf.pages, start=1):
            annots = page.obj.get("/Annots")
            if not isinstance(annots, pikepdf.Array):
                continue
            _page, box, rotation, _size = frame_of(pdf, number_)
            for index, annot in enumerate(annots):
                if not isinstance(annot, pikepdf.Dictionary):
                    continue
                subtype = str(annot.get("/Subtype", ""))
                if subtype in SKIPPED_SUBTYPES or not subtype:
                    continue
                try:
                    rect = to_display_rect(box, rotation, annot["/Rect"])
                except (KeyError, TypeError, ValueError, pikepdf.PdfError):
                    continue
                result.append({
                    "id": annotation_id(number_, index),
                    "page": number_,
                    "type": subtype[1:],
                    "author": _text(annot.get("/T")),
                    "contents": _text(annot.get("/Contents")),
                    "date": _date(annot.get("/M") or annot.get("/CreationDate")),
                    "rect": rect,
                    "color": _hex(annot.get("/C", [])),
                    "reply": "/IRT" in annot,
                })
        return {
            "pages": len(pdf.pages),
            "signatures": count_signatures(pdf),
            "annotations": result,
        }


# ───────────── Words (text selection) ─────────────

def page_words(source: Source, page_number: int) -> dict:
    """The words of a page with displayed-point boxes, in reading order, for text-markup tools.

    ``lines`` numbers the text line of every word, so a selection can be grouped into one
    rectangle per line. Text comes from the redaction engine's glyph walker, which honours fonts,
    transformations, /Rotate and CropBox."""
    with engine.open_pdf(source) as pdf:
        page, box, rotation, size = frame_of(pdf, page_number)
        glyphs = collect_page(pdf, page, FontCache())
        page_text = build_text(glyphs)
        words: list[dict] = []
        text = page_text.text
        start = None
        for position in range(len(text) + 1):
            char = text[position] if position < len(text) else " "
            if char in " \n":
                if start is not None:
                    _add_word(words, page_text, glyphs, text, start, position, box, rotation)
                    start = None
            elif start is None:
                start = position
        return {"page": page_number, "width": round(size[0], 2), "height": round(size[1], 2),
                "words": words}


def _add_word(words, page_text, glyphs, text, start, end, box, rotation) -> None:
    indexes = sorted({g for owner in page_text.owners[start:end] for g in owner})
    if not indexes:
        return
    xs: list[float] = []
    ys: list[float] = []
    for index in indexes:
        for x, y in glyphs[index].quad:
            dx, dy = user_to_display(box, rotation, x, y)
            xs.append(dx)
            ys.append(dy)
    if not xs or max(xs) - min(xs) <= 0 or max(ys) - min(ys) <= 0:
        return
    words.append({
        "text": text[start:end],
        "box": [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)],
        "line": page_text.glyph_line[indexes[0]],
    })


# ───────────── Item parsing ─────────────

@dataclass
class Context:
    pdf: pikepdf.Pdf
    author: str
    now: str
    helvetica_ready: bool = False


def parse_json(raw, fallback, limit: int | None = None):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else fallback
        except ValueError as exc:
            raise PdfToolError(INVALID_ITEMS) from exc
    if raw is None:
        raw = fallback
    if limit is not None and isinstance(raw, (list, dict)) and len(raw) > limit:
        raise PdfToolError(INVALID_ITEMS)
    return raw


def _string(value, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise PdfToolError(INVALID_ITEMS)
    return value.replace("\x00", "")


def _opacity(item: dict, default: float = 1.0) -> float:
    return number(item.get("opacity"), default, 0.05, 1.0)


def _stroke_color(item: dict, key: str = "color"):
    return color(item.get(key), color(DEFAULT_COLORS[item["type"]]))


def _width(item: dict, default: float = 2.0) -> float:
    return number(item.get("width"), default, 0.0, 50.0)


# ───────────── Annotation dictionaries ─────────────

def _gs(opacity: float, multiply: bool = False) -> pikepdf.Dictionary:
    state = pikepdf.Dictionary(Type=pikepdf.Name.ExtGState, CA=opacity, ca=opacity, AIS=False)
    if multiply:
        state["/BM"] = pikepdf.Name.Multiply
    return pikepdf.Dictionary(ExtGState=pikepdf.Dictionary(GS=state))


def _ap(ctx: Context, content: str, rect: Rect, rotation: int, opacity: float = 1.0,
        multiply: bool = False) -> pikepdf.Dictionary:
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    resources = _gs(opacity, multiply)
    form = form_xobject(ctx.pdf, "/GS gs\n" + content, width, height, rotation, resources)
    return pikepdf.Dictionary(N=ctx.pdf.make_indirect(form))


class Local:
    """Displayed point -> the appearance's own frame (origin bottom left of ``rect``, y up)."""

    def __init__(self, rect: Rect) -> None:
        self.x0, self.y0 = rect[0], rect[1]
        self.height = rect[3] - rect[1]

    def __call__(self, x: float, y: float) -> tuple[float, float]:
        return x - self.x0, self.height - (y - self.y0)


def _base(
    ctx: Context, page: pikepdf.Page, subtype: str, user_rect: Rect, item: dict,
    opacity: float, rgb, contents: str | None = None,
) -> pikepdf.Dictionary:
    author = _string(item.get("author"), 200) or ctx.author
    annot = pikepdf.Dictionary(
        Type=pikepdf.Name.Annot,
        Subtype=pikepdf.Name("/" + subtype),
        Rect=pikepdf.Array([round(v, 3) for v in user_rect]),
        F=4,  # print
        NM=pikepdf.String(str(uuid.uuid4())),
        M=pikepdf.String(ctx.now),
        CreationDate=pikepdf.String(ctx.now),
        P=page.obj,
    )
    if author:
        annot["/T"] = pikepdf.String(author)
    if rgb is not None:
        annot["/C"] = pikepdf.Array([round(v, 4) for v in rgb])
    if opacity < 1.0:
        annot["/CA"] = round(opacity, 4)
    text = contents if contents is not None else _string(item.get("contents"))
    if text:
        annot["/Contents"] = pikepdf.String(text)
    return annot


def _union(rects: list[Rect], pad: float = 0.0) -> Rect:
    return (
        min(r[0] for r in rects) - pad, min(r[1] for r in rects) - pad,
        max(r[2] for r in rects) + pad, max(r[3] for r in rects) + pad,
    )


def _quads(item: dict, size) -> list[Rect]:
    raw = item.get("quads")
    if not isinstance(raw, list) or not raw or len(raw) > MAX_QUADS:
        raise PdfToolError(INVALID_ITEMS)
    return [clean_rect(entry, size, 1.0) for entry in raw]


def build_markup(ctx, page, box, rotation, size, item) -> pikepdf.Dictionary:
    kind = item["type"]
    quads = _quads(item, size)
    rgb = _stroke_color(item)
    opacity = _opacity(item, 0.5 if kind == "highlight" else 1.0)
    frame = _union(quads)
    local = Local(frame)
    parts: list[str] = []
    points: list[float] = []
    for x0, y0, x1, y1 in quads:
        for corner in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):  # TL TR BL BR as displayed
            points.extend(round(v, 3) for v in to_user_point(box, rotation, corner))
        (lx0, ly1), (lx1, ly0) = local(x0, y0), local(x1, y1)
        if kind == "highlight":
            parts.append(f"{lx0:.3f} {ly0:.3f} {lx1 - lx0:.3f} {ly1 - ly0:.3f} re f")
        else:
            thickness = max(0.7, min(2.0, (y1 - y0) * 0.07))
            line_y = ly0 + thickness / 2 if kind == "underline" else (ly0 + ly1) / 2
            parts.append(f"{thickness:.3f} w {lx0:.3f} {line_y:.3f} m {lx1:.3f} {line_y:.3f} l S")
    paint = rg(rgb) if kind == "highlight" else rg(rgb, stroke=True)
    content = f"{paint}\n" + "\n".join(parts)
    user = to_user_rect(box, rotation, frame)
    name = {"highlight": "Highlight", "underline": "Underline", "strikeout": "StrikeOut"}[kind]
    annot = _base(ctx, page, name, user, item, opacity, rgb)
    annot["/QuadPoints"] = pikepdf.Array(points)
    annot["/AP"] = _ap(ctx, content, frame, rotation, opacity, multiply=kind == "highlight")
    return annot


def _ellipse_path(x: float, y: float, w: float, h: float) -> str:
    k = 0.5522847498
    cx, cy, rx, ry = x + w / 2, y + h / 2, w / 2, h / 2
    return (
        f"{cx + rx:.3f} {cy:.3f} m "
        f"{cx + rx:.3f} {cy + ry * k:.3f} {cx + rx * k:.3f} {cy + ry:.3f} {cx:.3f} {cy + ry:.3f} c "
        f"{cx - rx * k:.3f} {cy + ry:.3f} {cx - rx:.3f} {cy + ry * k:.3f} {cx - rx:.3f} {cy:.3f} c "
        f"{cx - rx:.3f} {cy - ry * k:.3f} {cx - rx * k:.3f} {cy - ry:.3f} {cx:.3f} {cy - ry:.3f} c "
        f"{cx + rx * k:.3f} {cy - ry:.3f} {cx + rx:.3f} {cy - ry * k:.3f} "
        f"{cx + rx:.3f} {cy:.3f} c h"
    )


def build_shape(ctx, page, box, rotation, size, item) -> pikepdf.Dictionary:
    kind = item["type"]
    rect = clean_rect(item.get("rect"), size)
    stroke = None if item.get("stroke") in ("", "none") else _stroke_color(item, "stroke")
    fill = color(item.get("fill"))
    width = _width(item)
    opacity = _opacity(item)
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    inset = width / 2
    iw, ih = max(w - width, 0.5), max(h - width, 0.5)
    path = (
        f"{inset:.3f} {inset:.3f} {iw:.3f} {ih:.3f} re" if kind == "rect"
        else _ellipse_path(inset, inset, iw, ih)
    )
    operator = "B" if fill and width > 0 and stroke else "f" if fill else "S"
    content = ""
    if fill:
        content += rg(fill) + "\n"
    if stroke and width > 0:
        content += f"{rg(stroke, stroke=True)} {width:.3f} w\n"
    elif not fill:
        operator = "n"
    content += f"{path} {operator}"
    annot = _base(ctx, page, "Square" if kind == "rect" else "Circle",
                  to_user_rect(box, rotation, rect), item, opacity, stroke)
    if fill:
        annot["/IC"] = pikepdf.Array([round(v, 4) for v in fill])
    annot["/BS"] = pikepdf.Dictionary(W=round(width, 3), S=pikepdf.Name.S)
    annot["/AP"] = _ap(ctx, content, rect, rotation, opacity)
    return annot


def build_line(ctx, page, box, rotation, size, item) -> pikepdf.Dictionary:
    arrow = item["type"] == "arrow"
    raw = item.get("points")
    if not isinstance(raw, list) or len(raw) != 4:
        raise PdfToolError(INVALID_ITEMS)
    (x1, y1), (x2, y2) = clean_point(raw[:2], size), clean_point(raw[2:], size)
    rgb = _stroke_color(item, "stroke")
    width = max(_width(item), 0.25)
    opacity = _opacity(item)
    head = max(8.0, width * 4) if arrow else 0.0
    pad = width + head
    frame = (min(x1, x2) - pad, min(y1, y2) - pad, max(x1, x2) + pad, max(y1, y2) + pad)
    frame = (max(frame[0], 0.0), max(frame[1], 0.0), min(frame[2], size[0]), min(frame[3], size[1]))
    frame = (frame[0], frame[1], max(frame[2], frame[0] + 1), max(frame[3], frame[1] + 1))
    local = Local(frame)
    (ax, ay), (bx, by) = local(x1, y1), local(x2, y2)
    length = math.hypot(bx - ax, by - ay)
    content = f"{rg(rgb, stroke=True)} {rg(rgb)} {width:.3f} w 1 J 1 j\n"
    if arrow and length > 1e-6:
        ux, uy = (bx - ax) / length, (by - ay) / length
        base_x, base_y = bx - ux * head, by - uy * head
        spread = head * 0.4
        left = (base_x - uy * spread, base_y + ux * spread)
        right = (base_x + uy * spread, base_y - ux * spread)
        stop_x, stop_y = bx - ux * head * 0.8, by - uy * head * 0.8
        content += f"{ax:.3f} {ay:.3f} m {stop_x:.3f} {stop_y:.3f} l S\n"
        content += (f"{bx:.3f} {by:.3f} m {left[0]:.3f} {left[1]:.3f} l "
                    f"{right[0]:.3f} {right[1]:.3f} l h f")
    else:
        content += f"{ax:.3f} {ay:.3f} m {bx:.3f} {by:.3f} l S"
    annot = _base(ctx, page, "Line", to_user_rect(box, rotation, frame), item, opacity, rgb)
    user_start = to_user_point(box, rotation, (x1, y1))
    user_end = to_user_point(box, rotation, (x2, y2))
    annot["/L"] = pikepdf.Array([round(v, 3) for v in (*user_start, *user_end)])
    annot["/LE"] = pikepdf.Array([pikepdf.Name("/None"),
                                  pikepdf.Name("/ClosedArrow" if arrow else "/None")])
    if arrow:
        annot["/IC"] = pikepdf.Array([round(v, 4) for v in rgb])
    annot["/BS"] = pikepdf.Dictionary(W=round(width, 3), S=pikepdf.Name.S)
    annot["/AP"] = _ap(ctx, content, frame, rotation, opacity)
    return annot


def build_ink(ctx, page, box, rotation, size, item) -> pikepdf.Dictionary:
    raw = item.get("strokes")
    if not isinstance(raw, list) or not raw or len(raw) > MAX_STROKES:
        raise PdfToolError(INVALID_ITEMS)
    strokes: list[list[tuple[float, float]]] = []
    total = 0
    for stroke in raw:
        if not isinstance(stroke, list) or not stroke:
            raise PdfToolError(INVALID_ITEMS)
        total += len(stroke)
        if total > MAX_POINTS:
            raise PdfToolError(INVALID_ITEMS)
        strokes.append([clean_point(point, size) for point in stroke])
    rgb = _stroke_color(item)
    width = max(_width(item), 0.25)
    opacity = _opacity(item)
    flat = [p for stroke in strokes for p in stroke]
    pad = width / 2 + 1
    frame = (min(p[0] for p in flat) - pad, min(p[1] for p in flat) - pad,
             max(p[0] for p in flat) + pad, max(p[1] for p in flat) + pad)
    local = Local(frame)
    parts = [f"{rg(rgb, stroke=True)} {width:.3f} w 1 J 1 j"]
    for stroke in strokes:
        pts = [local(*p) for p in stroke]
        if len(pts) == 1:
            pts.append((pts[0][0] + 0.01, pts[0][1]))
        parts.append(
            f"{pts[0][0]:.3f} {pts[0][1]:.3f} m "
            + " ".join(f"{x:.3f} {y:.3f} l" for x, y in pts[1:]) + " S"
        )
    annot = _base(ctx, page, "Ink", to_user_rect(box, rotation, frame), item, opacity, rgb)
    annot["/InkList"] = pikepdf.Array([
        pikepdf.Array([round(v, 3) for p in stroke for v in to_user_point(box, rotation, p)])
        for stroke in strokes
    ])
    annot["/BS"] = pikepdf.Dictionary(W=round(width, 3), S=pikepdf.Name.S)
    annot["/AP"] = _ap(ctx, "\n".join(parts), frame, rotation, opacity)
    return annot


def ensure_helvetica(pdf: pikepdf.Pdf) -> pikepdf.Dictionary:
    """/AcroForm with /DR /Font /Helv (WinAnsi plus the Turkish letters) and /ZaDb; /DA default.
    Returns the AcroForm dictionary. Existing entries are never replaced."""
    form = acroform(pdf)
    if form is None:
        form = pdf.make_indirect(pikepdf.Dictionary(Fields=pikepdf.Array()))
        pdf.Root["/AcroForm"] = form
    if "/Fields" not in form:
        form["/Fields"] = pikepdf.Array()
    resources = form.get("/DR")
    if not isinstance(resources, pikepdf.Dictionary):
        resources = pikepdf.Dictionary()
        form["/DR"] = resources
    fonts = resources.get("/Font")
    if not isinstance(fonts, pikepdf.Dictionary):
        fonts = pikepdf.Dictionary()
        resources["/Font"] = fonts
    if "/Helv" not in fonts:
        # Codes 0x81 0x8D 0x8E 0x8F 0x90 0x9D (undefined or rarely used in WinAnsi) carry Turkish
        # letters, so viewers that regenerate a field with /Helv can draw Ğ ğ İ Ş ş ı.
        encoding = pikepdf.Dictionary(
            Type=pikepdf.Name.Encoding, BaseEncoding=pikepdf.Name.WinAnsiEncoding,
            Differences=pikepdf.Array([
                129, pikepdf.Name.Gbreve, 141, pikepdf.Name.gbreve, 142, pikepdf.Name.Idotaccent,
                143, pikepdf.Name.Scedilla, 144, pikepdf.Name.scedilla, 157, pikepdf.Name.dotlessi,
            ]),
        )
        fonts["/Helv"] = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica,
            Encoding=encoding,
        ))
    if "/ZaDb" not in fonts:
        fonts["/ZaDb"] = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.ZapfDingbats,
        ))
    if "/DA" not in form:
        form["/DA"] = pikepdf.String("/Helv 0 Tf 0 g")
    return form


def build_freetext(ctx, page, box, rotation, size, item) -> pikepdf.Dictionary:
    rect = clean_rect(item.get("rect"), size, 8.0)
    text = _string(item.get("text"))
    if not text.strip():
        raise PdfToolError(INVALID_ITEMS)
    font_size = number(item.get("font_size"), 12.0, 4.0, 200.0)
    text_color = color(item.get("color"), (0.0, 0.0, 0.0))
    fill = color(item.get("fill"))
    border = color(item.get("border"))
    border_width = number(item.get("border_width"), 1.0 if border else 0.0, 0.0, 20.0)
    align = int(number(item.get("align"), 0, 0, 2))
    ensure_helvetica(ctx.pdf)
    look = WidgetLook(
        kind="multiline", width=rect[2] - rect[0], height=rect[3] - rect[1], text=text,
        size=font_size, align=align, base=str(item.get("font") or "Helvetica"),
        color=text_color, background=fill, border=border if border_width else None,
        border_width=border_width,
    )
    form = text_forms(ctx.pdf, [look], [rotation])[0]
    annot = _base(ctx, page, "FreeText", to_user_rect(box, rotation, rect), item, 1.0,
                  fill, contents=text)
    annot["/DA"] = pikepdf.String(f"/Helv {font_size:g} Tf {rg(text_color)}")
    annot["/Q"] = align
    annot["/IT"] = pikepdf.Name.FreeText
    if border and border_width:
        annot["/BS"] = pikepdf.Dictionary(W=round(border_width, 3), S=pikepdf.Name.S)
    else:
        annot["/BS"] = pikepdf.Dictionary(W=0)
    annot["/AP"] = pikepdf.Dictionary(N=ctx.pdf.make_indirect(form))
    return annot


def build_stamp(ctx, page, box, rotation, size, item) -> pikepdf.Dictionary:
    rect = clean_rect(item.get("rect"), size, 12.0)
    text = _string(item.get("text"), 200).strip()
    if not text:
        raise PdfToolError(INVALID_ITEMS)
    rgb = _stroke_color(item)
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    frame_width = max(1.5, min(4.0, height * 0.08))
    look = WidgetLook(
        kind="text", width=width, height=height, text=text, base="Helvetica-Bold", align=1,
        color=rgb, border=rgb, border_width=frame_width,
    )
    from .forms_appearance import _width, choose_font  # noqa: PLC0415

    font = choose_font(look)
    unit = _width(text, font, 1.0) or 1.0
    look.size = max(4.0, min(height * 0.55, (width - 4 * frame_width - 4) / unit))
    form = text_forms(ctx.pdf, [look], [rotation])[0]
    annot = _base(ctx, page, "Stamp", to_user_rect(box, rotation, rect), item, 1.0, rgb,
                  contents=text)
    annot["/Name"] = pikepdf.Name("/" + (re.sub(r"[^A-Za-z0-9]", "", unicodedata.normalize(
        "NFKD", text).encode("ascii", "ignore").decode())[:30] or "Stamp"))
    annot["/AP"] = pikepdf.Dictionary(N=ctx.pdf.make_indirect(form))
    return annot


def build_note(ctx, page, box, rotation, size, item) -> list[pikepdf.Dictionary]:
    if isinstance(item.get("rect"), list):
        x, y = clean_rect(item["rect"], size)[:2]
    else:
        x, y = number(item.get("x"), None, 0, 1e7), number(item.get("y"), None, 0, 1e7)
    x = min(max(x, 0.0), max(size[0] - NOTE_SIZE, 0.0))
    y = min(max(y, 0.0), max(size[1] - NOTE_SIZE, 0.0))
    rect = (x, y, x + NOTE_SIZE, y + NOTE_SIZE)
    rgb = _stroke_color(item)
    content = (
        f"{rg(rgb)} {rg((0.3, 0.25, 0.0), stroke=True)} 1 w "
        "1.5 1.5 17 17 re B\n"
        f"{rg((0.3, 0.25, 0.0), stroke=True)} 0.9 w "
        "4.5 14 m 15.5 14 l S 4.5 10.5 m 15.5 10.5 l S 4.5 7 m 11 7 l S"
    )
    annot = _base(ctx, page, "Text", to_user_rect(box, rotation, rect), item, 1.0, rgb)
    annot["/Name"] = pikepdf.Name.Comment
    annot["/Open"] = False
    annot["/AP"] = _ap(ctx, content, rect, rotation)
    # a closed popup next to the icon (clamped to the page), as Acrobat writes it
    px0 = min(x + NOTE_SIZE + 2, max(size[0] - POPUP_WIDTH, 0.0))
    py0 = min(y, max(size[1] - POPUP_HEIGHT, 0.0))
    popup_rect = (px0, py0, min(px0 + POPUP_WIDTH, size[0]), min(py0 + POPUP_HEIGHT, size[1]))
    popup = pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Popup,
        Rect=pikepdf.Array([round(v, 3) for v in to_user_rect(box, rotation, popup_rect)]),
        Open=False, F=28, P=page.obj,
    )
    return [annot, popup]


MARKUP = {"highlight", "underline", "strikeout"}
SHAPES = {"rect", "ellipse"}
LINES = {"line", "arrow"}


def build_item(ctx: Context, item) -> tuple[int, list[pikepdf.Dictionary]]:
    if not isinstance(item, dict) or not isinstance(item.get("type"), str):
        raise PdfToolError(INVALID_ITEMS)
    kind = item["type"]
    if kind not in DEFAULT_COLORS:
        raise PdfToolError(UNKNOWN_TYPE.format(type=kind[:40]))
    page_number = item.get("page")
    page, box, rotation, size = frame_of(ctx.pdf, page_number)
    args = (ctx, page, box, rotation, size, item)
    if kind in MARKUP:
        built = [build_markup(*args)]
    elif kind in SHAPES:
        built = [build_shape(*args)]
    elif kind in LINES:
        built = [build_line(*args)]
    elif kind == "ink":
        built = [build_ink(*args)]
    elif kind == "freetext":
        built = [build_freetext(*args)]
    elif kind == "stamp":
        built = [build_stamp(*args)]
    else:
        built = build_note(*args)
    return page_number, built


def attach(ctx: Context, page_number: int, annots: list[pikepdf.Dictionary]) -> list[tuple]:
    """Add annotation dictionaries (the first may own a following popup) to the page."""
    page = ctx.pdf.pages[page_number - 1]
    if "/Annots" not in page.obj or not isinstance(page.obj["/Annots"], pikepdf.Array):
        page.obj["/Annots"] = pikepdf.Array()
    refs = []
    for annot in annots:
        ref = ctx.pdf.make_indirect(annot)
        page.obj["/Annots"].append(ref)
        refs.append(ref.objgen)
    if len(annots) == 2 and str(annots[1].get("/Subtype")) == "/Popup":
        popup_ref = page.obj["/Annots"][-1]
        popup_ref["/Parent"] = page.obj["/Annots"][-2]
        page.obj["/Annots"][-2]["/Popup"] = popup_ref
    return refs


# ───────────── Delete and edit existing ─────────────

def _resolve(pdf: pikepdf.Pdf, identifier) -> tuple[int, int]:
    if not isinstance(identifier, str) or not re.fullmatch(r"\d{1,6}:\d{1,8}", identifier):
        raise PdfToolError(UNKNOWN_ID.format(id=str(identifier)[:40]))
    page_number, index = (int(part) for part in identifier.split(":"))
    if page_number < 1 or page_number > len(pdf.pages):
        raise PdfToolError(UNKNOWN_ID.format(id=identifier))
    annots = pdf.pages[page_number - 1].obj.get("/Annots")
    if not isinstance(annots, pikepdf.Array) or index >= len(annots) \
            or not isinstance(annots[index], pikepdf.Dictionary) \
            or str(annots[index].get("/Subtype", "")) in SKIPPED_SUBTYPES:
        raise PdfToolError(UNKNOWN_ID.format(id=identifier))
    return page_number, index


def delete_annotations(pdf: pikepdf.Pdf, identifiers: list) -> int:
    per_page: dict[int, set[int]] = {}
    for identifier in dict.fromkeys(identifiers):
        page_number, index = _resolve(pdf, identifier)
        per_page.setdefault(page_number, set()).add(index)
    removed = 0
    for page_number, indexes in per_page.items():
        page = pdf.pages[page_number - 1]
        annots = list(page.obj["/Annots"])
        doomed = {annots[i].objgen for i in indexes if annots[i].objgen != (0, 0)}
        for i in indexes:  # the popup of a removed annotation goes too
            popup = annots[i].get("/Popup")
            if isinstance(popup, pikepdf.Dictionary) and popup.objgen != (0, 0):
                doomed.add(popup.objgen)
        keep = []
        for i, annot in enumerate(annots):
            reply_to = annot.get("/IRT") if isinstance(annot, pikepdf.Dictionary) else None
            replies = isinstance(reply_to, pikepdf.Dictionary) and reply_to.objgen in doomed
            if i in indexes or (annot.objgen != (0, 0) and annot.objgen in doomed) or replies:
                removed += 1 if i in indexes else 0
                continue
            keep.append(annot)
        page.obj["/Annots"] = pikepdf.Array(keep)
    return removed


def edit_annotations(ctx: Context, edits: dict) -> int:
    """Change /Contents of existing annotations; a FreeText gets a fresh appearance."""
    count = 0
    for identifier, change in edits.items():
        page_number, index = _resolve(ctx.pdf, identifier)
        if not isinstance(change, dict):
            raise PdfToolError(INVALID_ITEMS)
        text = _string(change.get("contents"))
        page = ctx.pdf.pages[page_number - 1]
        annot = page.obj["/Annots"][index]
        if text:
            annot["/Contents"] = pikepdf.String(text)
        elif "/Contents" in annot:
            del annot["/Contents"]
        if "/RC" in annot:
            del annot["/RC"]
        annot["/M"] = pikepdf.String(ctx.now)
        if str(annot.get("/Subtype")) == "/FreeText":
            _redraw_freetext(ctx, page_number, annot, text)
        count += 1
    return count


_DA_SIZE = re.compile(r"([\d.]+)\s+Tf")


def _redraw_freetext(ctx: Context, page_number: int, annot, text: str) -> None:
    _page, box, rotation, size = frame_of(ctx.pdf, page_number)
    try:
        rect = clean_rect(to_display_rect(box, rotation, annot["/Rect"]), size, 8.0)
    except (KeyError, TypeError, ValueError, pikepdf.PdfError):
        return
    da = _text(annot.get("/DA"))
    match = _DA_SIZE.search(da)
    font_size = float(match.group(1)) if match and float(match.group(1)) > 0 else 12.0
    rgb_match = re.search(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg", da)
    text_color = tuple(float(v) for v in rgb_match.groups()) if rgb_match else (0.0, 0.0, 0.0)
    try:
        align = int(annot.get("/Q", 0) or 0)
    except (TypeError, ValueError, pikepdf.PdfError):
        align = 0
    fill = None
    try:
        parts = [float(v) for v in annot.get("/C", [])]
        fill = tuple(parts) if len(parts) == 3 else None
    except (TypeError, ValueError, pikepdf.PdfError):
        fill = None
    look = WidgetLook(
        kind="multiline", width=rect[2] - rect[0], height=rect[3] - rect[1], text=text,
        size=font_size, align=align if align in (0, 1, 2) else 0, color=text_color,
        background=fill,
    )
    form = text_forms(ctx.pdf, [look], [rotation])[0]
    annot["/AP"] = pikepdf.Dictionary(N=ctx.pdf.make_indirect(form))


# ───────────── Flatten ─────────────

def _subtype(annot) -> str:
    return str(annot.get("/Subtype", "")) if isinstance(annot, pikepdf.Dictionary) else ""


def _flatten(pdf: pikepdf.Pdf, burn_ids: set[tuple[int, int]], flatten_all: bool) -> int:
    """Burn annotations into the page content: the new ones (``burn_ids``) or all of them."""
    stashed: list[tuple[pikepdf.Page, list]] = []
    burning = 0
    for page in pdf.pages:
        annots = page.obj.get("/Annots")
        if not isinstance(annots, pikepdf.Array):
            continue
        burn, keep = [], []
        for annot in annots:
            subtype = _subtype(annot)
            if subtype in ("/Widget", "/Link", "/Popup", ""):
                keep.append(annot)
            elif flatten_all or annot.objgen in burn_ids:
                burn.append(annot)
            else:
                keep.append(annot)
        burn_ids_here = {a.objgen for a in burn}
        keep = [
            a for a in keep
            if _subtype(a) != "/Popup"
            or not isinstance(a.get("/Parent"), pikepdf.Dictionary)
            or a["/Parent"].objgen not in burn_ids_here
        ]
        burning += len(burn)
        stashed.append((page, keep))
        page.obj["/Annots"] = pikepdf.Array(burn)
    if burning:
        # QPDF's flattener also tidies the AcroForm; with the widgets set aside it would drop it
        form = pdf.Root.get("/AcroForm")
        if form is not None:
            del pdf.Root["/AcroForm"]
        try:
            pdf.flatten_annotations("screen")
        except (pikepdf.PdfError, RuntimeError, ValueError) as exc:
            raise PdfToolError(engine.INVALID_MESSAGE) from exc
        finally:
            if form is not None:
                pdf.Root["/AcroForm"] = form
    for page, keep in stashed:  # whatever could not be burnt (no appearance) is dropped
        if keep:
            page.obj["/Annots"] = pikepdf.Array(keep)
        elif "/Annots" in page.obj:
            del page.obj["/Annots"]
    return burning


# ───────────── Entry point ─────────────

def annotate_pdf(
    source: Source,
    items=None,
    delete=None,
    edits=None,
    *,
    author: str = "",
    flatten: bool = False,
    flatten_all: bool = False,
    allow_breaking_signatures: bool = False,
    spool: bool = False,
):
    """Apply ``items`` (new annotations), ``delete`` (ids from ``list_annotations``) and ``edits``
    ({id: {"contents": text}}); returns ``(result, report)``."""
    new_items = parse_json(items, [], MAX_ITEMS)
    doomed = parse_json(delete, [], MAX_ITEMS * 10)
    changes = parse_json(edits, {}, MAX_ITEMS)
    if not (isinstance(new_items, list) and isinstance(doomed, list)
            and isinstance(changes, dict)):
        raise PdfToolError(INVALID_ITEMS)
    if not new_items and not doomed and not changes and not flatten:
        raise PdfToolError(NOTHING_TO_DO)
    author = _string(author, 200).strip()
    with engine.open_pdf(source) as pdf:
        signed = count_signatures(pdf)
        if signed and not allow_breaking_signatures:
            raise PdfToolError(SIGNED)
        ctx = Context(pdf, author, pdf_date())
        edited = edit_annotations(ctx, changes) if changes else 0
        removed = delete_annotations(pdf, doomed) if doomed else 0
        added_ids: set[tuple[int, int]] = set()
        for item in new_items:
            page_number, built = build_item(ctx, item)
            added_ids.update(attach(ctx, page_number, built))
        flattened = _flatten(pdf, added_ids, flatten_all) if flatten else 0
        result = engine.save_pdf(pdf, spool=spool)
    return result, {
        "added": len(new_items), "deleted": removed, "edited": edited,
        "flattened": flattened, "signatures": signed,
    }
