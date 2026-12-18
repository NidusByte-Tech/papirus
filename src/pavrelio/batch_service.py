"""Batch processing: apply one single-file tool to many files in a background job.

* ``OPERATIONS`` maps an operation id to an :class:`Operation` (allowed options, how to parse
  them, the service call, the output naming). Every call goes through the same service
  function as the single-file endpoint; adding an operation means adding one entry.
* A :class:`BatchManager` owns the jobs. One job runs at a time in a worker thread (the services
  parallelise internally where it helps, so no process pool is nested); up to ``MAX_QUEUED`` more
  wait. Inputs are spooled to disk on upload and deleted one by one as they are processed; every
  output is streamed straight into the job's ZIP (a spool file), so memory stays flat.
* Everything of a job (inputs, ZIP) is deleted on ``delete``, on shutdown and ``TTL_SECONDS``
  after the job finished.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from . import browser, engine, ghostscript, html_service, image_formats, office, spool
from .attachments_service import NO_ATTACHMENTS
from .attachments_service import remove_all as remove_all_attachments
from .bookmarks_detect import EXISTING as BOOKMARKS_EXIST
from .bookmarks_detect import NO_HEADINGS, auto_bookmarks
from .bookmarks_service import remove_bookmarks
from .compress_service import (
    DPI_CHOICES,
    MAX_QUALITY,
    MIN_QUALITY,
    CompressOptions,
    compress_pdf_report,
    parse_dpi,
)
from .crop_service import crop_pdf
from .errors import PdfToolError
from .extract_service import MODES as EXTRACT_MODES
from .extract_service import extract_content
from .forms_service import NO_FLATTEN, flatten_pdf
from .i18n import translate
from .ocr import find_tesseract, ocr_pdf
from .pptx_service import DPI_CHOICES as PPTX_DPI_CHOICES
from .pptx_service import MODES as PPTX_MODES
from .pptx_service import pdf_to_pptx
from .preview import PDFIUM_LOCK
from .repair_service import repair_pdf
from .scan_service import ScanOptions, clean_scan
from .scan_service import parse_dpi as parse_scan_dpi
from .security_service import decrypt_pdf, encrypt_pdf
from .spool import Blob
from .tools_service import StampOptions, pdf_to_images, stamp_pdf, write_metadata

log = logging.getLogger(__name__)

MAX_FILES = 200
MAX_TOTAL_BYTES = 20 * 1024 * 1024 * 1024  # all inputs of one batch, on disk
MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # same as the single-file tools
MEMORY_BOUND_LIMIT = 256 * 1024 * 1024  # tools that work on the whole file in RAM
MAX_QUEUED = 3  # jobs waiting behind the running one
TTL_SECONDS = 2 * 3600  # a finished job is deleted this long after it ended

QUEUE_FULL = "Toplu işlem kuyruğu dolu; birinin bitmesini bekleyin."
NOT_FINISHED = "Toplu işlem henüz bitmedi."
NOT_FOUND = "Toplu işlem bulunamadı."
INVALID_OPERATION = "Geçersiz toplu işlem seçildi."
INVALID_OPTIONS = "Geçersiz toplu işlem ayarları."
NOT_PROCESSED = "Bu dosya işlenemedi."
NO_PROPERTIES = "Güncellenecek en az bir belge bilgisi girin."


def too_many_files() -> str:
    return f"Toplu işlemde en fazla {MAX_FILES} dosya olabilir."


def too_much_data() -> str:
    return f"Toplu işlemin toplam boyutu en fazla {MAX_TOTAL_BYTES // 1024 ** 3} GB olabilir."


class Produced(NamedTuple):
    data: bytes | Blob
    extension: str
    tag: str  # output-name suffix key (see i18n.suffix)


@dataclass(frozen=True)
class Operation:
    id: str
    kind: str  # "pdf" | "office" | "html": what the input files are
    options: frozenset[str]
    parse: Callable[[dict[str, Any]], Any]  # options -> validated parameters (raises PdfToolError)
    run: Callable[[Blob, str, Any, str], Produced]  # (input, file name, params, language)
    limit: Callable[[Any], int] = lambda _params: MAX_FILE_SIZE  # per-file size limit
    check: Callable[[], None] | None = None  # raises when an engine is missing
    names: tuple[str, str] = ("", "")  # ZIP name part: (tr, en)
    pdf_output: bool = True  # False: the result is not a PDF (only the last step of a workflow)
    # Errors that only mean "nothing to do for this file" (no form to flatten, not encrypted ...):
    # inside a workflow of several steps the file then passes the step unchanged.
    nothing_to_do: frozenset[str] = frozenset()


# ───────────── Option helpers ─────────────

def _text(options: dict[str, Any], key: str, default: str = "") -> str:
    value = options.get(key, default)
    if value is None:
        return default
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise PdfToolError(INVALID_OPTIONS)
    return str(value)


def _flag(options: dict[str, Any], key: str, default: bool = False) -> bool | None:
    value = options.get(key, default)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    raise PdfToolError(INVALID_OPTIONS)


def _number(options: dict[str, Any], key: str, default: float) -> float:
    value = options.get(key, default)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise PdfToolError(INVALID_OPTIONS)
    try:
        return float(value)
    except (TypeError, ValueError):
        raise PdfToolError(INVALID_OPTIONS) from None


def _int(options: dict[str, Any], key: str, default: int) -> int:
    return int(_number(options, key, default))


def _stem(name: str) -> str:
    return Path(name).stem


def _source(blob: Blob):
    return blob.source


# ───────────── Operations ─────────────

def _compress_parse(o: dict[str, Any]) -> tuple[str, CompressOptions]:
    level = _text(o, "level", "balanced")
    if level not in {"light", "balanced", "strong"}:
        raise PdfToolError("Geçersiz sıkıştırma seviyesi seçildi.")
    quality = o.get("quality")
    if quality in (None, ""):
        quality = None
    else:
        quality = _int(o, "quality", 0)
        if not MIN_QUALITY <= quality <= MAX_QUALITY:
            raise PdfToolError("Geçersiz JPEG kalitesi.")
    dpi = parse_dpi(o.get("dpi") if o.get("dpi") not in (None, "") else None)
    if dpi not in (None, 0) and dpi not in DPI_CHOICES:
        raise PdfToolError("Geçersiz çözünürlük.")

    def optional(key: str) -> bool | None:
        return None if o.get(key) is None else _flag(o, key)

    return level, CompressOptions(
        quality=quality, dpi=dpi, grayscale=optional("grayscale"), lossless=optional("lossless"),
        strip_metadata=optional("strip_metadata"), strip_extras=optional("strip_extras"),
    )


def _compress_run(blob: Blob, _name: str, params: Any, _lang: str) -> Produced:
    level, options = params
    result, _report = compress_pdf_report(_source(blob), level, options, spool=True)
    return Produced(result, "pdf", "sikistirilmis")


def _protect_parse(o: dict[str, Any]) -> dict[str, Any]:
    user = _text(o, "user_password")
    if not user:
        raise PdfToolError("Açma parolası boş olamaz.")
    return {
        "user_password": user, "owner_password": _text(o, "owner_password"),
        "allow_print": _flag(o, "allow_print", True), "allow_copy": _flag(o, "allow_copy", True),
        "allow_modify": _flag(o, "allow_modify", True),
    }


def _protect_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    result = encrypt_pdf(
        _source(blob), p["user_password"], p["owner_password"], p["allow_print"],
        p["allow_copy"], p["allow_modify"], spool=True,
    )
    return Produced(result, "pdf", "korumali")


def _unlock_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    return Produced(decrypt_pdf(_source(blob), p["password"], spool=True), "pdf", "parolasiz")


def _repair_run(blob: Blob, _name: str, _p: Any, _lang: str) -> Produced:
    result, _report = repair_pdf(_source(blob), spool=True)
    return Produced(result, "pdf", "onarildi")


def _crop_parse(o: dict[str, Any]) -> dict[str, Any]:
    mode = _text(o, "mode", "margins")
    if mode not in {"margins", "auto"}:
        raise PdfToolError("Geçersiz kırpma modu seçildi.")
    return {
        "mode": mode,
        "margins": {side: _number(o, side, 0.0) for side in ("top", "right", "bottom", "left")},
        "padding": _number(o, "padding", 5.0), "pages": _text(o, "pages", "all") or "all",
        "permanent": _flag(o, "permanent", False),
    }


def _crop_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    result, _report = crop_pdf(
        _source(blob), p["mode"], p["margins"], p["padding"], p["pages"], p["permanent"],
        spool=True,
    )
    return Produced(result, "pdf", "kirpildi")


def _stamp_parse(o: dict[str, Any]) -> dict[str, Any]:
    params = {
        "page_numbers": _flag(o, "page_numbers", False),
        "position": _text(o, "position", "bottom-center"),
        "number_format": _text(o, "number_format", "n"),
        "start_number": max(0, min(_int(o, "start_number", 1), 99999)),
        "font_size": _number(o, "font_size", 11),
        "skip_first": _flag(o, "skip_first", False),
        "watermark": _text(o, "watermark"),
        "watermark_opacity": _number(o, "watermark_opacity", 0.15),
        "watermark_size": _number(o, "watermark_size", 56),
        "watermark_angle": max(-90, min(_number(o, "watermark_angle", 45), 90)),
        "watermark_color": _text(o, "watermark_color", "#d93a28"),
        "pages": _text(o, "pages", "all") or "all",
    }
    if not params["page_numbers"] and not params["watermark"].strip():
        raise PdfToolError("Sayfa numarası veya filigran seçin.")
    return params


def _stamp_run(blob: Blob, _name: str, p: Any, lang: str) -> Produced:
    options = StampOptions(**p, page_word="Page" if lang == "en" else "Sayfa")
    return Produced(stamp_pdf(blob.read(), options), "pdf", "numarali")


METADATA_KEYS = ("title", "author", "subject", "keywords", "creator")


def _metadata_parse(o: dict[str, Any]) -> dict[str, str]:
    values = {key: _text(o, key).strip() for key in METADATA_KEYS}
    values = {key: value for key, value in values.items() if value}  # empty = leave unchanged
    if not values:
        raise PdfToolError(NO_PROPERTIES)
    return values


def _metadata_run(blob: Blob, name: str, values: Any, _lang: str) -> Produced:
    stem = _stem(name)
    filled = {key: value.replace("{name}", stem) for key, value in values.items()}
    return Produced(write_metadata(_source(blob), filled, spool=True), "pdf", "")


def _rotate_parse(o: dict[str, Any]) -> int:
    raw = _text(o, "angle", "90")
    try:
        angle = int(raw)
    except ValueError:
        raise PdfToolError(f"Geçersiz döndürme açısı: {raw}") from None
    if angle not in {90, 180, 270}:
        raise PdfToolError(f"Geçersiz döndürme açısı: {raw}")
    return angle


def rotate_pdf(document: spool.Source, angle: int, *, spool_result: bool = True):
    """Rotate every page clockwise by ``angle`` degrees (added to the page's own rotation)."""
    with engine.open_pdf(document) as pdf:
        try:
            for page in pdf.pages:
                page.rotate(angle, relative=True)
        except Exception as exc:  # pikepdf raises several types for broken page objects
            raise PdfToolError(engine.INVALID_MESSAGE) from exc
        return engine.save_pdf(pdf, spool=spool_result)


def _rotate_run(blob: Blob, _name: str, angle: Any, _lang: str) -> Produced:
    return Produced(rotate_pdf(_source(blob), angle), "pdf", "dondurulmus")


def _images_parse(o: dict[str, Any]) -> dict[str, Any]:
    image_format = _text(o, "format", "png")
    if image_format not in {"png", "jpg", "webp", "tiff", "tif", "bmp", "gif"}:
        raise PdfToolError("Geçersiz görsel biçimi.")
    dpi = _int(o, "dpi", 150)
    if dpi not in {72, 96, 150, 200, 300}:
        raise PdfToolError("Geçersiz çözünürlük.")
    params = {
        "format": image_format, "dpi": dpi, "pages": _text(o, "pages", "all") or "all",
        "quality": _int(o, "quality", 0), "lossless": _flag(o, "lossless", False),
        "compression": _text(o, "compression", "lzw"), "multipage": _flag(o, "multipage", False),
        "color_mode": _text(o, "color_mode", "color"), "threshold": _int(o, "threshold", 128),
    }
    image_formats.normalize(  # refuse bad values up front instead of failing every file
        image_format, quality=params["quality"], lossless=params["lossless"],
        compression=params["compression"], multipage=params["multipage"],
        color_mode=params["color_mode"], threshold=params["threshold"],
    )
    return params


def _images_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    extra = {key: p[key] for key in
             ("quality", "lossless", "compression", "multipage", "color_mode", "threshold")}
    result, extension = pdf_to_images(
        _source(blob), p["format"], p["dpi"], p["pages"], spool=True, **extra
    )
    return Produced(result, extension, "gorseller" if extension == "zip" else "gorsel")


def _extract_parse(o: dict[str, Any]) -> dict[str, Any]:
    mode = _text(o, "mode", "text")
    if mode not in EXTRACT_MODES:
        raise PdfToolError("Geçersiz çıkarma modu seçildi.")
    return {
        "mode": mode, "layout": _flag(o, "layout", False) and mode == "text",
        "pages": _text(o, "pages", "all") or "all",
    }


def _extract_run(blob: Blob, _name: str, p: Any, lang: str) -> Produced:
    source = _source(blob) if p["mode"] == "images" else blob.read()
    result, extension = extract_content(
        source, p["mode"], pages=p["pages"], layout=p["layout"], language=lang, spool=True
    )
    tag = {"text": "metin", "images": "gorseller", "tables": "tablolar"}[p["mode"]]
    return Produced(result, extension, tag)


def _extract_limit(p: Any) -> int:
    return MAX_FILE_SIZE if p["mode"] == "images" else MEMORY_BOUND_LIMIT


def _ocr_parse(o: dict[str, Any]) -> dict[str, Any]:
    raw = o.get("languages", "tur+eng")
    text = "+".join(str(code) for code in raw) if isinstance(raw, list) else _text(o, "languages")
    codes = [c for c in re.split(r"[+,\s]+", text or "tur+eng") if re.fullmatch(r"[a-z_]{3,10}", c)]
    return {"languages": codes, "skip_text": _text(o, "mode", "skip-text") != "all"}


def _ocr_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    result, _recognised, _skipped = ocr_pdf(blob.read(), p["languages"], p["skip_text"])
    return Produced(result, "pdf", "ocr")


def _ocr_check() -> None:
    if find_tesseract() is None:
        raise PdfToolError("Metin tanıma için Tesseract OCR bulunamadı.")


def _office_run(blob: Blob, name: str, _p: Any, _lang: str) -> Produced:
    (result,) = office.convert_to_pdf([(name, blob)])
    return Produced(result, "pdf", "")


def _office_check() -> None:
    if office.find_soffice() is None:
        raise PdfToolError(office.MISSING_MESSAGE)


def _html_parse(o: dict[str, Any]) -> html_service.HtmlOptions:
    return html_service.parse_options(
        _text(o, "paper", "a4"), _text(o, "orientation", "portrait"),
        _text(o, "margins", "normal"), _flag(o, "background", True),
        _number(o, "scale", 100), _flag(o, "javascript", False),
    )


def _html_run(blob: Blob, name: str, p: Any, _lang: str) -> Produced:
    (result,) = html_service.convert_to_pdf([(name, blob)], p)
    return Produced(result, "pdf", "")


def _html_check() -> None:
    if browser.find_browser() is None:
        raise PdfToolError(browser.MISSING_MESSAGE)


def _scan_parse(o: dict[str, Any]) -> ScanOptions:
    return ScanOptions(
        remove_blank=_flag(o, "remove_blank", False),
        sensitivity=_text(o, "blank_sensitivity", "medium"),
        report_only=_flag(o, "blank_report_only", False),
        auto_rotate=_flag(o, "auto_rotate", False),
        deskew=_flag(o, "deskew", False),
        enhance=_flag(o, "enhance", False),
        mode=_text(o, "mode", "gray"),
        dpi=parse_scan_dpi(_text(o, "dpi", "200")),
        orient_confidence=_number(o, "orient_confidence", 5.0),
        despeckle=_flag(o, "despeckle", True),
        sharpen=_flag(o, "sharpen", False),
    ).validate()


def _scan_run(blob: Blob, _name: str, p: ScanOptions, _lang: str) -> Produced:
    result, _report = clean_scan(_source(blob), p, spool=True)
    return Produced(result, "pdf", "iyilestirilmis")


def _no_options(_o: dict[str, Any]) -> None:
    return None


def _unlock_parse(o: dict[str, Any]) -> dict[str, str]:
    return {"password": _text(o, "password")}


def _pdfa_parse(o: dict[str, Any]) -> str:
    return ghostscript.check_level(_text(o, "level", ghostscript.DEFAULT_LEVEL))


def _pdfa_run(blob: Blob, _name: str, level: Any, _lang: str) -> Produced:
    result, _report = ghostscript.convert_to_pdfa(blob, level)
    return Produced(result, "pdf", "pdfa")


def _pdfa_check() -> None:
    if ghostscript.find_ghostscript() is None:
        raise ghostscript.missing_error()


def _memory(_p: Any) -> int:
    return MEMORY_BOUND_LIMIT


def _define(*operations: Operation) -> dict[str, Operation]:
    return {operation.id: operation for operation in operations}


# To add an operation: write its parse/run functions above and register it here. ``run`` must call
# the same service function as the single-file endpoint and return a :class:`Produced`.
OPERATIONS: dict[str, Operation] = _define(
    Operation(
        "compress", "pdf",
        frozenset({"level", "quality", "dpi", "grayscale", "lossless", "strip_metadata",
                   "strip_extras"}),
        _compress_parse, _compress_run, names=("sikistir", "compress"),
    ),
    Operation(
        "protect", "pdf",
        frozenset({"user_password", "owner_password", "allow_print", "allow_copy",
                   "allow_modify"}),
        _protect_parse, _protect_run, names=("parola-koy", "protect"),
    ),
    Operation("unlock", "pdf", frozenset({"password"}), _unlock_parse, _unlock_run,
              names=("parola-kaldir", "unlock"),
              nothing_to_do=frozenset({"Bu PDF parola korumalı değil."})),
    Operation("repair", "pdf", frozenset(), _no_options, _repair_run, names=("onar", "repair")),
    Operation(
        "crop", "pdf",
        frozenset({"mode", "top", "right", "bottom", "left", "padding", "pages", "permanent"}),
        _crop_parse, _crop_run, names=("kirp", "crop"),
    ),
    Operation(
        "stamp", "pdf",
        frozenset({"page_numbers", "position", "number_format", "start_number", "font_size",
                   "skip_first", "watermark", "watermark_opacity", "watermark_size",
                   "watermark_angle", "watermark_color", "pages"}),
        _stamp_parse, _stamp_run, limit=_memory, names=("numara-filigran", "stamp"),
    ),
    Operation("metadata", "pdf", frozenset(METADATA_KEYS), _metadata_parse, _metadata_run,
              names=("belge-bilgileri", "metadata")),
    Operation("rotate", "pdf", frozenset({"angle"}), _rotate_parse, _rotate_run,
              names=("dondur", "rotate")),
    Operation("images", "pdf",
              frozenset({"format", "dpi", "pages", "quality", "lossless", "compression",
                         "multipage", "color_mode", "threshold"}),
              _images_parse, _images_run, names=("gorsel", "images"), pdf_output=False),
    Operation("extract", "pdf", frozenset({"mode", "layout", "pages"}), _extract_parse,
              _extract_run, limit=_extract_limit, names=("cikar", "extract"),
              pdf_output=False),
    Operation("ocr", "pdf", frozenset({"languages", "mode"}), _ocr_parse, _ocr_run,
              limit=_memory, check=_ocr_check, names=("ocr", "ocr")),
    Operation("office", "office", frozenset(), _no_options, _office_run,
              limit=lambda _p: office.MAX_OFFICE_SIZE, check=_office_check,
              names=("office-pdf", "office-to-pdf")),
    Operation("html", "html",
              frozenset({"paper", "orientation", "margins", "background", "scale", "javascript"}),
              _html_parse, _html_run, limit=lambda _p: html_service.MAX_ZIP_SIZE,
              check=_html_check, names=("html-pdf", "html-to-pdf")),
    Operation(
        "scan", "pdf",
        frozenset({"remove_blank", "blank_sensitivity", "blank_report_only", "auto_rotate",
                   "deskew", "enhance", "mode", "dpi", "orient_confidence", "despeckle",
                   "sharpen"}),
        _scan_parse, _scan_run, names=("tarama-iyilestir", "clean-scan"),
    ),
    Operation("pdfa", "pdf", frozenset({"level"}), _pdfa_parse, _pdfa_run, check=_pdfa_check,
              names=("pdfa", "pdfa")),
)


# Flatten forms and PDF -> PowerPoint (added after the registry above; same service calls as the
# single-file endpoints).
def _flatten_parse(o: dict[str, Any]) -> dict[str, bool]:
    return {
        "flatten_all": bool(_flag(o, "flatten_all", False)),
        "allow_breaking_signatures": bool(_flag(o, "allow_breaking_signatures", False)),
    }


def _flatten_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    result, _report = flatten_pdf(
        _source(blob), flatten_all=p["flatten_all"],
        allow_breaking_signatures=p["allow_breaking_signatures"], spool=True,
    )
    return Produced(result, "pdf", "duzlestirildi")


def _powerpoint_parse(o: dict[str, Any]) -> dict[str, Any]:
    mode = _text(o, "mode", "fidelity")
    if mode not in PPTX_MODES:
        raise PdfToolError("Geçersiz dönüşüm modu seçildi.")
    dpi = _int(o, "dpi", 150)
    if dpi not in PPTX_DPI_CHOICES:
        raise PdfToolError("Geçersiz çözünürlük.")
    return {
        "mode": mode, "dpi": dpi, "pages": _text(o, "pages", "all") or "all",
        "notes": bool(_flag(o, "notes", False)),
    }


def _powerpoint_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    with PDFIUM_LOCK:
        result = pdf_to_pptx(blob.read(), p["mode"], p["dpi"], p["pages"], p["notes"])
    return Produced(result, "pptx", "")


OPERATIONS.update(_define(
    Operation("flatten", "pdf", frozenset({"flatten_all", "allow_breaking_signatures"}),
              _flatten_parse, _flatten_run, names=("duzlestir", "flatten"),
              nothing_to_do=frozenset({NO_FLATTEN})),
    Operation("powerpoint", "pdf", frozenset({"mode", "dpi", "pages", "notes"}),
              _powerpoint_parse, _powerpoint_run, limit=_memory,
              names=("powerpoint", "powerpoint"), pdf_output=False),
))


# Bookmarks (auto-create from headings, remove) and attachments (remove). They change the file, so
# like "flatten" they refuse a signed PDF unless ``allow_breaking_signatures``.
def _guarded(o: dict[str, Any]) -> bool:
    return bool(_flag(o, "allow_breaking_signatures", False))


def _bookmarks_auto_parse(o: dict[str, Any]) -> dict[str, Any]:
    levels = _int(o, "max_levels", 3)
    if not 1 <= levels <= 6:
        raise PdfToolError("Geçersiz yer imi listesi.")
    return {
        "max_levels": levels, "replace": bool(_flag(o, "replace", False)),
        "show_on_open": bool(_flag(o, "show_on_open", True)),
        "allow_breaking_signatures": _guarded(o),
    }


def _bookmarks_auto_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    result, _report = auto_bookmarks(
        _source(blob), p["max_levels"], replace=p["replace"], show_on_open=p["show_on_open"],
        allow_breaking_signatures=p["allow_breaking_signatures"], spool=True,
    )
    return Produced(result, "pdf", "yer-imli")


def _guard_parse(o: dict[str, Any]) -> dict[str, bool]:
    return {"allow_breaking_signatures": _guarded(o)}


def _bookmarks_remove_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    result, _report = remove_bookmarks(
        _source(blob), allow_breaking_signatures=p["allow_breaking_signatures"], spool=True
    )
    return Produced(result, "pdf", "yer-imsiz")


def _attachments_remove_run(blob: Blob, _name: str, p: Any, _lang: str) -> Produced:
    result, _report = remove_all_attachments(
        _source(blob), allow_breaking_signatures=p["allow_breaking_signatures"], spool=True
    )
    return Produced(result, "pdf", "eksiz")


OPERATIONS.update(_define(
    Operation(
        "bookmarks-auto", "pdf",
        frozenset({"max_levels", "replace", "show_on_open", "allow_breaking_signatures"}),
        _bookmarks_auto_parse, _bookmarks_auto_run, limit=_memory,
        names=("yer-imleri-olustur", "bookmarks-auto"),
        nothing_to_do=frozenset({NO_HEADINGS, BOOKMARKS_EXIST}),
    ),
    Operation("bookmarks-remove", "pdf", frozenset({"allow_breaking_signatures"}), _guard_parse,
              _bookmarks_remove_run, names=("yer-imleri-sil", "bookmarks-remove")),
    Operation("attachments-remove", "pdf", frozenset({"allow_breaking_signatures"}),
              _guard_parse, _attachments_remove_run,
              names=("ekleri-sil", "attachments-remove"),
              nothing_to_do=frozenset({NO_ATTACHMENTS})),
))


def get_operation(operation_id: str) -> Operation:
    operation = OPERATIONS.get(operation_id)
    if operation is None:
        raise PdfToolError(INVALID_OPERATION)
    return operation


def prepare(operation_id: str, options: Any) -> tuple[Operation, Any]:
    """Validate an operation id and its options. Returns the operation and parsed parameters.
    ``pipeline`` (a workflow, ``options = {"steps": [...]}``) returns a combined operation whose
    parameters are the list of :class:`Step`."""
    if operation_id == PIPELINE_ID:
        return prepare_pipeline(options)
    operation = get_operation(operation_id)
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise PdfToolError(INVALID_OPTIONS)
    allowed = {key: value for key, value in options.items() if key in operation.options}
    params = operation.parse(allowed)
    if operation.check is not None:
        operation.check()
    return operation, params


# ───────────── Workflows (pipelines) ─────────────
# Several operations chained per file: the output of a step is the input of the next one. Every
# step but the last must produce a PDF; Office / HTML conversion can only be the first step. The
# chain is wrapped in one :class:`Operation`, so the job machinery (queue, ZIP, report, cleanup)
# is the same as for a single operation.

PIPELINE_ID = "pipeline"
MAX_STEPS = 12
NO_STEPS = "İş akışına en az bir adım ekleyin."
FIRST_ONLY = "Bu dönüşüm yalnızca ilk adım olabilir."
LAST_ONLY = "PDF üretmeyen bir adım yalnızca son adım olabilir."
PIPELINE_NAMES = ("is-akisi", "workflow")
PIPELINE_TAG = "islenmis"
_MB = 1024 * 1024


def too_many_steps() -> str:
    return f"Bir iş akışında en fazla {MAX_STEPS} adım olabilir."


def step_error(index: int, message: str) -> str:
    """``"2. adım: <message>"``; i18n.translate translates both parts."""
    return f"{index}. adım: {message}"


@dataclass(frozen=True)
class Step:
    operation: Operation
    params: Any


def prepare_pipeline(options: Any) -> tuple[Operation, list[Step]]:
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise PdfToolError(INVALID_OPTIONS)
    raw = options.get("steps")
    if not isinstance(raw, list) or not raw:
        raise PdfToolError(NO_STEPS)
    if len(raw) > MAX_STEPS:
        raise PdfToolError(too_many_steps())
    steps: list[Step] = []
    for index, entry in enumerate(raw, 1):
        if not isinstance(entry, dict) or not isinstance(entry.get("operation"), str):
            raise PdfToolError(step_error(index, INVALID_OPERATION))
        operation_id = entry["operation"]
        if operation_id == PIPELINE_ID:
            raise PdfToolError(step_error(index, INVALID_OPERATION))
        try:
            operation, params = prepare(operation_id, entry.get("options"))
        except PdfToolError as exc:
            raise PdfToolError(step_error(index, str(exc))) from None
        if index > 1 and operation.kind != "pdf":
            raise PdfToolError(step_error(index, FIRST_ONLY))
        if index < len(raw) and not operation.pdf_output:
            raise PdfToolError(step_error(index, LAST_ONLY))
        steps.append(Step(operation, params))
    first = steps[0].operation
    combined = Operation(
        PIPELINE_ID, first.kind, frozenset(), _no_options, _pipeline_run,
        limit=lambda chain: chain[0].operation.limit(chain[0].params), names=PIPELINE_NAMES,
        pdf_output=steps[-1].operation.pdf_output,
    )
    return combined, steps


def _pipeline_run(blob: Blob, name: str, steps: Any, language: str) -> Produced:
    """Run the steps one after the other on one file. Intermediate results are owned here and
    deleted as soon as the next step has read them; the job owns ``blob``."""
    current, owned = blob, None
    stem = _stem(name) or "file"
    last = len(steps) - 1
    try:
        for index, step in enumerate(steps):
            operation = step.operation
            if index:
                limit = min(operation.limit(step.params), MAX_FILE_SIZE)
                if current.size > limit:
                    raise PdfToolError(step_error(
                        index + 1,
                        f"Bu araç en fazla {limit // _MB} MB boyutundaki dosyalarla çalışır.",
                    ))
            try:
                produced = operation.run(
                    current, name if index == 0 else f"{stem}.pdf", step.params, language
                )
            except PdfToolError as exc:
                if last == 0:
                    raise
                if str(exc) in operation.nothing_to_do:  # e.g. no form: pass the file on as is
                    if index == last:
                        owned = None  # handed over with the result
                        return Produced(current, "pdf", PIPELINE_TAG)
                    continue
                raise PdfToolError(step_error(index + 1, str(exc))) from None
            except Exception as exc:
                if last == 0:
                    raise
                log.exception("workflow step %s failed", operation.id)
                raise PdfToolError(step_error(index + 1, NOT_PROCESSED)) from exc
            result = produced.data
            if owned is not None and owned is not result:
                owned.close()
            owned = None
            if index == last:
                tag = produced.tag if (last == 0 or not operation.pdf_output) else PIPELINE_TAG
                return Produced(result, produced.extension, tag)
            current = owned = result if isinstance(result, Blob) else Blob.from_bytes(result)
    finally:
        if owned is not None:
            owned.close()
    raise PdfToolError(NO_STEPS)  # pragma: no cover - steps is never empty


def operation_names(operation: Operation, params: Any) -> tuple[str, str]:
    """(tr, en) label of a job's operation; a workflow lists its steps."""
    if operation.id != PIPELINE_ID or not params:
        return operation.names
    return (
        " → ".join(step.operation.names[0] for step in params),
        " → ".join(step.operation.names[1] for step in params),
    )


def zip_name(operation: Operation, language: str) -> str:
    english = language == "en"
    return f"{'batch' if english else 'toplu'}-{operation.names[1 if english else 0]}.zip"


# ───────────── Jobs ─────────────

@dataclass
class Item:
    name: str
    state: str = "queued"  # queued | running | done | failed | cancelled
    blob: Blob | None = None
    error: str | None = None
    output_name: str | None = None
    size: int | None = None


@dataclass
class Job:
    id: str
    operation: Operation
    params: Any
    language: str
    items: list[Item] = field(default_factory=list)
    state: str = "queued"  # queued | running | done | cancelled | failed
    current: str | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    zip_path: Path | None = None
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    deleted: bool = False
    total_bytes: int = 0

    def add_input(self, name: str, blob: Blob) -> None:
        self.items.append(Item(name, blob=blob))
        self.total_bytes += blob.size

    def add_failed(self, name: str, error: str) -> None:
        self.items.append(Item(name, state="failed", error=error))

    def free_inputs(self) -> None:
        for item in self.items:
            if item.blob is not None:
                item.blob.close()
                item.blob = None

    def free(self) -> None:
        """Delete every file of this job (inputs and ZIP)."""
        self.free_inputs()
        path, self.zip_path = self.zip_path, None
        if path is not None:
            spool.remove_file(path)
        self.params = None  # it may hold passwords


_REPORT_TEXT = {
    "tr": {
        "title": "Toplu işlem raporu", "operation": "İşlem", "files": "Dosya sayısı",
        "ok": "Başarılı", "failed": "Başarısız", "cancelled": "İptal edilen",
        "state": {"done": "TAMAM", "failed": "HATA", "cancelled": "İPTAL", "queued": "ATLANDI",
                  "running": "YARIM"},
    },
    "en": {
        "title": "Batch report", "operation": "Operation", "files": "Files",
        "ok": "Succeeded", "failed": "Failed", "cancelled": "Cancelled",
        "state": {"done": "OK", "failed": "FAILED", "cancelled": "CANCELLED", "queued": "SKIPPED",
                  "running": "INTERRUPTED"},
    },
}


def build_report(job: Job) -> str:
    text = _REPORT_TEXT["en" if job.language == "en" else "tr"]
    ok = sum(1 for item in job.items if item.state == "done")
    failed = sum(1 for item in job.items if item.state == "failed")
    cancelled = sum(1 for item in job.items if item.state in {"cancelled", "queued", "running"})
    name = operation_names(job.operation, job.params)[1 if job.language == "en" else 0]
    lines = [
        text["title"], "=" * len(text["title"]), "",
        f"{text['operation']}: {name}", f"{text['files']}: {len(job.items)}",
        f"{text['ok']}: {ok}", f"{text['failed']}: {failed}", f"{text['cancelled']}: {cancelled}",
        "",
    ]
    for item in job.items:
        label = text["state"].get(item.state, item.state)
        line = f"[{label}] {item.name}"
        if item.state == "done" and item.output_name:
            line += f" -> {item.output_name}"
        if item.error:
            line += f": {item.error}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def report_name(language: str) -> str:
    return "report.txt" if language == "en" else "rapor.txt"


def unique_entry(name: str, taken: set[str]) -> str:
    """``a.pdf``, ``a-2.pdf``, ``a-3.pdf`` ... (case-insensitive, like Windows file names)."""
    candidate, counter = name, 1
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    while candidate.lower() in taken:
        counter += 1
        candidate = f"{stem}-{counter}{dot}{extension}"
    taken.add(candidate.lower())
    return candidate


def clean_name(name: str | None) -> str:
    """Base name of an uploaded file (browsers send plain names; be safe about paths)."""
    base = re.split(r"[\\/]", name or "")[-1].strip()
    return base or "file"


_STORED = {"pdf", "zip", "png", "jpg"}  # already compressed: do not spend time deflating


class BatchManager:
    """All batch jobs of the app. ``name_fn(source, tag, extension, language)`` builds output
    names (injected so this module does not import the web layer)."""

    def __init__(
        self, name_fn: Callable[[str | None, str, str, str], str], ttl: float | None = None
    ) -> None:
        self._name = name_fn
        self.ttl = TTL_SECONDS if ttl is None else ttl
        self._jobs: dict[str, Job] = {}
        self._queue: deque[Job] = deque()
        self._running: Job | None = None
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None

    # ── creating ──
    def new_job(self, operation: Operation, params: Any, language: str) -> Job:
        import secrets

        return Job(secrets.token_urlsafe(12), operation, params, language)

    def check_capacity(self) -> None:
        self.sweep()
        with self._lock:
            if len(self._queue) >= MAX_QUEUED and self._running is not None:
                raise PdfToolError(QUEUE_FULL)

    def submit(self, job: Job) -> None:
        with self._lock:
            if len(self._queue) >= MAX_QUEUED and self._running is not None:
                raise PdfToolError(QUEUE_FULL)
            self._jobs[job.id] = job
            self._queue.append(job)
            self._pump()

    # ── scheduling ──
    def _pump(self) -> None:
        """Start the next job if none is running (call with the lock held)."""
        if self._running is not None or not self._queue:
            return
        job = self._queue.popleft()
        self._running = job
        job.state = "running"
        self._thread = threading.Thread(
            target=self._execute, args=(job,), name="pavrelio-batch", daemon=True
        )
        self._thread.start()

    def _execute(self, job: Job) -> None:
        try:
            self._process(job)
        except BaseException:  # noqa: BLE001 - the job must always end in a final state
            log.exception("batch job crashed")
            with self._lock:
                job.state = "failed"
                job.error = translate(NOT_PROCESSED, job.language)
                for item in job.items:
                    if item.state in {"queued", "running"}:
                        item.state = "cancelled"
        finally:
            with self._lock:
                job.free_inputs()
                job.current = None
                job.finished = time.time()
                if job.deleted:
                    job.free()
                    self._jobs.pop(job.id, None)
                else:
                    timer = threading.Timer(self.ttl + 0.5, self.sweep)
                    timer.daemon = True
                    timer.start()
                self._running = None
                self._pump()

    def _process(self, job: Job) -> None:
        operation, language = job.operation, job.language
        path = spool.new_path(".zip")
        job.zip_path = path
        taken: set[str] = {report_name(language)}
        with zipfile.ZipFile(path, "w", allowZip64=True) as archive:
            for item in job.items:
                if item.state == "failed":
                    continue  # refused while uploading
                if job.cancel.is_set():
                    break
                with self._lock:
                    item.state, job.current = "running", item.name
                try:
                    assert item.blob is not None
                    produced = operation.run(item.blob, item.name, job.params, language)
                    try:
                        name = self._name(item.name, produced.tag, produced.extension, language)
                        entry = unique_entry(name, taken)
                        self._write(archive, entry, produced)
                        size = produced.data.size if isinstance(produced.data, Blob) else len(
                            produced.data
                        )
                    finally:
                        if isinstance(produced.data, Blob):
                            produced.data.close()
                    with self._lock:
                        item.state, item.output_name, item.size = "done", entry, size
                except PdfToolError as exc:
                    self._fail(item, translate(str(exc), language))
                except Exception:  # noqa: BLE001 - never leak raw engine messages
                    log.exception("batch item failed")
                    self._fail(item, translate(NOT_PROCESSED, language))
                finally:
                    if item.blob is not None:
                        item.blob.close()  # free the disk space as we go
                        item.blob = None
            with self._lock:
                for item in job.items:
                    if item.state in {"queued", "running"}:
                        item.state = "cancelled"
            archive.writestr(report_name(language), build_report(job).encode("utf-8"))
        with self._lock:  # only now is the ZIP complete and downloadable
            job.state = "cancelled" if job.cancel.is_set() else "done"

    @staticmethod
    def _write(archive: zipfile.ZipFile, entry: str, produced: Produced) -> None:
        method = zipfile.ZIP_STORED if produced.extension in _STORED else zipfile.ZIP_DEFLATED
        data = produced.data
        if isinstance(data, Blob):
            if data.in_memory:
                archive.writestr(zipfile.ZipInfo(entry, time.localtime()[:6]), data.read(), method)
            else:
                info = zipfile.ZipInfo(entry, time.localtime()[:6])
                info.compress_type = method
                with (
                    data.path.open("rb") as source,
                    archive.open(info, "w", force_zip64=True) as out,
                ):
                    while chunk := source.read(spool.CHUNK_SIZE):
                        out.write(chunk)
        else:
            archive.writestr(zipfile.ZipInfo(entry, time.localtime()[:6]), data, method)

    def _fail(self, item: Item, error: str) -> None:
        with self._lock:
            item.state, item.error = "failed", error

    # ── queries ──
    def get(self, job_id: str) -> Job | None:
        self.sweep()
        with self._lock:
            job = self._jobs.get(job_id)
            return job if job is not None and not job.deleted else None

    def status(self, job: Job) -> dict[str, Any]:
        with self._lock:
            items = []
            for item in job.items:
                entry: dict[str, Any] = {"name": item.name, "state": item.state}
                if item.error:
                    entry["error"] = item.error
                if item.output_name:
                    entry["output_name"] = item.output_name
                if item.size is not None:
                    entry["size"] = item.size
                items.append(entry)
            processed = sum(1 for item in job.items if item.state in {"done", "failed"})
            failed = sum(1 for item in job.items if item.state == "failed")
            body: dict[str, Any] = {
                "state": job.state,
                "operation": job.operation.id,
                "steps": (
                    [step.operation.id for step in job.params]
                    if job.operation.id == PIPELINE_ID and job.params else None
                ),
                "total": len(job.items),
                "done": processed,
                "failed": failed,
                "current": job.current,
                "items": items,
                "result_name": zip_name(job.operation, job.language),
            }
            if job.state == "queued":
                body["position"] = (list(self._queue).index(job) + 1) if job in self._queue else 0
            if job.error:
                body["error"] = job.error
            return body

    def result_path(self, job: Job) -> Path:
        """The finished ZIP of a job (raises while it is still running)."""
        with self._lock:
            if job.state in {"queued", "running"} or job.zip_path is None:
                raise PdfToolError(NOT_FINISHED)
            return job.zip_path

    # ── control ──
    def cancel(self, job: Job) -> None:
        with self._lock:
            if job.state == "queued":
                with contextlib.suppress(ValueError):
                    self._queue.remove(job)
                job.cancel.set()
                for item in job.items:
                    if item.state == "queued":
                        item.state = "cancelled"
                job.state, job.finished = "cancelled", time.time()
                job.free_inputs()
                self._write_empty_zip(job)
            elif job.state == "running":
                job.cancel.set()  # the worker stops before the next file

    def _write_empty_zip(self, job: Job) -> None:
        path = spool.new_path(".zip")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(report_name(job.language), build_report(job).encode("utf-8"))
        job.zip_path = path

    def delete(self, job: Job) -> None:
        with self._lock:
            job.deleted = True
            job.cancel.set()
            with contextlib.suppress(ValueError):
                self._queue.remove(job)
            if job.state != "running":
                job.free()
                self._jobs.pop(job.id, None)
            # a running job frees itself when its current file is done

    def sweep(self, now: float | None = None) -> int:
        """Delete finished jobs older than the TTL; returns how many were removed."""
        now = time.time() if now is None else now
        with self._lock:
            expired = [
                job for job in self._jobs.values()
                if job.finished is not None and job.state != "running"
                and now - job.finished >= self.ttl
            ]
            for job in expired:
                job.free()
                self._jobs.pop(job.id, None)
            return len(expired)

    def discard(self, job: Job) -> None:
        """Throw away a job that was never submitted (an upload failed half way)."""
        job.free()

    def clear(self, wait: float = 5.0) -> None:
        """Stop and delete every job (app exit, tests)."""
        with self._lock:
            jobs = list(self._jobs.values())
            thread = self._thread
            for job in jobs:
                job.deleted = True
                job.cancel.set()
            self._queue.clear()
            for job in jobs:
                if job.state != "running":
                    job.free()
                    self._jobs.pop(job.id, None)
        if thread is not None and thread.is_alive():
            thread.join(wait)
        with self._lock:
            for job in list(self._jobs.values()):
                job.free()
            self._jobs.clear()


# ───────────── Upload intake ─────────────

async def store_on_disk(file: Any, limit: int, too_big: Callable[[], Exception]) -> Blob:
    """Copy an upload into a spool file (always on disk: 200 files must not pile up in RAM)."""
    from fastapi.concurrency import run_in_threadpool

    path = spool.new_path(".bin")
    total = 0
    try:
        with path.open("wb") as handle:
            while chunk := await file.read(spool.CHUNK_SIZE):
                total += len(chunk)
                if total > limit:
                    raise too_big()
                await run_in_threadpool(handle.write, chunk)
        return Blob.from_path(path)
    except BaseException:
        spool.remove_file(path)
        raise
    finally:
        with contextlib.suppress(Exception):
            await file.close()


async def receive(job: Job, files: list[Any]) -> None:
    """Spool the uploads into ``job``. A file that is not acceptable becomes a failed item (the
    rest of the batch still runs); too many files or too much data refuses the whole batch."""
    operation = job.operation
    if not files:
        raise PdfToolError(
            "En az bir Office dosyası seçin." if operation.kind == "office"
            else html_service.NO_FILES if operation.kind == "html"
            else "En az bir PDF seçin."
        )
    if len(files) > MAX_FILES:
        raise PdfToolError(too_many_files())
    limit = min(operation.limit(job.params), MAX_FILE_SIZE)
    for upload in files:
        name = clean_name(upload.filename)
        try:
            if operation.kind == "office":
                office.check_extension(name)
            elif operation.kind == "html":
                html_service.check_extension(name)

            def too_big(name: str = name) -> PdfToolError:
                if limit >= MAX_FILE_SIZE:
                    return PdfToolError("Dosya boyutu 2 GB sınırını aşıyor.")
                megabytes, label = limit // (1024 * 1024), office.display_name(name)
                if operation.kind == "office":
                    return PdfToolError(
                        f"{label}: Office belgeleri en fazla {megabytes} MB olabilir."
                    )
                if operation.kind == "html":
                    return PdfToolError(f"{label}: bu dosya en fazla {megabytes} MB olabilir.")
                return PdfToolError(
                    f"Bu araç en fazla {megabytes} MB boyutundaki dosyalarla çalışır."
                )

            blob = await store_on_disk(upload, limit, too_big)
        except PdfToolError as exc:
            job.add_failed(name, translate(str(exc), job.language))
            with contextlib.suppress(Exception):
                await upload.close()
            continue
        job.add_input(name, blob)
        if job.total_bytes > MAX_TOTAL_BYTES:
            raise PdfToolError(too_much_data())
