"""Visual signature: stamp a signature picture (with optional name and date) onto pages.

This is *not* a cryptographic signature: it only draws an image, anybody can copy or move it, and
nothing proves who placed it or whether the file changed afterwards. Digital signatures live in
``sign_digital.py``.

Placements are in *displayed* page coordinates, the system of
``/api/documents/{id}/pages/{n}/geometry`` and of Crop and Redact: points, origin at the top left
of the visible page (CropBox clipped to MediaBox, after /Rotate), y pointing down. A placement is
``{"page": 2, "x": 40, "y": 600, "w": 160, "h": 70}``; ``page`` may also be ``"all"``.

The picture, the caption lines and (optionally) a border are drawn once per size with ReportLab
into a small one-page PDF that is turned into a Form XObject and painted with a matrix that undoes
the page's /Rotate and CropBox origin, so the signature always appears upright where it was placed.
The image keeps its alpha channel as an /SMask.
"""

from __future__ import annotations

import io
import json
import math
from datetime import datetime

import pikepdf
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas

from . import engine, fonts, signature_image
from .crop_service import _inherited, page_rotation, visible_box
from .errors import PdfToolError
from .redact_engine import display_to_user
from .spool import Source

MAX_PLACEMENTS = 500
COORDINATE_LIMIT = 1_000_000.0
MIN_SIZE = 8.0  # points; a smaller box cannot show a readable signature
INVALID_PLACEMENT = "Geçersiz imza alanı."
NO_PLACEMENT = "İmzayı yerleştirmek için sayfada bir alan seçin."
TOO_MANY = "En fazla {n} imza alanı kullanılabilir."
NO_IMAGE = "İmza görseli eksik."
CAPTION_FONT_SIZE = 9.0
MIN_CAPTION_SIZE = 4.5

Rect = tuple[float, float, float, float]


# ───────────── Placements ─────────────

def _number(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise PdfToolError(INVALID_PLACEMENT) from exc
    if not math.isfinite(number) or abs(number) > COORDINATE_LIMIT:
        raise PdfToolError(INVALID_PLACEMENT)
    return number


def parse_placements(raw: str | list | None, page_count: int) -> list[tuple[int, Rect]]:
    """``[(page_index, (x0, y0, x1, y1))]`` in displayed points, from the JSON the UI sends."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError as exc:
            raise PdfToolError(INVALID_PLACEMENT) from exc
    if not isinstance(raw, list):
        raise PdfToolError(INVALID_PLACEMENT)
    if not raw:
        raise PdfToolError(NO_PLACEMENT)
    if len(raw) > MAX_PLACEMENTS:
        raise PdfToolError(TOO_MANY.format(n=MAX_PLACEMENTS))
    result: list[tuple[int, Rect]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise PdfToolError(INVALID_PLACEMENT)
        x, y = _number(item.get("x")), _number(item.get("y"))
        width, height = _number(item.get("w")), _number(item.get("h"))
        if width < MIN_SIZE or height < MIN_SIZE:
            raise PdfToolError(INVALID_PLACEMENT)
        page = item.get("page")
        if page in ("all", "tümü", 0):
            indexes = range(page_count)
        else:
            try:
                number = int(page)
            except (TypeError, ValueError) as exc:
                raise PdfToolError(INVALID_PLACEMENT) from exc
            if number < 1 or number > page_count:
                raise PdfToolError(
                    f"{number}. sayfa yok. Bu dosyada toplam {page_count} sayfa var."
                )
            indexes = range(number - 1, number)
        for index in indexes:
            result.append((index, (x, y, x + width, y + height)))
            if len(result) > MAX_PLACEMENTS * 4:
                raise PdfToolError(TOO_MANY.format(n=MAX_PLACEMENTS))
    return result


def fit_to_page(rect: Rect, page_width: float, page_height: float) -> Rect:
    """Clamp a displayed rectangle into the page; a box that ends up (nearly) empty is an error."""
    x0, y0 = max(rect[0], 0.0), max(rect[1], 0.0)
    x1, y1 = min(rect[2], page_width), min(rect[3], page_height)
    if x1 - x0 < MIN_SIZE or y1 - y0 < MIN_SIZE:
        raise PdfToolError(INVALID_PLACEMENT)
    return x0, y0, x1, y1


def displayed_to_user_rect(page: pikepdf.Page, rect: Rect) -> tuple[Rect, int, Rect]:
    """``(user rectangle, rotation, visible box)`` for a displayed rectangle of ``page``."""
    box, rotation = visible_box(page), page_rotation(page)
    first = display_to_user(box, rotation, rect[0], rect[1])
    second = display_to_user(box, rotation, rect[2], rect[3])
    user = (min(first[0], second[0]), min(first[1], second[1]),
            max(first[0], second[0]), max(first[1], second[1]))
    return user, rotation, box


def displayed_page_size(page: pikepdf.Page) -> tuple[float, float]:
    box, rotation = visible_box(page), page_rotation(page)
    width, height = box[2] - box[0], box[3] - box[1]
    return (height, width) if rotation in (90, 270) else (width, height)


# ───────────── Matrices ─────────────

def placement_matrix(box: Rect, rotation: int, rect: Rect) -> tuple[float, ...]:
    """Matrix taking an upright form (origin bottom left, ``w`` x ``h`` of ``rect``) to user space
    so that it fills the displayed rectangle ``rect`` of a page with the given visible box."""
    _x0, _y0, _x1, y1 = rect
    origin = display_to_user(box, rotation, rect[0], y1)  # bottom-left corner as displayed
    along_x = display_to_user(box, rotation, rect[0] + 1.0, y1)
    along_y = display_to_user(box, rotation, rect[0], y1 - 1.0)
    return (
        along_x[0] - origin[0], along_x[1] - origin[1],
        along_y[0] - origin[0], along_y[1] - origin[1],
        origin[0], origin[1],
    )


def annotation_matrix(rotation: int, user_width: float, user_height: float) -> tuple[float, ...]:
    """/Matrix of an annotation appearance that is drawn upright in displayed orientation
    (width/height swapped for 90/270) so that it stays upright on a page with /Rotate."""
    shown_height = user_width if rotation in (90, 270) else user_height
    frame = (0.0, 0.0, user_width, user_height)
    origin = display_to_user(frame, rotation, 0.0, shown_height)
    along_x = display_to_user(frame, rotation, 1.0, shown_height)
    along_y = display_to_user(frame, rotation, 0.0, shown_height - 1.0)
    return (
        along_x[0] - origin[0], along_x[1] - origin[1],
        along_y[0] - origin[0], along_y[1] - origin[1],
        origin[0], origin[1],
    )


# ───────────── The overlay (image + caption lines) ─────────────

def _font() -> str:
    return fonts.unicode_font()


def _fit_font_size(lines: list[str], font: str, width: float, size: float) -> float:
    widest = max((pdfmetrics.stringWidth(line, font, size) for line in lines), default=0.0)
    if widest > width > 0:
        size *= width / widest
    return max(size, MIN_CAPTION_SIZE)


def build_overlay(
    width: float,
    height: float,
    image_png: bytes | None,
    lines: list[str] | None = None,
    *,
    border: bool = False,
) -> bytes:
    """A one-page PDF of ``width`` x ``height`` points: the picture on top, the caption lines
    centred below it (or, without a picture, a text box)."""
    font = _font()
    captions = [fonts.drawable_text(line, font) for line in (lines or []) if line.strip()]
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(width, height), pageCompression=1)
    margin = 2.0 if border else 0.0
    inner_width = max(width - 2 * margin, 1.0)
    size = min(CAPTION_FONT_SIZE, max(MIN_CAPTION_SIZE, height * 0.16))
    if image_png is None and captions:
        size = min(CAPTION_FONT_SIZE + 1, max(MIN_CAPTION_SIZE, height / (len(captions) + 1) * 0.7))
    if captions:
        size = _fit_font_size(captions, font, inner_width - 2, size)
    leading = size * 1.25
    caption_height = leading * len(captions) + (1.5 if captions else 0.0)
    if border:
        sheet.setLineWidth(0.8)
        sheet.setStrokeColorRGB(0.2, 0.2, 0.25)
        sheet.rect(0.4, 0.4, width - 0.8, height - 0.8, fill=0, stroke=1)
    if image_png is not None:
        picture = signature_image.load_png(image_png)
        area_height = max(height - caption_height - 2 * margin, 1.0)
        scale = min(inner_width / picture.width, area_height / picture.height)
        draw_width, draw_height = picture.width * scale, picture.height * scale
        sheet.drawImage(
            ImageReader(picture), (width - draw_width) / 2,
            caption_height + margin + (area_height - draw_height) / 2,
            draw_width, draw_height, mask="auto",
        )
    if captions:
        sheet.setFont(font, size)
        sheet.setFillColorRGB(0.1, 0.1, 0.15)
        # the first line sits just below the picture; without one the block is centred
        top = (caption_height if image_png is not None else (height + caption_height) / 2) - margin
        if image_png is None:
            top = (height + leading * len(captions)) / 2
        for number, line in enumerate(captions):
            baseline = top - leading * (number + 1) + (leading - size) * 0.8
            sheet.drawCentredString(width / 2, baseline, line)
    sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def format_date(moment: datetime, language: str = "tr", *, with_time: bool = False) -> str:
    if language != "tr":
        return moment.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")
    return moment.strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")


# ───────────── Signatures that are already in a file ─────────────

def count_signatures(pdf: pikepdf.Pdf) -> int:
    """Number of signature fields that carry a signature value (filled, not just empty fields)."""
    try:
        fields = pdf.Root.get("/AcroForm", {}).get("/Fields", [])
    except (pikepdf.PdfError, AttributeError):
        return 0
    seen: set = set()
    count = 0
    stack = list(fields)[:5000]
    while stack and len(seen) < 20_000:
        node = stack.pop()
        try:
            marker = node.objgen
            if marker in seen:
                continue
            seen.add(marker)
            if node.get("/FT") == "/Sig" and node.get("/V") is not None:
                count += 1
            stack.extend(node.get("/Kids", []))
        except (pikepdf.PdfError, AttributeError, TypeError):
            continue
    return count


def field_names(pdf: pikepdf.Pdf) -> set[str]:
    names: set[str] = set()
    try:
        stack = list(pdf.Root.get("/AcroForm", {}).get("/Fields", []))
    except (pikepdf.PdfError, AttributeError):
        return names
    seen: set = set()
    while stack and len(seen) < 20_000:
        node = stack.pop()
        try:
            if node.objgen in seen:
                continue
            seen.add(node.objgen)
            if "/T" in node:
                names.add(str(node.T))
            stack.extend(node.get("/Kids", []))
        except (pikepdf.PdfError, AttributeError, TypeError):
            continue
    return names


# ───────────── Applying ─────────────

def _own_resources(pdf: pikepdf.Pdf, page: pikepdf.Page) -> pikepdf.Dictionary:
    """The page's own /Resources (copied from the page tree when it only inherits them)."""
    own = page.obj.get("/Resources")
    if own is None:
        inherited = _inherited(page, "/Resources")
        own = pdf.make_indirect(
            pikepdf.Dictionary(inherited) if inherited is not None else pikepdf.Dictionary()
        )
        page.obj["/Resources"] = own
    return own


def _overlay_form(pdf: pikepdf.Pdf, overlay: bytes) -> pikepdf.Object:
    with pikepdf.open(io.BytesIO(overlay)) as source:
        form = pikepdf.Page(source.pages[0]).as_form_xobject()
        return pdf.copy_foreign(form)


def apply_visual_signature(
    document: Source,
    image_png: bytes,
    placements: str | list,
    *,
    name: str = "",
    show_date: bool = False,
    language: str = "tr",
    spool: bool = False,
):
    """Stamp ``image_png`` at every placement; returns ``(result, report)``.

    ``name`` and ``show_date`` add caption lines under the picture. The file is written out in full
    (any signature the file already carries stops being valid; the report says how many there were).
    """
    if not image_png:
        raise PdfToolError(NO_IMAGE)
    signature_image.load_png(image_png)  # reject unreadable images before the PDF is touched
    caption = [" ".join(name.split())[:80]] if name.strip() else []
    if show_date:
        caption.append(format_date(datetime.now().astimezone(), language))
    with engine.open_pdf(document) as pdf:
        rects = parse_placements(placements, len(pdf.pages))
        existing = count_signatures(pdf)
        forms: dict[tuple[float, float], pikepdf.Object] = {}
        wrapped: set[int] = set()
        try:
            for index, rect in rects:
                page = pdf.pages[index]
                width, height = displayed_page_size(page)
                rect = fit_to_page(rect, width, height)
                size = (round(rect[2] - rect[0], 2), round(rect[3] - rect[1], 2))
                if size not in forms:
                    forms[size] = _overlay_form(pdf, build_overlay(*size, image_png, caption))
                box, rotation = visible_box(page), page_rotation(page)
                matrix = placement_matrix(box, rotation, rect)
                _own_resources(pdf, page)
                key = page.add_resource(forms[size], pikepdf.Name.XObject, prefix="PavSig")
                if index not in wrapped:  # the stamp must not inherit the page's graphics state
                    page.contents_add(pdf.make_stream(b"q\n"), prepend=True)
                    page.contents_add(pdf.make_stream(b"Q\n"), prepend=False)
                    wrapped.add(index)
                paint = "q {:.6f} {:.6f} {:.6f} {:.6f} {:.4f} {:.4f} cm {} Do Q\n".format(
                    *matrix, key
                )
                page.contents_add(pdf.make_stream(paint.encode()), prepend=False)
        except PdfToolError:
            raise
        except (pikepdf.PdfError, RuntimeError, ValueError) as exc:
            raise PdfToolError(engine.INVALID_MESSAGE) from exc
        result = engine.save_pdf(pdf, spool=spool)
    return result, {
        "pages": len({index for index, _rect in rects}),
        "placements": len(rects),
        "replaced_signatures": existing,
    }

