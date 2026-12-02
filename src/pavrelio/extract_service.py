"""Extract the content of a PDF: text (TXT), embedded images (ZIP) or tables (ZIP of CSV)."""

from __future__ import annotations

import csv
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pikepdf
from pikepdf import PdfImage

from . import engine
from . import spool as spool_module
from .conversion_service import _open_pdf, _safe_cell, _table_data
from .errors import PdfToolError
from .ranges import parse_page_range
from .spool import Source

MODES = {"text", "images", "tables"}
MIN_IMAGE_SIDE = 16  # smaller images are bullets, rules and spacers, not content
NO_IMAGES_MESSAGE = "Bu PDF'te çıkarılacak görsel yok."
NO_TABLES_MESSAGE = "Bu PDF'te çıkarılacak tablo yok."
_PAGE_WORD = {"tr": "Sayfa", "en": "Page"}
_NO_TEXT_NOTE = {
    "tr": "[Metin katmanı olmayan sayfalar: {pages}. Önce metin tanıma (OCR) çalıştırın.]",
    "en": "[Pages without a text layer: {pages}. Run text recognition (OCR) first.]",
}
_MAX_NOTE_PAGES = 40


def _selected(pages: str, page_count: int) -> list[int]:
    return list(dict.fromkeys(parse_page_range(pages or "all", page_count)))


def _page_list(numbers: list[int]) -> str:
    """``[1, 2, 3, 7]`` -> ``1-3, 7`` (capped so the note stays one line)."""
    parts: list[str] = []
    start = previous = numbers[0]
    for number in [*numbers[1:], None]:
        if number is not None and number == previous + 1:
            previous = number
            continue
        parts.append(str(start) if start == previous else f"{start}-{previous}")
        if number is not None:
            start = previous = number
    if len(parts) > _MAX_NOTE_PAGES:
        parts = [*parts[:_MAX_NOTE_PAGES], "…"]
    return ", ".join(parts)


# ───────────── Text ─────────────

def extract_text(
    document: bytes, pages: str = "all", layout: bool = False, language: str = "tr"
) -> bytes:
    """UTF-8 text (no BOM, LF line ends) with a ``--- Sayfa N ---`` line before every page.
    Pages without a text layer are listed once in a note at the end."""
    word = _PAGE_WORD.get(language, _PAGE_WORD["tr"])
    empty: list[int] = []
    chunks: list[str] = []
    with _open_pdf(document) as pdf:
        if not pdf.pages:
            raise PdfToolError(engine.NO_PAGES_MESSAGE)
        for index in _selected(pages, len(pdf.pages)):
            page = pdf.pages[index]
            try:
                text = page.extract_text(layout=layout) or ""
            except Exception as exc:
                raise PdfToolError(engine.INVALID_MESSAGE) from exc
            finally:
                page.flush_cache()
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            body = "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")
            if not body.strip():
                empty.append(index + 1)
                body = ""
            chunks.append(f"--- {word} {index + 1} ---\n{body}\n")
    output = "\n".join(chunks)
    if empty:
        note = _NO_TEXT_NOTE.get(language, _NO_TEXT_NOTE["tr"]).format(pages=_page_list(empty))
        output += f"\n{note}\n"
    return output.encode("utf-8")


# ───────────── Images ─────────────

def _inherited_resources(page_obj: pikepdf.Object):
    node = page_obj
    for _ in range(32):  # the /Parent chain is short; the bound only guards against loops
        resources = node.get("/Resources")
        if resources is not None:
            return resources
        node = node.get("/Parent")
        if node is None:
            return None
    return None


def _page_images(page_obj: pikepdf.Object) -> list[pikepdf.Object]:
    """Image XObjects of a page in resource order, including those inside form XObjects."""
    found: list[pikepdf.Object] = []
    visited: set[tuple[int, int]] = set()

    def walk(resources, depth: int) -> None:
        xobjects = resources.get("/XObject") if resources is not None else None
        if xobjects is None:
            return
        for name in list(xobjects.keys()):
            obj = xobjects[name]
            subtype = obj.get("/Subtype")
            if obj.objgen != (0, 0):
                if obj.objgen in visited:
                    continue
                visited.add(obj.objgen)
            if subtype == "/Image":
                found.append(obj)
            elif subtype == "/Form" and depth < 4:
                walk(obj.get("/Resources"), depth + 1)

    walk(_inherited_resources(page_obj), 0)
    return found


def _mask_ids(images: list[pikepdf.Object]) -> set[tuple[int, int]]:
    """Objects used as soft/explicit masks of other images: they are not pictures themselves."""
    ids: set[tuple[int, int]] = set()
    for image in images:
        for key in ("/SMask", "/Mask"):
            mask = image.get(key)
            if isinstance(mask, pikepdf.Stream) and mask.objgen != (0, 0):
                ids.add(mask.objgen)
    return ids


def _extract_one(obj: pikepdf.Object) -> tuple[bytes, str] | None:
    """The image as ``(bytes, extension)``: JPEG/JPEG 2000 streams are copied untouched,
    everything else is decoded to PNG. ``None`` when it cannot be decoded."""
    buffer = BytesIO()
    try:
        extension = PdfImage(obj).extract_to(stream=buffer)
    except Exception:
        return None
    return buffer.getvalue(), extension.lower()


def extract_images(document: Source, pages: str = "all", *, spool: bool = False):
    """ZIP of the embedded images (``page-003-01.jpg``). The archive is streamed into a spool
    sink and images are decoded one at a time, so thousands of images never pile up in memory.
    An image object used on several pages is written once, at its first page."""
    with engine.open_pdf(document) as pdf:
        page_count = len(pdf.pages)
        indexes = _selected(pages, page_count)
        digits = max(3, len(str(page_count)))
        seen: set[tuple[int, int]] = set()
        written = 0
        archive = spool_module.make_sink(spool)
        try:
            with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
                for index in indexes:
                    images = _page_images(pdf.pages[index].obj)
                    masks = _mask_ids(images)
                    number = 0
                    for obj in images:
                        objgen = obj.objgen
                        if objgen != (0, 0):
                            if objgen in seen or objgen in masks:
                                continue
                            seen.add(objgen)
                        try:
                            width, height = int(obj.get("/Width", 0)), int(obj.get("/Height", 0))
                        except (TypeError, ValueError):
                            continue
                        if min(width, height) < MIN_IMAGE_SIDE:
                            continue
                        extracted = _extract_one(obj)
                        if extracted is None:
                            continue
                        data, extension = extracted
                        number += 1
                        name = f"page-{index + 1:0{digits}d}-{number:02d}{extension}"
                        compression = ZIP_STORED if extension in {".jpg", ".jp2"} else ZIP_DEFLATED
                        zip_file.writestr(name, data, compress_type=compression)
                        written += 1
            if not written:
                raise PdfToolError(NO_IMAGES_MESSAGE)
        except BaseException:
            spool_module.discard_sink(archive)
            raise
        return spool_module.finish_sink(archive)


# ───────────── Tables ─────────────

def _csv_cell(value: object) -> str:
    cell = str(_safe_cell("" if value is None else value))
    # Excel also treats a leading tab or carriage return as the start of a formula.
    return "'" + cell if cell.startswith(("\t", "\r")) else cell


def _csv_bytes(rows: list[list[str | None]]) -> bytes:
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)  # CRLF line ends, as Excel expects
    for row in rows:
        writer.writerow([_csv_cell(cell) for cell in row])
    return buffer.getvalue().encode("utf-8-sig")  # BOM: Excel then reads Turkish characters


def extract_tables(document: bytes, pages: str = "all", *, spool: bool = False):
    """ZIP with one CSV per detected table (``page-002-table-1.csv``), using the same table
    detection as PDF → Excel."""
    with _open_pdf(document) as pdf:
        if not pdf.pages:
            raise PdfToolError(engine.NO_PAGES_MESSAGE)
        indexes = _selected(pages, len(pdf.pages))
        digits = max(3, len(str(len(pdf.pages))))
        written = 0
        archive = spool_module.make_sink(spool)
        try:
            with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
                for index in indexes:
                    page = pdf.pages[index]
                    try:
                        tables = _table_data(page)
                    finally:
                        page.flush_cache()
                    number = 0
                    for _bbox, rows in tables:
                        if not any((cell or "").strip() for row in rows for cell in row):
                            continue
                        number += 1
                        name = f"page-{index + 1:0{digits}d}-table-{number}.csv"
                        zip_file.writestr(name, _csv_bytes(rows))
                        written += 1
            if not written:
                raise PdfToolError(NO_TABLES_MESSAGE)
        except BaseException:
            spool_module.discard_sink(archive)
            raise
        return spool_module.finish_sink(archive)


def extract_content(
    document: Source,
    mode: str,
    *,
    pages: str = "all",
    layout: bool = False,
    language: str = "tr",
    spool: bool = False,
):
    """Dispatch on ``mode``. Returns ``(result, extension)``. Text and tables need the whole
    file as ``bytes``; images also accept a file path (read lazily by QPDF)."""
    if mode not in MODES:
        raise PdfToolError("Geçersiz çıkarma modu seçildi.")
    if mode == "images":
        return extract_images(document, pages, spool=spool), "zip"
    if not spool_module.is_memory(document):
        with open(document, "rb") as handle:
            document = handle.read()
    if mode == "text":
        return extract_text(document, pages, layout, language), "txt"
    return extract_tables(document, pages, spool=spool), "zip"
