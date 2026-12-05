"""Clean up scan: blank pages, auto orientation, deskew and enhancement."""

import json
import os
from io import BytesIO

import numpy as np
import pikepdf
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from scan_synth import (
    bars_page,
    blank_scan,
    marked_scan,
    pdf_from_images,
    scanned,
    text_page,
    vector_text_pdf,
)

from pavrelio import scan_engine, scan_tasks, spool, workers
from pavrelio.app import app, results
from pavrelio.errors import PdfToolError
from pavrelio.ocr import find_tesseract
from pavrelio.scan_service import ScanOptions, analyze_scan, clean_scan, parse_dpi

DPI = 150


def tesseract_with_osd() -> bool:
    engine = find_tesseract()
    if engine is None:
        return False
    from pathlib import Path

    folders = [engine.tessdata] if engine.tessdata else [
        str(Path(engine.executable).parent / "tessdata"),
        "/usr/share/tesseract-ocr/5/tessdata", "/usr/share/tesseract-ocr/4.00/tessdata",
        "/usr/share/tessdata", "/opt/homebrew/share/tessdata", "/usr/local/share/tessdata",
    ]
    return any((Path(folder) / "osd.traineddata").is_file() for folder in folders if folder)


needs_osd = pytest.mark.skipif(not tesseract_with_osd(), reason="Tesseract OSD data not available")


def gray_of(image: Image.Image, dpi: int = 50) -> np.ndarray:
    size = (round(image.width * dpi / DPI), round(image.height * dpi / DPI))
    return np.asarray(image.convert("L").resize(size, Image.Resampling.BOX))


def page_image(pdf_bytes: bytes, index: int = 0, dpi: int = DPI) -> Image.Image:
    document = pdfium.PdfDocument(pdf_bytes)
    try:
        bitmap = document[index].render(scale=dpi / 72, grayscale=True)
        return bitmap.to_pil()
    finally:
        document.close()


# ───────────── Blank detection ─────────────

def test_blank_page_with_scanner_noise_is_blank_at_every_sensitivity():
    ratio = scan_engine.blank_ink_ratio(gray_of(blank_scan()))
    assert ratio < scan_engine.BLANK_SENSITIVITY["low"]


def test_single_small_mark_is_not_blank_at_default_sensitivity():
    ratio = scan_engine.blank_ink_ratio(gray_of(marked_scan()))  # a 3.7 mm square
    assert ratio >= scan_engine.BLANK_SENSITIVITY["medium"]
    assert ratio < 0.01  # still tiny: the "high" preset treats it as blank
    assert ratio < scan_engine.BLANK_SENSITIVITY["high"]


def test_text_pages_are_far_from_blank():
    for page in (text_page(), bars_page()):
        assert scan_engine.blank_ink_ratio(gray_of(scanned(page))) > 0.05


def test_dust_and_edge_shadow_do_not_count_as_ink():
    noisy = scanned(Image.new("L", (1240, 1754), 255), noise=9.0, specks=300, seed=11)
    array = np.asarray(noisy).copy()
    array[:, -20:] = 40  # dark scanner edge
    array[:12, :] = 40
    ratio = scan_engine.blank_ink_ratio(gray_of(Image.fromarray(array)))
    assert ratio < scan_engine.BLANK_SENSITIVITY["medium"]


def test_black_page_is_not_blank():
    assert scan_engine.blank_ink_ratio(np.zeros((200, 150), dtype=np.uint8)) == 1.0


# ───────────── Skew ─────────────

@pytest.mark.parametrize("page", [text_page, bars_page])
def test_skew_estimate_within_a_third_of_a_degree(page):
    base = page()
    errors = []
    for angle in (-7, -5.5, -3.3, -1.1, -0.4, 0.0, 0.6, 1.7, 3.0, 4.9, 7):
        found = scan_engine.estimate_skew(np.asarray(scanned(base, angle=angle)))
        measured = 0.0 if found is None else found[0]
        errors.append(abs(measured - angle))
    assert max(errors) <= 0.3, errors


def test_skew_is_none_without_content_or_beyond_the_range():
    assert scan_engine.estimate_skew(np.asarray(blank_scan())) is None
    # 20 degrees is outside the +-10 search range: no answer rather than a wrong one
    assert scan_engine.estimate_skew(np.asarray(scanned(bars_page(), angle=20))) is None


# ───────────── Enhancement and encoding ─────────────

def background_and_ink(base: Image.Image, result: Image.Image):
    clean = np.asarray(base.convert("L"))
    from PIL import ImageFilter

    ink = np.asarray(base.convert("L").point(lambda v: 255 if v < 128 else 0)
                     .filter(ImageFilter.MinFilter(3))) == 255
    paper = np.asarray(
        base.convert("L").point(lambda v: 255 if v < 200 else 0).filter(ImageFilter.MaxFilter(9))
    ) == 0
    out = np.asarray(result.convert("L"))
    assert out.shape == clean.shape
    return out[paper], out[ink]


@pytest.mark.parametrize("mode", ["color", "gray", "bw"])
def test_enhance_whitens_the_background_and_keeps_text_dark(mode):
    base = text_page()
    scan = scanned(base, color=True)
    result = scan_engine.enhance_image(scan, mode, DPI)
    assert result.mode == {"color": "RGB", "gray": "L", "bw": "1"}[mode]
    paper, ink = background_and_ink(base, result)
    assert np.percentile(paper, 5) >= 240, np.percentile(paper, 5)
    assert np.median(paper) == 255
    assert ink.mean() < 100


def test_enhance_removes_a_tinted_shaded_background():
    dark = scanned(text_page(), paper=170, color=True)  # dim, yellowish paper
    result = np.asarray(scan_engine.enhance_image(dark, "color", DPI))
    assert np.median(result, axis=(0, 1)).min() >= 245  # every channel is white


def test_bw_is_one_bit_and_smaller_than_gray():
    scan = scanned(text_page())
    gray = scan_engine.encode_image(scan_engine.enhance_image(scan, "gray", DPI))
    bw_image = scan_engine.enhance_image(scan, "bw", DPI)
    bw = scan_engine.encode_image(bw_image)
    assert bw_image.mode == "1" and bw.bits == 1
    assert bw.pdf_filter == "CCITTFaxDecode"
    assert bw.parms["K"] == -1 and bw.parms["BlackIs1"] is True
    assert len(bw.data) * 5 < len(gray.data)


def test_ccitt_g4_roundtrip_through_pdfium():
    from pikepdf import PdfImage

    from pavrelio.scan_service import _replace_page

    bw_image = scan_engine.enhance_image(scanned(text_page()), "bw", DPI)
    encoded = scan_engine.encode_image(bw_image)
    assert encoded.pdf_filter == "CCITTFaxDecode"
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(595, 842))
    _replace_page(pdf, pdf.pages[0], encoded, 595.2, 841.92)
    buffer = BytesIO()
    pdf.save(buffer)
    with pikepdf.open(BytesIO(buffer.getvalue())) as reopened:
        image = next(iter(reopened.pages[0].images.values()))
        assert str(image.Filter) == "/CCITTFaxDecode" and int(image.BitsPerComponent) == 1
        decoded = PdfImage(image).as_pil_image().convert("L")
    assert np.array_equal(np.asarray(decoded) > 127, np.asarray(bw_image.convert("L")) > 127)
    rendered = page_image(buffer.getvalue())  # PDFium shows black text on white, not inverted
    expected = bw_image.convert("L").resize(rendered.size, Image.Resampling.BOX)
    assert abs(np.asarray(rendered).mean() - np.asarray(expected).mean()) < 6
    assert np.asarray(rendered).mean() > 200


# ───────────── Whole documents ─────────────

def ten_page_scan() -> tuple[bytes, dict]:
    base = text_page()
    images, truth = [], {"blank": [], "marked": [], "tilt": {}}
    for number in range(10):
        if number in (2, 6):
            images.append(blank_scan(seed=number))
            truth["blank"].append(number + 1)
        elif number == 4:
            images.append(marked_scan())
            truth["marked"].append(number + 1)
        else:
            angle = [0, 2.5, 0, -4.0, 0, 0, 0, 6.0, 0.8, -1.5][number]
            images.append(scanned(base, angle=angle, seed=number))
            truth["tilt"][number + 1] = angle
    return pdf_from_images(images), truth


def test_analyze_reports_blank_pages_and_skew():
    document, truth = ten_page_scan()
    report = analyze_scan(document, ScanOptions(remove_blank=True, deskew=True))
    assert [page["page"] for page in report["pages"]] == list(range(1, 11))
    assert report["blank"] == truth["blank"]  # nothing else is blank, the marked page included
    by_page = {page["page"]: page for page in report["pages"]}
    assert by_page[5]["blank"] is False and by_page[5]["ink_percent"] > 0
    assert by_page[3]["ink_percent"] == 0.0
    for number, angle in truth["tilt"].items():
        assert abs((by_page[number]["skew"] or 0.0) - angle) <= 0.3, number
        assert by_page[number]["deskew"] is (abs(angle) >= 0.2)
    assert all(page["kind"] == "scan" for page in report["pages"])


def test_clean_removes_blank_pages_and_reports_them():
    document, truth = ten_page_scan()
    result, report = clean_scan(document, ScanOptions(remove_blank=True))
    assert report["removed"] == truth["blank"] == report["blank"]
    with pikepdf.open(BytesIO(result)) as pdf:
        assert len(pdf.pages) == 8
    assert 5 not in report["removed"]  # the marked page stays


def test_report_only_keeps_every_page():
    document, truth = ten_page_scan()
    result, report = clean_scan(document, ScanOptions(remove_blank=True, report_only=True))
    assert report["blank"] == truth["blank"]
    assert report["removed"] == [] and report["report_only"] is True
    with pikepdf.open(BytesIO(result)) as pdf:
        assert len(pdf.pages) == 10


def test_keep_pages_overrides_a_blank_page():
    document, _ = ten_page_scan()
    result, report = clean_scan(document, ScanOptions(remove_blank=True, keep_pages="3"))
    assert report["removed"] == [7]
    with pikepdf.open(BytesIO(result)) as pdf:
        assert len(pdf.pages) == 9


def test_sensitivity_high_drops_the_marked_page_too():
    document, truth = ten_page_scan()
    _, report = clean_scan(document, ScanOptions(remove_blank=True, sensitivity="high"))
    assert set(report["removed"]) == set(truth["blank"]) | set(truth["marked"])


def test_all_blank_document_is_refused():
    document = pdf_from_images([blank_scan(), blank_scan(seed=9)])
    with pytest.raises(PdfToolError, match="en az bir sayfa kalmalı"):
        clean_scan(document, ScanOptions(remove_blank=True))


def test_nothing_selected_is_refused():
    with pytest.raises(PdfToolError, match="en az bir işlem"):
        clean_scan(pdf_from_images([scanned(text_page())]), ScanOptions())


def test_invalid_options_are_refused():
    document = pdf_from_images([scanned(text_page())])
    for options in (ScanOptions(enhance=True, mode="sepia"),
                    ScanOptions(remove_blank=True, sensitivity="extreme"),
                    ScanOptions(enhance=True, dpi=123)):
        with pytest.raises(PdfToolError):
            clean_scan(document, options)
    assert parse_dpi("original") is None and parse_dpi("300") == 300


def test_deskew_straightens_pages():
    base = text_page()
    document = pdf_from_images([scanned(base, angle=a, seed=i) for i, a in
                                enumerate((3.0, -5.0, 0.0))])
    result, report = clean_scan(document, ScanOptions(deskew=True))
    assert [entry[0] for entry in report["deskewed"]] == [1, 2]  # page 3 was straight
    for index in range(3):
        found = scan_engine.estimate_skew(np.asarray(page_image(result, index)))
        assert found is None or abs(found[0]) <= 0.3


def test_enhanced_pages_are_clean_and_smaller():
    document = pdf_from_images([scanned(text_page(), color=True, seed=i) for i in range(3)])
    sizes = {}
    for mode in ("color", "gray", "bw"):
        result, report = clean_scan(document, ScanOptions(enhance=True, mode=mode, dpi=150))
        sizes[mode] = len(result)
        assert report["enhanced"] == 3 and report["mode"] == mode and report["dpi"] == 150
        page = np.asarray(page_image(result))
        assert np.percentile(page, 90) >= 250  # white paper
        assert page.min() <= 40  # black text
    assert sizes["bw"] < sizes["gray"] < len(document)
    assert sizes["bw"] * 5 < sizes["gray"]


def test_output_dpi_choice_and_original():
    document = pdf_from_images([scanned(text_page())], dpi=150)
    widths = {}
    for dpi in ("150", "300", "original"):
        result, _ = clean_scan(document, ScanOptions(enhance=True, mode="gray", dpi=parse_dpi(dpi)))
        with pikepdf.open(BytesIO(result)) as pdf:
            image = next(iter(pdf.pages[0].images.values()))
            widths[dpi] = int(image.Width)
            assert round(float(pdf.pages[0].MediaBox[2])) == 595
    assert abs(widths["150"] - 1240) <= 2 and abs(widths["300"] - 2480) <= 2
    assert abs(widths["original"] - 1240) <= 2  # the scan's own 150 dpi


def test_vector_pages_are_never_rasterized_and_mixed_documents_work():
    vector = vector_text_pdf(2)
    scan = pdf_from_images([scanned(text_page(), angle=2.0), blank_scan()])
    with pikepdf.open(BytesIO(vector)) as pdf, pikepdf.open(BytesIO(scan)) as other:
        pdf.pages.extend(other.pages)
        buffer = BytesIO()
        pdf.save(buffer)
    mixed = buffer.getvalue()
    with pikepdf.open(BytesIO(mixed)) as pdf:
        before = [page.Contents.read_bytes() for page in pdf.pages[:2]]
    result, report = clean_scan(
        mixed, ScanOptions(remove_blank=True, deskew=True, enhance=True, mode="bw", dpi=150)
    )
    assert report["removed"] == [4] and report["deskewed"][0][0] == 3
    with pikepdf.open(BytesIO(result)) as pdf:
        assert len(pdf.pages) == 3
        assert [page.Contents.read_bytes() for page in pdf.pages[:2]] == before
        assert not any(page.get_images() if hasattr(page, "get_images") else page.images
                       for page in pdf.pages[:2])  # no image was introduced
        assert "/CCITTFaxDecode" in str(next(iter(pdf.pages[2].images.values())).Filter)
    reader = pdfium.PdfDocument(result)
    assert "Vector text page 1" in reader[0].get_textpage().get_text_bounded()
    reader.close()


def test_pages_with_annotations_or_text_are_protected():
    document = vector_text_pdf(1)
    result, report = clean_scan(document, ScanOptions(remove_blank=True, enhance=True))
    assert report["removed"] == [] and report["rasterized"] == 0
    with pikepdf.open(BytesIO(result)) as pdf:
        assert not pdf.pages[0].images

    scan = pdf_from_images([scanned(text_page()), scanned(text_page(), seed=4)])
    with pikepdf.open(BytesIO(scan)) as pdf:
        pdf.pages[1].Annots = pdf.make_indirect(pikepdf.Array([pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Text, Rect=[10, 10, 30, 30]))]))
        buffer = BytesIO()
        pdf.save(buffer)
    _, report = clean_scan(buffer.getvalue(), ScanOptions(enhance=True))
    assert report["rasterized"] == 1  # the page with the annotation was left alone


def test_text_layer_orientation_is_applied_losslessly_without_tesseract(monkeypatch):
    monkeypatch.setattr("pavrelio.scan_service.find_tesseract", lambda: None)
    sideways = vector_text_pdf(2)
    with pikepdf.open(BytesIO(sideways)) as pdf:
        pdf.pages[0].Rotate = 90  # text now reads bottom to top
        buffer = BytesIO()
        pdf.save(buffer)
    document = buffer.getvalue()
    analysis = analyze_scan(document, ScanOptions(auto_rotate=True))
    assert analysis["pages"][0]["orientation"]["source"] == "text"
    assert analysis["pages"][0]["orientation"]["angle"] == 270  # rotate 270 more: upright
    assert analysis["pages"][1]["orientation"]["apply"] is False  # already upright
    result, report = clean_scan(document, ScanOptions(auto_rotate=True))
    assert report["rotated"] == [[1, 270, "text"]]
    with pikepdf.open(BytesIO(result)) as pdf:
        assert int(pdf.pages[0].Rotate) == 0
        assert "BT" in pdf.pages[0].Contents.read_bytes().decode("latin-1")  # still vector


@needs_osd
@pytest.mark.parametrize("turn", [90, 180, 270])
def test_osd_orientation_fixes_rotated_scans(turn):
    base = scanned(text_page(width=1654, height=2339, dpi=200), seed=turn)
    skewed = base.rotate(-turn, expand=True)  # a clockwise ``turn`` degrees
    document = pdf_from_images([base, skewed], dpi=200)
    analysis = analyze_scan(document, ScanOptions(auto_rotate=True))
    upright, turned = analysis["pages"]
    assert upright["orientation"]["angle"] == 0
    assert turned["orientation"]["angle"] == (360 - turn) % 360
    assert turned["orientation"]["apply"] is True
    result, report = clean_scan(document, ScanOptions(auto_rotate=True))
    assert report["rotated"] == [[2, (360 - turn) % 360, "ocr"]]
    with pikepdf.open(BytesIO(result)) as pdf:
        assert int(pdf.pages[1].Rotate) == (360 - turn) % 360  # image untouched
    fixed = page_image(result, 1, 100)
    assert fixed.width < fixed.height  # portrait again


@needs_osd
def test_orientation_is_baked_into_re_rendered_pages():
    base = scanned(text_page(width=1654, height=2339, dpi=200))
    document = pdf_from_images([base.rotate(90, expand=True)], dpi=200)
    result, report = clean_scan(document, ScanOptions(auto_rotate=True, enhance=True, dpi=150))
    assert report["rotated"] == [[1, 90, "ocr"]] and report["rasterized"] == 1
    with pikepdf.open(BytesIO(result)) as pdf:
        assert int(pdf.pages[0].Rotate) == 0
        assert float(pdf.pages[0].MediaBox[2]) < float(pdf.pages[0].MediaBox[3])
    assert analyze_scan(result, ScanOptions(auto_rotate=True))["pages"][0]["orientation"][
        "angle"] == 0


def test_orientation_unavailable_without_tesseract_leaves_scans_alone(monkeypatch):
    monkeypatch.setattr("pavrelio.scan_service.find_tesseract", lambda: None)
    document = pdf_from_images([scanned(text_page()).rotate(90, expand=True)])
    result, report = clean_scan(document, ScanOptions(auto_rotate=True))
    assert report["rotated"] == [] and report["tesseract"] is False
    with pikepdf.open(BytesIO(result)) as pdf:
        assert int(pdf.pages[0].get("/Rotate", 0)) == 0


# ───────────── Parallel, disk-backed ─────────────

def test_parallel_result_equals_serial(monkeypatch):
    document, _ = ten_page_scan()
    options = ScanOptions(remove_blank=True, deskew=True, enhance=True, mode="gray", dpi=150)
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    expected, expected_report = clean_scan(document, options)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    before = workers.status()["parallel_jobs"]
    try:
        actual, report = clean_scan(document, options)
    finally:
        workers.shutdown(wait=True)
    assert workers.status()["parallel_jobs"] >= before + 2  # analysis and processing
    assert report == expected_report
    assert actual == expected


def test_disk_backed_input_works_page_by_page(tmp_path):
    document, truth = ten_page_scan()
    path = tmp_path / "scan.pdf"
    path.write_bytes(document)
    result, report = clean_scan(path, ScanOptions(remove_blank=True, enhance=True, dpi=150),
                                spool=True)
    assert report["removed"] == truth["blank"]
    data = result.read() if hasattr(result, "read") else result
    with pikepdf.open(BytesIO(data)) as pdf:
        assert len(pdf.pages) == 8
    if hasattr(result, "close"):
        result.close()


def test_worker_tasks_are_importable_and_picklable():
    import pickle

    encoded = scan_engine.encode_image(Image.new("L", (40, 40), 200))
    assert pickle.loads(pickle.dumps(encoded)) == encoded
    for function in (scan_tasks.analyze_pages, scan_tasks.process_pages):
        assert pickle.loads(pickle.dumps(function)) is function


# ───────────── Endpoints ─────────────

@pytest.fixture
def client():
    app.state.desktop = False
    before = set(spool.spool_files())
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()
    assert set(spool.spool_files()) - before == set(), "temp files left behind"


def test_clean_endpoint_names_header_and_result(client):
    document, truth = ten_page_scan()
    data = {"remove_blank": "true", "deskew": "true", "enhance": "true", "mode": "bw",
            "dpi": "150"}
    response = client.post("/api/scan/clean", files={"file": ("Tarama.pdf", document,
                                                              "application/pdf")}, data=data)
    assert response.status_code == 200
    assert "Tarama-iyilestirilmis.pdf" in response.headers["content-disposition"]
    report = json.loads(response.headers["x-pavrelio-scan"])
    response.headers["x-pavrelio-scan"].encode("ascii")
    assert report["removed"] == truth["blank"] and report["mode"] == "bw"
    assert report["enhanced"] == 8
    with pikepdf.open(BytesIO(response.content)) as pdf:
        assert len(pdf.pages) == 8

    english = client.post("/api/scan/clean", files={"file": ("Scan.pdf", document,
                                                             "application/pdf")},
                          data={"remove_blank": "true"}, headers={"X-Lang": "en"})
    assert "Scan-cleaned.pdf" in english.headers["content-disposition"]


def test_clean_endpoint_errors_are_translated(client):
    document = pdf_from_images([blank_scan()])
    files = {"file": ("a.pdf", document, "application/pdf")}
    tr = client.post("/api/scan/clean", files=files, data={})
    assert tr.status_code == 422 and "en az bir işlem" in tr.json()["detail"]
    en = client.post("/api/scan/clean", files=files, data={}, headers={"X-Lang": "en"})
    assert en.json()["detail"] == "Select at least one clean-up step for the scan."
    en = client.post("/api/scan/clean", files=files, data={"remove_blank": "true"},
                     headers={"X-Lang": "en"})
    assert en.json()["detail"] == "All pages look blank; at least one page must remain."
    en = client.post("/api/scan/clean", files=files, data={"enhance": "true", "mode": "x"},
                     headers={"X-Lang": "en"})
    assert en.json()["detail"] == "Invalid output mode."


def test_analyze_endpoint_with_file_and_registered_document(client):
    document, truth = ten_page_scan()
    data = {"auto_rotate": "false", "deskew": "true"}
    by_file = client.post("/api/scan/analyze", data=data,
                          files={"file": ("a.pdf", document, "application/pdf")})
    assert by_file.status_code == 200
    body = by_file.json()
    assert body["blank"] == truth["blank"] and len(body["pages"]) == 10
    assert set(body["pages"][0]) >= {"page", "kind", "blank", "ink_percent", "orientation",
                                      "skew", "deskew"}
    registered = client.post("/api/documents", files={"file": ("a.pdf", document,
                                                               "application/pdf")}).json()
    by_id = client.post("/api/scan/analyze", data={**data, "document_id": registered["id"]})
    assert by_id.json() == body
    assert client.post("/api/scan/analyze", data={"document_id": "nope"}).status_code == 404
    assert client.post("/api/scan/analyze").status_code == 422
    client.delete(f"/api/documents/{registered['id']}")


def test_large_upload_is_spooled_and_cleaned_up(client, monkeypatch):
    monkeypatch.setattr(spool, "SPOOL_THRESHOLD", 1024)
    document = pdf_from_images([scanned(text_page()), blank_scan()])
    response = client.post(
        "/api/scan/clean", files={"file": ("a.pdf", document, "application/pdf")},
        data={"remove_blank": "true", "enhance": "true", "mode": "gray", "dpi": "150"},
    )
    assert response.status_code == 200
    with pikepdf.open(BytesIO(response.content)) as pdf:
        assert len(pdf.pages) == 1


# ───────────── Licenses ─────────────

def test_numpy_passes_the_strict_license_gate():
    import sys
    from importlib.metadata import distribution

    from pavrelio import third_party

    component = third_party.python_component(distribution("numpy"))
    assert component.texts and "BSD" in component.license.upper()
    assert third_party.copyleft_violations([component], sys.platform) == []
    # and the whole inventory, as the release build computes it, stays clean
    third_party.build_inventory(["libtesseract-5.dll"], strict=True)


def test_libquadmath_is_never_waved_through():
    from pavrelio import third_party

    lgpl = third_party.Component(
        "numpy", "BSD-3-Clause",
        texts=[{"title": "LICENSE.txt", "text":
                "Name: libquadmath\nFiles: numpy.libs/libquadmath*.so\n"
                "License: LGPL-2.1-or-later"}],
    )
    assert third_party.copyleft_violations([lgpl], "linux") != []
    assert third_party.match_library("libquadmath-96973f99.so.0.0.0") is None
    runtime = third_party.Component(
        "numpy", "BSD-3-Clause",
        texts=[{"title": "LICENSE.txt", "text":
                "Name: GCC runtime library libgfortran\nLicense: GPL-3.0-or-later WITH "
                "GCC-exception-3.1"}],
    )
    assert third_party.copyleft_violations([runtime], "linux") == []


def test_environment_has_no_stray_scan_files():
    assert not [name for name in os.listdir(os.getcwd()) if name.startswith("osd-")]
