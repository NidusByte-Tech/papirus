"""Crop pages: trim margins by hand or auto-detect the content, per page.

Cropping sets the page's /CropBox (the area viewers show and printers use); with
``permanent`` the /MediaBox follows it. The content outside the box is *not* removed from the
file, so this is a layout tool and not a redaction tool.

Rotation: the user thinks in what is *displayed* (top/right/bottom/left of the page as seen),
while the boxes live in the page's unrotated coordinate system. ``/Rotate`` turns the page
clockwise when displayed, so a displayed side maps to another box edge (``_ROTATION_EDGES``).
The starting point is always the visible box: /CropBox (or /MediaBox when absent) clipped to
/MediaBox.
"""

from __future__ import annotations

import math

import pikepdf

from . import engine
from . import spool as spool_module
from .errors import PdfToolError
from .ranges import parse_page_range
from .spool import Source

MM = 72.0 / 25.4  # points per millimetre
MIN_SIZE_MM = 10.0
MIN_SIZE = MIN_SIZE_MM * MM
MAX_MARGIN_MM = 200.0
SIDES = ("top", "right", "bottom", "left")
PREVIEW_DPI = 50
PARALLEL_MIN_PAGES = 8

# displayed side -> edge of the unrotated box that ends up on that side
_ROTATION_EDGES = {
    0: {"top": "y1", "right": "x1", "bottom": "y0", "left": "x0"},
    90: {"top": "x0", "right": "y1", "bottom": "x1", "left": "y0"},
    180: {"top": "y0", "right": "x0", "bottom": "y1", "left": "x1"},
    270: {"top": "x1", "right": "y0", "bottom": "x0", "left": "y1"},
}
_EDGE_INDEX = {"x0": 0, "y0": 1, "x1": 2, "y1": 3}


def _inherited(page: pikepdf.Page, key: str):
    """A page attribute that may be inherited from the /Pages tree."""
    node = page.obj
    for _ in range(64):
        if key in node:
            return node[key]
        parent = node.get("/Parent")
        if parent is None:
            return None
        node = parent
    return None


def page_rotation(page: pikepdf.Page) -> int:
    try:
        value = float(_inherited(page, "/Rotate") or 0)
    except (TypeError, ValueError, pikepdf.PdfError):
        return 0
    return int(round(value / 90.0)) % 4 * 90


def _rectangle(value) -> tuple[float, float, float, float] | None:
    try:
        x0, y0, x1, y1 = (float(item) for item in value)
    except (TypeError, ValueError, pikepdf.PdfError):
        return None
    if not all(math.isfinite(number) for number in (x0, y0, x1, y1)):
        return None
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def visible_box(page: pikepdf.Page) -> tuple[float, float, float, float]:
    """CropBox clipped to MediaBox, in the page's unrotated coordinates."""
    media = _rectangle(_inherited(page, "/MediaBox") or []) or (0.0, 0.0, 612.0, 792.0)
    crop = _rectangle(_inherited(page, "/CropBox") or [])
    if crop is None:
        return media
    x0, y0 = max(media[0], crop[0]), max(media[1], crop[1])
    x1, y1 = min(media[2], crop[2]), min(media[3], crop[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else media


def display_size(box: tuple[float, float, float, float], rotation: int) -> tuple[float, float]:
    """Width and height of ``box`` as displayed (swapped for pages rotated by 90/270)."""
    width, height = box[2] - box[0], box[3] - box[1]
    return (height, width) if rotation in (90, 270) else (width, height)


def apply_margins(
    box: tuple[float, float, float, float], rotation: int, margins: dict[str, float]
) -> tuple[float, float, float, float]:
    """Shrink ``box`` by displayed-side margins (points); ``rotation`` is the page's /Rotate."""
    edges = list(box)
    for side, edge in _ROTATION_EDGES[rotation].items():
        index = _EDGE_INDEX[edge]
        edges[index] += margins[side] if edge in ("x0", "y0") else -margins[side]
    return tuple(edges)  # type: ignore[return-value]


def _too_small(number: int) -> PdfToolError:
    return PdfToolError(
        f"{number}. sayfa bu kırpmayla {MIN_SIZE_MM:g} × {MIN_SIZE_MM:g} mm'den küçük kalır."
    )


def _check_number(value: float, maximum: float, message: str) -> float:
    if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= maximum:
        raise PdfToolError(message)
    return float(value)


def _clean_margins(margins_mm: dict[str, float] | None) -> dict[str, float]:
    values = margins_mm or {}
    return {
        side: _check_number(values.get(side, 0.0), MAX_MARGIN_MM, "Geçersiz kenar boşluğu.") * MM
        for side in SIDES
    }


def _crop_geometry(
    page: pikepdf.Page,
    margins: dict[str, float],
    number: int,
) -> tuple[float, float, float, float]:
    box = apply_margins(visible_box(page), page_rotation(page), margins)
    if box[2] - box[0] < MIN_SIZE or box[3] - box[1] < MIN_SIZE:
        raise _too_small(number)
    return box


# ───────────── Content detection (auto-trim) ─────────────

def detect_fractions(
    indexes: list[int], source: Source, dpi: int = PREVIEW_DPI
) -> list[tuple[int, tuple[float, float, float, float] | None]]:
    """Content bounding boxes of pages (0-based), as fractions of the displayed page
    (left, top, right, bottom); ``None`` for a blank page. Runs PDFium in this process."""
    from . import parallel_tasks

    return parallel_tasks.detect_content_boxes(
        indexes, source if spool_module.is_memory(source) else str(source), dpi
    )


def _detect_all(document: Source, indexes: list[int]):
    from contextlib import ExitStack

    from . import parallel_tasks, workers
    from .preview import PDFIUM_LOCK

    parallel = len(indexes) >= PARALLEL_MIN_PAGES and workers.should_parallelize(len(indexes))
    chunks = workers.split_chunks(indexes, workers.worker_count() if parallel else 1)
    with ExitStack() as stack:
        if parallel:
            path = str(stack.enter_context(spool_module.as_path(document)))
        else:
            path = document if spool_module.is_memory(document) else str(document)
        batches = workers.run_chunks(
            parallel_tasks.detect_content_boxes, chunks, path, PREVIEW_DPI,
            parallel=parallel, serial_lock=PDFIUM_LOCK,
        )
    return {index: fractions for batch in batches for index, fractions in batch}


def _auto_margins(
    page: pikepdf.Page, fractions: tuple[float, float, float, float], padding: float
) -> dict[str, float]:
    width, height = display_size(visible_box(page), page_rotation(page))
    left, top, right, bottom = fractions
    return {
        "left": max(0.0, left * width - padding),
        "top": max(0.0, top * height - padding),
        "right": max(0.0, (1.0 - right) * width - padding),
        "bottom": max(0.0, (1.0 - bottom) * height - padding),
    }


# ───────────── Public API ─────────────

def page_geometry(document: Source, page_number: int) -> dict[str, float | int]:
    """Displayed size (points) and rotation of the visible area of a page (1-based)."""
    with engine.open_pdf(document) as pdf:
        if page_number < 1 or page_number > len(pdf.pages):
            raise PdfToolError(f"{page_number}. sayfa bulunamadı.")
        page = pdf.pages[page_number - 1]
        rotation = page_rotation(page)
        width, height = display_size(visible_box(page), rotation)
    return {"width": round(width, 2), "height": round(height, 2), "rotate": rotation}


def detect_page_margins(document: Source, page_number: int, padding_mm: float = 5.0) -> dict:
    """Preview for auto-trim: the margins (points, displayed sides) that would be cut from one
    page, or ``margins: None`` if the page looks blank."""
    from .preview import PDFIUM_LOCK

    padding = _check_number(padding_mm, MAX_MARGIN_MM, "Geçersiz kenar boşluğu.") * MM
    geometry = page_geometry(document, page_number)
    with PDFIUM_LOCK:
        found = dict(detect_fractions([page_number - 1], document))
    fractions = found.get(page_number - 1)
    margins = None
    if fractions is not None:
        left, top, right, bottom = fractions
        width, height = geometry["width"], geometry["height"]
        margins = {
            "left": round(max(0.0, left * width - padding), 2),
            "top": round(max(0.0, top * height - padding), 2),
            "right": round(max(0.0, (1.0 - right) * width - padding), 2),
            "bottom": round(max(0.0, (1.0 - bottom) * height - padding), 2),
        }
    return {**geometry, "margins": margins}


def crop_pdf(
    document: Source,
    mode: str = "margins",
    margins_mm: dict[str, float] | None = None,
    padding_mm: float = 5.0,
    pages: str = "all",
    permanent: bool = False,
    *,
    spool: bool = False,
):
    """Crop the chosen pages. Returns ``(result, report)`` with ``pages`` (selected),
    ``cropped`` and ``skipped`` (blank pages that auto-trim left alone)."""
    if mode not in {"margins", "auto"}:
        raise PdfToolError("Geçersiz kırpma modu seçildi.")
    margins = _clean_margins(margins_mm) if mode == "margins" else {}
    padding = _check_number(padding_mm, MAX_MARGIN_MM, "Geçersiz kenar boşluğu.") * MM
    if mode == "margins" and not any(margins.values()):
        raise PdfToolError("Kırpmak için en az bir kenar boşluğu girin.")

    with engine.open_pdf(document) as pdf:
        indexes = list(dict.fromkeys(parse_page_range(pages or "all", len(pdf.pages))))
        detected = _detect_all(document, indexes) if mode == "auto" else {}
        cropped = skipped = 0
        try:
            for index in indexes:
                page = pdf.pages[index]
                if mode == "auto":
                    fractions = detected.get(index)
                    if fractions is None:
                        skipped += 1
                        continue
                    page_margins = _auto_margins(page, fractions, padding)
                else:
                    page_margins = margins
                box = _crop_geometry(page, page_margins, index + 1)
                _set_boxes(page, box, permanent)
                cropped += 1
        except (pikepdf.PdfError, RuntimeError) as exc:
            raise PdfToolError(engine.INVALID_MESSAGE) from exc
        if not cropped:
            raise PdfToolError("Kırpılacak içerik bulunamadı; seçili sayfalar boş görünüyor.")
        result = engine.save_pdf(pdf, spool=spool)
    return result, {"pages": len(indexes), "cropped": cropped, "skipped": skipped}


def _set_boxes(page: pikepdf.Page, box: tuple[float, float, float, float], permanent: bool) -> None:
    values = [round(value, 3) for value in box]
    page.obj["/CropBox"] = pikepdf.Array(values)
    if permanent:
        page.obj["/MediaBox"] = pikepdf.Array(values)
    # Trim/bleed/art boxes must lie inside the crop box.
    for key in ("/TrimBox", "/BleedBox", "/ArtBox"):
        current = _rectangle(page.obj.get(key) or [])
        if current is None:
            continue
        clamped = [
            max(current[0], values[0]), max(current[1], values[1]),
            min(current[2], values[2]), min(current[3], values[3]),
        ]
        if clamped[2] > clamped[0] and clamped[3] > clamped[1]:
            page.obj[key] = pikepdf.Array(clamped)
        else:
            del page.obj[key]
