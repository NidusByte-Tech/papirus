"""Per-page pdfplumber tasks run by ``workers.map_pages`` (in child processes or inline).

pdfplumber is pure Python and spends ~0.1-0.2 s per text page building its character objects, so
text / table extraction, PDF → Excel / Word and heading detection are split across the worker
pool page by page (#5). Every task takes its chunk of 0-based page indexes first, then ``source``
(raw bytes inline, or the path of a file in child processes) and returns ``[(index, value)]``.
Values are plain data (str, float, tuples, dicts, bytes) so they pickle cheaply. Keep imports
lazy and never import the GUI modules here.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any


def _plumber(source: bytes | str):
    import pdfplumber

    return pdfplumber.open(BytesIO(source) if isinstance(source, (bytes, bytearray)) else source)


def table_data(page) -> list[tuple[tuple[float, ...], list[list[str | None]]]]:
    """Tables of a pdfplumber page as ``[(bbox, rows)]`` (shared by PDF → Excel / Word and table
    extraction)."""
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


def page_texts(indexes: list[int], source: bytes | str, layout: bool = False):
    """``(index, text)``; ``text`` is None when pdfplumber cannot read the page."""
    result: list[tuple[int, str | None]] = []
    with _plumber(source) as pdf:
        for index in indexes:
            page = pdf.pages[index]
            try:
                text: str | None = page.extract_text(layout=layout) or ""
            except Exception:  # noqa: BLE001 - reported by the caller
                text = None
            finally:
                page.flush_cache()
            result.append((index, text))
    return result


def page_tables(indexes: list[int], source: bytes | str):
    result = []
    with _plumber(source) as pdf:
        for index in indexes:
            page = pdf.pages[index]
            try:
                result.append((index, table_data(page)))
            finally:
                page.flush_cache()
    return result


def page_sheets(indexes: list[int], source: bytes | str):
    """PDF → Excel: ``(index, (tables, text))``; ``text`` (layout text) only for pages without
    tables, else None."""
    result: list[tuple[int, tuple[list, str | None]]] = []
    with _plumber(source) as pdf:
        for index in indexes:
            page = pdf.pages[index]
            try:
                tables = table_data(page)
                text = None if tables else (page.extract_text(layout=True) or "")
            finally:
                page.flush_cache()
            result.append((index, (tables, text)))
    return result


def page_heading_lines(indexes: list[int], source: bytes | str):
    """Heading detection: ``(index, (page height, lines))``."""
    from .bookmarks_detect import _page_lines

    result = []
    with _plumber(source) as pdf:
        for index in indexes:
            page = pdf.pages[index]
            try:
                result.append((index, (float(page.height), _page_lines(page))))
            finally:
                page.flush_cache()
    return result


def page_docx_content(indexes: list[int], source: bytes | str):
    """PDF → Word (editable): ``(index, [(top, kind, value)])`` sorted top to bottom, where
    ``kind`` is ``table`` (rows), ``text`` (a text block) or ``image`` (a block with PNG bytes)."""
    import pypdfium2 as pdfium

    from .conversion_service import _image_blocks, _render_page, _text_blocks

    result: list[tuple[int, list[tuple[float, str, Any]]]] = []
    render_pdf = pdfium.PdfDocument(source)
    try:
        with _plumber(source) as pdf:
            for index in indexes:
                layout_page = pdf.pages[index]
                try:
                    tables = table_data(layout_page)
                    content: list[tuple[float, str, Any]] = [
                        (bbox[1], "table", rows) for bbox, rows in tables
                    ]
                    regions = [bbox for bbox, _rows in tables]
                    content += [
                        (block["bbox"][1], "text", block)
                        for block in _text_blocks(layout_page, regions)
                    ]
                    if layout_page.images:
                        rendered = _render_page(render_pdf[index])
                        content += [
                            (block["bbox"][1], "image", block)
                            for block in _image_blocks(layout_page, rendered)
                        ]
                finally:
                    layout_page.flush_cache()
                content.sort(key=lambda item: item[0])
                result.append((index, content))
    finally:
        render_pdf.close()
    return result
