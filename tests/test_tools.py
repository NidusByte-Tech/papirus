import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter

from pavrelio import i18n, ocr, updates
from pavrelio.app import app
from pavrelio.errors import PdfToolError
from pavrelio.pdf_service import compose_pdfs
from pavrelio.tools_service import (
    StampOptions,
    images_to_pdf,
    pdf_to_images,
    read_metadata,
    stamp_pdf,
    write_metadata,
)


def make_pdf(pages: int = 2, width: int = 200, height: int = 260) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width, height=height)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def image_bytes(size=(400, 300), fmt="PNG", mode="RGB", color="red") -> bytes:
    output = BytesIO()
    Image.new(mode, size, color).save(output, format=fmt)
    return output.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


# ───────────── Rotation ─────────────

def test_compose_rotates_pages():
    result = compose_pdfs([make_pdf(3)], "1:1@90; 1:2; 1:3@270")
    rotations = [page.rotation for page in PdfReader(BytesIO(result)).pages]
    assert rotations == [90, 0, 270]


def test_rotating_a_duplicated_page_does_not_affect_the_copy():
    result = compose_pdfs([make_pdf(1)], "1:1@180; 1:1")
    assert [page.rotation for page in PdfReader(BytesIO(result)).pages] == [180, 0]


def test_invalid_rotation_is_rejected():
    with pytest.raises(PdfToolError):
        compose_pdfs([make_pdf(1)], "1:1@45")


# ───────────── Stamp ─────────────

def test_stamp_adds_numbers_and_watermark():
    options = StampOptions(page_numbers=True, number_format="n-of-total", watermark="TASLAK")
    reader = PdfReader(BytesIO(stamp_pdf(make_pdf(3), options)))
    texts = [page.extract_text() for page in reader.pages]
    assert all("TASLAK" in text for text in texts)
    assert "3 / 3" in texts[2]


def test_stamp_skip_first_and_start_number():
    options = StampOptions(page_numbers=True, skip_first=True, start_number=5)
    reader = PdfReader(BytesIO(stamp_pdf(make_pdf(3), options)))
    texts = [page.extract_text().strip() for page in reader.pages]
    assert texts == ["", "5", "6"]


def test_stamp_requires_an_option():
    with pytest.raises(PdfToolError):
        stamp_pdf(make_pdf(1), StampOptions())


def test_stamp_handles_rotated_pages():
    writer = PdfWriter()
    writer.add_blank_page(400, 300).rotate(90)
    output = BytesIO()
    writer.write(output)
    result = stamp_pdf(output.getvalue(), StampOptions(page_numbers=True))
    page = PdfReader(BytesIO(result)).pages[0]
    assert page.rotation == 0
    assert "1" in page.extract_text()


# ───────────── Metadata ─────────────

def test_metadata_round_trip_and_clearing():
    first = write_metadata(make_pdf(1), {"title": "Yıllık Rapor", "author": "Ayşe"})
    assert read_metadata(first)["title"] == "Yıllık Rapor"
    second = write_metadata(first, {"title": "Yeni", "author": ""})
    metadata = read_metadata(second)
    assert metadata["title"] == "Yeni"
    assert metadata["author"] == ""


# ───────────── Images ─────────────

def test_images_to_pdf_page_sizes():
    images = [("a.png", image_bytes((800, 400))), ("b.jpg", image_bytes((300, 600), "JPEG"))]
    reader = PdfReader(BytesIO(images_to_pdf(images, "a4", "auto", "small")))
    sizes = [
        (round(float(page.mediabox.width)), round(float(page.mediabox.height)))
        for page in reader.pages
    ]
    assert sizes == [(842, 595), (595, 842)]


def test_images_to_pdf_handles_transparency_and_fit():
    images = [("t.png", image_bytes((200, 100), mode="RGBA", color=(0, 0, 0, 0)))]
    reader = PdfReader(BytesIO(images_to_pdf(images, "fit", "auto", "none")))
    assert round(float(reader.pages[0].mediabox.width)) == 150  # 200 px at 96 dpi


def test_images_to_pdf_rejects_non_images():
    with pytest.raises(PdfToolError):
        images_to_pdf([("x.png", b"nope")])


def test_pdf_to_images_single_and_zip():
    data, extension = pdf_to_images(make_pdf(1, 144, 72), "png", 150)
    assert extension == "png"
    assert Image.open(BytesIO(data)).size == (300, 150)
    data, extension = pdf_to_images(make_pdf(3), "jpg", 72, "2-3")
    assert extension == "zip"
    assert ZipFile(BytesIO(data)).namelist() == ["02.jpg", "03.jpg"]


# ───────────── API ─────────────

def test_stamp_endpoint(client):
    response = client.post(
        "/api/stamp",
        files={"file": ("Rapor.pdf", make_pdf(2), "application/pdf")},
        data={"page_numbers": "true", "number_format": "page-n", "watermark": ""},
        headers={"X-Lang": "en"},
    )
    assert response.status_code == 200
    assert "Rapor-stamped.pdf" in response.headers["content-disposition"]
    assert "Page 2" in PdfReader(BytesIO(response.content)).pages[1].extract_text()


def test_documents_include_metadata(client):
    pdf = write_metadata(make_pdf(1), {"title": "Başlık"})
    body = client.post("/api/documents", files={"file": ("a.pdf", pdf, "application/pdf")}).json()
    assert body["metadata"]["title"] == "Başlık"


def test_metadata_endpoint(client):
    response = client.post(
        "/api/metadata",
        files={"file": ("a.pdf", make_pdf(1), "application/pdf")},
        data={"title": "Merhaba", "keywords": "pdf, test"},
    )
    assert read_metadata(response.content)["keywords"] == "pdf, test"


def test_image_endpoints(client):
    response = client.post(
        "/api/images-to-pdf",
        files=[("files", ("foto.png", image_bytes(), "image/png"))],
        data={"page_size": "letter"},
    )
    assert response.status_code == 200
    assert "foto-gorsellerden.pdf" in response.headers["content-disposition"]

    response = client.post(
        "/api/convert/images",
        files={"file": ("a.pdf", make_pdf(2), "application/pdf")},
        data={"format": "jpg", "dpi": "72"},
    )
    assert response.headers["content-type"] == "application/zip"


def test_errors_are_translated(client):
    response = client.post(
        "/api/page-count",
        files={"file": ("x.pdf", b"broken", "application/pdf")},
        headers={"X-Lang": "en"},
    )
    assert response.json()["detail"] == "The file is not a valid, readable PDF."


def test_every_service_message_has_a_translation():
    import re
    from pathlib import Path

    source_dir = Path(__file__).parents[1] / "src" / "pavrelio"
    pattern = re.compile(r'PdfToolError\(\s*f?"([^"]+)"', re.S)
    missing = []
    for path in source_dir.glob("*.py"):
        for message in pattern.findall(path.read_text(encoding="utf-8")):
            if message.endswith(": "):
                message += "detail"  # message is completed by string concatenation
            sample = re.sub(r"\{[^}]+\}", "X1", message)
            if not i18n.known_message(sample) and not i18n.known_message(
                re.sub(r"\{[^}]+\}", "1", message)
            ):
                missing.append(f"{path.name}: {message}")
    assert missing == []


# ───────────── Updates ─────────────

def test_version_comparison():
    assert updates.is_newer("1.10.0", "1.9.3")
    assert not updates.is_newer("v1.0.0", "1.0.0")
    assert updates.is_newer("2.0", "1.99.99")


def test_update_check_uses_release_data(monkeypatch):
    monkeypatch.setattr(
        updates,
        "_fetch_latest",
        lambda timeout=5.0: json.loads(
            '{"tag_name": "v99.0.0", "html_url": "https://example.test/r", "body": "x"}'
        ),
    )
    result = updates.check_for_update(force=True)
    assert result["update_available"] is True
    assert result["latest"] == "99.0.0"


def test_update_check_survives_network_errors(monkeypatch):
    def fail(timeout=5.0):
        raise OSError("offline")

    monkeypatch.setattr(updates, "_fetch_latest", fail)
    result = updates.check_for_update(force=True)
    assert result["update_available"] is False
    assert result["error"] == "OSError"


# ───────────── OCR ─────────────

def test_ocr_status_shape(client):
    body = client.get("/api/ocr/status").json()
    assert set(body) >= {"available", "languages"}


@pytest.mark.skipif(ocr.find_tesseract() is None, reason="Tesseract is not installed")
def test_ocr_makes_scanned_page_searchable():
    from PIL import ImageDraw, ImageFont

    image = Image.new("RGB", (1240, 400), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=72)
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    draw.text((60, 140), "HELLO OCR WORLD", fill="black", font=font)
    scanned = images_to_pdf([("scan.png", image_bytes_from(image))], "fit", "auto", "none")
    assert not PdfReader(BytesIO(scanned)).pages[0].extract_text().strip()

    result, recognised, skipped = ocr.ocr_pdf(scanned, ["eng"])
    assert (recognised, skipped) == (1, 0)
    text = PdfReader(BytesIO(result)).pages[0].extract_text().upper()
    assert "OCR" in text or "HELLO" in text


def image_bytes_from(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_update_check_treats_missing_release_as_current(monkeypatch):
    import urllib.error

    def not_found(timeout=5.0):
        raise urllib.error.HTTPError(updates.LATEST_URL, 404, "Not Found", None, None)

    monkeypatch.setattr(updates, "_fetch_latest", not_found)
    result = updates.check_for_update(force=True)
    assert result["update_available"] is False
    assert result["error"] is None
