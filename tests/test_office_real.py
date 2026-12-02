"""Office -> PDF with a real LibreOffice. Skipped unless soffice is installed (CI installs it on
Linux). PowerPoint is covered with a real .pptx built by python-pptx (a dev-only dependency; a
hand-written minimal .odp crashed LibreOffice 7.3 on Ubuntu 22.04, real files convert fine)."""

import re
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pypdf import PdfReader

from pavrelio import office, spool
from pavrelio.app import app, results
from pavrelio.spool import Blob

SOFFICE = office.find_soffice()
pytestmark = pytest.mark.skipif(SOFFICE is None, reason="LibreOffice (soffice) is not installed")

TURKISH = "Çalışma ğüşıöç"


@pytest.fixture(autouse=True)
def fresh_detection():
    """Other test modules fake soffice; look again at the real machine."""
    office.find_soffice(refresh=True)
NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
    'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
    'office:version="1.2"'
)


def odf(mime: str, body: str) -> bytes:
    """A minimal OpenDocument package (the mimetype entry must come first, stored)."""
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.2">'
        f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    content = (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {NS}>'
        f"<office:body>{body}</office:body></office:document-content>"
    )
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("mimetype", mime, compress_type=ZIP_STORED)
        archive.writestr("META-INF/manifest.xml", manifest, compress_type=ZIP_DEFLATED)
        archive.writestr("content.xml", content, compress_type=ZIP_DEFLATED)
    return output.getvalue()


def odt() -> bytes:
    return odf(
        "application/vnd.oasis.opendocument.text",
        f"<office:text><text:p>{TURKISH}</text:p></office:text>",
    )


def ods() -> bytes:
    cell = (
        '<table:table-cell office:value-type="string">'
        f"<text:p>{TURKISH}</text:p></table:table-cell>"
    )
    return odf(
        "application/vnd.oasis.opendocument.spreadsheet",
        '<office:spreadsheet><table:table table:name="Sayfa1">'
        f"<table:table-row>{cell}</table:table-row></table:table></office:spreadsheet>",
    )


def pptx() -> bytes:
    """A real PowerPoint file (python-pptx, dev-only dependency) with two slides."""
    from pptx import Presentation
    from pptx.util import Cm

    presentation = Presentation()
    for number in (1, 2):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])  # blank layout
        box = slide.shapes.add_textbox(Cm(2), Cm(2), Cm(20), Cm(3))
        box.text_frame.text = f"{TURKISH} {number}"
    output = BytesIO()
    presentation.save(output)
    return output.getvalue()


def docx() -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph(f"{TURKISH} birinci sayfa")
    document.add_page_break()
    document.add_paragraph(f"{TURKISH} ikinci sayfa")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def xlsx() -> bytes:
    workbook = Workbook()
    workbook.active.title = "Birinci"
    workbook.active["A1"] = f"{TURKISH} tablo"
    workbook.create_sheet("İkinci")["A1"] = f"{TURKISH} ikinci sayfa"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def convert(name: str, data: bytes) -> PdfReader:
    blob = Blob.from_bytes(data)
    try:
        (result,) = office.convert_to_pdf([(name, blob)])
    finally:
        blob.close()
    try:
        return PdfReader(BytesIO(result.read()))
    finally:
        result.close()


def text_of(reader: PdfReader) -> str:
    return re.sub(r"\s+", " ", " ".join(page.extract_text() or "" for page in reader.pages))


def has_turkish(text: str) -> bool:
    # Fallback fonts (e.g. Calibri substituted) make PDF text extraction insert spaces between
    # glyphs ("ğ ü şıö ç"), so compare the letters themselves, ignoring whitespace.
    return re.sub(r"\s+", "", TURKISH) in re.sub(r"\s+", "", text)


@pytest.mark.parametrize(
    ("name", "build", "pages"),
    [
        ("belge.docx", docx, 2),
        ("tablo.xlsx", xlsx, 2),  # every sheet is printed
        ("belge.odt", odt, 1),
        ("tablo.ods", ods, 1),
        ("sunum.pptx", pptx, 2),
    ],
)
def test_real_conversion_keeps_pages_and_turkish_text(name, build, pages):
    reader = convert(name, build())
    assert len(reader.pages) == pages
    assert has_turkish(text_of(reader))
    assert spool.spool_files() == []


def test_real_csv_with_semicolons_and_utf8():
    reader = convert("liste.csv", f"Ad;Not\n{TURKISH};5\n".encode())
    text = text_of(reader)
    assert has_turkish(text) and "Not" in text
    assert ";" not in text  # the separator was detected, not printed


def test_real_rtf():
    rtf = rb"{\rtf1\ansi\deff0 {\fonttbl{\f0 Arial;}} Hello Pavrelio\par}"
    assert "Hello Pavrelio" in text_of(convert("not.rtf", rtf))


def test_real_endpoint_merges_in_order():
    app.state.desktop = False
    with TestClient(app) as client:
        response = client.post(
            "/api/convert/office",
            files=[
                ("files", ("a.docx", docx(), "application/octet-stream")),
                ("files", ("b.odt", odt(), "application/octet-stream")),
            ],
            data={"merge": "true"},
        )
    results.clear()
    assert response.status_code == 200, response.text
    reader = PdfReader(BytesIO(response.content))
    assert len(reader.pages) == 3
    assert "birinci sayfa" in (reader.pages[0].extract_text() or "")


def test_real_status_reports_a_version():
    status = office.office_status()
    assert status["available"] is True
    assert re.match(r"\d+\.\d+", str(status["version"])) or status["version"] is None
