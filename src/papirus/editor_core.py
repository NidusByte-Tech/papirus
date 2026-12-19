"""Shared building blocks of the page editor tools (Annotate, Create form, and later content
editing): page frames, validation of displayed-point geometry, appearance-stream plumbing and the
page image used by the editor surface.

Every coordinate the editor sends is a *displayed point*: origin at the top left of the visible
page (CropBox after /Rotate), y pointing down, the system of Crop, Redact, Sign and Forms. The
helpers here turn them into user space (and back) and build /AP form XObjects so that content drawn
upright in the displayed frame stays upright on rotated pages (``/Matrix``).
"""

from __future__ import annotations

import io
import math
import re
from datetime import UTC, datetime

import pikepdf

from . import preview
from .crop_service import display_size, page_rotation, visible_box
from .errors import PdfToolError
from .forms_appearance import WidgetLook, render
from .redact_engine import display_rect_to_user, display_to_user, user_rect_to_display
from .spool import Source

Rect = tuple[float, float, float, float]

MIN_BOX = 2.0  # smallest side of any box, in points
MAX_IMAGE_WIDTH = 2400
MIN_IMAGE_WIDTH = 160
INVALID_ITEMS = "Geçersiz düzenleme verisi."
PAGE_MISSING = "{page}. sayfa bulunamadı."


def frame_of(
    pdf: pikepdf.Pdf, page_number: int
) -> tuple[pikepdf.Page, Rect, int, tuple[float, float]]:
    """``(page, visible box, rotation, displayed (width, height))`` of a 1-based page."""
    if not isinstance(page_number, int) or page_number < 1 or page_number > len(pdf.pages):
        raise PdfToolError(PAGE_MISSING.format(page=page_number))
    page = pdf.pages[page_number - 1]
    box, rotation = visible_box(page), page_rotation(page)
    return page, box, rotation, display_size(box, rotation)


def number(value, default: float | None = None, low: float = -1e7, high: float = 1e7) -> float:
    """A finite number within limits (booleans and strings are refused)."""
    if value is None and default is not None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PdfToolError(INVALID_ITEMS)
    if not math.isfinite(value) or not low <= value <= high:
        raise PdfToolError(INVALID_ITEMS)
    return float(value)


def clean_rect(value, size: tuple[float, float], minimum: float = MIN_BOX) -> Rect:
    """A displayed rectangle ``[x0, y0, x1, y1]``, ordered, at least ``minimum`` wide and tall and
    moved inside the displayed page."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise PdfToolError(INVALID_ITEMS)
    x0, y0, x1, y1 = (number(entry) for entry in value)
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    width, height = size
    x1 = max(x1, x0 + minimum)
    y1 = max(y1, y0 + minimum)
    if x1 - x0 > width or y1 - y0 > height:  # larger than the page: keep it, but on the page
        x0, x1 = max(0.0, x0), min(width, x1)
        y0, y1 = max(0.0, y0), min(height, y1)
        return x0, y0, max(x1, x0 + minimum), max(y1, y0 + minimum)
    shift_x = min(0.0, width - x1) if x1 > width else max(0.0, -x0)
    shift_y = min(0.0, height - y1) if y1 > height else max(0.0, -y0)
    return x0 + shift_x, y0 + shift_y, x1 + shift_x, y1 + shift_y


def clean_point(value, size: tuple[float, float]) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise PdfToolError(INVALID_ITEMS)
    x, y = number(value[0]), number(value[1])
    return min(max(x, 0.0), size[0]), min(max(y, 0.0), size[1])


def to_user_rect(box: Rect, rotation: int, rect: Rect) -> Rect:
    return display_rect_to_user(box, rotation, rect)


def to_user_point(box: Rect, rotation: int, point: tuple[float, float]) -> tuple[float, float]:
    return display_to_user(box, rotation, point[0], point[1])


def to_display_rect(box: Rect, rotation: int, rect) -> list[float]:
    x0, y0, x1, y1 = user_rect_to_display(box, rotation, tuple(float(v) for v in rect))
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]


def rotation_matrix(rotation: int, width: float, height: float) -> list[float] | None:
    """/Matrix that turns an appearance drawn upright in the displayed frame (``width`` x
    ``height``) into the page's user space, so it displays upright on a page with /Rotate."""
    if rotation == 90:
        return [0, 1, -1, 0, width, 0]
    if rotation == 180:
        return [-1, 0, 0, -1, width, height]
    if rotation == 270:
        return [0, -1, 1, 0, 0, height]
    return None


def form_xobject(
    pdf: pikepdf.Pdf, content: str | bytes, width: float, height: float, rotation: int = 0,
    resources: pikepdf.Dictionary | None = None,
) -> pikepdf.Stream:
    """A Form XObject drawing ``content`` in a ``width`` x ``height`` box (y up, origin bottom
    left), turned for the page's /Rotate."""
    data = content.encode("latin-1") if isinstance(content, str) else content
    stream = pikepdf.Stream(pdf, data)
    stream["/Type"] = pikepdf.Name.XObject
    stream["/Subtype"] = pikepdf.Name.Form
    stream["/BBox"] = pikepdf.Array([0, 0, round(width, 3), round(height, 3)])
    matrix = rotation_matrix(rotation, width, height)
    if matrix is not None:
        stream["/Matrix"] = pikepdf.Array(matrix)
    if resources is not None:
        stream["/Resources"] = resources
    return stream


def text_forms(
    pdf: pikepdf.Pdf, looks: list[WidgetLook], rotations: list[int] | None = None
) -> list[pikepdf.Stream]:
    """Form XObjects of text boxes drawn by ReportLab (Unicode font embedded when needed)."""
    if not looks:
        return []
    data = render(looks)
    out: list[pikepdf.Stream] = []
    with pikepdf.open(io.BytesIO(data)) as source:
        for index, look in enumerate(looks):
            form = pdf.copy_foreign(pikepdf.Page(source.pages[index]).as_form_xobject())
            turn = rotations[index] if rotations else 0
            matrix = rotation_matrix(turn, look.width, look.height)
            if matrix is not None:
                form["/Matrix"] = pikepdf.Array(matrix)
            out.append(form)
    return out


_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def color(value, default: tuple[float, float, float] | None = None):
    """``#rrggbb`` -> (r, g, b) in 0..1; ``None``/"" -> ``default`` (e.g. no fill)."""
    if value in (None, "", "none", "transparent"):
        return default
    if isinstance(value, str) and (match := _HEX.match(value.strip())):
        raw = match.group(1)
        return tuple(int(raw[i:i + 2], 16) / 255 for i in (0, 2, 4))
    raise PdfToolError(INVALID_ITEMS)


def pdf_date(moment: datetime | None = None) -> str:
    moment = moment or datetime.now(UTC)
    return moment.strftime("D:%Y%m%d%H%M%S") + "Z"


def rg(values: tuple[float, float, float], stroke: bool = False) -> str:
    return " ".join(f"{v:.4f}" for v in values) + (" RG" if stroke else " rg")


def page_image(source: Source, page_number: int, width: int) -> bytes:
    """A page as JPEG ``width`` px wide for the editor (annotations drawn)."""
    width = max(MIN_IMAGE_WIDTH, min(MAX_IMAGE_WIDTH, int(width)))
    with preview.PDFIUM_LOCK:
        try:
            pdf = preview.pdfium.PdfDocument(source if isinstance(source, bytes) else str(source))
        except Exception as exc:
            raise PdfToolError("Önizleme için PDF okunamadı.") from exc
        try:
            if page_number < 1 or page_number > len(pdf):
                raise PdfToolError(PAGE_MISSING.format(page=page_number))
            page = pdf[page_number - 1]
            try:
                page_width, _height = page.get_size()
                bitmap = page.render(scale=width / max(page_width, 1.0), draw_annots=True)
                try:
                    image = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            pdf.close()
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=85)
    return output.getvalue()
