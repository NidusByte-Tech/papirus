"""Top-level, picklable task functions executed by ``workers`` (in a child process or inline).

Every task takes its chunk of work first and reads the document from ``source`` - either
raw bytes (inline) or the path of a file (child processes and large documents, so the
document is not pickled once per worker nor loaded into memory). Keep imports lazy and never
import the GUI modules here.
"""

from __future__ import annotations

import os
from io import BytesIO


def resample_images(
    items: list[tuple[tuple[int, int], int | None, int | None]],
    source: bytes | str,
    quality: int,
    grayscale: bool = False,
) -> list[tuple[tuple[int, int], bytes, int, int, bool, bool, int]]:
    """Recompress image XObjects as JPEG.

    ``items`` are ``(object id, max width, max height)``; the image is shrunk to fit that box
    (never enlarged), ``None`` leaves its size alone. Returns ``(id, jpeg, width, height,
    grayscale, downsampled, original_size)`` for every image that got smaller; images that
    cannot be decoded are left alone.
    """
    import pikepdf
    from pikepdf import PdfImage
    from PIL import Image

    stream = BytesIO(source) if isinstance(source, bytes) else source
    results = []
    with pikepdf.open(stream) as pdf:
        for object_id, max_width, max_height in items:
            try:
                obj = pdf.get_object(object_id)
                original_size = len(obj.read_raw_bytes())
                image = PdfImage(obj).as_pil_image()
                image.load()
                original_dimensions = image.size
                if max_width and max_height and (
                    image.width > max_width or image.height > max_height
                ):
                    image.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
                if image.mode not in {"RGB", "L"}:
                    background = Image.new("RGB", image.size, "white")
                    if "A" in image.getbands():
                        background.paste(image, mask=image.getchannel("A"))
                    else:
                        background.paste(image.convert("RGB"))
                    image = background
                if grayscale and image.mode != "L":
                    image = image.convert("L")
                encoded = BytesIO()
                image.save(encoded, format="JPEG", quality=quality)
                data = encoded.getvalue()
                if len(data) < original_size:
                    results.append((
                        object_id, data, image.width, image.height, image.mode == "L",
                        image.size != original_dimensions, original_size,
                    ))
            except Exception:
                continue
    return results


def content_fractions(
    image, threshold: int = 245, min_run: int = 3
) -> tuple[float, float, float, float] | None:
    """Bounding box of the non-white pixels of a grayscale image as fractions (left, top,
    right, bottom). Rows and columns need at least ``min_run`` dark pixels so isolated specks
    of noise are ignored (a page with nothing else falls back to single pixels)."""
    width, height = image.size
    table = [255 if value < threshold else 0 for value in range(256)]
    data = image.point(table).tobytes()
    rows = [data[y * width:(y + 1) * width].count(255) for y in range(height)]
    columns = [data[x::width].count(255) for x in range(width)]
    for need in (min_run, 1):
        ys = [y for y, count in enumerate(rows) if count >= need]
        xs = [x for x, count in enumerate(columns) if count >= need]
        if ys and xs:
            return xs[0] / width, ys[0] / height, (xs[-1] + 1) / width, (ys[-1] + 1) / height
    return None


def detect_content_boxes(
    indexes: list[int], source: bytes | str, dpi: int = 50
) -> list[tuple[int, tuple[float, float, float, float] | None]]:
    """Render pages (0-based) at a low resolution and find where their content is."""
    import pypdfium2 as pdfium

    found = []
    pdf = pdfium.PdfDocument(source)
    try:
        for index in indexes:
            page = pdf[index]
            try:
                width, height = page.get_size()
                scale = min(dpi / 72, 2000 / max(width, height, 1.0))
                bitmap = page.render(scale=scale, draw_annots=True)
                try:
                    image = bitmap.to_pil().convert("L")
                finally:
                    bitmap.close()
            finally:
                page.close()
            found.append((index, content_fractions(image)))
    finally:
        pdf.close()
    return found


def render_pages(
    indexes: list[int],
    source: bytes | str,
    image_format: str,
    dpi: int,
    digits: int,
    out_dir: str | None = None,
    options=None,
) -> list[tuple[int, str, bytes | str]]:
    """Render pages (0-based ``indexes``) with PDFium. Returns (index, file name, data).

    With ``out_dir`` every image is written there and the third item is its path instead of
    the bytes, so a document with thousands of pages never piles up in memory.

    ``options`` (``image_formats.ImageOptions``) selects WebP / TIFF / BMP / GIF and the colour
    mode; with ``options.multipage`` each page is stored as a lossless PNG (``.png``) for the
    multi-page TIFF writer. PNG/JPG without options are saved exactly as before.
    """
    import pypdfium2 as pdfium

    if options is not None and not options.plain:
        return _render_with_options(indexes, source, dpi, digits, out_dir, options)

    formats = {"png": "PNG", "jpg": "JPEG"}
    rendered = []
    pdf = pdfium.PdfDocument(source)
    try:
        for index in indexes:
            page = pdf[index]
            try:
                bitmap = page.render(scale=dpi / 72, draw_annots=True)
                try:
                    image = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
            name = f"{index + 1:0{digits}d}.{image_format}"
            save_args = {"quality": 90, "optimize": True} if image_format == "jpg" else {}
            if out_dir is not None:
                target = os.path.join(out_dir, name)
                image.save(target, format=formats[image_format], dpi=(dpi, dpi), **save_args)
                rendered.append((index, name, target))
                continue
            output = BytesIO()
            image.save(output, format=formats[image_format], dpi=(dpi, dpi), **save_args)
            rendered.append((index, name, output.getvalue()))
    finally:
        pdf.close()
    return rendered


def _render_with_options(indexes, source, dpi, digits, out_dir, options):
    """``render_pages`` for the extra formats and colour modes (see ``image_formats``)."""
    import pypdfium2 as pdfium

    from . import image_formats

    rendered = []
    pdf = pdfium.PdfDocument(source)
    try:
        for index in indexes:
            page = pdf[index]
            try:
                bitmap = page.render(scale=dpi / 72, draw_annots=True)
                try:
                    image = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
            extension = "png" if options.multipage else options.extension
            name = f"{index + 1:0{digits}d}.{extension}"
            if options.multipage:
                if out_dir is None:
                    raise ValueError("multi-page output needs a scratch folder")
                target = os.path.join(out_dir, name)
                image_formats.intermediate(image, options, target, dpi)
                rendered.append((index, name, target))
            elif out_dir is not None:
                target = os.path.join(out_dir, name)
                image_formats.encode(image, target, options, dpi)
                rendered.append((index, name, target))
            else:
                output = BytesIO()
                image_formats.encode(image, output, options, dpi)
                rendered.append((index, name, output.getvalue()))
    finally:
        pdf.close()
    return rendered
