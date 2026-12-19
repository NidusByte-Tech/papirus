"""Page numbers, watermarks, metadata and image conversions."""

from __future__ import annotations

import os
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter

from . import engine
from . import spool as spool_module
from .errors import PdfToolError
from .fonts import drawable_text, unicode_font
from .pdf_service import _reader, _write, close_reader
from .ranges import parse_page_range
from .spool import Source

# ───────────── Page numbers & watermark ─────────────

POSITIONS = {
    "bottom-center", "bottom-right", "bottom-left",
    "top-center", "top-right", "top-left",
}
NUMBER_FORMATS = {
    "n": "{n}",
    "n-of-total": "{n} / {total}",
    "page-n": "{page} {n}",
    "page-n-of-total": "{page} {n} / {total}",
}


@dataclass
class StampOptions:
    page_numbers: bool = False
    position: str = "bottom-center"
    number_format: str = "n"
    start_number: int = 1
    font_size: float = 11
    skip_first: bool = False
    watermark: str = ""
    watermark_opacity: float = 0.15
    watermark_size: float = 56
    watermark_angle: float = 45
    watermark_color: str = "#d93a28"
    pages: str = "all"
    page_word: str = "Sayfa"


def _hex_color(value: str):
    from reportlab.lib.colors import HexColor

    value = value.strip()
    if not value.startswith("#") or len(value) not in {4, 7}:
        raise PdfToolError("Geçersiz filigran rengi.")
    try:
        return HexColor(value)
    except ValueError as exc:
        raise PdfToolError("Geçersiz filigran rengi.") from exc


def _overlay(width: float, height: float, number_text: str | None, options: StampOptions):
    from reportlab.pdfgen import canvas

    font = unicode_font()
    buffer = BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(width, height))

    if options.watermark:
        text = drawable_text(options.watermark, font)
        size = min(options.watermark_size, max(width, height) / max(len(text), 1) * 1.6)
        sheet.saveState()
        sheet.setFillColor(_hex_color(options.watermark_color))
        sheet.setFillAlpha(options.watermark_opacity)
        sheet.setFont(font, size)
        sheet.translate(width / 2, height / 2)
        sheet.rotate(options.watermark_angle)
        sheet.drawCentredString(0, -size / 3, text)
        sheet.restoreState()

    if number_text:
        text = drawable_text(number_text, font)
        margin = max(18.0, options.font_size * 2)
        vertical, horizontal = options.position.split("-")
        y = margin if vertical == "bottom" else height - margin - options.font_size * 0.7
        sheet.setFont(font, options.font_size)
        sheet.setFillColorRGB(0.15, 0.15, 0.15)
        if horizontal == "center":
            sheet.drawCentredString(width / 2, y, text)
        elif horizontal == "right":
            sheet.drawRightString(width - margin, y, text)
        else:
            sheet.drawString(margin, y, text)

    sheet.showPage()
    sheet.save()
    return PdfReader(BytesIO(buffer.getvalue())).pages[0]


def stamp_pdf(document: bytes, options: StampOptions) -> bytes:
    """Add page numbers and/or a diagonal text watermark."""
    options.watermark = options.watermark.strip()[:120]
    if not options.page_numbers and not options.watermark:
        raise PdfToolError("Sayfa numarası veya filigran seçin.")
    if options.position not in POSITIONS:
        raise PdfToolError("Geçersiz numara konumu.")
    if options.number_format not in NUMBER_FORMATS:
        raise PdfToolError("Geçersiz numara biçimi.")
    options.font_size = min(max(options.font_size, 6), 48)
    options.watermark_size = min(max(options.watermark_size, 8), 200)
    options.watermark_opacity = min(max(options.watermark_opacity, 0.03), 1)

    reader = _reader(document)
    total = len(reader.pages)
    selected = set(parse_page_range(options.pages or "all", total))
    writer = PdfWriter(clone_from=reader)
    template = NUMBER_FORMATS[options.number_format]
    numbered_total = total - (1 if options.skip_first else 0)

    for index, page in enumerate(writer.pages):
        if index not in selected:
            continue
        number_text = None
        if options.page_numbers and not (options.skip_first and index == 0):
            n = index + options.start_number - (1 if options.skip_first else 0)
            number_text = template.format(
                n=n, total=numbered_total + options.start_number - 1, page=options.page_word
            )
        if number_text is None and not options.watermark:
            continue
        # Draw in the page's visual orientation, whatever its /Rotate value is.
        page.transfer_rotation_to_content()
        box = page.cropbox
        overlay = _overlay(float(box.width), float(box.height), number_text, options)
        from pypdf import Transformation

        page.merge_transformed_page(
            overlay, Transformation().translate(float(box.left), float(box.bottom))
        )
    return _write(writer)


# ───────────── Metadata ─────────────

METADATA_FIELDS = {
    "title": "/Title",
    "author": "/Author",
    "subject": "/Subject",
    "keywords": "/Keywords",
    "creator": "/Creator",
}


def _pdf_date(value) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    return None


def read_metadata(document: Source) -> dict[str, object]:
    reader = _reader(document)
    try:
        return _metadata_of(reader)
    finally:
        close_reader(reader)


def _metadata_of(reader) -> dict[str, object]:
    info = reader.metadata or {}
    result: dict[str, object] = {}
    for key, pdf_key in METADATA_FIELDS.items():
        value = info.get(pdf_key)
        result[key] = str(value) if value is not None else ""
    result["producer"] = str(info.get("/Producer") or "")
    try:
        result["created"] = _pdf_date(info.creation_date) if info else None
        result["modified"] = _pdf_date(info.modification_date) if info else None
    except Exception:  # malformed date strings are common; ignore them
        result["created"] = result["modified"] = None
    result["pages"] = len(reader.pages)
    return result


def write_metadata(document: Source, values: dict[str, str], *, spool: bool = False):
    with engine.open_pdf(document) as pdf:
        info = pdf.docinfo
        for key, pdf_key in METADATA_FIELDS.items():
            if key not in values:
                continue
            value = values[key].strip()[:1000]
            if value:
                info[pdf_key] = value
            elif pdf_key in info:
                del info[pdf_key]
        info["/ModDate"] = datetime.now().strftime("D:%Y%m%d%H%M%S")
        return engine.save_pdf(pdf, spool=spool)


# ───────────── Images → PDF ─────────────

PAGE_SIZES = {"fit": None, "a4": (595.28, 841.89), "letter": (612.0, 792.0)}
MARGINS = {"none": 0.0, "small": 20.0, "large": 48.0}
MAX_IMAGE_PIXELS = 120_000_000


MAX_TIFF_FRAMES = 2000  # pages taken from one multi-page TIFF


def _frame_count(data: Source, name: str) -> int:
    """Pages of an image file: every frame of a multi-page TIFF, one for anything else (GIF and
    animated WebP use their first frame)."""
    try:
        with Image.open(BytesIO(data) if spool_module.is_memory(data) else os.fspath(data)) as im:
            if im.format == "TIFF":
                return min(max(getattr(im, "n_frames", 1), 1), MAX_TIFF_FRAMES)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise PdfToolError(f"{name} okunabilir bir görsel değil.") from exc
    return 1


def _load_image(data: Source, name: str, frame: int = 0) -> tuple[Image.Image, bool]:
    try:
        image = Image.open(BytesIO(data) if spool_module.is_memory(data) else os.fspath(data))
        if image.width * image.height > MAX_IMAGE_PIXELS:  # checked before decoding
            raise PdfToolError(f"{name} çok büyük bir görsel.")
        if frame:
            image.seek(frame)
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise PdfToolError(f"{name} çok büyük bir görsel.")
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise PdfToolError(f"{name} okunabilir bir görsel değil.") from exc
    is_jpeg = image.format == "JPEG"
    transposed = ImageOps.exif_transpose(image)
    rotated = transposed is not image
    image = transposed
    if image.mode in {"RGBA", "LA", "P", "PA"}:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        image = background
    elif image.mode not in {"RGB", "L", "CMYK"}:
        image = image.convert("RGB")
    return image, is_jpeg and not rotated


def images_to_pdf(
    images: list[tuple[str, Source]],
    page_size: str = "fit",
    orientation: str = "auto",
    margin: str = "small",
    *,
    spool: bool = False,
):
    if not images:
        raise PdfToolError("En az bir görsel seçin.")
    if page_size not in PAGE_SIZES or margin not in MARGINS:
        raise PdfToolError("Geçersiz sayfa ayarı.")
    if orientation not in {"auto", "portrait", "landscape"}:
        raise PdfToolError("Geçersiz sayfa ayarı.")

    buffer = spool_module.make_sink(spool)
    try:
        return _draw_images(images, page_size, orientation, margin, buffer)
    except BaseException:
        spool_module.discard_sink(buffer)
        raise


def _draw_images(images, page_size, orientation, margin, buffer):
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    sheet = canvas.Canvas(buffer)
    sheet.setTitle("")
    pad = MARGINS[margin]
    pages = [
        (name, data, frame) for name, data in images for frame in range(_frame_count(data, name))
    ]
    if len(pages) > MAX_TIFF_FRAMES:
        raise PdfToolError(f"Görsellerden en fazla {MAX_TIFF_FRAMES} sayfa oluşturulabilir.")
    for name, data, frame in pages:
        image, passthrough = _load_image(data, name, frame)
        image_w, image_h = image.size
        dpi = image.info.get("dpi", (96, 96))[0] or 96
        dpi = min(max(float(dpi), 72), 600)
        natural_w, natural_h = image_w * 72 / dpi, image_h * 72 / dpi

        if PAGE_SIZES[page_size] is None:
            scale = min(1.0, 1440 / max(natural_w, natural_h))  # cap at 20 inches
            draw_w, draw_h = natural_w * scale, natural_h * scale
            page_w, page_h = draw_w + 2 * pad, draw_h + 2 * pad
        else:
            page_w, page_h = PAGE_SIZES[page_size]
            landscape = orientation == "landscape" or (
                orientation == "auto" and image_w > image_h
            )
            if landscape:
                page_w, page_h = page_h, page_w
            fit = min((page_w - 2 * pad) / natural_w, (page_h - 2 * pad) / natural_h, 1.0)
            draw_w, draw_h = natural_w * fit, natural_h * fit

        if passthrough:
            # embeds the original JPEG untouched
            source = ImageReader(BytesIO(data) if spool_module.is_memory(data) else os.fspath(data))
        elif image.mode == "CMYK" or (image_w * image_h > 4_000_000 and image.mode == "RGB"):
            encoded = BytesIO()
            image.convert("RGB").save(encoded, format="JPEG", quality=92)
            source = ImageReader(BytesIO(encoded.getvalue()))
        else:
            source = ImageReader(image)

        sheet.setPageSize((page_w, page_h))
        sheet.drawImage(
            source, (page_w - draw_w) / 2, (page_h - draw_h) / 2, draw_w, draw_h
        )
        sheet.showPage()
    sheet.save()
    return spool_module.finish_sink(buffer)


# ───────────── PDF → images ─────────────

IMAGE_FORMATS = {"png": "PNG", "jpg": "JPEG"}


def _multipage_tiff(rendered, options, dpi: int, spool: bool):
    """One TIFF from the per-page scratch images, appended page by page (see
    ``image_formats.write_multipage_tiff``); each scratch file is deleted once it is written."""
    from . import image_formats

    target = spool_module.new_path(".tiff")

    def pages():
        for _name, path in rendered:
            with Image.open(path) as image:
                image.load()
                yield image
            os.unlink(path)

    try:
        image_formats.write_multipage_tiff(target, pages(), options, dpi)
        if spool:
            return spool_module.Blob.from_path(target)
        data = target.read_bytes()
    except BaseException:
        spool_module.remove_file(target)
        raise
    spool_module.remove_file(target)
    return data


def pdf_to_images(
    document: Source,
    image_format: str = "png",
    dpi: int = 150,
    pages: str = "all",
    *,
    spool: bool = False,
    quality: int | None = 0,
    lossless: bool = False,
    compression: str = "lzw",
    multipage: bool = False,
    color_mode: str = "color",
    threshold: int | None = 128,
):
    """Render pages to images. Returns (data, extension): one image or a ZIP.

    For a document stored in a file, pages are rendered into a private scratch folder and
    streamed into the ZIP, so even thousands of pages never pile up in memory.

    Formats: PNG, JPG (``quality``), WebP (``quality`` or ``lossless``), TIFF (``compression``
    lzw / deflate / jpeg / none, CCITT G4 for 1-bit pages; ``multipage`` writes ONE TIFF whose
    pages are appended one at a time), BMP and GIF (palette). ``color_mode`` is ``color``,
    ``gray`` or ``bw`` (1-bit, pixels below ``threshold`` turn black).
    """
    from . import image_formats, parallel_tasks, workers
    from .preview import PDFIUM_LOCK

    options = image_formats.normalize(
        image_format, quality=quality, lossless=lossless, compression=compression,
        multipage=multipage, color_mode=color_mode, threshold=threshold,
    )
    image_format = options.format
    if dpi not in {72, 96, 150, 200, 300}:
        raise PdfToolError("Geçersiz çözünürlük.")
    page_count = engine.page_count(document)
    indexes = list(dict.fromkeys(parse_page_range(pages or "all", page_count)))
    digits = max(2, len(str(page_count)))
    on_disk = not spool_module.is_memory(document)

    parallel = workers.should_parallelize(len(indexes))
    chunks = workers.split_chunks(indexes, workers.worker_count() if parallel else 1)
    with ExitStack() as stack:
        # A multi-page TIFF always goes through scratch files, whatever the document size.
        scratch = on_disk or options.multipage
        out_dir = str(stack.enter_context(spool_module.workdir())) if scratch else None
        if parallel:
            # Child processes read the document from a file instead of getting a copy each.
            source = str(stack.enter_context(spool_module.as_path(document)))
        else:
            source = document if not on_disk else str(document)
        batches = workers.run_chunks(
            parallel_tasks.render_pages, chunks, source, image_format, dpi, digits, out_dir,
            None if options.plain else options,
            parallel=parallel, serial_lock=PDFIUM_LOCK,
        )
        rendered_by_page = {
            index: (name, data) for batch in batches for index, name, data in batch
        }
        rendered = [rendered_by_page[index] for index in indexes]

        if options.multipage:
            return _multipage_tiff(rendered, options, dpi, spool), "tiff"
        if len(rendered) == 1:
            data = rendered[0][1]
            if isinstance(data, str):
                with open(data, "rb") as handle:
                    data = handle.read()
            return (spool_module.Blob.from_bytes(data) if spool else data), image_format
        archive = spool_module.make_sink(spool)
        try:
            with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
                for name, data in rendered:
                    if isinstance(data, str):
                        zip_file.write(data, name)
                        os.unlink(data)  # keep the scratch folder small
                    else:
                        zip_file.writestr(name, data)
        except BaseException:
            spool_module.discard_sink(archive)
            raise
        return spool_module.finish_sink(archive), "zip"
