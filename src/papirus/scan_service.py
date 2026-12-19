"""Clean up scans: remove blank pages, straighten, auto-rotate and enhance - page by page.

Four independent steps (see ``ScanOptions``):

1. **Blank pages**: low-resolution render, ink pixels counted outside a margin band and without
   isolated specks. Pages with text (other than whitespace) or annotations are never blank.
2. **Orientation**: text layers tell their own direction; image-only pages go through Tesseract
   OSD. Applied as a lossless /Rotate (or baked into the new image when the page is re-rendered).
3. **Deskew**: image-only pages only; the page is re-rendered, rotated by the measured tilt.
4. **Enhance**: image-only pages only; whitening, auto-levels, despeckle, Color/Gray/B&W.

Pages with text or drawings are never rasterised: they only take part in blank removal and the
lossless rotation. Per-page image work runs in the worker pool for >= 8 pages; the document is
read page by page from its file (QPDF/PDFium/pdfplumber all read lazily), so large scans never
sit in memory at once - only the encoded result images are collected before saving.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass

import pikepdf

from . import engine, scan_engine, scan_tasks, workers
from . import spool as spool_module
from .crop_service import page_rotation
from .errors import PdfToolError
from .ocr import find_tesseract
from .preview import PDFIUM_LOCK
from .ranges import parse_page_range
from .spool import Source

PARALLEL_MIN_PAGES = 8
MIN_TILT = 0.2  # smaller skew angles are left alone
DEFAULT_ORIENT_CONFIDENCE = 5.0
DPI_CHOICES = (150, 200, 300)
SENSITIVITIES = tuple(scan_engine.BLANK_SENSITIVITY)
REPORT_LIST_LIMIT = 200  # entries per list in the report (the header must stay small)

NOTHING_SELECTED = "Taramayı iyileştirmek için en az bir işlem seçin."
INVALID_SENSITIVITY = "Geçersiz boş sayfa hassasiyeti seçildi."
INVALID_MODE = "Geçersiz çıktı modu seçildi."
INVALID_DPI = "Geçersiz çözünürlük."
ALL_BLANK = "Tüm sayfalar boş görünüyor; en az bir sayfa kalmalı."
INVALID_CONFIDENCE = "Geçersiz yön güveni."


@dataclass(frozen=True)
class ScanOptions:
    remove_blank: bool = False
    sensitivity: str = "medium"
    report_only: bool = False  # find blank pages but keep them
    auto_rotate: bool = False
    deskew: bool = False
    enhance: bool = False
    mode: str = "gray"  # color | gray | bw
    dpi: int | None = 200  # None: the images' own resolution
    orient_confidence: float = DEFAULT_ORIENT_CONFIDENCE
    despeckle: bool = True
    sharpen: bool = False
    keep_pages: str = ""  # blank candidates the user wants to keep (page range text)

    def validate(self) -> ScanOptions:
        if self.sensitivity not in scan_engine.BLANK_SENSITIVITY:
            raise PdfToolError(INVALID_SENSITIVITY)
        if self.mode not in scan_engine.MODES:
            raise PdfToolError(INVALID_MODE)
        if self.dpi is not None and self.dpi not in DPI_CHOICES:
            raise PdfToolError(INVALID_DPI)
        if not 0 <= self.orient_confidence <= 100:
            raise PdfToolError(INVALID_CONFIDENCE)
        return self


def parse_dpi(value: object) -> int | None:
    """``150``/``200``/``300`` or ``original`` (None)."""
    text = str(value if value is not None else "200").strip().lower()
    if text in {"original", "orijinal", "0", ""}:
        return None
    if not text.isdigit() or int(text) not in DPI_CHOICES:
        raise PdfToolError(INVALID_DPI)
    return int(text)


# ───────────── Running page tasks ─────────────

def _run(task, items: list, source: Source, options: dict) -> list:
    """Run ``task`` over ``items`` in chunks (worker pool for many pages, else inline)."""
    parallel = len(items) >= PARALLEL_MIN_PAGES and workers.should_parallelize(len(items))
    chunks = workers.split_chunks(items, workers.worker_count() if parallel else 1)
    with ExitStack() as stack:
        if parallel:
            path = str(stack.enter_context(spool_module.as_path(source)))
        else:
            path = source if spool_module.is_memory(source) else str(source)
        batches = workers.run_chunks(
            task, chunks, path, options, parallel=parallel, serial_lock=PDFIUM_LOCK
        )
    return [entry for batch in batches for entry in batch]


def _protected_pages(pdf: pikepdf.Pdf) -> set[int]:
    """Pages with annotations: they stay as they are (and are never blank)."""
    found = set()
    for index, page in enumerate(pdf.pages):
        try:
            annots = page.obj.get("/Annots")
            if annots is not None and len(annots):
                found.add(index)
        except (pikepdf.PdfError, TypeError, ValueError):
            found.add(index)
    return found


def _detect(pdf: pikepdf.Pdf, source: Source, options: ScanOptions, scratch: str) -> list[dict]:
    protected = _protected_pages(pdf)
    count = len(pdf.pages)
    tesseract = find_tesseract() is not None
    task_options = {
        "blank": options.remove_blank,
        "blank_threshold": scan_engine.BLANK_SENSITIVITY[options.sensitivity],
        "orient": options.auto_rotate,
        "orient_min": options.orient_confidence,
        "osd": tesseract,
        "deskew": options.deskew,
        "scratch": scratch,
        "protected": sorted(protected),
    }
    raw = _run(scan_tasks.analyze_pages, list(range(count)), source, task_options)
    raw.sort(key=lambda entry: entry["index"])
    for entry in raw:
        entry["annotations"] = entry["index"] in protected
    return raw


def _page_decisions(raw: list[dict], options: ScanOptions, keep: set[int]) -> list[dict]:
    """Turn detections into what will happen to each page."""
    threshold = scan_engine.BLANK_SENSITIVITY[options.sensitivity]
    decisions = []
    for entry in raw:
        index = entry["index"]
        usable = entry["error"] is None and not entry["annotations"]
        blank = bool(
            options.remove_blank and usable and entry["ink"] is not None
            and entry["ink"] < threshold and not entry["text_chars"]
        )
        removed = blank and not options.report_only and index not in keep
        rotation = (
            scan_tasks.orientation_to_apply(entry["orientation"], options.orient_confidence)
            if options.auto_rotate and usable and not blank else 0
        )
        tilt = entry["skew"] if options.deskew and usable and not blank else None
        tilt = tilt if tilt is not None and abs(tilt) >= MIN_TILT else 0.0
        raster = (
            usable and entry["kind"] == "scan" and not removed
            and (options.enhance or tilt != 0.0)
        )
        decisions.append({
            "blank": blank, "removed": removed, "rotation": rotation, "tilt": tilt,
            "raster": raster,
        })
    return decisions


# ───────────── Analysis (preview) ─────────────

def analyze_scan(document: Source, options: ScanOptions) -> dict:
    """Detections per page, for the preview: blank (with its ink ratio), orientation and skew."""
    options.validate()
    with engine.open_pdf(document) as pdf, spool_module.workdir() as scratch:
        raw = _detect(pdf, document, options, str(scratch))
    decisions = _page_decisions(raw, options, set())
    pages = []
    for entry, decision in zip(raw, decisions, strict=True):
        orientation = entry["orientation"]
        pages.append({
            "page": entry["index"] + 1,
            "kind": entry["kind"],
            "text": entry["text_chars"] > 0,
            "annotations": entry["annotations"],
            "blank": decision["blank"],
            "ink_percent": None if entry["ink"] is None else round(entry["ink"] * 100, 4),
            "orientation": None if orientation is None else {
                "angle": orientation["angle"],
                "confidence": round(orientation["confidence"], 2),
                "source": orientation["source"],
                "apply": decision["rotation"] != 0,
            },
            "skew": entry["skew"],
            "deskew": decision["tilt"] != 0.0,
            "error": entry["error"],
        })
    return {
        "pages": pages,
        "tesseract": find_tesseract() is not None,
        "blank": [page["page"] for page in pages if page["blank"]],
    }


# ───────────── Rebuilding pages ─────────────

def _image_object(pdf: pikepdf.Pdf, encoded: scan_engine.Encoded) -> pikepdf.Object:
    Name = pikepdf.Name
    if encoded.pdf_filter == "FlateDecode":
        image = pikepdf.Stream(pdf, b"")
        image.write(encoded.data, filter=Name.FlateDecode)  # already deflated: keep as is
    else:
        image = pikepdf.Stream(pdf, encoded.data)
        image.Filter = Name(f"/{encoded.pdf_filter}")
        if encoded.parms:
            image.DecodeParms = pikepdf.Dictionary(
                {f"/{key}": value for key, value in encoded.parms.items()}
            )
    image.Type = Name.XObject
    image.Subtype = Name.Image
    image.Width = encoded.width
    image.Height = encoded.height
    image.ColorSpace = Name(f"/{encoded.color_space}")
    image.BitsPerComponent = encoded.bits
    return image


def _replace_page(
    pdf: pikepdf.Pdf, page: pikepdf.Page, encoded: scan_engine.Encoded, width: float, height: float
) -> None:
    """Make ``page`` show ``encoded`` as its only content, upright, without crop or rotation."""
    image = _image_object(pdf, encoded)
    for key in ("/CropBox", "/TrimBox", "/BleedBox", "/ArtBox", "/Annots", "/Thumb"):
        if key in page.obj:
            del page.obj[key]
    page.obj["/MediaBox"] = pikepdf.Array([0, 0, round(width, 3), round(height, 3)])
    page.obj["/Rotate"] = 0
    page.obj["/Resources"] = pikepdf.Dictionary(
        XObject=pikepdf.Dictionary(Im0=image)
    )
    content = f"q {width:.3f} 0 0 {height:.3f} 0 0 cm /Im0 Do Q".encode("ascii")
    page.obj["/Contents"] = pdf.make_stream(content)


# ───────────── Public API ─────────────

def clean_scan(document: Source, options: ScanOptions, *, spool: bool = False):
    """Run the selected steps. Returns ``(result, report)``; see ``_report`` for the keys."""
    options.validate()
    if not (options.remove_blank or options.auto_rotate or options.deskew or options.enhance):
        raise PdfToolError(NOTHING_SELECTED)
    with engine.open_pdf(document) as pdf, spool_module.workdir() as scratch:
        count = len(pdf.pages)
        keep = set(parse_page_range(options.keep_pages, count)) if options.keep_pages else set()
        raw = _detect(pdf, document, options, str(scratch))
        decisions = _page_decisions(raw, options, keep)
        removed = [i for i, d in enumerate(decisions) if d["removed"]]
        if len(removed) == count:
            raise PdfToolError(ALL_BLANK)

        # Re-render the image-only pages that need it.
        jobs = [
            (i, d["rotation"], d["tilt"], raw[i]["native_dpi"])
            for i, d in enumerate(decisions) if d["raster"]
        ]
        rendered = {}
        failed: list[int] = []
        if jobs:
            process_options = {
                "enhance": options.enhance, "mode": options.mode, "dpi": options.dpi,
                "despeckle": options.despeckle, "sharpen": options.sharpen,
                "min_tilt": MIN_TILT,
            }
            for entry in _run(scan_tasks.process_pages, jobs, document, process_options):
                if entry[6] is None:
                    rendered[entry[0]] = entry
                else:
                    failed.append(entry[0])

        rotated: list[tuple[int, int, str]] = []
        deskewed: list[tuple[int, float]] = []
        try:
            for index, decision in enumerate(decisions):
                page = pdf.pages[index]
                if decision["removed"]:
                    continue
                if index in rendered:
                    _, encoded, width, height, _dpi, applied, _error = rendered[index]
                    _replace_page(pdf, page, encoded, width, height)
                    if applied:
                        deskewed.append((index + 1, applied))
                elif decision["rotation"]:
                    page.obj["/Rotate"] = (page_rotation(page) + decision["rotation"]) % 360
                if decision["rotation"]:
                    source_kind = raw[index]["orientation"]["source"]
                    rotated.append((index + 1, decision["rotation"], source_kind))
            for index in reversed(removed):
                del pdf.pages[index]
        except (pikepdf.PdfError, RuntimeError) as exc:
            raise PdfToolError(engine.INVALID_MESSAGE) from exc
        result = engine.save_pdf(pdf, spool=spool)

    return result, _report(
        count, raw, decisions, options, removed, rotated, deskewed, len(rendered), failed
    )


def _report(
    count: int, raw: list[dict], decisions: list[dict], options: ScanOptions,
    removed: list[int], rotated: list, deskewed: list, enhanced: int, failed: list[int],
) -> dict:
    blank = [i + 1 for i, d in enumerate(decisions) if d["blank"]]
    cap = REPORT_LIST_LIMIT
    return {
        "pages": count,
        "blank": blank[:cap],
        "blank_count": len(blank),
        "removed": [i + 1 for i in removed][:cap],
        "removed_count": len(removed),
        "report_only": options.report_only,
        "rotated": [list(entry) for entry in rotated[:cap]],
        "rotated_count": len(rotated),
        "deskewed": [list(entry) for entry in deskewed[:cap]],
        "deskewed_count": len(deskewed),
        "enhanced": enhanced if options.enhance else 0,
        "rasterized": enhanced,
        "mode": options.mode if options.enhance else None,
        "dpi": options.dpi if options.enhance else None,
        "tesseract": find_tesseract() is not None,
        "failed": [i + 1 for i in failed][:cap],
    }
