import json
from io import BytesIO

import pikepdf
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import ImageChops
from reportlab.pdfgen import canvas

from pavrelio import workers
from pavrelio.app import app, results
from pavrelio.crop_service import MM, crop_pdf, detect_page_margins, page_geometry
from pavrelio.errors import PdfToolError

WIDTH, HEIGHT = 300, 400
RECT = (60, 100, 180, 250)  # x0, y0, x1, y1 of the black rectangle, in unrotated points


def make_pdf(pages: int = 1, rotate: int = 0, rect=RECT, draw: bool = True) -> bytes:
    buffer = BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(WIDTH, HEIGHT))
    for _ in range(pages):
        if draw:
            sheet.setFillColorRGB(0, 0, 0)
            sheet.rect(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], fill=1, stroke=0)
            sheet.setFillColorRGB(1, 0, 0)  # an asymmetric marker: rotation errors show up
            sheet.rect(rect[0], rect[3] - 20, 40, 20, fill=1, stroke=0)
        sheet.showPage()
    sheet.save()
    if not rotate:
        return buffer.getvalue()
    with pikepdf.open(BytesIO(buffer.getvalue())) as pdf:
        for page in pdf.pages:
            page.Rotate = rotate
        output = BytesIO()
        pdf.save(output)
    return output.getvalue()


def boxes(data: bytes, key: str = "/CropBox") -> list[list[float]]:
    with pikepdf.open(BytesIO(data)) as pdf:
        return [[float(v) for v in page.obj[key]] for page in pdf.pages]


def close(actual, expected, tolerance=0.01):
    return all(abs(a - e) <= tolerance for a, e in zip(actual, expected, strict=True))


MARGINS = {"top": 10, "right": 20, "bottom": 30, "left": 40}  # mm


@pytest.mark.parametrize(
    ("rotate", "expected"),
    [
        # expected (x0, y0, x1, y1): the displayed side that lands on each edge, worked out by hand
        (0, lambda m: (m["left"], m["bottom"], WIDTH - m["right"], HEIGHT - m["top"])),
        (90, lambda m: (m["top"], m["left"], WIDTH - m["bottom"], HEIGHT - m["right"])),
        (180, lambda m: (m["right"], m["top"], WIDTH - m["left"], HEIGHT - m["bottom"])),
        (270, lambda m: (m["bottom"], m["right"], WIDTH - m["top"], HEIGHT - m["left"])),
    ],
)
def test_margins_follow_the_displayed_sides(rotate, expected):
    result, report = crop_pdf(make_pdf(rotate=rotate), "margins", MARGINS)
    points = {side: value * MM for side, value in MARGINS.items()}
    assert close(boxes(result)[0], expected(points), 0.01)
    assert report == {"pages": 1, "cropped": 1, "skipped": 0}


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_cropped_page_renders_like_the_cut_out_original(rotate):
    """Independent of the box math: crop the rendering of the original by the same displayed
    margins and compare with the rendering of the cropped file."""
    margins_mm = {"top": 12.7, "right": 25.4, "bottom": 0, "left": 19.05}  # 36, 72, 0, 54 pt
    original = make_pdf(rotate=rotate)
    result, _ = crop_pdf(original, "margins", margins_mm)

    def render(data):
        page = pdfium.PdfDocument(data)[0]
        return page.render(scale=1).to_pil().convert("RGB")

    full = render(original)
    expected = full.crop((54, 36, full.width - 72, full.height - 0))
    actual = render(result)
    assert actual.size == expected.size
    difference = ImageChops.difference(actual, expected)
    assert max(difference.getextrema()[i][1] for i in range(3)) < 40


def test_existing_cropbox_is_the_starting_point():
    with pikepdf.open(BytesIO(make_pdf())) as pdf:
        pdf.pages[0].CropBox = [20, 30, 280, 380]
        buffer = BytesIO()
        pdf.save(buffer)
    result, _ = crop_pdf(buffer.getvalue(), "margins", {"left": 10, "top": 5})
    x0, y0, x1, y1 = boxes(result)[0]
    assert close((x0, y0, x1, y1), (20 + 10 * MM, 30, 280, 380 - 5 * MM))


def test_cropbox_larger_than_mediabox_is_clamped():
    with pikepdf.open(BytesIO(make_pdf())) as pdf:
        pdf.pages[0].CropBox = [-50, -50, 500, 500]
        buffer = BytesIO()
        pdf.save(buffer)
    result, _ = crop_pdf(buffer.getvalue(), "margins", {"left": 10})
    assert close(boxes(result)[0], (10 * MM, 0, WIDTH, HEIGHT))


def test_page_range_only_touches_selected_pages():
    result, report = crop_pdf(make_pdf(3), "margins", {"top": 10}, pages="2")
    assert report["cropped"] == 1
    with pikepdf.open(BytesIO(result)) as pdf:
        assert "/CropBox" not in pdf.pages[0].obj
        assert "/CropBox" in pdf.pages[1].obj
        assert "/CropBox" not in pdf.pages[2].obj


def test_page_range_out_of_bounds_is_a_friendly_error():
    with pytest.raises(PdfToolError, match="sayfa yok"):
        crop_pdf(make_pdf(2), "margins", {"top": 10}, pages="5")


def test_permanent_also_sets_the_media_box():
    result, _ = crop_pdf(make_pdf(), "margins", {"left": 10, "right": 10}, permanent=True)
    assert boxes(result, "/MediaBox") == boxes(result, "/CropBox")
    assert close(boxes(result, "/MediaBox")[0], (10 * MM, 0, WIDTH - 10 * MM, HEIGHT))
    kept, _ = crop_pdf(make_pdf(), "margins", {"left": 10})
    assert boxes(kept, "/MediaBox")[0] == [0, 0, WIDTH, HEIGHT]


def test_trim_box_is_kept_inside_the_crop_box():
    with pikepdf.open(BytesIO(make_pdf())) as pdf:
        pdf.pages[0].TrimBox = [0, 0, 300, 400]
        buffer = BytesIO()
        pdf.save(buffer)
    result, _ = crop_pdf(buffer.getvalue(), "margins", {"left": 10})
    assert close(boxes(result, "/TrimBox")[0], boxes(result)[0])


def test_too_small_crop_names_the_page():
    with pytest.raises(PdfToolError, match=r"2\. sayfa .*10 × 10 mm"):
        crop_pdf(make_pdf(2), "margins", {"left": 60, "right": 40, "top": 0}, pages="2")
    # 300 pt wide = 105.8 mm: 98 mm of margins leaves less than 10 mm
    with pytest.raises(PdfToolError, match=r"1\. sayfa"):
        crop_pdf(make_pdf(), "margins", {"left": 49, "right": 49})
    # exactly enough room stays valid
    crop_pdf(make_pdf(), "margins", {"left": 45, "right": 45})


def test_rotated_page_too_small_is_measured_as_displayed():
    # displayed width is the 400 pt side (141 mm); left+right margins work on that side
    crop_pdf(make_pdf(rotate=90), "margins", {"left": 60, "right": 60})
    with pytest.raises(PdfToolError, match="sayfa"):
        crop_pdf(make_pdf(rotate=90), "margins", {"top": 100, "bottom": 100})


@pytest.mark.parametrize("bad", [-1, 201, float("nan")])
def test_margin_limits(bad):
    with pytest.raises(PdfToolError, match="kenar boşluğu"):
        crop_pdf(make_pdf(), "margins", {"top": bad})


def test_nothing_to_crop_and_bad_mode():
    with pytest.raises(PdfToolError, match="en az bir kenar"):
        crop_pdf(make_pdf(), "margins", {})
    with pytest.raises(PdfToolError, match="kırpma modu"):
        crop_pdf(make_pdf(), "sideways", {"top": 5})


# ───────────── Auto-trim ─────────────

@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_auto_trim_finds_the_drawn_rectangle(rotate):
    result, report = crop_pdf(make_pdf(rotate=rotate), "auto", padding_mm=0)
    # The content is the same drawing whatever the rotation: its unrotated bounds do not change.
    assert close(boxes(result)[0], RECT, 3.0)
    assert report["cropped"] == 1


def test_auto_trim_padding_grows_the_box():
    result, _ = crop_pdf(make_pdf(), "auto", padding_mm=5)
    pad = 5 * MM
    expected = (RECT[0] - pad, RECT[1] - pad, RECT[2] + pad, RECT[3] + pad)
    assert close(boxes(result)[0], expected, 3.0)


def test_auto_trim_padding_never_leaves_the_page():
    result, _ = crop_pdf(make_pdf(rect=(2, 2, 298, 398)), "auto", padding_mm=20)
    assert close(boxes(result)[0], (0, 0, WIDTH, HEIGHT), 3.0)


def test_auto_trim_ignores_specks():
    buffer = BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(WIDTH, HEIGHT))
    sheet.setFillColorRGB(0, 0, 0)
    sheet.rect(100, 150, 80, 60, fill=1, stroke=0)
    sheet.rect(5, 5, 1.2, 1.2, fill=1, stroke=0)  # dust in the corner
    sheet.showPage()
    sheet.save()
    result, _ = crop_pdf(buffer.getvalue(), "auto", padding_mm=0)
    assert close(boxes(result)[0], (100, 150, 180, 210), 3.0)


def test_auto_trim_respects_an_existing_cropbox():
    with pikepdf.open(BytesIO(make_pdf())) as pdf:
        pdf.pages[0].CropBox = [0, 0, 150, 400]  # cuts the rectangle (60..180) in half
        buffer = BytesIO()
        pdf.save(buffer)
    result, _ = crop_pdf(buffer.getvalue(), "auto", padding_mm=0)
    assert close(boxes(result)[0], (60, 100, 150, 250), 3.0)


def test_auto_trim_fails_if_all_pages_are_blank():
    with pytest.raises(PdfToolError, match="Kırpılacak içerik"):
        crop_pdf(make_pdf(2, draw=False), "auto")


def test_auto_trim_blank_page_among_content_is_left_alone():
    buffer = BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(WIDTH, HEIGHT))
    sheet.rect(50, 50, 100, 100, fill=1)
    sheet.showPage()
    sheet.showPage()  # blank
    sheet.save()
    result, report = crop_pdf(buffer.getvalue(), "auto", padding_mm=0)
    assert report == {"pages": 2, "cropped": 1, "skipped": 1}
    with pikepdf.open(BytesIO(result)) as pdf:
        assert "/CropBox" in pdf.pages[0].obj
        assert "/CropBox" not in pdf.pages[1].obj


def test_auto_trim_tiny_content_without_padding_is_too_small():
    with pytest.raises(PdfToolError, match="1\\. sayfa"):
        crop_pdf(make_pdf(rect=(100, 100, 110, 110)), "auto", padding_mm=0)


def test_parallel_auto_trim_matches_serial(monkeypatch):
    document = make_pdf(4)
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    expected, _ = crop_pdf(document, "auto", padding_mm=2)
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setattr("pavrelio.crop_service.PARALLEL_MIN_PAGES", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    before = workers.status()["parallel_jobs"]
    try:
        actual, _ = crop_pdf(document, "auto", padding_mm=2)
    finally:
        workers.shutdown(wait=True)
    assert workers.status()["parallel_jobs"] == before + 1
    assert actual == expected


def test_works_on_a_file_path(tmp_path):
    path = tmp_path / "in.pdf"
    path.write_bytes(make_pdf(2))
    result, _ = crop_pdf(path, "auto", padding_mm=0)
    assert close(boxes(result)[0], RECT, 3.0)


# ───────────── Geometry and endpoints ─────────────

def test_page_geometry_is_as_displayed():
    assert page_geometry(make_pdf(rotate=90), 1) == {"width": 400.0, "height": 300.0, "rotate": 90}
    assert page_geometry(make_pdf(), 1)["rotate"] == 0
    with pytest.raises(PdfToolError, match="bulunamadı"):
        page_geometry(make_pdf(), 3)


def test_detect_page_margins_in_displayed_sides():
    found = detect_page_margins(make_pdf(), 1, 0)
    margins = found["margins"]
    assert close(
        (margins["left"], margins["bottom"], margins["right"], margins["top"]),
        (RECT[0], RECT[1], WIDTH - RECT[2], HEIGHT - RECT[3]),
        3.0,
    )
    assert detect_page_margins(make_pdf(draw=False), 1)["margins"] is None


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def pdf_file(data=None, name="Rapor.pdf"):
    return {"file": (name, data or make_pdf(2), "application/pdf")}


def test_crop_endpoint_names_and_header(client):
    response = client.post(
        "/api/crop", files=pdf_file(), data={"mode": "margins", "top": "10", "left": "5"}
    )
    assert response.status_code == 200
    assert "Rapor-kirpildi.pdf" in response.headers["content-disposition"]
    report = json.loads(response.headers["x-pavrelio-crop"])
    assert report == {"pages": 2, "cropped": 2, "skipped": 0}
    assert len(boxes(response.content)) == 2

    english = client.post(
        "/api/crop", files=pdf_file(), data={"top": "10"}, headers={"X-Lang": "en"}
    )
    assert "Rapor-cropped.pdf" in english.headers["content-disposition"]


def test_crop_endpoint_errors_are_translated(client):
    data = {"left": "60", "right": "60"}
    tr = client.post("/api/crop", files=pdf_file(), data=data)
    assert tr.status_code == 422
    assert "sayfa" in tr.json()["detail"] and "mm'den küçük" in tr.json()["detail"]
    en = client.post("/api/crop", files=pdf_file(), data=data, headers={"X-Lang": "en"})
    assert en.json()["detail"] == "Page 1 would be smaller than 10 × 10 mm with this crop."
    blank = client.post(
        "/api/crop", files=pdf_file(make_pdf(draw=False)), data={"mode": "auto"},
        headers={"X-Lang": "en"},
    )
    assert "look blank" in blank.json()["detail"]
    invalid = client.post(
        "/api/crop", files=pdf_file(), data={"top": "500"}, headers={"X-Lang": "en"}
    )
    assert invalid.json()["detail"] == "Invalid margin."


def test_crop_preview_and_geometry_endpoints(client):
    registered = client.post("/api/documents", files=pdf_file(make_pdf(2, rotate=90))).json()
    document_id = registered["id"]
    geometry = client.get(f"/api/documents/{document_id}/pages/1/geometry").json()
    assert geometry == {"width": 400.0, "height": 300.0, "rotate": 90}
    preview = client.post(
        "/api/crop/preview", data={"document_id": document_id, "page": "2", "padding": "0"}
    ).json()
    assert preview["width"] == 400.0 and preview["margins"] is not None
    # displayed sides of the 90 degree page: the left margin is the unrotated bottom (y0) gap
    assert abs(preview["margins"]["left"] - RECT[1]) < 3.0
    assert client.get("/api/documents/nope/pages/1/geometry").status_code == 404
    assert client.post("/api/crop/preview", data={"document_id": "nope"}).status_code == 404
    client.delete(f"/api/documents/{document_id}")


def test_cropped_pdf_stays_openable_and_keeps_pages():
    result, _ = crop_pdf(make_pdf(3, rotate=270), "margins", {"top": 5, "bottom": 5})
    with pikepdf.open(BytesIO(result)) as pdf:
        assert len(pdf.pages) == 3
        assert all(int(page.Rotate) == 270 for page in pdf.pages)
