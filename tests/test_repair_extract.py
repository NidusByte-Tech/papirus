import csv
import json
from io import BytesIO, StringIO
from zipfile import ZipFile

import pikepdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from pavrelio import i18n
from pavrelio.app import app, results
from pavrelio.errors import PdfToolError
from pavrelio.extract_service import extract_content, extract_images, extract_tables, extract_text
from pavrelio.fonts import unicode_font
from pavrelio.repair_service import repair_pdf
from pavrelio.security_service import encrypt_pdf

needs_unicode_font = pytest.mark.skipif(
    unicode_font() == "Helvetica", reason="no Unicode TrueType font on this system"
)
ENCRYPTED = "Bu PDF parola korumalı. Önce parolayı kaldırın."
INVALID = "Dosya geçerli veya okunabilir bir PDF değil."


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def upload(data: bytes, name: str = "Report.pdf"):
    return {"file": (name, data, "application/pdf")}


def blank_pdf(pages: int = 3) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=260)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def png_bytes(size=(40, 30), color="red", mode="RGB") -> bytes:
    output = BytesIO()
    Image.new(mode, size, color).save(output, "PNG")
    return output.getvalue()


def jpeg_bytes(size=(60, 40), color="blue") -> bytes:
    output = BytesIO()
    Image.new("RGB", size, color).save(output, "JPEG")
    return output.getvalue()


def text_pdf(pages: list[str | None]) -> bytes:
    """One page per entry; ``None`` leaves the page without any text."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(300, 300))
    font = unicode_font()
    for text in pages:
        if text:
            pdf.setFont(font, 12)
            for number, line in enumerate(text.split("\n")):
                pdf.drawString(30, 260 - number * 18, line)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def table_pdf(cells: list[list[str]], extra_page: bool = False) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(400, 400))
    pdf.setFont(unicode_font(), 11)
    x0, y0, width, height = 40, 340, 100, 24
    rows, columns = len(cells), len(cells[0])
    for row in range(rows + 1):
        pdf.line(x0, y0 - row * height, x0 + columns * width, y0 - row * height)
    for column in range(columns + 1):
        pdf.line(x0 + column * width, y0, x0 + column * width, y0 - rows * height)
    for r, row in enumerate(cells):
        for c, value in enumerate(row):
            pdf.drawString(x0 + c * width + 6, y0 - r * height - 16, value)
    pdf.showPage()
    if extra_page:
        pdf.drawString(40, 300, "no table here")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def image_pdf(images: list[list[tuple[str, bytes]]]) -> bytes:
    """One page per entry; each image is (label, bytes)."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(300, 300))
    for page_images in images:
        for number, (_name, data) in enumerate(page_images):
            reader = ImageReader(BytesIO(data))
            pdf.drawImage(reader, 10 + number * 70, 100, width=60, height=60, mask="auto")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


# ───────────── Repair ─────────────

def broken_startxref(data: bytes) -> bytes:
    index = data.rfind(b"startxref")
    return data[:index] + b"startxref\n99999\n%%EOF\n"


def assert_clean(data: bytes, pages: int) -> None:
    with pikepdf.open(BytesIO(data)) as pdf:
        assert len(pdf.pages) == pages
    reader = PdfReader(BytesIO(data))
    assert len(reader.pages) == pages


def test_repairs_a_corrupted_startxref():
    result, report = repair_pdf(broken_startxref(blank_pdf(3)))
    assert_clean(result, 3)
    assert report["pages"] == 3
    assert report["recovered"] is True
    assert report["warning_count"] >= 1
    assert report["warnings"]


def test_repairs_a_destroyed_xref_table():
    damaged = blank_pdf(4).replace(b"xref\n", b"xrex\n")
    result, report = repair_pdf(damaged)
    assert_clean(result, 4)
    assert report["recovered"] is True


def test_repairs_a_truncated_trailer():
    data = blank_pdf(3)
    result, report = repair_pdf(data[:-110])  # cuts into the trailer / startxref
    assert_clean(result, 3)
    assert report["recovered"] is True


def test_healthy_pdf_reports_no_problems():
    result, report = repair_pdf(blank_pdf(2))
    assert_clean(result, 2)
    assert report == {"pages": 2, "recovered": False, "warning_count": 0, "warnings": []}


def test_report_is_short_and_free_of_internals():
    _result, report = repair_pdf(blank_pdf(5)[: len(blank_pdf(5)) // 2])
    assert report["recovered"] is True
    assert len(report["warnings"]) <= 20
    for line in report["warnings"]:
        assert len(line) <= 160
        assert "0x" not in line  # no object reprs


def test_garbage_and_encrypted_input_are_rejected():
    with pytest.raises(PdfToolError, match="geçerli veya okunabilir"):
        repair_pdf(b"this is definitely not a pdf" * 20)
    with pytest.raises(PdfToolError, match="boş"):
        repair_pdf(b"")
    with pytest.raises(PdfToolError) as caught:
        repair_pdf(encrypt_pdf(blank_pdf(1), "pw"))
    assert str(caught.value) == ENCRYPTED


def test_repair_can_spool_its_result(tmp_path):
    path = tmp_path / "in.pdf"
    path.write_bytes(broken_startxref(blank_pdf(2)))
    result, report = repair_pdf(str(path), spool=True)
    try:
        assert_clean(result.read(), 2)
    finally:
        result.close()
    assert report["recovered"] is True
    assert str(path) not in json.dumps(report)


def test_repair_endpoint(client):
    response = client.post(
        "/api/repair",
        files=upload(broken_startxref(blank_pdf(3)), "Rapor Ünlü.pdf"),
        headers={"X-Lang": "en"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "Rapor-Unlu-repaired.pdf" in response.headers["content-disposition"]
    assert_clean(response.content, 3)
    raw = response.headers["x-pavrelio-repair"]
    raw.encode("ascii")  # ASCII-safe
    report = json.loads(raw)
    assert report["pages"] == 3 and report["recovered"] is True and report["warnings"]

    tr = client.post("/api/repair", files=upload(blank_pdf(1), "Rapor.pdf"))
    assert "Rapor-onarildi.pdf" in tr.headers["content-disposition"]
    assert json.loads(tr.headers["x-pavrelio-repair"])["recovered"] is False


def test_repair_endpoint_errors(client):
    garbage = client.post(
        "/api/repair", files=upload(b"junk" * 100), headers={"X-Lang": "en"}
    )
    assert garbage.status_code == 422
    assert garbage.json()["detail"] == "The file is not a valid, readable PDF."
    locked = client.post("/api/repair", files=upload(encrypt_pdf(blank_pdf(1), "pw")))
    assert locked.status_code == 422
    assert locked.json()["detail"] == ENCRYPTED


# ───────────── Extract: text ─────────────

@needs_unicode_font
def test_text_keeps_turkish_characters_and_page_separators():
    data = text_pdf(["Çalışma Öğrenci Şişli\nığdır İstanbul", "ikinci sayfa Ğ"])
    text = extract_text(data).decode("utf-8")
    assert "--- Sayfa 1 ---" in text and "--- Sayfa 2 ---" in text
    assert "Çalışma Öğrenci Şişli" in text
    assert "ığdır İstanbul" in text
    assert "\r" not in text
    assert not extract_text(data).startswith(b"\xef\xbb\xbf")  # no BOM


def test_text_separator_follows_language_and_pages_option():
    data = text_pdf(["one", "two", "three"])
    english = extract_text(data, "2-3", language="en").decode()
    assert "--- Page 2 ---" in english and "--- Page 3 ---" in english
    assert "Page 1 ---" not in english and "one" not in english
    with pytest.raises(PdfToolError, match="sayfa yok"):
        extract_text(data, "9")


def test_text_layout_option_keeps_columns():
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(400, 200))
    pdf.drawString(30, 150, "left")
    pdf.drawString(300, 150, "right")
    pdf.showPage()
    pdf.save()
    plain = extract_text(buffer.getvalue(), layout=False).decode()
    spaced = extract_text(buffer.getvalue(), layout=True).decode()
    assert "left right" in plain
    line = next(row for row in spaced.splitlines() if "left" in row)
    assert "left" in line and "right" in line and line.index("right") - line.index("left") > 20


def test_text_notes_pages_without_a_text_layer_once_at_the_end():
    data = text_pdf(["hello", None, "world", None])
    text = extract_text(data, language="en").decode()
    assert text.count("run text recognition") + text.count("Run text recognition") == 1
    assert text.rstrip().endswith("Run text recognition (OCR) first.]")
    assert "[Pages without a text layer: 2, 4." in text
    turkish = extract_text(data).decode()
    assert "[Metin katmanı olmayan sayfalar: 2, 4." in turkish
    full = extract_text(text_pdf(["a", "b"])).decode()
    assert "Metin katmanı" not in full


# ───────────── Extract: images ─────────────

def zip_names(blob: bytes) -> list[str]:
    with ZipFile(BytesIO(blob)) as archive:
        return archive.namelist()


def test_images_keep_jpeg_bytes_and_write_png_for_the_rest():
    jpeg, png = jpeg_bytes(), png_bytes((50, 50), "green")
    data = image_pdf([[("a", jpeg), ("b", png)]])
    archive_bytes, extension = extract_content(data, "images")
    assert extension == "zip"
    names = zip_names(archive_bytes)
    assert len(names) == 2 and all(n.startswith("page-001-0") for n in names)
    assert sorted(name.rsplit(".", 1)[1] for name in names) == ["jpg", "png"]
    with ZipFile(BytesIO(archive_bytes)) as archive:
        jpg = next(n for n in names if n.endswith(".jpg"))
        png_name = next(n for n in names if n.endswith(".png"))
        assert Image.open(BytesIO(archive.read(jpg))).format == "JPEG"
        assert Image.open(BytesIO(archive.read(png_name))).size == (50, 50)
        # the JPEG stream is copied as-is: reportlab embeds the original file bytes
        assert archive.read(jpg) == jpeg


def test_images_dedupe_identical_objects_and_skip_tiny_ones():
    shared = png_bytes((40, 40), "red")
    other = png_bytes((30, 30), "yellow")
    tiny = png_bytes((8, 8), "black")
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(300, 300))
    for page_images in ([shared, tiny], [shared, other]):
        for number, data in enumerate(page_images):
            pdf.drawImage(ImageReader(BytesIO(data)), 10 + number * 70, 100, 50, 50)
        pdf.showPage()
    pdf.save()
    document = buffer.getvalue()
    # reportlab de-duplicates by content, so the shared picture is one object on both pages
    with pikepdf.open(BytesIO(document)) as pdf_file:
        ids = [
            obj.objgen
            for page in pdf_file.pages
            for obj in page.images.values()
        ]
    assert len(ids) == 4 and len(set(ids)) == 3
    names = zip_names(extract_images(document))
    assert names == ["page-001-01.png", "page-002-01.png"]  # tiny skipped, duplicate once


def test_images_skip_soft_masks_and_respect_the_page_range():
    rgba = Image.new("RGBA", (40, 40), (255, 0, 0, 128))
    buffer = BytesIO()
    rgba.save(buffer, "PNG")
    data = image_pdf([[("a", buffer.getvalue())], [("b", png_bytes((33, 33)))]])
    assert zip_names(extract_images(data)) == ["page-001-01.png", "page-002-01.png"]
    assert zip_names(extract_images(data, "2")) == ["page-002-01.png"]


def test_images_with_nothing_to_extract_gives_the_friendly_message(client):
    for document in (blank_pdf(2), image_pdf([[("t", png_bytes((8, 8)))]])):
        with pytest.raises(PdfToolError) as caught:
            extract_images(document)
        assert str(caught.value) == "Bu PDF'te çıkarılacak görsel yok."
    tr = client.post("/api/extract", files=upload(blank_pdf(1)), data={"mode": "images"})
    assert tr.status_code == 422
    assert tr.json()["detail"] == "Bu PDF'te çıkarılacak görsel yok."
    en = client.post(
        "/api/extract",
        files=upload(blank_pdf(1)),
        data={"mode": "images"},
        headers={"X-Lang": "en"},
    )
    assert en.json()["detail"] == "This PDF has no images to extract."


def test_images_work_from_a_disk_file_and_spool_the_archive(tmp_path):
    path = tmp_path / "images.pdf"
    path.write_bytes(image_pdf([[("a", jpeg_bytes())], [("b", png_bytes((40, 40)))]]))
    blob, extension = extract_content(str(path), "images", spool=True)
    try:
        assert extension == "zip"
        assert zip_names(blob.read()) == ["page-001-01.jpg", "page-002-01.png"]
    finally:
        blob.close()


# ───────────── Extract: tables ─────────────

@needs_unicode_font
def test_tables_become_csv_with_bom_and_turkish_characters():
    cells = [["Ad", "Şehir", "Tutar"], ["Çağrı", "İzmir", "10"], ["Özge", "Iğdır", "20"]]
    document = table_pdf(cells, extra_page=True)
    archive_bytes, extension = extract_content(document, "tables")
    assert extension == "zip"
    assert zip_names(archive_bytes) == ["page-001-table-1.csv"]
    with ZipFile(BytesIO(archive_bytes)) as archive:
        raw = archive.read("page-001-table-1.csv")
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(StringIO(raw.decode("utf-8-sig"))))
    assert rows == cells


def test_tables_are_neutralised_against_csv_injection():
    cells = [["Ad", "Not"], ["=HYPERLINK(1)", "+cmd"], ["@SUM(A1)", "-2+3"]]
    with ZipFile(BytesIO(extract_tables(table_pdf(cells)))) as archive:
        rows = list(csv.reader(StringIO(archive.read("page-001-table-1.csv").decode("utf-8-sig"))))
    assert rows[1] == ["'=HYPERLINK(1)", "'+cmd"]
    assert rows[2] == ["'@SUM(A1)", "'-2+3"]


def test_no_tables_gives_the_friendly_message(client):
    with pytest.raises(PdfToolError) as caught:
        extract_tables(text_pdf(["just text"]))
    assert str(caught.value) == "Bu PDF'te çıkarılacak tablo yok."
    en = client.post(
        "/api/extract",
        files=upload(text_pdf(["just text"])),
        data={"mode": "tables"},
        headers={"X-Lang": "en"},
    )
    assert en.status_code == 422
    assert en.json()["detail"] == "This PDF has no tables to extract."


def test_invalid_mode_and_translations():
    with pytest.raises(PdfToolError):
        extract_content(blank_pdf(1), "nope")
    for message in (
        "Geçersiz çıkarma modu seçildi.",
        "Bu PDF'te çıkarılacak görsel yok.",
        "Bu PDF'te çıkarılacak tablo yok.",
        "Metin ve tablo çıkarma en fazla 256 MB dosyalarla çalışır; "
        "görsel çıkarma 2 GB'a kadar çalışır.",
    ):
        assert i18n.known_message(message)
    assert i18n.translate(
        "Metin ve tablo çıkarma en fazla 256 MB dosyalarla çalışır; "
        "görsel çıkarma 2 GB'a kadar çalışır.",
        "en",
    ) == (
        "Text and table extraction works with files up to 256 MB; "
        "image extraction works up to 2 GB."
    )
    assert i18n.suffix("onarildi", "en") == "repaired"
    assert i18n.suffix("metin", "en") == "text"
    assert i18n.suffix("tablolar", "en") == "tables"
    assert i18n.suffix("gorseller", "en") == "images"


# ───────────── Extract: endpoint ─────────────

@needs_unicode_font
def test_extract_endpoint_text(client):
    data = text_pdf(["Çalışma günü", "ikinci"])
    response = client.post(
        "/api/extract",
        files=upload(data, "Rapor Ünlü.pdf"),
        data={"mode": "text", "layout": "false", "pages": "all"},
        headers={"X-Lang": "en"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert "Rapor-Unlu-text.txt" in response.headers["content-disposition"]
    assert "--- Page 1 ---" in response.text and "Çalışma günü" in response.text

    tr = client.post(
        "/api/extract", files=upload(data, "Rapor.pdf"), data={"mode": "text", "pages": "2"}
    )
    assert "Rapor-metin.txt" in tr.headers["content-disposition"]
    assert "--- Sayfa 2 ---" in tr.text and "Sayfa 1" not in tr.text


def test_extract_endpoint_images_and_tables(client):
    images = client.post(
        "/api/extract",
        files=upload(image_pdf([[("a", jpeg_bytes())]]), "Rapor.pdf"),
        data={"mode": "images"},
    )
    assert images.status_code == 200
    assert images.headers["content-type"] == "application/zip"
    assert "Rapor-gorseller.zip" in images.headers["content-disposition"]
    assert zip_names(images.content) == ["page-001-01.jpg"]  # one file still comes as a ZIP

    tables = client.post(
        "/api/extract",
        files=upload(table_pdf([["A", "B"], ["1", "2"]]), "Rapor.pdf"),
        data={"mode": "tables"},
        headers={"X-Lang": "en"},
    )
    assert tables.status_code == 200
    assert tables.headers["content-type"] == "application/zip"
    assert "Rapor-tables.zip" in tables.headers["content-disposition"]
    assert zip_names(tables.content) == ["page-001-table-1.csv"]


def test_extract_endpoint_rejects_bad_input(client):
    bad_mode = client.post(
        "/api/extract", files=upload(blank_pdf(1)), data={"mode": "xml"}, headers={"X-Lang": "en"}
    )
    assert bad_mode.status_code == 422
    assert bad_mode.json()["detail"] == "Invalid extraction mode."
    locked = client.post(
        "/api/extract", files=upload(encrypt_pdf(blank_pdf(1), "pw")), data={"mode": "text"}
    )
    assert locked.json()["detail"] == ENCRYPTED
    garbage = client.post("/api/extract", files=upload(b"nope" * 50), data={"mode": "images"})
    assert garbage.json()["detail"] == INVALID
    bad_range = client.post(
        "/api/extract", files=upload(blank_pdf(2)), data={"mode": "text", "pages": "7"}
    )
    assert bad_range.status_code == 422


def test_memory_bound_modes_report_their_size_limit(client, monkeypatch):
    from pavrelio import app as app_module

    monkeypatch.setattr(app_module, "MEMORY_BOUND_LIMIT", 1024 * 1024)
    big = blank_pdf(2) + b"%" + b"0" * (2 * 1024 * 1024)
    response = client.post(
        "/api/extract", files=upload(big), data={"mode": "text"}, headers={"X-Lang": "en"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Text and table extraction works with files up to 1 MB; image extraction works up to 2 GB."
    )
    # images mode is not bound by that limit
    images = client.post("/api/extract", files=upload(big), data={"mode": "images"})
    assert images.json()["detail"] == "Bu PDF'te çıkarılacak görsel yok."
