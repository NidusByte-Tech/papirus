"""PDF -> images in WebP, TIFF, BMP and GIF, colour modes, and TIFF/WebP/BMP/GIF -> PDF
(roadmap #37)."""

import gc
import io
import weakref
import zipfile
from zipfile import ZipFile

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageChops
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from pavrelio import image_formats, spool, workers
from pavrelio.app import app
from pavrelio.errors import PdfToolError
from pavrelio.tools_service import images_to_pdf, pdf_to_images


def make_pdf(pages=3, width=200, height=100):
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(width, height))
    for number in range(pages):
        sheet.setFillColorRGB(0.1, 0.4, 0.8)
        sheet.rect(10, 10, 60, 40, fill=1, stroke=0)
        sheet.setFillColorRGB(0.9, 0.9, 0.9)  # a light grey patch: white in black and white
        sheet.rect(100, 10, 40, 40, fill=1, stroke=0)
        sheet.setFillColorRGB(0, 0, 0)
        sheet.drawString(10, 80, f"Page {number + 1} of {pages}")
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def opened(data):
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def render_png(pdf, scale=1.0):
    document = pdfium.PdfDocument(pdf)
    try:
        page = document[0]
        bitmap = page.render(scale=scale, draw_annots=True)
        image = bitmap.to_pil().convert("RGB")
        bitmap.close()
        page.close()
        return image
    finally:
        document.close()


# ───────────── Every format opens with Pillow ─────────────

@pytest.mark.parametrize(("fmt", "pillow", "mode"), [
    ("png", "PNG", "RGB"), ("jpg", "JPEG", "RGB"), ("webp", "WEBP", "RGB"),
    ("tiff", "TIFF", "RGB"), ("bmp", "BMP", "RGB"), ("gif", "GIF", "P"),
])
def test_each_format_has_the_right_mode_and_size(fmt, pillow, mode):
    data, extension = pdf_to_images(make_pdf(1), fmt, 72, "all")
    assert extension == fmt
    image = opened(data)
    assert image.format == pillow and image.mode == mode and image.size == (200, 100)
    big, _ = pdf_to_images(make_pdf(1), fmt, 150, "all")
    assert opened(big).size == (417, 209)


@pytest.mark.parametrize("fmt", ["webp", "tiff", "bmp", "gif"])
def test_several_pages_make_a_zip_with_that_extension(fmt):
    data, extension = pdf_to_images(make_pdf(3), fmt, 72, "all")
    assert extension == "zip"
    with ZipFile(io.BytesIO(data)) as archive:
        assert archive.namelist() == [f"{n:02d}.{fmt}" for n in (1, 2, 3)]
        assert all(opened(archive.read(n)).size == (200, 100) for n in archive.namelist())


def test_aliases_and_invalid_options():
    assert pdf_to_images(make_pdf(1), "tif", 72)[1] == "tiff"
    assert pdf_to_images(make_pdf(1), "jpeg", 72)[1] == "jpg"
    for kwargs in ({"image_format": "svg"}, {"color_mode": "sepia"}, {"quality": 101},
                   {"quality": -5}, {"compression": "rle"}, {"threshold": 0}, {"threshold": 256}):
        with pytest.raises(PdfToolError):
            pdf_to_images(make_pdf(1), dpi=72, **{"image_format": "png", **kwargs})


# ───────────── PNG and JPG stay what they were ─────────────

def test_png_and_jpg_defaults_are_unchanged():
    pdf = make_pdf(1)
    expected = io.BytesIO()
    render_png(pdf, 72 / 72).save(expected, format="PNG", dpi=(72, 72))
    assert pdf_to_images(pdf, "png", 72)[0] == expected.getvalue()
    expected_jpg = io.BytesIO()
    render_png(pdf).save(expected_jpg, format="JPEG", dpi=(72, 72), quality=90, optimize=True)
    assert pdf_to_images(pdf, "jpg", 72)[0] == expected_jpg.getvalue()
    # an explicit quality of 90 takes the new code path and gives the same file
    assert pdf_to_images(pdf, "jpg", 72, quality=90)[0] == expected_jpg.getvalue()
    low = pdf_to_images(pdf, "jpg", 72, quality=20)[0]
    assert len(low) < len(expected_jpg.getvalue())


# ───────────── Colour modes ─────────────

@pytest.mark.parametrize(("fmt", "gray_mode", "bw_mode"), [
    ("png", "L", "1"), ("jpg", "L", "L"), ("tiff", "L", "1"), ("bmp", "L", "1"),
    ("gif", ("L", "P"), ("1", "P", "L")), ("webp", "RGB", "RGB"),
])
def test_gray_and_black_and_white(fmt, gray_mode, bw_mode):
    pdf = make_pdf(1)
    gray = opened(pdf_to_images(pdf, fmt, 72, color_mode="gray")[0])
    assert gray.mode in (gray_mode if isinstance(gray_mode, tuple) else (gray_mode,))
    bw = opened(pdf_to_images(pdf, fmt, 72, color_mode="bw")[0])
    assert bw.mode in (bw_mode if isinstance(bw_mode, tuple) else (bw_mode,))
    values = set(bw.convert("L").getdata())
    if fmt in {"png", "tiff", "bmp"}:  # lossless: only black and white
        assert values == {0, 255}
    else:  # JPEG and WebP blur the edges; GIF may use palette entries
        assert min(values) < 40 and max(values) > 215


def test_threshold_decides_where_black_starts():
    pdf = make_pdf(1)
    white = opened(pdf_to_images(pdf, "png", 72, color_mode="bw", threshold=100)[0])
    black = opened(pdf_to_images(pdf, "png", 72, color_mode="bw", threshold=250)[0])
    patch = (120, 70)  # inside the light grey patch (230/255)
    assert white.convert("L").getpixel(patch) == 255
    assert black.convert("L").getpixel(patch) == 0
    assert sum(black.convert("L").getdata()) < sum(white.convert("L").getdata())


def test_gif_color_is_a_real_palette():
    image = opened(pdf_to_images(make_pdf(1), "gif", 72)[0])
    assert image.mode == "P" and 2 <= len(image.getcolors()) <= 256


# ───────────── WebP ─────────────

def test_webp_lossless_round_trips_exactly():
    pdf = make_pdf(1)
    source = render_png(pdf)
    lossless = opened(pdf_to_images(pdf, "webp", 72, lossless=True)[0]).convert("RGB")
    assert ImageChops.difference(source, lossless).getbbox() is None
    lossy = opened(pdf_to_images(pdf, "webp", 72, quality=10)[0]).convert("RGB")
    assert ImageChops.difference(source, lossy).getbbox() is not None


def test_webp_quality_changes_the_size():
    pdf = make_pdf(1, 600, 400)
    small = pdf_to_images(pdf, "webp", 150, quality=15)[0]
    large = pdf_to_images(pdf, "webp", 150, quality=95)[0]
    assert len(small) < len(large)
    assert opened(small).size == opened(large).size


# ───────────── TIFF ─────────────

@pytest.mark.parametrize(("choice", "expected"), [
    ("lzw", "tiff_lzw"), ("deflate", "tiff_adobe_deflate"), ("jpeg", "jpeg"), ("none", "raw"),
])
def test_tiff_compression_choices(choice, expected):
    image = opened(pdf_to_images(make_pdf(1), "tiff", 72, compression=choice)[0])
    assert image.info["compression"] == expected and image.size == (200, 100)


def test_one_bit_tiff_uses_ccitt_g4():
    image = opened(pdf_to_images(make_pdf(1), "tiff", 150, color_mode="bw")[0])
    assert image.mode == "1" and image.info["compression"] == "group4"
    plain = pdf_to_images(make_pdf(1), "tiff", 150, color_mode="gray")[0]
    g4 = pdf_to_images(make_pdf(1), "tiff", 150, color_mode="bw")[0]
    assert len(g4) < len(plain) / 3
    forced = opened(pdf_to_images(make_pdf(1), "tiff", 150, color_mode="bw", compression="none")[0])
    assert forced.mode == "1" and forced.info["compression"] == "raw"


def test_multipage_tiff_has_one_frame_per_page():
    pdf = make_pdf(5)
    data, extension = pdf_to_images(pdf, "tiff", 72, multipage=True)
    assert extension == "tiff"  # not a ZIP, not even for several pages
    image = opened(data)
    assert image.n_frames == 5 and image.size == (200, 100)
    reference = render_png(pdf)
    first = {tuple(reference.getpixel((x, 70))) for x in range(10, 60)}
    assert tuple(image.convert("RGB").getpixel((30, 70))) in first
    # page order is the PDF's: the text sits at the same place but the digit differs
    frames = []
    for index in range(5):
        image.seek(index)
        frames.append(image.convert("L").tobytes())
    assert len(set(frames)) == 5
    subset, _ = pdf_to_images(pdf, "tiff", 72, "2-4", multipage=True)
    assert opened(subset).n_frames == 3
    single, extension = pdf_to_images(pdf, "tiff", 72, "1", multipage=True)
    assert extension == "tiff" and opened(single).n_frames == 1


def test_multipage_tiff_black_and_white_and_compressions():
    pdf = make_pdf(4)
    bw = opened(pdf_to_images(pdf, "tiff", 72, multipage=True, color_mode="bw")[0])
    assert bw.n_frames == 4 and bw.mode == "1" and bw.info["compression"] == "group4"
    for choice in ("lzw", "deflate", "jpeg"):
        image = opened(pdf_to_images(pdf, "tiff", 72, multipage=True, compression=choice)[0])
        assert image.n_frames == 4 and image.mode == "RGB"
    gray = opened(pdf_to_images(pdf, "tiff", 72, multipage=True, color_mode="gray")[0])
    assert gray.n_frames == 4 and gray.mode == "L"


def test_multipage_flag_is_ignored_for_other_formats():
    data, extension = pdf_to_images(make_pdf(2), "png", 72, multipage=True)
    assert extension == "zip"


def test_multipage_tiff_from_a_file_and_blob(tmp_path):
    path = tmp_path / "in.pdf"
    path.write_bytes(make_pdf(6))
    before = set(spool.spool_files())
    blob, extension = pdf_to_images(path, "tiff", 72, multipage=True, spool=True)
    try:
        assert extension == "tiff" and opened(blob.read()).n_frames == 6
    finally:
        blob.close()
    assert set(spool.spool_files()) - before == set()  # scratch pages and result are gone


def test_multipage_tiff_with_the_worker_pool_matches_serial(monkeypatch):
    pdf = make_pdf(6)
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    expected, _ = pdf_to_images(pdf, "tiff", 72, multipage=True, color_mode="bw")
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    try:
        actual, _ = pdf_to_images(pdf, "tiff", 72, multipage=True, color_mode="bw")
        assert workers._broken is False
    finally:
        workers.shutdown(wait=True)
    one, two = opened(expected), opened(actual)
    assert one.n_frames == two.n_frames == 6
    for index in range(6):
        one.seek(index)
        two.seek(index)
        assert one.tobytes() == two.tobytes()


def test_the_tiff_writer_takes_pages_one_at_a_time(tmp_path):
    alive = []
    peak = 0

    def pages():
        nonlocal peak
        for number in range(12):
            image = Image.new("RGB", (64, 64), (number * 20, 10, 10))
            alive.append(weakref.ref(image))
            gc.collect()
            peak = max(peak, sum(1 for ref in alive if ref() is not None))
            yield image
            del image

    options = image_formats.normalize("tiff", multipage=True)
    count = image_formats.write_multipage_tiff(tmp_path / "x.tiff", pages(), options, 72)
    assert count == 12 and peak <= 2  # the generator is never turned into a list
    with Image.open(tmp_path / "x.tiff") as image:
        assert image.n_frames == 12


# ───────────── Images -> PDF ─────────────

def page_count(pdf):
    return len(PdfReader(io.BytesIO(pdf)).pages)


def make_tiff(frames=3, mode="RGB", size=(120, 80), compression="tiff_lzw"):
    images = [Image.new(mode, size, 255 - index * 60 if mode != "RGB" else (index * 80, 50, 120))
              for index in range(frames)]
    out = io.BytesIO()
    images[0].save(out, format="TIFF", save_all=True, append_images=images[1:],
                   compression=compression)
    return out.getvalue()


def test_multipage_tiff_becomes_one_pdf_page_per_frame():
    pdf = images_to_pdf([("scan.tiff", make_tiff(4))])
    assert page_count(pdf) == 4
    assert page_count(images_to_pdf([("a.tif", make_tiff(2)), ("b.tif", make_tiff(3))])) == 5
    assert page_count(images_to_pdf([("one.tiff", make_tiff(1))])) == 1


@pytest.mark.parametrize("make", [
    lambda: make_tiff(3, "1", compression="group4"), lambda: make_tiff(2, "L"),
])
def test_one_bit_and_gray_tiff_frames(make):
    data = make()
    assert page_count(images_to_pdf([("s.tiff", data)])) == len(list(range(opened(data).n_frames)))


@pytest.mark.parametrize("fmt", ["WEBP", "BMP", "GIF", "PNG", "TIFF"])
def test_other_formats_are_one_page(fmt):
    out = io.BytesIO()
    Image.new("RGB", (90, 60), (200, 30, 30)).save(out, format=fmt)
    assert page_count(images_to_pdf([(f"x.{fmt.lower()}", out.getvalue())])) == 1


def test_gif_and_webp_use_the_first_frame_only():
    frames = [Image.new("P", (40, 40), index) for index in range(3)]
    gif = io.BytesIO()
    frames[0].save(gif, format="GIF", save_all=True, append_images=frames[1:])
    assert page_count(images_to_pdf([("anim.gif", gif.getvalue())])) == 1
    rgb = [Image.new("RGB", (40, 40), (index * 90, 0, 0)) for index in range(3)]
    webp = io.BytesIO()
    rgb[0].save(webp, format="WEBP", save_all=True, append_images=rgb[1:])
    assert page_count(images_to_pdf([("anim.webp", webp.getvalue())])) == 1


def test_frame_limit_and_unreadable_images(monkeypatch):
    from pavrelio import tools_service

    monkeypatch.setattr(tools_service, "MAX_TIFF_FRAMES", 3)
    assert page_count(images_to_pdf([("many.tiff", make_tiff(10))])) == 3  # capped per file
    with pytest.raises(PdfToolError):
        images_to_pdf([("a.tiff", make_tiff(3)), ("b.tiff", make_tiff(3))])  # 6 > 3
    with pytest.raises(PdfToolError) as caught:
        images_to_pdf([("broken.tiff", b"II*\x00garbage")])
    assert "okunabilir bir görsel değil" in str(caught.value)


def test_round_trip_pdf_to_tiff_to_pdf():
    tiff, _ = pdf_to_images(make_pdf(3), "tiff", 72, multipage=True)
    again = images_to_pdf([("pages.tiff", tiff)], page_size="fit", margin="none")
    assert page_count(again) == 3


# ───────────── API and batch ─────────────

@pytest.fixture
def client():
    app.state.desktop = False
    before = set(spool.spool_files())
    with TestClient(app) as test_client:
        yield test_client
    assert set(spool.spool_files()) - before == set(), "temp files left behind"


def post_images(client, data, headers=None, pdf=None):
    return client.post(
        "/api/convert/images", files={"file": ("rapor.pdf", pdf or make_pdf(3), "application/pdf")},
        data={"dpi": "72", **data}, headers=headers or {},
    )


@pytest.mark.parametrize(("fmt", "media"), [
    ("webp", "image/webp"), ("tiff", "image/tiff"), ("bmp", "image/bmp"), ("gif", "image/gif"),
    ("png", "image/png"), ("jpg", "image/jpeg"),
])
def test_endpoint_single_page_in_every_format(client, fmt, media):
    response = post_images(client, {"format": fmt, "pages": "1"})
    assert response.status_code == 200 and response.headers["content-type"] == media
    assert f"rapor-gorsel.{fmt}" in response.headers["content-disposition"]
    assert opened(response.content).size == (200, 100)


def test_endpoint_options_and_names_in_both_languages(client):
    zipped = post_images(client, {"format": "webp", "lossless": "true", "color_mode": "gray"})
    assert "rapor-gorseller.zip" in zipped.headers["content-disposition"]
    with ZipFile(io.BytesIO(zipped.content)) as archive:
        assert archive.namelist() == ["01.webp", "02.webp", "03.webp"]
    multi = post_images(client, {"format": "tiff", "multipage": "true", "compression": "deflate",
                                 "color_mode": "bw", "threshold": "140"}, {"X-Lang": "en"})
    assert multi.headers["content-type"] == "image/tiff"
    assert "rapor-image.tiff" in multi.headers["content-disposition"]
    image = opened(multi.content)
    assert image.n_frames == 3 and image.mode == "1"
    jpg = post_images(client, {"format": "jpg", "quality": "20", "pages": "1"})
    assert opened(jpg.content).format == "JPEG"
    default = post_images(client, {"pages": "1"})  # no new field: PNG as before
    assert opened(default.content).format == "PNG"


def test_endpoint_errors_are_translated(client):
    def detail(data):
        response = post_images(client, data, {"X-Lang": "en"})
        assert response.status_code == 422
        return response.json()["detail"]

    assert detail({"format": "svg"}) == "Invalid image format."
    assert detail({"color_mode": "sepia"}) == "Invalid colour mode."
    assert detail({"quality": "500"}) == "Invalid image quality."
    assert detail({"compression": "rle"}) == "Invalid TIFF compression."
    assert detail({"threshold": "0"}) == "Invalid threshold."
    assert detail({"dpi": "10"}) == "Invalid resolution."


def test_endpoint_images_to_pdf_from_a_multipage_tiff(client):
    response = client.post(
        "/api/images-to-pdf",
        files=[("files", ("sayfalar.tiff", make_tiff(4), "image/tiff")),
               ("files", ("a.webp", _webp(), "image/webp"))],
    )
    assert response.status_code == 200
    assert page_count(response.content) == 5
    assert "sayfalar-gorsellerden.pdf" in response.headers["content-disposition"]


def _webp():
    out = io.BytesIO()
    Image.new("RGB", (50, 50), (10, 200, 10)).save(out, format="WEBP")
    return out.getvalue()


def test_csrf_still_blocks_other_origins(client):
    evil = post_images(client, {"format": "tiff"}, {"Origin": "https://evil.example"})
    assert evil.status_code == 403
    same = post_images(client, {"format": "tiff"}, {"Origin": "http://testserver"})
    assert same.status_code == 200


def test_batch_images_operation_takes_the_new_options(client):
    import json
    import time

    response = client.post(
        "/api/batch", files=[("files", ("A.pdf", make_pdf(3), "application/pdf")),
                             ("files", ("B.pdf", make_pdf(1), "application/pdf"))],
        data={"operation": "images", "options": json.dumps({
            "format": "tiff", "dpi": 72, "multipage": True, "color_mode": "bw",
            "threshold": 128, "compression": "lzw"})},
    )
    assert response.status_code == 200
    job = response.json()["job_id"]
    for _ in range(600):
        status = client.get(f"/api/batch/{job}").json()
        if status["state"] in {"done", "failed", "cancelled"}:
            break
        time.sleep(0.05)
    assert status["state"] == "done" and status["failed"] == 0, status
    result = client.get(f"/api/batch/{job}/result")
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        names = [n for n in archive.namelist() if n != "rapor.txt"]
        assert names == ["A-gorsel.tiff", "B-gorsel.tiff"]
        assert opened(archive.read("A-gorsel.tiff")).n_frames == 3
        assert opened(archive.read("A-gorsel.tiff")).mode == "1"
    client.delete(f"/api/batch/{job}")
    bad = client.post(
        "/api/batch", files=[("files", ("A.pdf", make_pdf(1), "application/pdf"))],
        data={"operation": "images", "options": json.dumps({"format": "svg"})},
        headers={"X-Lang": "en"},
    )
    assert bad.status_code == 422 and bad.json()["detail"] == "Invalid image format."
    worse = client.post(
        "/api/batch", files=[("files", ("A.pdf", make_pdf(1), "application/pdf"))],
        data={"operation": "images", "options": json.dumps({"format": "png", "color_mode": "x"})},
        headers={"X-Lang": "en"},
    )
    assert worse.status_code == 422 and worse.json()["detail"] == "Invalid colour mode."
