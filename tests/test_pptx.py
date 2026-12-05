"""PDF -> PowerPoint (roadmap #20), plus the new batch operations."""

import io
import json
import time
import zipfile

import pikepdf
import pytest
from fastapi.testclient import TestClient
from forms_helpers import make_form
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from pavrelio import batch_service, fonts, i18n, pptx_service, spool, workers
from pavrelio.app import app, batches, results
from pavrelio.errors import PdfToolError
from pavrelio.security_service import encrypt_pdf

EMU = 12700


def make_pdf(pages=2, size=(595, 842), unicode_text=True) -> bytes:
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=size)
    font = fonts.unicode_font() if unicode_text else "Helvetica"
    for number in range(1, pages + 1):
        height = size[1]
        sheet.setFillColorRGB(0.9, 0.9, 0.5)
        sheet.rect(40, height - 200, 200, 60, fill=1, stroke=1)
        sheet.setFont("Helvetica-Bold", 20)
        sheet.setFillColorRGB(0.1, 0.2, 0.6)
        sheet.drawString(50, height - 60, f"Title {number}")
        sheet.setFont(font, 11)
        sheet.setFillColorRGB(0, 0, 0)
        for row in range(4):
            sheet.drawString(50, height - 100 - row * 14, f"Başlık satırı numara {row} ığüşİ")
        sheet.drawImage(ImageReader(Image.new("RGB", (80, 60), (200, 30, 30))), 300,
                        height - 340, 120, 90)
        sheet.line(50, height - 400, 300, height - 400)
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def shapes_of(slide, kind):
    return [shape for shape in slide.shapes if shape.shape_type == kind]


def convert(data, **options):
    return Presentation(io.BytesIO(pptx_service.pdf_to_pptx(data, **options)))


def test_keep_layout_makes_a_picture_slide_per_page():
    deck = convert(make_pdf(3), mode="fidelity", dpi=100)
    assert len(deck.slides) == 3
    assert deck.slide_width / deck.slide_height == pytest.approx(595 / 842, rel=1e-3)
    for slide in deck.slides:
        pictures = shapes_of(slide, MSO_SHAPE_TYPE.PICTURE)
        assert len(pictures) == 1 and len(slide.shapes) == 1
        assert pictures[0].width == deck.slide_width and pictures[0].height == deck.slide_height
    picture = shapes_of(deck.slides[0], MSO_SHAPE_TYPE.PICTURE)[0]
    assert Image.open(io.BytesIO(picture.image.blob)).size == (827, 1170)  # 100 dpi


def test_editable_slides_hold_real_text_images_and_shapes():
    deck = convert(make_pdf(2), mode="editable", dpi=100)
    assert len(deck.slides) == 2
    slide = deck.slides[0]
    boxes = shapes_of(slide, MSO_SHAPE_TYPE.TEXT_BOX)
    text = "\n".join(box.text_frame.text for box in boxes)
    assert "Title 1" in text and "Başlık satırı numara 2 ığüşİ" in text
    heading = next(box for box in boxes if "Title 1" in box.text_frame.text)
    run = heading.text_frame.paragraphs[0].runs[0]
    assert run.font.bold is True and run.font.size.pt == pytest.approx(20, abs=0.5)
    assert str(run.font.color.rgb) == "1A3399"
    assert heading.left == pytest.approx(50 * EMU, abs=EMU)
    assert heading.top == pytest.approx(41.7 * EMU, abs=3 * EMU)  # baseline 60 pt - ascent
    paragraph = next(box for box in boxes if "numara 0" in box.text_frame.text)
    assert len(paragraph.text_frame.paragraphs) == 1  # four lines, one text box, line breaks
    pictures = shapes_of(slide, MSO_SHAPE_TYPE.PICTURE)
    assert len(pictures) == 1  # the image, not a page-sized background
    assert pictures[0].width == pytest.approx(120 * EMU, abs=2 * EMU)
    assert pictures[0].left == pytest.approx(300 * EMU, abs=2 * EMU)
    assert shapes_of(slide, MSO_SHAPE_TYPE.AUTO_SHAPE) and shapes_of(slide, MSO_SHAPE_TYPE.LINE)
    rectangle = shapes_of(slide, MSO_SHAPE_TYPE.AUTO_SHAPE)[0]
    assert str(rectangle.fill.fore_color.rgb) == "E6E680"


def test_complex_vector_graphics_become_a_background_picture():
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(400, 300))
    sheet.setFillColorRGB(0.2, 0.6, 0.3)
    sheet.circle(200, 150, 80, fill=1)  # curves: cannot be a simple shape
    sheet.setFillColorRGB(0, 0, 0)
    sheet.drawString(30, 270, "Label over a circle")
    sheet.showPage()
    sheet.save()
    slide = convert(buffer.getvalue(), mode="editable", dpi=100).slides[0]
    pictures = shapes_of(slide, MSO_SHAPE_TYPE.PICTURE)
    assert len(pictures) == 1 and not shapes_of(slide, MSO_SHAPE_TYPE.AUTO_SHAPE)
    background = Image.open(io.BytesIO(pictures[0].image.blob)).convert("RGB")
    assert background.getpixel((int(200 / 72 * 100), int(150 / 72 * 100))) == (51, 153, 77)
    # the text is a text box and is not baked into the picture
    assert "Label over a circle" in slide.shapes[-1].text_frame.text
    assert background.getpixel((40, 40)) == (255, 255, 255)


def test_plain_text_pages_have_no_background_picture():
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(400, 300))
    sheet.drawString(30, 270, "Only text")
    sheet.showPage()
    sheet.save()
    slide = convert(buffer.getvalue(), mode="editable").slides[0]
    assert [shape.shape_type for shape in slide.shapes] == [MSO_SHAPE_TYPE.TEXT_BOX]


def test_scanned_pages_stay_one_picture():
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(300, 400))
    sheet.drawImage(ImageReader(Image.new("RGB", (300, 400), (230, 230, 230))), 0, 0, 300, 400)
    sheet.setFillColorRGB(1, 1, 1)
    sheet.drawString(30, 300, "hidden ocr layer words")
    sheet.showPage()
    sheet.save()
    slide = convert(buffer.getvalue(), mode="editable", notes=True).slides[0]
    assert [s.shape_type for s in slide.shapes] == [MSO_SHAPE_TYPE.PICTURE]
    assert "hidden ocr layer words" in slide.notes_slide.notes_text_frame.text


def test_notes_hold_the_page_text_in_both_modes():
    data = make_pdf(2)
    for mode in ("fidelity", "editable"):
        deck = convert(data, mode=mode, notes=True)
        assert "Title 2" in deck.slides[1].notes_slide.notes_text_frame.text
        assert "ığüşİ" in deck.slides[0].notes_slide.notes_text_frame.text
        plain = convert(data, mode=mode)
        assert not plain.slides[0].has_notes_slide


def test_page_range_slide_size_and_mixed_pages():
    deck = convert(make_pdf(3), mode="fidelity", dpi=72, pages="2-3")
    assert len(deck.slides) == 2
    landscape = convert(make_pdf(1, size=(842, 595)), mode="editable")
    assert landscape.slide_width > landscape.slide_height
    with pikepdf.open(io.BytesIO(make_pdf(2))) as pdf:
        pdf.pages[0].Rotate = 90
        out = io.BytesIO()
        pdf.save(out)
    rotated = convert(out.getvalue(), mode="fidelity", dpi=72)
    assert rotated.slide_width > rotated.slide_height  # the first page, turned
    # the second page is portrait on a landscape slide: scaled to fit and centred
    second = shapes_of(rotated.slides[1], MSO_SHAPE_TYPE.PICTURE)[0]
    assert abs(second.height - rotated.slide_height) < 10 and second.left > 0


def test_invalid_input():
    with pytest.raises(PdfToolError, match="Geçersiz dönüşüm modu"):
        pptx_service.pdf_to_pptx(make_pdf(1), mode="magic")
    with pytest.raises(PdfToolError, match="Geçersiz çözünürlük"):
        pptx_service.pdf_to_pptx(make_pdf(1), dpi=77)
    with pytest.raises(PdfToolError, match="Geçersiz çözünürlük"):
        pptx_service.pdf_to_pptx(make_pdf(1), dpi="abc")
    with pytest.raises(PdfToolError, match="2. sayfa yok|sayfa yok"):
        pptx_service.pdf_to_pptx(make_pdf(1), pages="2")
    with pytest.raises(PdfToolError):
        pptx_service.pdf_to_pptx(b"")
    with pytest.raises(PdfToolError, match="parola"):
        pptx_service.pdf_to_pptx(encrypt_pdf(make_pdf(1), "a", "b"))


def test_many_pages_use_the_worker_pool(monkeypatch):
    data = make_pdf(9)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    before = workers.status()["parallel_jobs"]
    for mode in ("fidelity", "editable"):
        deck = convert(data, mode=mode, dpi=72)
        assert len(deck.slides) == 9
        assert "Title 9" in "".join(
            s.text_frame.text for s in deck.slides[8].shapes if s.has_text_frame
        ) or mode == "fidelity"
    workers.shutdown(wait=True)
    assert workers.status()["parallel_jobs"] >= before + 2


def test_no_scratch_files_are_left_behind():
    before = set(spool.spool_files())
    pptx_service.pdf_to_pptx(make_pdf(2), mode="editable")
    assert set(spool.spool_files()) - before == set()


# ───────────── API and batch ─────────────

@pytest.fixture
def client():
    app.state.desktop = False
    before = set(spool.spool_files())
    with TestClient(app) as test_client:
        yield test_client
        batches.clear()
    results.clear()
    assert set(spool.spool_files()) - before == set(), "temp files left behind"


def test_powerpoint_endpoint(client):
    response = client.post(
        "/api/convert/powerpoint",
        files={"file": ("sunum.pdf", make_pdf(2), "application/pdf")},
        data={"mode": "editable", "dpi": "100", "pages": "1", "notes": "true"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].endswith("presentationml.presentation")
    assert 'filename="sunum.pptx"' in response.headers["content-disposition"]
    deck = Presentation(io.BytesIO(response.content))
    assert len(deck.slides) == 1 and deck.slides[0].has_notes_slide
    default = client.post("/api/convert/powerpoint",
                          files={"file": ("a.pdf", make_pdf(2), "application/pdf")})
    assert len(Presentation(io.BytesIO(default.content)).slides) == 2
    english = client.post("/api/convert/powerpoint", headers={"X-Lang": "en"},
                          files={"file": ("a.pdf", make_pdf(1), "application/pdf")},
                          data={"mode": "magic"})
    assert english.status_code == 422 and english.json()["detail"] == "Invalid conversion mode."
    cross = client.post("/api/convert/powerpoint",
                        files={"file": ("a.pdf", make_pdf(1), "application/pdf")},
                        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403


def run_batch(client, operation, files, options=None):
    response = client.post(
        "/api/batch",
        files=[("files", (name, data, "application/pdf")) for name, data in files],
        data={"operation": operation, "options": json.dumps(options or {})},
    )
    assert response.status_code == 200, response.text
    job = response.json()["job_id"]
    end = time.time() + 90
    while time.time() < end:
        body = client.get(f"/api/batch/{job}").json()
        if body["state"] in ("done", "failed", "cancelled"):
            return body, client.get(f"/api/batch/{job}/result")
        time.sleep(0.05)
    raise AssertionError("batch did not finish")


def test_batch_powerpoint(client):
    body, result = run_batch(client, "powerpoint", [("a.pdf", make_pdf(2)), ("b.pdf", make_pdf(1))],
                             {"mode": "fidelity", "dpi": 72})
    assert body["state"] == "done"
    archive = zipfile.ZipFile(io.BytesIO(result.content))
    names = sorted(n for n in archive.namelist() if n.endswith(".pptx"))
    assert names == ["a.pptx", "b.pptx"]
    assert len(Presentation(io.BytesIO(archive.read("a.pptx"))).slides) == 2
    assert "toplu-powerpoint.zip" in result.headers["content-disposition"]
    with pytest.raises(PdfToolError):
        batch_service.prepare("powerpoint", {"mode": "magic"})
    with pytest.raises(PdfToolError):
        batch_service.prepare("powerpoint", {"dpi": 5})


def test_batch_flatten(client):
    body, result = run_batch(client, "flatten", [("form.pdf", make_form()),
                                                 ("plain.pdf", make_pdf(1))])
    assert body["state"] == "done"
    states = {item["name"]: item["state"] for item in body["items"]}
    assert states == {"form.pdf": "done", "plain.pdf": "failed"}  # nothing to flatten
    archive = zipfile.ZipFile(io.BytesIO(result.content))
    assert "form-duzlestirildi.pdf" in archive.namelist()
    with pikepdf.open(io.BytesIO(archive.read("form-duzlestirildi.pdf"))) as pdf:
        assert "/AcroForm" not in pdf.Root
    assert "flatten" in batch_service.OPERATIONS
    assert batch_service.zip_name(batch_service.OPERATIONS["flatten"], "en") == "batch-flatten.zip"


def test_messages_suffixes_and_operations_have_english():
    for message in (pptx_service.INVALID_MODE, pptx_service.INVALID_DPI):
        assert i18n.known_message(message) and i18n.translate(message, "en") != message
    assert batch_service.zip_name(batch_service.OPERATIONS["powerpoint"], "en") == (
        "batch-powerpoint.zip"
    )
