"""Page numbers, watermarks, metadata and image conversions."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter

from . import engine
from .errors import PdfToolError
from .fonts import drawable_text, unicode_font
from .pdf_service import _reader, _write
from .ranges import parse_page_range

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


def read_metadata(document: bytes) -> dict[str, object]:
    reader = _reader(document)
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


def write_metadata(document: bytes, values: dict[str, str]) -> bytes:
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
        return engine.save_pdf(pdf)


# ───────────── Images → PDF ─────────────

PAGE_SIZES = {"fit": None, "a4": (595.28, 841.89), "letter": (612.0, 792.0)}
MARGINS = {"none": 0.0, "small": 20.0, "large": 48.0}
MAX_IMAGE_PIXELS = 120_000_000


def _load_image(data: bytes, name: str) -> tuple[Image.Image, bool]:
    try:
        image = Image.open(BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise PdfToolError(f"{name} okunabilir bir görsel değil.") from exc
    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise PdfToolError(f"{name} çok büyük bir görsel.")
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
    images: list[tuple[str, bytes]],
    page_size: str = "fit",
    orientation: str = "auto",
    margin: str = "small",
) -> bytes:
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    if not images:
        raise PdfToolError("En az bir görsel seçin.")
    if page_size not in PAGE_SIZES or margin not in MARGINS:
        raise PdfToolError("Geçersiz sayfa ayarı.")
    if orientation not in {"auto", "portrait", "landscape"}:
        raise PdfToolError("Geçersiz sayfa ayarı.")

    buffer = BytesIO()
    sheet = canvas.Canvas(buffer)
    sheet.setTitle("")
    pad = MARGINS[margin]
    for name, data in images:
        image, passthrough = _load_image(data, name)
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
            source = ImageReader(BytesIO(data))  # embeds the original JPEG untouched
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
    return buffer.getvalue()


# ───────────── PDF → images ─────────────

IMAGE_FORMATS = {"png": "PNG", "jpg": "JPEG"}


def pdf_to_images(
    document: bytes, image_format: str = "png", dpi: int = 150, pages: str = "all"
) -> tuple[bytes, str]:
    """Render pages to images. Returns (data, extension): one image or a ZIP."""
    from . import parallel_tasks, workers
    from .preview import PDFIUM_LOCK

    if image_format not in IMAGE_FORMATS:
        raise PdfToolError("Geçersiz görsel biçimi.")
    if dpi not in {72, 96, 150, 200, 300}:
        raise PdfToolError("Geçersiz çözünürlük.")
    page_count = engine.page_count(document)
    indexes = list(dict.fromkeys(parse_page_range(pages or "all", page_count)))
    digits = max(2, len(str(page_count)))

    parallel = workers.should_parallelize(len(indexes))
    chunks = workers.split_chunks(indexes, workers.worker_count() if parallel else 1)
    if parallel:
        # Child processes read the document from a temp file instead of getting a copy each.
        with tempfile.TemporaryDirectory(prefix="pav-pdf-") as workdir:
            path = os.path.join(workdir, "source.pdf")
            with open(path, "wb") as handle:
                handle.write(document)
            batches = workers.run_chunks(
                parallel_tasks.render_pages, chunks, path, image_format, dpi, digits,
                serial_lock=PDFIUM_LOCK,
            )
    else:
        batches = workers.run_chunks(
            parallel_tasks.render_pages, chunks, document, image_format, dpi, digits,
            parallel=False, serial_lock=PDFIUM_LOCK,
        )
    rendered_by_page = {index: (name, data) for batch in batches for index, name, data in batch}
    rendered = [rendered_by_page[index] for index in indexes]

    if len(rendered) == 1:
        return rendered[0][1], image_format
    archive = BytesIO()
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
        for name, data in rendered:
            zip_file.writestr(name, data)
    return archive.getvalue(), "zip"
