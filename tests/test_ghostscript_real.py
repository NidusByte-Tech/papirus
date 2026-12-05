"""PDF/A with a real Ghostscript. Skipped unless Ghostscript 9.55+ is installed (CI installs it on
Linux with ``apt-get install ghostscript``)."""

from io import BytesIO

import pikepdf
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from pavrelio import ghostscript, spool
from pavrelio.app import app, results

pytestmark = pytest.mark.skipif(
    ghostscript.find_ghostscript() is None, reason="Ghostscript 9.55+ is not installed"
)


@pytest.fixture(autouse=True)
def fresh_detection():
    """Other test modules fake gs; look again at the real machine."""
    ghostscript.find_ghostscript(refresh=True)


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def text_pdf(javascript=False) -> bytes:
    output = BytesIO()
    page = canvas.Canvas(output, pagesize=(300, 300))
    page.setFont("Helvetica", 18)  # a standard, non-embedded font: Ghostscript must embed it
    page.drawString(30, 200, "Merhaba PDF/A world")
    page.showPage()
    page.save()
    if not javascript:
        return output.getvalue()
    with pikepdf.open(BytesIO(output.getvalue())) as pdf:
        pdf.Root.OpenAction = pikepdf.Dictionary(
            S=pikepdf.Name.JavaScript, JS=pikepdf.String("app.alert(1)")
        )
        result = BytesIO()
        pdf.save(result)
        return result.getvalue()


@pytest.mark.parametrize("level,part", [("1b", 1), ("2b", 2), ("3b", 3)])
def test_real_conversion_passes_the_self_check(client, level, part):
    response = client.post(
        "/api/pdfa", files={"file": ("a.pdf", text_pdf(), "application/pdf")}, data={"level": level}
    )
    assert response.status_code == 200, response.text
    import json

    report = json.loads(response.headers["x-pavrelio-pdfa"])
    assert report["part"] == part and report["conformance"] == "B"
    assert report["output_intent"] is True and report["encrypted"] is False
    assert report["unembedded_fonts"] == 0  # Helvetica was embedded
    text = PdfReader(BytesIO(response.content)).pages[0].extract_text()
    assert "PDF/A" in text
    assert spool.spool_files() == []


def test_real_conversion_removes_javascript(client):
    response = client.post(
        "/api/pdfa", files={"file": ("a.pdf", text_pdf(javascript=True), "application/pdf")}
    )
    assert response.status_code == 200, response.text
    with pikepdf.open(BytesIO(response.content)) as pdf:
        assert "/OpenAction" not in pdf.Root or "/JS" not in pdf.Root.OpenAction
        assert ghostscript._scan_objects(pdf)[0] == 0


def test_real_conversion_of_a_path_with_unusual_characters(tmp_path, monkeypatch):
    """The private work folder may contain spaces, parentheses and non-ASCII letters."""
    odd = tmp_path / "Çalışma (kopya) 1"
    odd.mkdir()
    monkeypatch.setattr(spool, "spool_dir", lambda: odd)
    blob = spool.Blob.from_bytes(text_pdf())
    try:
        result, report = ghostscript.convert_to_pdfa(blob, "2b")
        result.close()
    finally:
        blob.close()
    assert report["part"] == 2
