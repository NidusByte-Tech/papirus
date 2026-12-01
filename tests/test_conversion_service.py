from io import BytesIO

from docx import Document
from openpyxl import load_workbook
from pypdf import PdfWriter

from pavrelio.conversion_service import pdf_to_docx, pdf_to_xlsx


def blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_blank_pdf_to_word_produces_valid_docx():
    result = pdf_to_docx(blank_pdf())
    document = Document(BytesIO(result))
    assert "Sayfa 1" in [paragraph.text for paragraph in document.paragraphs]


def test_blank_pdf_to_excel_produces_valid_xlsx():
    result = pdf_to_xlsx(blank_pdf())
    workbook = load_workbook(BytesIO(result))
    assert workbook.sheetnames == ["Sayfa 1"]


def test_fidelity_word_conversion_preserves_page_as_image():
    result = pdf_to_docx(blank_pdf(), mode="fidelity")
    document = Document(BytesIO(result))
    assert len(document.inline_shapes) == 1
