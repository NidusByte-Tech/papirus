from __future__ import annotations

import re
from io import BytesIO

import pdfplumber
import pypdfium2 as pdfium
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.shared import Inches, Pt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .errors import PdfToolError
from .pdf_service import ensure_not_encrypted

VALID_CONVERSION_MODES = {"editable", "fidelity"}


def _open_pdf(document: bytes):
    if not document:
        raise PdfToolError("PDF dosyası boş.")
    ensure_not_encrypted(document)
    try:
        return pdfplumber.open(BytesIO(document))
    except Exception as exc:
        raise PdfToolError("Dosya geçerli veya okunabilir bir PDF değil.") from exc


def _open_render_document(document: bytes) -> pdfium.PdfDocument:
    if not document:
        raise PdfToolError("PDF dosyası boş.")
    ensure_not_encrypted(document)
    try:
        pdf = pdfium.PdfDocument(document)
        if len(pdf) == 0:
            pdf.close()
            raise PdfToolError("PDF dosyasında sayfa bulunamadı.")
        return pdf
    except PdfToolError:
        raise
    except Exception as exc:
        raise PdfToolError("Dosya geçerli veya okunabilir bir PDF değil.") from exc


def _validate_mode(mode: str) -> str:
    if mode not in VALID_CONVERSION_MODES:
        raise PdfToolError("Geçersiz dönüşüm modu seçildi.")
    return mode


def _inside_region(bbox: tuple[float, ...], regions: list[tuple[float, ...]]) -> bool:
    center_x = (bbox[0] + bbox[2]) / 2
    center_y = (bbox[1] + bbox[3]) / 2
    return any(
        x0 <= center_x <= x1 and top <= center_y <= bottom
        for x0, top, x1, bottom in regions
    )


def _table_data(page) -> list[tuple[tuple[float, ...], list[list[str | None]]]]:
    tables = []
    try:
        for table in page.find_tables():
            data = table.extract()
            if data:
                tables.append((tuple(table.bbox), data))
    except Exception:
        for number, data in enumerate(page.extract_tables() or []):
            if data:
                tables.append(((0.0, float(number), float(page.width), float(number + 1)), data))
    return tables


def _render_page(page, scale: float = 2.0):
    bitmap = page.render(scale=scale, rev_byteorder=True, draw_annots=True)
    try:
        return bitmap.to_pil().copy()
    finally:
        bitmap.close()


def _text_blocks(page, table_regions: list[tuple[float, ...]]) -> list[dict]:
    try:
        words = page.extract_words(
            use_text_flow=True,
            keep_blank_chars=False,
            extra_attrs=["fontname", "size"],
        )
    except Exception:
        words = page.extract_words(use_text_flow=True, keep_blank_chars=False)
    words = [
        word
        for word in words
        if not _inside_region(
            (word["x0"], word["top"], word["x1"], word["bottom"]), table_regions
        )
    ]
    lines: list[list[dict]] = []
    for word in sorted(words, key=lambda item: (round(item["top"], 1), item["x0"])):
        if not lines or abs(lines[-1][0]["top"] - word["top"]) > 2.5:
            lines.append([word])
        else:
            lines[-1].append(word)

    blocks = []
    for line in lines:
        line.sort(key=lambda item: item["x0"])
        spans = []
        for index, word in enumerate(line):
            suffix = " " if index < len(line) - 1 else ""
            spans.append(
                {
                    "text": f"{word['text']}{suffix}",
                    "font": word.get("fontname", ""),
                    "size": word.get("size", 10),
                    "flags": 0,
                }
            )
        blocks.append(
            {
                "bbox": (
                    min(word["x0"] for word in line),
                    min(word["top"] for word in line),
                    max(word["x1"] for word in line),
                    max(word["bottom"] for word in line),
                ),
                "lines": [{"spans": spans}],
            }
        )
    return blocks


def _image_blocks(page, rendered_page, scale: float = 2.0) -> list[dict]:
    blocks = []
    for image in page.images:
        try:
            bbox = (
                float(image["x0"]),
                float(image["top"]),
                float(image["x1"]),
                float(image["bottom"]),
            )
            crop_box = tuple(max(0, round(value * scale)) for value in bbox)
            cropped = rendered_page.crop(crop_box)
            if cropped.width < 2 or cropped.height < 2:
                continue
            image_data = BytesIO()
            cropped.save(image_data, format="PNG", optimize=True)
            blocks.append({"bbox": bbox, "image": image_data.getvalue()})
        except Exception:
            continue
    return blocks


def _add_docx_table(document: Document, rows: list[list[str | None]]) -> None:
    column_count = max((len(row) for row in rows), default=0)
    if not rows or not column_count:
        return
    table = document.add_table(rows=len(rows), cols=column_count)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    for row_index, row in enumerate(rows):
        for column_index in range(column_count):
            value = str(row[column_index] or "") if column_index < len(row) else ""
            table.cell(row_index, column_index).text = value


def _add_docx_text_block(document: Document, block: dict) -> bool:
    lines = block.get("lines", [])
    if not lines:
        return False
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(4)
    wrote_text = False
    for line_index, line in enumerate(lines):
        if line_index:
            paragraph.add_run().add_break()
        for span in line.get("spans", []):
            text = span.get("text", "")
            if not text:
                continue
            run = paragraph.add_run(text)
            font_name = span.get("font", "").lower()
            flags = int(span.get("flags", 0))
            run.bold = bool(flags & 16) or "bold" in font_name
            run.italic = bool(flags & 2) or "italic" in font_name
            run.font.size = Pt(min(max(float(span.get("size", 10)), 7), 30))
            wrote_text = True
    if not wrote_text:
        paragraph._element.getparent().remove(paragraph._element)
    return wrote_text


def _pdf_to_docx_editable(document: bytes) -> bytes:
    output_document = Document()
    for section in output_document.sections:
        section.top_margin = Inches(0.55)
        section.bottom_margin = Inches(0.55)
        section.left_margin = Inches(0.6)
        section.right_margin = Inches(0.6)

    render_pdf = _open_render_document(document)
    try:
        with _open_pdf(document) as layout_pdf:
            for page_number, (render_page, layout_page) in enumerate(
                zip(render_pdf, layout_pdf.pages, strict=False), start=1
            ):
                output_document.add_heading(f"Sayfa {page_number}", level=1)
                tables = _table_data(layout_page)
                table_regions = [bbox for bbox, _rows in tables]
                content: list[tuple[float, str, object]] = []
                for bbox, rows in tables:
                    content.append((bbox[1], "table", rows))
                for block in _text_blocks(layout_page, table_regions):
                    content.append((block["bbox"][1], "text", block))
                if layout_page.images:
                    rendered_page = _render_page(render_page)
                    for block in _image_blocks(layout_page, rendered_page):
                        content.append((block["bbox"][1], "image", block))

                added = False
                for _position, kind, value in sorted(content, key=lambda item: item[0]):
                    if kind == "table":
                        _add_docx_table(output_document, value)
                        added = True
                    elif kind == "text":
                        added = _add_docx_text_block(output_document, value) or added
                    elif kind == "image":
                        block = value
                        try:
                            width_points = max(36.0, float(block["bbox"][2] - block["bbox"][0]))
                            output_document.add_picture(
                                BytesIO(block["image"]), width=Inches(min(width_points / 72, 6.8))
                            )
                            added = True
                        except Exception:
                            continue

                if not added:
                    output_document.add_paragraph(
                        "[Bu sayfada çıkarılabilir içerik bulunamadı]"
                    )
                if page_number < len(render_pdf):
                    output_document.add_page_break()
    finally:
        render_pdf.close()

    output = BytesIO()
    output_document.save(output)
    return output.getvalue()


def _pdf_to_docx_fidelity(document: bytes) -> bytes:
    output_document = Document()
    render_pdf = _open_render_document(document)
    try:
        first_page = render_pdf[0]
        page_width, page_height = first_page.get_size()
        page_margin = Pt(6)
        for section in output_document.sections:
            section.page_width = Pt(page_width)
            section.page_height = Pt(page_height)
            section.top_margin = page_margin
            section.bottom_margin = page_margin
            section.left_margin = page_margin
            section.right_margin = page_margin
        normal_style = output_document.styles["Normal"]
        normal_style.paragraph_format.space_before = Pt(0)
        normal_style.paragraph_format.space_after = Pt(0)
        for page_number, page in enumerate(render_pdf, start=1):
            rendered_page = _render_page(page)
            image_data = BytesIO()
            rendered_page.save(image_data, format="PNG", optimize=True)
            output_document.add_picture(
                BytesIO(image_data.getvalue()), width=Pt(page_width - 12)
            )
            if page_number < len(render_pdf):
                output_document.add_page_break()
    finally:
        render_pdf.close()

    output = BytesIO()
    output_document.save(output)
    return output.getvalue()


def pdf_to_docx(document: bytes, mode: str = "editable") -> bytes:
    """Convert a PDF to DOCX using editable extraction or page-perfect rendering."""
    return (
        _pdf_to_docx_fidelity(document)
        if _validate_mode(mode) == "fidelity"
        else _pdf_to_docx_editable(document)
    )


def _safe_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _style_worksheet(sheet) -> None:
    header_fill = PatternFill("solid", fgColor="1E201B")
    header_font = Font(color="FFFFFF", bold=True)
    border = Border(bottom=Side(style="thin", color="D7D4CB"))
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for row in sheet.iter_rows():
        for cell in row:
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for column_index in range(1, sheet.max_column + 1):
        longest = max(
            (
                len(str(sheet.cell(row, column_index).value or ""))
                for row in range(1, sheet.max_row + 1)
            ),
            default=8,
        )
        sheet.column_dimensions[get_column_letter(column_index)].width = min(
            max(longest + 2, 10), 45
        )
    if sheet.max_row > 1:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions


def _unique_sheet_title(workbook: Workbook, title: str) -> str:
    clean_title = re.sub(r"[\\/*?:\[\]]", "-", title)[:31] or "Sayfa"
    candidate = clean_title
    suffix = 2
    while candidate in workbook.sheetnames:
        ending = f"-{suffix}"
        candidate = f"{clean_title[:31 - len(ending)]}{ending}"
        suffix += 1
    return candidate


def pdf_to_xlsx(document: bytes) -> bytes:
    """Extract detected tables into styled worksheets with a text fallback."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    with _open_pdf(document) as pdf:
        if not pdf.pages:
            raise PdfToolError("PDF dosyasında sayfa bulunamadı.")
        for page_number, page in enumerate(pdf.pages, start=1):
            tables = _table_data(page)
            if tables:
                for table_number, (_bbox, rows) in enumerate(tables, start=1):
                    title = _unique_sheet_title(workbook, f"S{page_number}-Tablo{table_number}")
                    sheet = workbook.create_sheet(title=title)
                    for row in rows:
                        sheet.append([_safe_cell(cell or "") for cell in row])
                    _style_worksheet(sheet)
            else:
                title = _unique_sheet_title(workbook, f"Sayfa {page_number}")
                sheet = workbook.create_sheet(title=title)
                text = page.extract_text(layout=True) or ""
                for line in text.splitlines():
                    if line.strip():
                        sheet.append([_safe_cell(line.strip())])
                if not text.strip():
                    sheet.append(["Bu sayfada çıkarılabilir veri bulunamadı"])
                _style_worksheet(sheet)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
