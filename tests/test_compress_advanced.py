import json
import random
import zlib
from io import BytesIO

import pikepdf
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pavrelio import compress_service, workers
from pavrelio.app import app, results
from pavrelio.compress_service import (
    CompressOptions,
    compress_pdf,
    compress_pdf_report,
    image_placements,
    merge_duplicate_streams,
    parse_dpi,
)
from pavrelio.errors import PdfToolError


def noise(size: int, seed: int = 60) -> Image.Image:
    """Deterministic photo-like noise: random blocks scaled up smoothly."""
    cells = max(2, size // 4)
    small = Image.frombytes("RGB", (cells, cells), random.Random(seed).randbytes(cells * cells * 3))
    return small.resize((size, size), Image.Resampling.BICUBIC)


def add_image(pdf: pikepdf.Pdf, image: Image.Image, smask: Image.Image | None = None):
    stream = pdf.make_stream(zlib.compress(image.tobytes()))
    stream.Type, stream.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    stream.Width, stream.Height, stream.BitsPerComponent = image.width, image.height, 8
    stream.ColorSpace = pikepdf.Name.DeviceRGB
    stream.Filter = pikepdf.Name.FlateDecode
    if smask is not None:
        mask = pdf.make_stream(zlib.compress(smask.convert("L").tobytes()))
        mask.Type, mask.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
        mask.Width, mask.Height, mask.BitsPerComponent = smask.width, smask.height, 8
        mask.ColorSpace = pikepdf.Name.DeviceGray
        mask.Filter = pikepdf.Name.FlateDecode
        stream.SMask = mask
    return stream


def build(placements, *, pages: int = 1, save: bool = True, pdf: pikepdf.Pdf | None = None):
    """A PDF whose pages paint ``(image, x, y, width, height)`` placements (one list per page,
    or the same list on every page); an image object can be reused by passing the same stream."""
    pdf = pdf or pikepdf.Pdf.new()
    for _ in range(pages):
        page = pdf.add_blank_page(page_size=(400, 400))
        xobjects, commands = {}, []
        for index, (image, x, y, width, height) in enumerate(placements):
            name = f"/Im{index}"
            xobjects[name] = image if isinstance(image, pikepdf.Object) else add_image(pdf, image)
            commands.append(f"q {width} 0 0 {height} {x} {y} cm {name} Do Q")
        page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(xobjects))
        page.Contents = pdf.make_stream("\n".join(commands).encode())
    if not save:
        return pdf
    buffer = BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


def pixels(image: pikepdf.Stream) -> bytes | None:
    try:
        return bytes(image.read_bytes())
    except pikepdf.PdfError:  # DCT data cannot be unfiltered by QPDF
        return None


def images_of(data: bytes) -> list[dict]:
    """Width, height, colour space and raw bytes of every image object."""
    with pikepdf.open(BytesIO(data)) as pdf:
        return [
            {"width": int(o.Width), "height": int(o.Height), "color": str(o.ColorSpace),
             "raw": bytes(o.read_raw_bytes()), "pixels": pixels(o)}
            for o in pdf.objects if isinstance(o, pikepdf.Stream) and o.get("/Subtype") == "/Image"
        ]


def image_sizes(data: bytes) -> list[tuple[int, int]]:
    with pikepdf.open(BytesIO(data)) as pdf:
        return sorted(
            (int(obj.Width), int(obj.Height)) for obj in pdf.objects
            if isinstance(obj, pikepdf.Stream) and obj.get("/Subtype") == "/Image"
        )


def renders(data: bytes) -> bool:
    page = pdfium.PdfDocument(data)[0]
    return page.render(scale=0.5).to_pil().size[0] > 0


# ───────────── Presets and the simple path ─────────────

def test_presets_are_unchanged():
    assert compress_service._COMPRESSION_PRESETS == {
        "light": (84, 2400), "balanced": (68, 1800), "strong": (46, 1280),
    }


def test_level_alone_is_the_old_behaviour():
    document = build([(noise(900), 0, 0, 400, 400)])
    plain, report = compress_pdf_report(document, "strong")
    empty = compress_pdf(document, "strong", CompressOptions())
    assert plain == empty
    assert report["advanced"] is False and report["merged_streams"] == 0
    assert len(plain) < len(document)
    # old rule: longest side limited to the preset's maximum (the image is smaller: kept)
    assert image_sizes(plain) == [(900, 900)]
    big = build([(noise(1600), 0, 0, 400, 400)])
    assert image_sizes(compress_pdf(big, "strong")) == [(1280, 1280)]


def test_level_is_validated():
    with pytest.raises(PdfToolError, match="sıkıştırma seviyesi"):
        compress_pdf(build([(noise(50), 0, 0, 50, 50)]), "maximum")


# ───────────── DPI ─────────────

def test_dpi_downsamples_a_large_image_placed_small():
    document = build([(noise(1200), 10, 10, 100, 100)])  # ~864 dpi
    result, report = compress_pdf_report(document, "balanced", CompressOptions(dpi=96))
    assert image_sizes(result) == [(134, 134)]  # ceil(100 / 72 * 96)
    assert report["images"]["downsampled"] == 1 and report["images"]["recompressed"] == 1
    assert renders(result)


def test_dpi_keeps_images_that_are_already_low_resolution():
    document = build([(noise(300), 0, 0, 300, 300)])  # 72 dpi
    result = compress_pdf(document, "balanced", CompressOptions(dpi=150))
    assert image_sizes(result) == [(300, 300)]


def test_dpi_uses_the_largest_placement_of_an_image():
    pdf = pikepdf.Pdf.new()
    stream = add_image(pdf, noise(1200))
    build([(stream, 0, 0, 50, 50), (stream, 100, 100, 200, 200)], save=False, pdf=pdf)
    buffer = BytesIO()
    pdf.save(buffer)
    result = compress_pdf(buffer.getvalue(), "balanced", CompressOptions(dpi=72))
    assert image_sizes(result) == [(200, 200)]


def test_dpi_original_never_downsamples():
    document = build([(noise(1200), 0, 0, 50, 50)])
    result = compress_pdf(document, "strong", CompressOptions(dpi=0))
    assert image_sizes(result) == [(1200, 1200)]


def test_dpi_falls_back_to_the_max_dimension_without_placement():
    pdf = build([(noise(2000), 0, 0, 50, 50)], save=False)
    pdf.pages[0].Contents = pdf.make_stream(b"")  # the image is never painted
    buffer = BytesIO()
    pdf.save(buffer)
    result = compress_pdf(buffer.getvalue(), "balanced", CompressOptions(dpi=96))
    assert image_sizes(result) == [(1800, 1800)]


def test_placement_follows_forms_rotation_and_nesting():
    pdf = pikepdf.Pdf.new()
    image = add_image(pdf, noise(64))
    form = pdf.make_stream(b"q 200 0 0 100 0 0 cm /Im0 Do Q")
    form.Type, form.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
    form.BBox = [0, 0, 200, 100]
    form.Matrix = [0.5, 0, 0, 0.5, 0, 0]
    form.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=image))
    page = pdf.add_blank_page(page_size=(400, 400))
    page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Fm0=form))
    # rotated by 90 degrees and scaled by two: the form paints 200x100 -> 200x400 on the page
    page.Contents = pdf.make_stream(b"q 0 2 -2 0 300 0 cm /Fm0 Do Q")
    found = image_placements(pdf)
    width, height = found[image.objgen]
    assert round(width) == 200 and round(height) == 100  # (0.5 * 200 * 2, 0.5 * 100 * 2)


def test_dpi_and_quality_validation():
    document = build([(noise(100), 0, 0, 50, 50)])
    with pytest.raises(PdfToolError, match="JPEG"):
        compress_pdf(document, "balanced", CompressOptions(quality=10))
    with pytest.raises(PdfToolError, match="JPEG"):
        compress_pdf(document, "balanced", CompressOptions(quality=99))
    with pytest.raises(PdfToolError, match="çözünürlük"):
        compress_pdf(document, "balanced", CompressOptions(dpi=123))
    assert parse_dpi("original") == 0 and parse_dpi("150") == 150 and parse_dpi(None) is None
    with pytest.raises(PdfToolError, match="çözünürlük"):
        parse_dpi("abc")


def test_quality_changes_the_size():
    document = build([(noise(800), 0, 0, 400, 400)])
    low = compress_pdf(document, "balanced", CompressOptions(quality=30, dpi=0))
    high = compress_pdf(document, "balanced", CompressOptions(quality=95, dpi=0))
    assert len(low) < len(high)


# ───────────── Grayscale ─────────────

def test_grayscale_converts_images():
    document = build([(noise(500), 0, 0, 400, 400)])
    result = compress_pdf(document, "balanced", CompressOptions(grayscale=True, dpi=0))
    (image,) = images_of(result)
    assert image["color"] == "/DeviceGray"
    color = compress_pdf(document, "balanced", CompressOptions(grayscale=False, dpi=0))
    assert images_of(color)[0]["color"] == "/DeviceRGB"
    assert len(result) < len(color)
    assert renders(result)


# ───────────── Lossless ─────────────

def test_lossless_leaves_image_bytes_untouched():
    document = build([(noise(400), 0, 0, 400, 400)], pages=1)
    original = [image["pixels"] for image in images_of(document)]
    result, report = compress_pdf_report(document, "strong", CompressOptions(lossless=True))
    # decoded pixels are identical (Flate is recompressed, never re-encoded lossily)
    assert [image["pixels"] for image in images_of(result)] == original
    assert report["lossless"] is True and report["images"]["recompressed"] == 0


def test_lossless_ignores_image_options():
    document = build([(noise(400), 0, 0, 400, 400)])
    result = compress_pdf(
        document, "strong", CompressOptions(lossless=True, grayscale=True, dpi=72, quality=30)
    )
    (image,) = images_of(result)
    assert image["color"] == "/DeviceRGB" and image["width"] == 400


def test_lossless_shrinks_structure():
    pdf = pikepdf.Pdf.new()
    for _ in range(30):
        page = pdf.add_blank_page(page_size=(200, 200))
        page.Contents = pdf.make_stream(b"0 0 100 100 re f " * 400)
        page.Thumb = pdf.make_stream(b"x" * 3000)
        page.PieceInfo = pikepdf.Dictionary(App=pikepdf.Dictionary(Data=pikepdf.String("secret")))
    buffer = BytesIO()
    pdf.save(buffer, compress_streams=False)
    document = buffer.getvalue()
    result, report = compress_pdf_report(document, "balanced", CompressOptions(lossless=True))
    assert len(result) < len(document) / 3
    assert report["structure_saved_bytes"] > 0 and report["images"]["saved_bytes"] == 0
    with pikepdf.open(BytesIO(result)) as out:
        assert len(out.pages) == 30
        assert all("/Thumb" not in page.obj and "/PieceInfo" not in page.obj for page in out.pages)


def test_flate_level_is_restored(monkeypatch):
    calls = []
    original = compress_service.pikepdf.settings.set_flate_compression_level
    monkeypatch.setattr(
        compress_service.pikepdf.settings, "set_flate_compression_level",
        lambda level: (calls.append(level), original(level))[1],
    )
    compress_pdf(build([(noise(100), 0, 0, 50, 50)]), "balanced", CompressOptions(lossless=True))
    assert calls == [9, -1]
    assert not compress_service._FLATE_LOCK.locked()
    compress_pdf(build([(noise(100), 0, 0, 50, 50)]), "balanced")  # simple path: untouched
    assert calls == [9, -1]


# ───────────── Duplicate streams ─────────────

def test_identical_images_are_merged_and_the_pdf_still_renders():
    pdf = pikepdf.Pdf.new()
    first = add_image(pdf, noise(300, 70), smask=noise(300, 30))
    second = add_image(pdf, noise(300, 70), smask=noise(300, 30))
    third = add_image(pdf, noise(300, 99))
    assert len({first.objgen, second.objgen}) == 2
    page = pdf.add_blank_page(page_size=(400, 400))
    page.Resources = pikepdf.Dictionary(
        XObject=pikepdf.Dictionary(A=first, B=second, C=third)
    )
    page.Contents = pdf.make_stream(
        b"q 100 0 0 100 0 0 cm /A Do Q q 100 0 0 100 150 0 cm /B Do Q "
        b"q 100 0 0 100 0 150 cm /C Do Q"
    )
    removed = merge_duplicate_streams(pdf)
    assert len(removed) == 2  # image B and its soft mask (found in a second pass)
    buffer = BytesIO()
    pdf.save(buffer)
    with pikepdf.open(BytesIO(buffer.getvalue())) as out:
        xobjects = out.pages[0].Resources.XObject
        assert xobjects.A.objgen == xobjects.B.objgen != xobjects.C.objgen
        assert xobjects.A.SMask.objgen == xobjects.B.SMask.objgen
    assert renders(buffer.getvalue())


def test_streams_that_differ_are_not_merged():
    pdf = pikepdf.Pdf.new()
    one = add_image(pdf, noise(64, 10))
    two = add_image(pdf, noise(64, 10))
    two.Decode = [1, 0, 1, 0, 1, 0]  # same bytes, different meaning
    assert merge_duplicate_streams(pdf) == set()
    assert one.objgen != two.objgen


def test_advanced_compression_dedups_end_to_end():
    shared = noise(600, 5)
    document = build([(shared, 0, 0, 200, 200), (shared.copy(), 200, 0, 200, 200)], pages=2)
    with pikepdf.open(BytesIO(document)) as source:
        assert len(images_of(document)) >= 2 and len(source.pages) == 2
    result, report = compress_pdf_report(
        document, "balanced", CompressOptions(lossless=True)
    )
    assert report["merged_streams"] >= 3  # per page two images collapse, pages share one object
    assert len(images_of(result)) == 1
    assert renders(result)
    # with image recompression the survivor is recompressed once
    lossy, lossy_report = compress_pdf_report(
        document, "balanced", CompressOptions(quality=50, dpi=0)
    )
    assert lossy_report["images"]["recompressed"] == 1
    assert len(lossy) < len(result)


# ───────────── Metadata, JavaScript, embedded files ─────────────

def document_with_extras() -> bytes:
    pdf = build([(noise(80), 0, 0, 50, 50)], save=False)
    with pdf.open_metadata() as meta:
        meta["dc:title"] = "Secret title"
    pdf.docinfo["/Author"] = "Jane Doe"
    pdf.attachments["note.txt"] = b"hello attachment" * 50
    names = pdf.Root.Names
    names.JavaScript = pikepdf.Dictionary(Names=pikepdf.Array([
        pikepdf.String("init"),
        pikepdf.Dictionary(S=pikepdf.Name.JavaScript, JS=pikepdf.String("app.alert('x')")),
    ]))
    pdf.Root.OpenAction = pikepdf.Dictionary(
        S=pikepdf.Name.JavaScript, JS=pikepdf.String("app.alert('open')")
    )
    page = pdf.pages[0]
    link = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Link, Rect=[0, 0, 10, 10],
        A=pikepdf.Dictionary(S=pikepdf.Name.JavaScript, JS=pikepdf.String("this.print()")),
    ))
    keep = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Link, Rect=[20, 20, 30, 30],
        A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String("https://example.com")),
    ))
    attachment = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.FileAttachment, Rect=[40, 40, 50, 50],
        FS=pikepdf.AttachedFileSpec(pdf, b"inside annotation", filename="a.txt").obj,
    ))
    page.Annots = pikepdf.Array([link, keep, attachment])
    buffer = BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


def has_javascript(pdf: pikepdf.Pdf) -> bool:
    return any(
        isinstance(obj, pikepdf.Dictionary) and ("/JS" in obj or obj.get("/S") == "/JavaScript")
        for obj in pdf.objects
    ) or "/JavaScript" in pdf.Root.get("/Names", {})


def test_metadata_is_stripped_only_when_asked():
    document = document_with_extras()
    stripped = compress_pdf(document, "balanced", CompressOptions(strip_metadata=True))
    with pikepdf.open(BytesIO(stripped)) as pdf:
        assert "/Metadata" not in pdf.Root and "/Info" not in pdf.trailer
        assert not pdf.docinfo
    assert b"Secret title" not in stripped and b"Jane Doe" not in stripped
    for options in (CompressOptions(strip_extras=True), CompressOptions(quality=60), None):
        kept = compress_pdf(document, "balanced", options)
        with pikepdf.open(BytesIO(kept)) as pdf:
            assert "/Metadata" in pdf.Root and pdf.docinfo["/Author"] == "Jane Doe"


def test_extras_are_stripped_only_when_asked():
    document = document_with_extras()
    stripped = compress_pdf(document, "balanced", CompressOptions(strip_extras=True))
    with pikepdf.open(BytesIO(stripped)) as pdf:
        assert not pdf.attachments
        assert not has_javascript(pdf)
        assert "/OpenAction" not in pdf.Root
        annotations = list(pdf.pages[0].Annots)
        assert [str(a.Subtype) for a in annotations] == ["/Link", "/Link"]  # attachment is gone
        assert "/A" not in annotations[0]  # the JavaScript link action was removed
        assert annotations[1].A.S == "/URI"  # harmless links stay
    assert b"inside annotation" not in stripped and b"hello attachment" not in stripped
    assert renders(stripped)
    for options in (CompressOptions(strip_metadata=True), CompressOptions(lossless=True), None):
        kept = compress_pdf(document, "balanced", options)
        with pikepdf.open(BytesIO(kept)) as pdf:
            assert "note.txt" in pdf.attachments
            assert has_javascript(pdf) and "/OpenAction" in pdf.Root
            assert len(pdf.pages[0].Annots) == 3


# ───────────── Never bigger, serial == parallel ─────────────

def test_never_returns_a_bigger_file():
    tiny = build([])
    choices = (None, CompressOptions(lossless=True), CompressOptions(grayscale=True, quality=95))
    for options in choices:
        result, report = compress_pdf_report(tiny, "light", options)
        assert len(result) <= len(tiny)
        if result is tiny or result == tiny:
            assert report["unchanged"] is True and report["structure_saved_bytes"] == 0
            assert report["images"]["saved_bytes"] == 0


def test_unchanged_report_when_nothing_helps():
    once = compress_pdf(build([]), "light")
    result, report = compress_pdf_report(once, "light")  # already as small as it gets
    assert result == once and report["unchanged"] is True
    assert report["images"]["saved_bytes"] == 0 and report["structure_saved_bytes"] == 0


def test_parallel_matches_serial_with_advanced_options(monkeypatch):
    document = build([(noise(500, 40 + n), 20 * n, 20 * n, 150, 150) for n in range(4)], pages=2)
    options = CompressOptions(quality=55, dpi=96, grayscale=True, strip_metadata=True,
                              strip_extras=True)
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    expected, expected_report = compress_pdf_report(document, "balanced", options)
    assert expected_report["images"]["downsampled"] == 4  # the second page's copies are merged
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    try:
        actual, actual_report = compress_pdf_report(document, "balanced", options)
    finally:
        workers.shutdown(wait=True)
    assert workers._broken is False
    assert actual == expected and actual_report == expected_report


def test_works_on_a_file_path(tmp_path):
    path = tmp_path / "in.pdf"
    path.write_bytes(build([(noise(800), 0, 0, 100, 100)]))
    result, report = compress_pdf_report(str(path), "balanced", CompressOptions(dpi=96))
    assert report["images"]["downsampled"] == 1
    assert len(result) < path.stat().st_size


# ───────────── Endpoint ─────────────

@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def post(client, data=None, document=None, headers=None):
    document = document or build([(noise(1000), 0, 0, 100, 100)])
    return client.post(
        "/api/compress", files={"file": ("Rapor.pdf", document, "application/pdf")},
        data=data or {}, headers=headers or {},
    )


def test_endpoint_level_only_reports_a_breakdown(client):
    response = post(client, {"level": "strong"})
    assert response.status_code == 200
    report = json.loads(response.headers["x-pavrelio-compress"])
    assert report["advanced"] is False and report["images"]["recompressed"] == 1
    assert int(response.headers["x-saved-percent"]) > 0
    assert "Rapor-sikistirilmis.pdf" in response.headers["content-disposition"]
    response.headers["x-pavrelio-compress"].encode("ascii")


def test_endpoint_advanced_fields(client):
    response = post(client, {
        "level": "balanced", "quality": "50", "dpi": "96", "grayscale": "true",
        "lossless": "false", "strip_metadata": "true", "strip_extras": "true",
    })
    assert response.status_code == 200
    report = json.loads(response.headers["x-pavrelio-compress"])
    assert report["advanced"] is True and report["images"]["downsampled"] == 1
    assert image_sizes(response.content) == [(134, 134)]
    assert images_of(response.content)[0]["color"] == "/DeviceGray"
    lossless = post(client, {"lossless": "true"})
    assert json.loads(lossless.headers["x-pavrelio-compress"])["lossless"] is True
    assert image_sizes(lossless.content) == [(1000, 1000)]


def test_endpoint_original_dpi_and_never_bigger(client):
    response = post(client, {"dpi": "original"})
    assert image_sizes(response.content) == [(1000, 1000)]
    once = compress_pdf(build([]), "light")
    unchanged = post(client, {"level": "light"}, document=once)
    assert unchanged.headers["x-saved-percent"] == "0"
    assert json.loads(unchanged.headers["x-pavrelio-compress"])["unchanged"] is True
    assert int(unchanged.headers["x-output-size"]) <= int(unchanged.headers["x-original-size"])


def test_endpoint_validation_is_translated(client):
    for data, english in (
        ({"quality": "10"}, "Invalid JPEG quality."),
        ({"dpi": "123"}, "Invalid resolution."),
        ({"level": "nope"}, "Invalid compression level."),
    ):
        response = post(client, data, headers={"X-Lang": "en"})
        assert response.status_code == 422
        assert response.json()["detail"] == english
    assert "JPEG" in post(client, {"quality": "99"}).json()["detail"]
