from io import BytesIO
from zipfile import ZipFile

import pytest
from pypdf import PdfReader, PdfWriter

from pavrelio.errors import PdfToolError
from pavrelio.pdf_service import (
    compose_pdfs,
    compress_pdf,
    merge_pdfs,
    organize_pdf,
    split_pdf,
)


def make_pdf(page_count: int, width_offset: int = 0) -> bytes:
    writer = PdfWriter()
    for number in range(page_count):
        writer.add_blank_page(width=100 + width_offset + number, height=200)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def widths(document: bytes) -> list[int]:
    return [int(page.mediabox.width) for page in PdfReader(BytesIO(document)).pages]


def test_merge_keeps_file_and_page_order():
    assert widths(merge_pdfs([make_pdf(2), make_pdf(2, 10)])) == [100, 101, 110, 111]


def test_merge_needs_two_documents():
    with pytest.raises(PdfToolError, match="en az iki"):
        merge_pdfs([make_pdf(1)])


def test_organize_can_remove_reorder_and_duplicate():
    assert widths(organize_pdf(make_pdf(4), "4,2,2")) == [103, 101, 101]


def test_compose_can_insert_pages_from_another_pdf():
    result = compose_pdfs([make_pdf(3), make_pdf(2, 20)], "1:1-2; 2:tümü; 1:3")
    assert widths(result) == [100, 101, 120, 121, 102]


def test_compose_rejects_unknown_source():
    with pytest.raises(PdfToolError, match="2. dosya seçili değil"):
        compose_pdfs([make_pdf(1)], "2:1")


def test_split_returns_one_pdf_per_group():
    archive = split_pdf(make_pdf(4), "1-2;4")
    with ZipFile(BytesIO(archive)) as zip_file:
        assert zip_file.namelist() == ["bolum-01.pdf", "bolum-02.pdf"]
        assert len(PdfReader(BytesIO(zip_file.read("bolum-01.pdf"))).pages) == 2
        assert len(PdfReader(BytesIO(zip_file.read("bolum-02.pdf"))).pages) == 1


def test_invalid_pdf_has_safe_error():
    with pytest.raises(PdfToolError, match="geçerli veya okunabilir"):
        merge_pdfs([b"not a pdf", make_pdf(1)])


def test_compress_returns_a_valid_pdf_with_same_pages():
    result = compress_pdf(make_pdf(3), "balanced")
    assert len(PdfReader(BytesIO(result)).pages) == 3


def test_compress_rejects_unknown_level():
    with pytest.raises(PdfToolError, match="sıkıştırma seviyesi"):
        compress_pdf(make_pdf(1), "maximum")
