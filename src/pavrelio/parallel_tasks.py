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
    object_ids: list[tuple[int, int]], source: bytes | str, quality: int, max_dimension: int
) -> list[tuple[tuple[int, int], bytes, int, int, bool]]:
    """Recompress image XObjects as JPEG. Returns (id, jpeg, width, height, grayscale) for
    every image that got smaller; images that cannot be decoded are left alone."""
    import pikepdf
    from pikepdf import PdfImage
    from PIL import Image

    stream = BytesIO(source) if isinstance(source, bytes) else source
    results = []
    with pikepdf.open(stream) as pdf:
        for object_id in object_ids:
            try:
                obj = pdf.get_object(object_id)
                original_size = len(obj.read_raw_bytes())
                image = PdfImage(obj).as_pil_image()
                image.load()
                if max(image.size) > max_dimension:
                    image.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
                if image.mode not in {"RGB", "L"}:
                    background = Image.new("RGB", image.size, "white")
                    if "A" in image.getbands():
                        background.paste(image, mask=image.getchannel("A"))
                    else:
                        background.paste(image.convert("RGB"))
                    image = background
                encoded = BytesIO()
                image.save(encoded, format="JPEG", quality=quality)
                data = encoded.getvalue()
                if len(data) < original_size:
                    results.append(
                        (object_id, data, image.width, image.height, image.mode == "L")
                    )
            except Exception:
                continue
    return results


def render_pages(
    indexes: list[int],
    source: bytes | str,
    image_format: str,
    dpi: int,
    digits: int,
    out_dir: str | None = None,
) -> list[tuple[int, str, bytes | str]]:
    """Render pages (0-based ``indexes``) with PDFium. Returns (index, file name, data).

    With ``out_dir`` every image is written there and the third item is its path instead of
    the bytes, so a document with thousands of pages never piles up in memory.
    """
    import pypdfium2 as pdfium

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
