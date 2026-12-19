from __future__ import annotations

import threading
from io import BytesIO

import pypdfium2 as pdfium

from .errors import PdfToolError
from .spool import Source

# PDFium is not thread-safe; every pdfium call in the app goes through this lock.
PDFIUM_LOCK = threading.RLock()

MIN_THUMB_WIDTH = 48
MAX_THUMB_WIDTH = 640


def render_thumbnail(document: Source, page_number: int, width: int = 180) -> bytes:
    """Render one page (1-based) as a JPEG that is ``width`` pixels wide."""
    width = max(MIN_THUMB_WIDTH, min(MAX_THUMB_WIDTH, int(width)))
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(document if isinstance(document, bytes) else str(document))
        except Exception as exc:
            raise PdfToolError("Önizleme için PDF okunamadı.") from exc
        try:
            if page_number < 1 or page_number > len(pdf):
                raise PdfToolError(f"{page_number}. sayfa bulunamadı.")
            page = pdf[page_number - 1]
            try:
                page_width, _page_height = page.get_size()
                scale = width / max(page_width, 1.0)
                bitmap = page.render(scale=scale, draw_annots=True)
                try:
                    image = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            pdf.close()
    output = BytesIO()
    image.save(output, format="JPEG", quality=82, optimize=True)
    return output.getvalue()
