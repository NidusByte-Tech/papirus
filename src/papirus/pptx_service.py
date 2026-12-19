"""PDF -> PowerPoint (roadmap #20) with python-pptx.

Two modes, like PDF -> Word:

* ``fidelity`` ("Keep layout"): every page is rendered with PDFium at the chosen resolution and
  becomes a full-slide picture.
* ``editable``: a slide per page built from the page's parts:
  text      - pdfplumber words, grouped into lines (split at wide gaps) and paragraph blocks; each
              block is one text box (no wrapping, original line breaks, font family, size, bold /
              italic from the font name, fill colour); position is approximate (PowerPoint's own
              line box differs from the PDF's, corrected by ~0.12 em);
  images    - cut out of a text-free PDFium render at their position;
  shapes    - filled / stroked rectangles and straight lines (only when the page's vector
              graphics are all simple: no curves, shadings or form XObjects, at most 400 shapes);
  the rest  - whatever those do not cover (curves, shadings, forms ...) is rendered with text,
              images and simple paths removed and placed as a background picture behind the text
              (omitted when it is blank).
  Pages that cannot be separated safely become one picture: scans (an image covers 80 % of the
  page; an invisible OCR layer would show twice), sideways or rotated text, text inside form
  XObjects, and pages without text. Their text still goes to the notes when ``notes`` is set.

The slide size follows the first selected page (clamped to PowerPoint's 1-56 inch limit); pages
of other sizes are scaled to fit and centred. Speaker notes optionally hold the page's plain text.
"""

from __future__ import annotations

import re
from contextlib import ExitStack
from io import BytesIO

import pypdfium2 as pdfium
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.util import Emu

from . import pptx_tasks, workers
from . import spool as spool_module
from .errors import PdfToolError
from .pdf_service import ensure_not_encrypted
from .preview import PDFIUM_LOCK
from .ranges import parse_page_range

MODES = {"fidelity", "editable"}
DPI_CHOICES = {72, 100, 150, 200, 300}
EMU_PER_POINT = 12700
MIN_SLIDE = 914_400  # 1 inch
MAX_SLIDE = 51_206_400  # 56 inches
INVALID_MODE = "Geçersiz dönüşüm modu seçildi."
INVALID_DPI = "Geçersiz çözünürlük."
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")


def _clean(text: str) -> str:
    return _CONTROL.sub("", text)


def _page_sizes(data: bytes) -> list[tuple[float, float]]:
    pdf = pdfium.PdfDocument(data)
    try:
        sizes = []
        for index in range(len(pdf)):
            page = pdf[index]
            try:
                sizes.append(tuple(float(v) for v in page.get_size()))
            finally:
                page.close()
        return sizes
    finally:
        pdf.close()


def _open(data: bytes) -> None:
    if not data:
        raise PdfToolError("PDF dosyası boş.")
    ensure_not_encrypted(data)


def _slide_frame(width: float, height: float) -> tuple[int, int]:
    """Slide size in EMU for a page of ``width`` x ``height`` points."""
    w, h = width * EMU_PER_POINT, height * EMU_PER_POINT
    factor = 1.0
    if min(w, h) < MIN_SLIDE:
        factor = MIN_SLIDE / min(w, h)
    if max(w, h) * factor > MAX_SLIDE:
        factor = MAX_SLIDE / max(w, h)
    return max(int(w * factor), 1), max(int(h * factor), 1)


def _place(slide_w: int, slide_h: int, width: float, height: float):
    """EMU per point and the offset that centres a page on the slide."""
    k = min(slide_w / width, slide_h / height)
    return k, (slide_w - width * k) / 2, (slide_h - height * k) / 2


def _rgb(color: tuple[int, int, int] | None) -> RGBColor | None:
    return None if color is None else RGBColor(*color)


def _text_box(slide, block: dict, k: float, ox: float, oy: float) -> None:
    first = block["lines"][0]
    size_ref = max(run["size"] for run in first["runs"])
    left = ox + block["x0"] * k
    top = oy + (first["top"] - 0.12 * size_ref) * k
    width = (block["x1"] - block["x0"]) * 1.06 * k + 2 * k
    last = block["lines"][-1]
    height = (last["bottom"] - first["top"] + 0.3 * size_ref) * k
    box = slide.shapes.add_textbox(Emu(int(left)), Emu(int(top)), Emu(int(width)), Emu(int(height)))
    frame = box.text_frame
    frame.word_wrap = False
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    paragraph = frame.paragraphs[0]
    if len(block["lines"]) > 1 and block["pitch"] > 0:
        paragraph.line_spacing = max(0.5, min(3.0, block["pitch"] / (1.2 * size_ref)))
    for number, line in enumerate(block["lines"]):
        if number:
            paragraph.add_line_break()
        for run in line["runs"]:
            piece = paragraph.add_run()
            piece.text = _clean(run["text"])
            font = piece.font
            font.name = run["font"]
            font.size = Emu(int(max(1.0, min(run["size"], 400.0)) * k))
            font.bold = run["bold"]
            font.italic = run["italic"]
            color = _rgb(run["color"])
            if color is not None:
                font.color.rgb = color


def _shape(slide, shape: dict, k: float, ox: float, oy: float) -> None:
    if shape["kind"] == "rect":
        item = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Emu(int(ox + shape["x0"] * k)), Emu(int(oy + shape["top"] * k)),
            Emu(max(int(shape["w"] * k), 1)), Emu(max(int(shape["h"] * k), 1)),
        )
        item.shadow.inherit = False
        if shape["fill"] is not None:
            item.fill.solid()
            item.fill.fore_color.rgb = _rgb(shape["fill"])
        else:
            item.fill.background()
        if shape["line"] is not None:
            item.line.color.rgb = _rgb(shape["line"])
            item.line.width = Emu(max(int(shape["weight"] * k), 1))
        else:
            item.line.fill.background()
        return
    connector = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Emu(int(ox + shape["x0"] * k)), Emu(int(oy + shape["y0"] * k)),
        Emu(int(ox + shape["x1"] * k)), Emu(int(oy + shape["y1"] * k)),
    )
    connector.line.color.rgb = _rgb(shape["line"])
    connector.line.width = Emu(max(int(shape["weight"] * k), 1))


def _picture(slide, path: str, x: float, y: float, w: float, h: float) -> None:
    slide.shapes.add_picture(
        path, Emu(int(x)), Emu(int(y)), Emu(max(int(w), 1)), Emu(max(int(h), 1))
    )


def _page_data(
    data: bytes, indexes: list[int], mode: str, dpi: int, notes: bool, out_dir: str
) -> list[dict]:
    parallel = workers.should_parallelize(len(indexes))
    chunks = workers.split_chunks(indexes, workers.worker_count() if parallel else 1)
    with ExitStack() as stack:
        source = data
        if parallel:
            source = str(stack.enter_context(spool_module.as_path(data)))
        if mode == "fidelity":
            batches = workers.run_chunks(
                pptx_tasks.fidelity_pages, chunks, source, dpi, out_dir, notes,
                parallel=parallel, serial_lock=PDFIUM_LOCK,
            )
            pages = [
                {"index": i, "width": w, "height": h, "background": path, "images": [],
                 "shapes": [], "blocks": [], "text": text}
                for batch in batches for i, w, h, path, text in batch
            ]
        else:
            batches = workers.run_chunks(
                pptx_tasks.editable_pages, chunks, source, dpi, out_dir, notes,
                parallel=parallel, serial_lock=PDFIUM_LOCK,
            )
            pages = [page for batch in batches for page in batch]
    return sorted(pages, key=lambda page: page["index"])


def pdf_to_pptx(
    document: bytes, mode: str = "fidelity", dpi: int = 150, pages: str = "all",
    notes: bool = False,
) -> bytes:
    """Convert (a range of) the pages of a PDF to a .pptx; one slide per page."""
    if mode not in MODES:
        raise PdfToolError(INVALID_MODE)
    try:
        dpi = int(dpi)
    except (TypeError, ValueError):
        raise PdfToolError(INVALID_DPI) from None
    if dpi not in DPI_CHOICES:
        raise PdfToolError(INVALID_DPI)
    _open(document)
    try:
        sizes = _page_sizes(document)
    except Exception as exc:
        raise PdfToolError("Dosya geçerli veya okunabilir bir PDF değil.") from exc
    if not sizes:
        raise PdfToolError("PDF dosyasında sayfa bulunamadı.")
    indexes = list(dict.fromkeys(parse_page_range(pages or "all", len(sizes))))
    presentation = Presentation()
    slide_w, slide_h = _slide_frame(*sizes[indexes[0]])
    presentation.slide_width, presentation.slide_height = Emu(slide_w), Emu(slide_h)
    layout = presentation.slide_layouts[6]  # blank

    with spool_module.workdir() as out_dir:
        page_data = _page_data(document, indexes, mode, dpi, notes, str(out_dir))
        for page in page_data:
            slide = presentation.slides.add_slide(layout)
            k, ox, oy = _place(slide_w, slide_h, page["width"], page["height"])
            if page["background"]:
                _picture(slide, page["background"], ox, oy, page["width"] * k, page["height"] * k)
            for image in page["images"]:
                _picture(
                    slide, image["path"], ox + image["x0"] * k, oy + image["top"] * k,
                    image["w"] * k, image["h"] * k,
                )
            for shape in page["shapes"]:
                _shape(slide, shape, k, ox, oy)
            for block in page["blocks"]:
                _text_box(slide, block, k, ox, oy)
            if notes and page.get("text"):
                slide.notes_slide.notes_text_frame.text = _clean(page["text"])
        output = BytesIO()
        presentation.save(output)
    return output.getvalue()
