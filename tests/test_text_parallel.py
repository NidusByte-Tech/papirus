"""pdfplumber-based tools split across the worker pool (#5): same output as the serial path."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document
from openpyxl import load_workbook
from reportlab.pdfgen import canvas

from pavrelio import bookmarks_detect, conversion_service, extract_service, workers
from pavrelio.redact_search import SearchSpec
from pavrelio.redact_service import find_matches


def text_pdf(pages: int = 4) -> bytes:
    buffer = BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(400, 500))
    for number in range(1, pages + 1):
        sheet.setFont("Helvetica-Bold", 20)
        sheet.drawString(30, 460, f"Chapter {number}")
        sheet.setFont("Helvetica", 10)
        for line in range(12):
            sheet.drawString(30, 430 - line * 14, f"page {number} line {line} secret text here")
        # A ruled 3 x 3 table.
        for row in range(4):
            sheet.line(30, 60 + row * 20, 330, 60 + row * 20)
        for column in range(4):
            sheet.line(30 + column * 100, 60, 30 + column * 100, 120)
        for row in range(3):
            for column in range(3):
                sheet.drawString(35 + column * 100, 66 + row * 20, f"r{row}c{column}p{number}")
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def both(monkeypatch, func):
    """``func()`` serially, then split over two worker processes."""
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    serial = func()
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    jobs = workers._parallel_jobs
    try:
        parallel = func()
    finally:
        workers.shutdown(wait=True)
    assert workers._broken is False
    assert workers._parallel_jobs > jobs, "the parallel run did not use worker processes"
    return serial, parallel


@pytest.fixture(scope="module")
def document():
    return text_pdf(4)


def test_text_matches(monkeypatch, document):
    serial, parallel = both(monkeypatch, lambda: extract_service.extract_text(document))
    assert serial == parallel
    text = parallel.decode()
    assert text.index("Sayfa 1") < text.index("Sayfa 4") and "page 3 line 7" in text


def test_tables_match(monkeypatch, document):
    serial, parallel = both(monkeypatch, lambda: extract_service.extract_tables(document))
    with ZipFile(BytesIO(serial)) as a, ZipFile(BytesIO(parallel)) as b:
        assert a.namelist() == b.namelist() and len(a.namelist()) == 4
        assert all(a.read(name) == b.read(name) for name in a.namelist())


def test_headings_match(monkeypatch, document):
    serial, parallel = both(monkeypatch, lambda: bookmarks_detect.detect_headings(document))
    assert serial == parallel
    assert [item["title"] for item in parallel["headings"]][:2] == ["Chapter 1", "Chapter 2"]


def _cells(data: bytes):
    book = load_workbook(BytesIO(data))
    return [(sheet.title, [list(row) for row in sheet.iter_rows(values_only=True)])
            for sheet in book.worksheets]


def test_excel_matches(monkeypatch, document):
    serial, parallel = both(monkeypatch, lambda: conversion_service.pdf_to_xlsx(document))
    assert _cells(serial) == _cells(parallel)


def _paragraphs(data: bytes):
    return [paragraph.text for paragraph in Document(BytesIO(data)).paragraphs]


def test_word_matches(monkeypatch, document):
    serial, parallel = both(monkeypatch, lambda: conversion_service.pdf_to_docx(document))
    assert _paragraphs(serial) == _paragraphs(parallel)
    assert any("page 2 line 5 secret text here" in text for text in _paragraphs(parallel))


def test_word_merges_runs_of_the_same_look(document):
    out = Document(BytesIO(conversion_service.pdf_to_docx(text_pdf(1))))
    line = next(p for p in out.paragraphs if "line 0 secret" in p.text)
    # One run per look (plus the line-break runs), not one per word.
    texts = [run.text for run in line.runs if run.text]
    assert "page 1 line 0 secret text here" in texts


def test_redaction_cross_check_matches(monkeypatch, document):
    spec = SearchSpec(("secret",), True, False, False, ())
    serial, parallel = both(monkeypatch, lambda: find_matches(document, spec))
    assert serial["warnings"] == parallel["warnings"] == []
    assert len(parallel["matches"]) == 4 * 12


def test_non_turkish_languages_get_english_page_labels(document):
    text = extract_service.extract_text(document, pages="1", language="de").decode()
    assert text.startswith("--- Page 1 ---")


def test_map_pages_small_jobs_stay_serial(monkeypatch):
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    jobs = workers._parallel_jobs
    from pavrelio import text_tasks

    result = workers.map_pages(text_tasks.page_texts, text_pdf(2), [1, 0])
    assert sorted(result) == [0, 1] and "page 2" in result[1]
    assert workers._parallel_jobs == jobs
