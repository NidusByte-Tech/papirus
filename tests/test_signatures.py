"""Visual signatures, certified digital signatures (pyHanko) and offline verification.

The PKI (test CA, signer certificate, PKCS#12) is generated in memory with ``cryptography``;
no test reaches the network.
"""

import io
import json
import logging
import socket

import pikepdf
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from signing_helpers import (
    PASSWORD,
    der,
    make_ca,
    make_p12,
    make_pdf,
    make_signer,
    pem,
)

from pavrelio import sign_digital, sign_visual, signature_image, trust_store, verify_service
from pavrelio.app import app
from pavrelio.errors import PdfToolError

BLUE = (0x1A, 0x3A, 0x8A)


@pytest.fixture(autouse=True)
def isolated_trust_store(tmp_path, monkeypatch):
    """Never read or write the real user's trusted certificates."""
    monkeypatch.setattr(trust_store, "data_dir", lambda: tmp_path / "data")


@pytest.fixture(scope="module")
def ca():
    return make_ca()


@pytest.fixture(scope="module")
def identity(ca):
    """(p12 bytes, signer certificate, CA certificate) with the CA included in the file."""
    key, cert = make_signer(ca)
    return make_p12(key, cert, [ca[1]]), cert, ca[1]


@pytest.fixture(scope="module")
def self_signed_p12():
    key, cert = make_signer(None, common="Self Signed Sam")
    return make_p12(key, cert)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def signature_png():
    return signature_image.render_name("Ayşe Yılmaz", "#1a3a8a")


def options(**kwargs) -> sign_digital.DigitalSignOptions:
    return sign_digital.DigitalSignOptions(**kwargs)


def sign(data, p12, **kwargs):
    appearance = kwargs.pop("appearance", None)
    return sign_digital.sign_pdf(data, p12, PASSWORD, options(**kwargs), appearance)


def only(report):
    assert len(report["signatures"]) == 1
    return report["signatures"][0]


def trust(certificate):
    trust_store.add(pem(certificate))


# ───────────── Rendering helpers ─────────────

def render(data: bytes, page: int = 0, scale: float = 2.0) -> Image.Image:
    document = pdfium.PdfDocument(data)
    document.init_forms()  # widget annotations (visible signatures) are drawn with the form layer
    return document[page].render(scale=scale, may_draw_forms=True).to_pil().convert("RGB")


def ink_box(image: Image.Image, colour=BLUE, tolerance=60):
    """Bounding box of the pixels close to ``colour`` (or None)."""
    pixels = image.load()
    xs, ys = [], []
    for y in range(image.height):
        for x in range(image.width):
            r, g, b = pixels[x, y]
            if abs(r - colour[0]) + abs(g - colour[1]) + abs(b - colour[2]) < tolerance:
                xs.append(x)
                ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def assert_inside(ink, rect, scale=2.0, slack=3):
    x0, y0, x1, y1 = (value * scale for value in rect)
    assert ink is not None, "no signature ink was drawn"
    assert ink[0] >= x0 - slack and ink[1] >= y0 - slack
    assert ink[2] <= x1 + slack and ink[3] <= y1 + slack
    assert (ink[2] - ink[0]) > (x1 - x0) * 0.5, "the signature does not fill its box"


# ───────────── Signature pictures ─────────────

def test_typed_name_is_a_trimmed_transparent_png_with_turkish_letters():
    png = signature_image.render_name("Çağrı Şükrü İğdır", "#112233")
    image = Image.open(io.BytesIO(png))
    assert image.mode == "RGBA" and image.width > image.height
    low, high = image.getchannel("A").getextrema()
    assert low == 0 and high == 255
    assert image.getchannel("A").getbbox()[0] <= 0.05 * image.width  # trimmed to the ink


def test_typed_name_validation():
    for bad, message in [("", signature_image.NAME_REQUIRED),
                         ("x" * 200, signature_image.NAME_TOO_LONG)]:
        with pytest.raises(PdfToolError, match=message[:10]):
            signature_image.render_name(bad)
    with pytest.raises(PdfToolError, match="Geçersiz imza rengi"):
        signature_image.render_name("Ali", "red; drop")


def scan_with_white_paper(background=(255, 255, 255), size=(400, 200)) -> bytes:
    image = Image.new("RGB", size, background)
    for step in range(40, 360, 4):  # a scribble in dark ink
        for dy in range(-3, 4):
            image.putpixel((step, 100 + int(25 * ((step // 8) % 2)) + dy), (20, 30, 90))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=92)
    return buffer.getvalue()


@pytest.mark.parametrize("paper", [(255, 255, 255), (238, 236, 230)])
def test_uploaded_scan_loses_its_paper_and_margins(paper):
    png = signature_image.prepare("upload", scan_with_white_paper(paper))
    image = Image.open(io.BytesIO(png))
    assert image.mode == "RGBA"
    alpha = image.getchannel("A")
    assert alpha.getpixel((0, 0)) == 0  # the corner (paper) is transparent
    assert alpha.getextrema()[1] == 255  # the ink is opaque
    assert image.width < 400 and image.height < 200  # margins trimmed
    transparent = alpha.histogram()[0]
    assert transparent > 0.4 * image.width * image.height


def test_transparent_png_is_kept_not_re_keyed():
    source = Image.new("RGBA", (120, 60), (0, 0, 0, 0))
    for x in range(20, 100):
        source.putpixel((x, 30), (250, 250, 250, 255))  # near-white *ink* on transparency
    buffer = io.BytesIO()
    source.save(buffer, "PNG")
    image = Image.open(io.BytesIO(signature_image.prepare("draw", buffer.getvalue())))
    assert image.getchannel("A").getextrema()[1] == 255


def test_unreadable_or_blank_images_are_refused():
    with pytest.raises(PdfToolError, match="okunamadı"):
        signature_image.prepare("upload", b"not an image")
    blank = io.BytesIO()
    Image.new("RGB", (50, 50), "white").save(blank, "PNG")
    with pytest.raises(PdfToolError, match="imza bulunamadı"):
        signature_image.prepare("upload", blank.getvalue())
    with pytest.raises(PdfToolError, match="Geçersiz imza kaynağı"):
        signature_image.prepare("scribble", blank.getvalue())


def test_sign_image_endpoint_modes(client):
    typed = client.post("/api/sign/image", data={"mode": "text", "name": "Ali Veli"})
    assert typed.status_code == 200 and typed.headers["content-type"] == "image/png"
    uploaded = client.post(
        "/api/sign/image", data={"mode": "upload"},
        files={"file": ("scan.jpg", scan_with_white_paper(), "image/jpeg")},
    )
    assert Image.open(io.BytesIO(uploaded.content)).mode == "RGBA"
    bad = client.post("/api/sign/image", data={"mode": "upload"},
                      files={"file": ("x.png", b"junk", "image/png")}, headers={"X-Lang": "en"})
    assert bad.status_code == 422 and "could not be read" in bad.json()["detail"]


# ───────────── Visual signature ─────────────

@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_visual_signature_lands_where_it_was_placed_on_rotated_pages(signature_png, rotate):
    data = make_pdf(1, size=(300, 400), rotate=rotate)
    shown_width, shown_height = (400, 300) if rotate in (90, 270) else (300, 400)
    rect = (30, shown_height - 120, 190, shown_height - 60)  # x0, y0, x1, y1 as displayed
    placement = {"page": 1, "x": rect[0], "y": rect[1], "w": rect[2] - rect[0],
                 "h": rect[3] - rect[1]}
    result, report = sign_visual.apply_visual_signature(data, signature_png, [placement])
    assert report == {"pages": 1, "placements": 1, "replaced_signatures": 0}
    image = render(bytes(result))
    assert image.size == (shown_width * 2, shown_height * 2)
    assert_inside(ink_box(image), rect)


def test_visual_signature_keeps_transparency(signature_png):
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(300, 400))
    page.Contents = pdf.make_stream(b"1 0 0 rg 0 0 300 400 re f")  # a red page
    buffer = io.BytesIO()
    pdf.save(buffer)
    result, _ = sign_visual.apply_visual_signature(
        buffer.getvalue(), signature_png, [{"page": 1, "x": 20, "y": 20, "w": 200, "h": 90}])
    with pikepdf.open(io.BytesIO(bytes(result))) as signed:
        images = [obj for obj in signed.objects
                  if isinstance(obj, pikepdf.Stream) and obj.get("/Subtype") == "/Image"]
        assert any("/SMask" in image for image in images)
    image = render(bytes(result))
    assert image.getpixel((40, 40)) == (255, 0, 0)  # transparent corner of the box: still red
    assert ink_box(image) is not None  # and the ink is drawn on top


def test_visual_signature_multiple_placements_and_all_pages(signature_png):
    data = make_pdf(3)
    placements = [
        {"page": 1, "x": 10, "y": 300, "w": 120, "h": 50},
        {"page": 3, "x": 150, "y": 20, "w": 100, "h": 40},
        {"page": 3, "x": 10, "y": 20, "w": 100, "h": 40},
    ]
    result, report = sign_visual.apply_visual_signature(data, signature_png, placements)
    assert report["pages"] == 2 and report["placements"] == 3
    assert ink_box(render(bytes(result), 0)) is not None
    assert ink_box(render(bytes(result), 1)) is None
    assert ink_box(render(bytes(result), 2)) is not None
    everywhere, report = sign_visual.apply_visual_signature(
        data, signature_png, [{"page": "all", "x": 10, "y": 10, "w": 100, "h": 40}])
    assert report["placements"] == 3
    assert all(ink_box(render(bytes(everywhere), index)) is not None for index in range(3))


def test_visual_signature_honours_the_crop_box(signature_png):
    with pikepdf.open(io.BytesIO(make_pdf(1))) as pdf:
        pdf.pages[0].CropBox = [50, 50, 250, 350]  # displayed 200 x 300, origin at (50, 350)
        buffer = io.BytesIO()
        pdf.save(buffer)
    rect = (20, 30, 150, 80)
    result, _ = sign_visual.apply_visual_signature(
        buffer.getvalue(), signature_png,
        [{"page": 1, "x": 20, "y": 30, "w": 130, "h": 50}])
    image = render(bytes(result))
    assert image.size == (400, 600)
    assert_inside(ink_box(image), rect)


def test_visual_signature_caption_and_validation(signature_png):
    data = make_pdf(1)
    result, _ = sign_visual.apply_visual_signature(
        data, signature_png, [{"page": 1, "x": 20, "y": 20, "w": 200, "h": 100}],
        name="Ayşe Yılmaz", show_date=True)
    with pdfium.PdfDocument(bytes(result)) as _:
        pass
    for bad in ([], [{"page": 1, "x": 0, "y": 0, "w": 2, "h": 2}],
                [{"page": 9, "x": 0, "y": 0, "w": 50, "h": 50}],
                [{"page": 1, "x": float("nan"), "y": 0, "w": 50, "h": 50}], "{not json",
                [{"page": 1, "x": 900, "y": 900, "w": 50, "h": 50}]):
        with pytest.raises(PdfToolError):
            sign_visual.apply_visual_signature(data, signature_png, bad)
    with pytest.raises(PdfToolError):
        sign_visual.apply_visual_signature(
            data, b"", [{"page": 1, "x": 0, "y": 0, "w": 50, "h": 50}])


def test_visual_signature_endpoint(client, signature_png):
    placements = json.dumps([{"page": 1, "x": 20, "y": 20, "w": 150, "h": 60}])
    response = client.post(
        "/api/sign/visual", data={"placements": placements, "name": "Ali", "show_date": "true"},
        files={"file": ("sözleşme.pdf", make_pdf(1), "application/pdf"),
               "image": ("sig.png", signature_png, "image/png")},
    )
    assert response.status_code == 200
    assert "s%C3%B6zle%C5%9Fme-imzali.pdf" in response.headers["content-disposition"]
    assert json.loads(response.headers["x-pavrelio-sign"])["placements"] == 1
    english = client.post(
        "/api/sign/visual", data={"placements": placements},
        files={"file": ("contract.pdf", make_pdf(1), "application/pdf"),
               "image": ("sig.png", signature_png, "image/png")},
        headers={"X-Lang": "en"},
    )
    assert "contract-signed.pdf" in english.headers["content-disposition"]
    invalid = client.post(
        "/api/sign/visual", data={"placements": "[]"},
        files={"file": ("a.pdf", make_pdf(1), "application/pdf"),
               "image": ("sig.png", signature_png, "image/png")}, headers={"X-Lang": "en"})
    assert invalid.status_code == 422 and "Select an area" in invalid.json()["detail"]


def test_visual_signature_reports_the_signatures_it_replaces(identity, signature_png):
    signed, _ = sign(make_pdf(1), identity[0])
    _, report = sign_visual.apply_visual_signature(
        signed, signature_png, [{"page": 1, "x": 20, "y": 20, "w": 100, "h": 40}])
    assert report["replaced_signatures"] == 1


# ───────────── Digital signatures ─────────────

def test_approval_signature_is_an_incremental_update_and_verifies(identity):
    p12, cert, root = identity
    original = make_pdf(2)
    signed, report = sign(original, p12, reason="Approved", location="İstanbul",
                          contact="a@example.org")
    assert signed.startswith(original) and len(signed) > len(original)
    assert report["certified"] is False and report["visible"] is False
    result = only(verify_service.verify_pdf(signed))
    assert result["integrity"] == "valid" and result["coverage"] == "entire_file"
    assert result["kind"] == "approval" and result["profile"] == "PAdES"
    assert result["signer"]["cn"] == "Ayse Yilmaz"
    assert result["issuer"]["cn"] == "Pavrelio Test Root CA"
    assert result["signing_time"]
    # the test CA is not trusted yet
    assert result["verdict"] == "untrusted" and result["trust_problem"] == "unknown_issuer"
    assert "revocation_not_checked" in result["notes"]
    assert result["revocation"] == "not_checked_offline"
    with pikepdf.open(io.BytesIO(signed)) as pdf:
        assert len(pdf.pages) == 2
        sig = pdf.Root.AcroForm.Fields[0].V
        assert str(sig.Reason) == "Approved" and str(sig.Location) == "İstanbul"
        assert sig.SubFilter == "/ETSI.CAdES.detached"


def test_self_signed_is_valid_but_untrusted_until_added(self_signed_p12):
    signed, _ = sign(make_pdf(1), self_signed_p12)
    result = only(verify_service.verify_pdf(signed))
    assert result["integrity"] == "valid"
    assert result["verdict"] == "untrusted" and result["trust_problem"] == "self_signed"
    key, cert = make_signer(None, common="Self Signed Sam")  # another cert: still untrusted
    trust(cert)
    assert only(verify_service.verify_pdf(signed))["verdict"] == "untrusted"


def test_user_trust_anchor_makes_the_signature_trusted(identity):
    p12, cert, root = identity
    signed, _ = sign(make_pdf(1), p12)
    trust(root)
    report = verify_service.verify_pdf(signed)
    assert only(report)["verdict"] == "trusted" and only(report)["trusted"] is True
    assert report["trust"]["user_roots"] == 1 and report["trust"]["mozilla_roots"] > 100
    assert verify_service.overall_verdict(report) == "trusted"
    # a self-signed signer certificate added directly as an anchor is trusted as well
    key, own = make_signer(None, common="Trusted Tina")
    own_p12 = make_p12(key, own)
    signed_own, _ = sign(make_pdf(1), own_p12)
    assert only(verify_service.verify_pdf(signed_own))["verdict"] == "untrusted"
    trust(own)
    assert only(verify_service.verify_pdf(signed_own))["verdict"] == "trusted"


@pytest.mark.parametrize(("permission", "level"), [
    ("no_changes", "no_changes"), ("form_filling", "form_filling"),
    ("form_filling_and_annotations", "form_filling_and_annotations"),
])
def test_certification_signature_levels(identity, permission, level):
    p12, _cert, root = identity
    trust(root)
    signed, report = sign(make_pdf(1), p12, certify=True, permission=permission)
    assert report["certified"] is True and report["permission"] == permission
    result = only(verify_service.verify_pdf(signed))
    assert result["kind"] == "certification" and result["docmdp_level"] == level
    assert result["verdict"] == "trusted"
    with pikepdf.open(io.BytesIO(signed)) as pdf:
        assert "/DocMDP" in pdf.Root.Perms


def test_certification_must_come_first_and_locks_later_signatures(identity):
    p12, _cert, _root = identity
    first, _ = sign(make_pdf(1), p12)
    with pytest.raises(PdfToolError, match="ilk imza"):
        sign(first, p12, certify=True)
    certified, _ = sign(make_pdf(1), p12, certify=True, permission="no_changes")
    with pytest.raises(PdfToolError, match="yeni imza eklenemez"):
        sign(certified, p12)
    form_ok, _ = sign(make_pdf(1), p12, certify=True, permission="form_filling")
    again, _ = sign(form_ok, p12)  # adding signatures is allowed at the form-filling level
    assert [item["kind"] for item in verify_service.verify_pdf(again)["signatures"]] == [
        "certification", "approval"]


def test_two_signers_are_both_valid(identity, self_signed_p12):
    p12, _cert, root = identity
    trust(root)
    first, _ = sign(make_pdf(2), p12)
    second, report = sign(first, self_signed_p12)
    assert report["existing_signatures"] == 1 and second.startswith(first)
    results = verify_service.verify_pdf(second)["signatures"]
    assert [item["field"] for item in results] == ["Signature1", "Signature2"]
    assert all(item["integrity"] == "valid" for item in results)
    # the first one is covered up to its own revision and was only followed by a signature
    assert results[0]["coverage"] == "revision" and results[0]["later_changes"] == "form_filling"
    assert results[0]["verdict"] == "trusted"
    assert results[1]["coverage"] == "entire_file" and results[1]["verdict"] == "untrusted"


def flip_signed_byte(data: bytes) -> bytes:
    index = data.index(b"/Count 1")  # inside the signed byte range
    return data[:index] + b"/Count 2" + data[index + 8:]


def test_changed_signed_bytes_are_detected(identity):
    p12, _cert, root = identity
    trust(root)
    signed, _ = sign(make_pdf(1), p12)
    result = only(verify_service.verify_pdf(flip_signed_byte(signed)))
    assert result["integrity"] == "invalid" and result["verdict"] == "invalid"
    assert "document_changed" in result["reasons"]


def append_update(data: bytes, change) -> bytes:
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

    writer = IncrementalPdfFileWriter(io.BytesIO(data))
    change(writer)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def change_page(writer):
    from pyhanko.pdf_utils import generic

    _ref, page = writer.find_page_for_modification(0)
    page["/MediaBox"] = generic.ArrayObject([generic.NumberObject(v) for v in (0, 0, 612, 792)])
    writer.update_container(page)


def test_content_added_after_signing_is_detected(identity):
    p12, _cert, root = identity
    trust(root)
    signed, _ = sign(make_pdf(1), p12)
    result = only(verify_service.verify_pdf(append_update(signed, change_page)))
    assert result["integrity"] == "valid"  # the signed bytes are untouched ...
    assert result["coverage"] == "revision" and result["later_changes"] == "other"
    assert result["verdict"] == "invalid" and "later_changes" in result["reasons"]


def test_docmdp_violation_is_detected(identity):
    p12, _cert, root = identity
    trust(root)
    certified, _ = sign(make_pdf(1), p12, certify=True, permission="no_changes")
    result = only(verify_service.verify_pdf(append_update(certified, change_page)))
    assert result["verdict"] == "invalid" and result["kind"] == "certification"
    assert result["docmdp_ok"] is False or "later_changes" in result["reasons"]


def test_no_signatures_and_unusable_input():
    report = verify_service.verify_pdf(make_pdf(1))
    assert report["signatures"] == [] and report["count"] == 0
    assert "imza bulunamadı" in report["message"]
    assert verify_service.overall_verdict(report) == "none"
    with pytest.raises(PdfToolError):
        verify_service.verify_pdf(b"this is not a pdf")
    with pytest.raises(PdfToolError):
        verify_service.verify_pdf(b"")


def encrypted_pdf() -> bytes:
    with pikepdf.open(io.BytesIO(make_pdf(1))) as pdf:
        buffer = io.BytesIO()
        pdf.save(buffer, encryption=pikepdf.Encryption(user="u", owner="o", R=6))
    return buffer.getvalue()


def test_encrypted_pdfs_are_refused(identity):
    with pytest.raises(PdfToolError, match="parola korumalı"):
        sign(encrypted_pdf(), identity[0])
    with pytest.raises(PdfToolError, match="parola korumalı"):
        verify_service.verify_pdf(encrypted_pdf())


def test_visible_signature_with_image_and_text_box(identity, signature_png):
    p12, _cert, root = identity
    trust(root)
    with_image, report = sign(make_pdf(2), p12, appearance={
        "placement": {"page": 2, "x": 30, "y": 40, "w": 200, "h": 80}, "image": signature_png,
        "show_name": True, "show_date": True})
    assert report["visible"] is True
    assert only(verify_service.verify_pdf(with_image))["verdict"] == "trusted"
    assert ink_box(render(with_image, 0)) is None
    assert_inside(ink_box(render(with_image, 1)), (30, 40, 230, 120))
    with pikepdf.open(io.BytesIO(with_image)) as pdf:
        widget = pdf.Root.AcroForm.Fields[0]
        assert pdf.pages[1].Annots[0].objgen == widget.objgen
        assert [round(float(v)) for v in widget.Rect] == [30, 400 - 120, 230, 400 - 40]
    boxed, _ = sign(make_pdf(1), p12, appearance={
        "placement": {"page": 1, "x": 20, "y": 20, "w": 180, "h": 60}, "image": None})
    text_only = render(boxed)
    assert ink_box(text_only, (0, 0, 0), 90) is not None  # dark text and border were drawn


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_visible_signature_stays_upright_on_rotated_pages(identity, signature_png, rotate):
    p12, _cert, _root = identity
    shown_height = 300 if rotate in (90, 270) else 400
    rect = (20, shown_height - 120, 220, shown_height - 40)
    signed, _ = sign(make_pdf(1, rotate=rotate), p12, appearance={
        "placement": {"page": 1, "x": rect[0], "y": rect[1], "w": 200, "h": 80},
        "image": signature_png, "show_name": False, "show_date": False})
    assert only(verify_service.verify_pdf(signed))["integrity"] == "valid"
    assert_inside(ink_box(render(signed)), rect)


def test_signing_appends_to_existing_signatures_and_keeps_them_valid(identity, signature_png):
    p12, _cert, root = identity
    trust(root)
    first, _ = sign(make_pdf(1), p12, appearance={
        "placement": {"page": 1, "x": 10, "y": 10, "w": 150, "h": 60}, "image": None})
    second, _ = sign(first, p12, appearance={
        "placement": {"page": 1, "x": 10, "y": 100, "w": 150, "h": 60}, "image": signature_png})
    results = verify_service.verify_pdf(second)["signatures"]
    assert [item["integrity"] for item in results] == ["valid", "valid"]
    assert [item["verdict"] for item in results] == ["trusted", "trusted"]


def test_wrong_password_and_bad_certificate_files(identity):
    p12 = identity[0]
    with pytest.raises(PdfToolError, match="parola yanlış") as wrong:
        sign_digital.sign_pdf(make_pdf(1), p12, "not-the-password", options())
    assert PASSWORD not in str(wrong.value) and "not-the-password" not in str(wrong.value)
    with pytest.raises(PdfToolError, match="parola yanlış"):
        sign_digital.sign_pdf(make_pdf(1), b"garbage", PASSWORD, options())
    with pytest.raises(PdfToolError, match="seçin"):
        sign_digital.sign_pdf(make_pdf(1), b"", PASSWORD, options())
    with pytest.raises(PdfToolError, match="en fazla 1 MB"):
        sign_digital.sign_pdf(make_pdf(1), b"x" * (2 * 1024 * 1024), PASSWORD, options())


def test_expired_and_future_certificates_are_refused(ca):
    old_key, old = make_signer(ca, days=-1, back=30)
    with pytest.raises(PdfToolError, match="süresi dolmuş"):
        sign_digital.sign_pdf(make_pdf(1), make_p12(old_key, old), PASSWORD, options())
    future_key, future = make_signer(ca, days=60, back=-30)
    with pytest.raises(PdfToolError, match="henüz geçerli değil"):
        sign_digital.sign_pdf(make_pdf(1), make_p12(future_key, future), PASSWORD, options())


def test_passwords_never_reach_logs_responses_or_headers(identity, client, caplog):
    p12 = identity[0]
    secret = "Sup3r-Secret-P12-word"
    key, cert = make_signer(None, common="Log Check")
    protected = make_p12(key, cert, password=secret)
    caplog.set_level(logging.DEBUG)
    ok = client.post("/api/sign/digital", data={"password": secret},
                     files={"file": ("a.pdf", make_pdf(1), "application/pdf"),
                            "certificate": ("k.p12", protected)})
    wrong = client.post("/api/sign/digital", data={"password": secret + "x"},
                        files={"file": ("a.pdf", make_pdf(1), "application/pdf"),
                               "certificate": ("k.p12", protected)})
    missing = client.post("/api/sign/digital", data={"password": secret},
                          files={"certificate": ("k.p12", p12)})
    bad_option = client.post("/api/sign/digital", data={"password": secret, "permission": "x"},
                             files={"file": ("a.pdf", make_pdf(1), "application/pdf"),
                                    "certificate": ("k.p12", protected)})
    assert (ok.status_code, wrong.status_code, missing.status_code) == (200, 422, 422)
    assert bad_option.status_code == 422
    for response in (ok, wrong, missing, bad_option):
        assert secret.encode() not in response.content
        assert secret not in str(dict(response.headers))
    assert secret not in caplog.text and secret.encode() not in b"".join(
        record.getMessage().encode() for record in caplog.records)
    assert b"s3cret" not in ok.content


LOOPBACK = {None, "", "127.0.0.1", "::1", "localhost"}


def forbid_network(monkeypatch):
    """Any connection to a non-loopback address fails the test (asyncio itself needs loopback
    socket pairs on Windows, so those stay allowed)."""
    real_connect, real_resolve = socket.socket.connect, socket.getaddrinfo

    def connect(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if host not in LOOPBACK:
            raise AssertionError(f"unexpected network access to {host!r}")
        return real_connect(self, address, *args, **kwargs)

    def resolve(host, *args, **kwargs):
        if host not in LOOPBACK:
            raise AssertionError(f"unexpected name lookup for {host!r}")
        return real_resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)


def test_no_network_without_a_timestamp_url(identity, monkeypatch):
    forbid_network(monkeypatch)
    p12, _cert, root = identity
    trust(root)
    signed, report = sign(make_pdf(1), p12, timestamp_url="")
    assert report["timestamped"] is False
    assert only(verify_service.verify_pdf(signed))["verdict"] == "trusted"


def test_timestamp_url_is_validated():
    for bad in ["ftp://tsa.example.org", "tsa.example.org", "http://user:pw@tsa.example.org/",
                "https://", "http://exa mple.org\x00", "javascript:alert(1)",
                "http://tsa.example.org:99999/"]:
        with pytest.raises(PdfToolError, match="Zaman damgası adresi"):
            sign_digital.check_timestamp_url(bad)
    assert sign_digital.check_timestamp_url(" https://tsa.example.org/tsr ") == (
        "https://tsa.example.org/tsr")
    assert sign_digital.check_timestamp_url("") == ""


def test_timestamp_is_requested_only_for_the_given_url_and_reported(identity, ca, monkeypatch):
    import datetime

    import pyhanko.sign.timestamps as timestamps
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    from pyhanko.keys.internal import (
        translate_pyca_cryptography_cert_to_asn1,
        translate_pyca_cryptography_key_to_asn1,
    )

    tsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)  # dummy TSA: RSA
    now = datetime.datetime.now(datetime.UTC)
    tsa_cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test TSA")]))
        .issuer_name(ca[1].subject).public_key(tsa_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]), critical=True)
        .sign(ca[0], hashes.SHA256())
    )
    requested = []

    def fake_timestamper(url, **kwargs):
        requested.append(url)
        return timestamps.DummyTimeStamper(
            translate_pyca_cryptography_cert_to_asn1(tsa_cert),
            translate_pyca_cryptography_key_to_asn1(tsa_key),
        )

    monkeypatch.setattr(timestamps, "HTTPTimeStamper", fake_timestamper)
    forbid_network(monkeypatch)
    p12, _cert, root = identity
    trust(root)
    signed, report = sign(make_pdf(1), p12, timestamp_url="https://tsa.example.org/tsr")
    assert requested == ["https://tsa.example.org/tsr"] and report["timestamped"] is True
    result = only(verify_service.verify_pdf(signed))
    assert result["timestamp_time"] and result["timestamp_trusted"] is True
    assert result["verdict"] == "trusted"


def test_unreachable_timestamp_server_gives_a_friendly_error(identity):
    # a closed local port: refused immediately, the signature is not produced
    with pytest.raises(PdfToolError, match="Zaman damgası alınamadı"):
        sign(make_pdf(1), identity[0], timestamp_url="http://127.0.0.1:9/tsr")


def test_revocation_data_in_the_file_is_used(identity, ca):
    """A CRL embedded in the DSS (PAdES B-LT style) that lists the signer makes it revoked."""
    import datetime

    from asn1crypto import crl as asn1_crl
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign.validation import DocumentSecurityStore

    key, cert = make_signer(ca, common="Revoked Rita", crl_url="http://crl.example.invalid/ca.crl")
    p12, root = make_p12(key, cert, [ca[1]]), ca[1]
    trust(root)
    signed, _ = sign(make_pdf(1), p12)
    assert only(verify_service.verify_pdf(signed))["verdict"] == "trusted"
    now = datetime.datetime.now(datetime.UTC)
    revoked = (
        x509.RevokedCertificateBuilder().serial_number(cert.serial_number)
        .revocation_date(now - datetime.timedelta(hours=1)).build()
    )
    crl = (
        x509.CertificateRevocationListBuilder().issuer_name(root.subject)
        .last_update(now - datetime.timedelta(hours=2))
        .next_update(now + datetime.timedelta(days=1))
        .add_revoked_certificate(revoked).sign(ca[0], hashes.SHA256())
    )
    writer = IncrementalPdfFileWriter(io.BytesIO(signed))
    DocumentSecurityStore.supply_dss_in_writer(
        writer, None,
        crls=[asn1_crl.CertificateList.load(crl.public_bytes(serialization.Encoding.DER))],
    )
    output = io.BytesIO()
    writer.write(output)
    result = only(verify_service.verify_pdf(output.getvalue()))
    assert result["integrity"] == "valid" and result["later_changes"] == "signature_maintenance"
    assert result["revocation"] == "revoked" and result["trust_problem"] == "revoked"
    assert result["verdict"] == "invalid" and "revoked" in result["reasons"]


# ───────────── API: digital signing and verification end to end ─────────────

def test_sign_and_verify_through_the_api(client, identity):
    p12, _cert, _root = identity
    data = {"password": PASSWORD, "reason": "ok", "certify": "true",
            "permission": "form_filling_and_annotations"}
    response = client.post(
        "/api/sign/digital", data=data,
        files={"file": ("report.pdf", make_pdf(1), "application/pdf"),
               "certificate": ("me.p12", p12, "application/x-pkcs12")},
    )
    assert response.status_code == 200
    assert "report-dijital-imzali.pdf" in response.headers["content-disposition"]
    assert json.loads(response.headers["x-pavrelio-sign"])["certified"] is True
    verified = client.post(
        "/api/verify", files={"file": ("signed.pdf", response.content, "application/pdf")})
    body = verified.json()
    assert verified.status_code == 200 and body["count"] == 1
    assert body["signatures"][0]["kind"] == "certification"
    assert body["signatures"][0]["docmdp_level"] == "form_filling_and_annotations"
    # registered documents can be verified by id as well
    registered = client.post(
        "/api/documents", files={"file": ("signed.pdf", response.content, "application/pdf")}
    ).json()
    again = client.get("/api/verify", params={"document_id": registered["id"]}).json()
    assert again["signatures"][0]["integrity"] == "valid"
    assert client.get("/api/verify", params={"document_id": "nope"}).status_code == 404
    english = client.post("/api/sign/digital", data={"password": PASSWORD},
                          files={"file": ("a.pdf", make_pdf(1), "application/pdf"),
                                 "certificate": ("me.p12", p12)}, headers={"X-Lang": "en"})
    assert "a-digitally-signed.pdf" in english.headers["content-disposition"]


def test_verify_endpoint_messages(client):
    plain = client.post("/api/verify", files={"file": ("a.pdf", make_pdf(1), "application/pdf")},
                        headers={"X-Lang": "en"})
    assert plain.json()["message"] == "No digital signatures were found in this PDF."
    turkish = client.post("/api/verify", files={"file": ("a.pdf", make_pdf(1), "application/pdf")})
    assert "bulunamadı" in turkish.json()["message"]
    assert client.post("/api/verify").status_code == 422
    junk = client.post("/api/verify", files={"file": ("a.pdf", b"nope", "application/pdf")})
    assert junk.status_code == 422


# ───────────── Trust store ─────────────

def test_trust_store_endpoints(client, ca):
    assert client.get("/api/settings/trust").json()["certificates"] == []
    added = client.post("/api/settings/trust", files={"file": ("root.crt", pem(ca[1]))}).json()
    assert [item["subject"] for item in added["added"]] == ["Pavrelio Test Root CA"]
    identifier = added["added"][0]["id"]
    assert added["certificates"][0]["self_signed"] is True and added["certificates"][0]["ca"]
    # the same certificate again (DER this time) is not duplicated
    again = client.post("/api/settings/trust", files={"file": ("root.cer", der(ca[1]))}).json()
    assert again["added"] == [] and len(again["certificates"]) == 1
    listing = client.get("/api/settings/trust").json()
    assert len(listing["certificates"]) == 1 and listing["mozilla_roots"] > 100
    assert client.delete(f"/api/settings/trust/{identifier}").status_code == 204
    assert client.get("/api/settings/trust").json()["certificates"] == []
    assert client.delete(f"/api/settings/trust/{identifier}").status_code == 422


def test_trust_store_refuses_keys_garbage_and_path_tricks(client, ca):
    key_pem = (b"-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n" + pem(ca[1]))
    refused = client.post("/api/settings/trust", files={"file": ("k.pem", key_pem)},
                          headers={"X-Lang": "en"})
    assert refused.status_code == 422 and "private key" in refused.json()["detail"]
    junk = client.post("/api/settings/trust", files={"file": ("x.crt", b"hello")})
    assert junk.status_code == 422
    assert client.post("/api/settings/trust").status_code == 422
    assert client.get("/api/settings/trust").json()["certificates"] == []
    for bad in ["..%2F..%2Fsettings", "ABC", "a" * 64 + ".pem", "../x"]:
        assert client.delete(f"/api/settings/trust/{bad}").status_code in {404, 405, 422}
    with pytest.raises(PdfToolError):
        trust_store.remove("../../etc/passwd")


def test_trust_store_files_live_under_the_data_folder(ca, tmp_path):
    trust_store.add(pem(ca[1]))
    stored = list((tmp_path / "data" / trust_store.DIRECTORY).glob("*.pem"))
    assert len(stored) == 1 and len(stored[0].stem) == 64
    assert b"PRIVATE" not in stored[0].read_bytes()
    bundle = pem(ca[1]) + pem(make_signer(ca)[1])
    assert len(trust_store.parse_certificates(bundle)) == 2


def test_new_dependencies_are_licensed_for_the_strict_gate():
    from pavrelio import third_party

    inventory = third_party.build_inventory(["libtesseract-5.dll"], strict=True)
    by_name = {component["name"].lower(): component for component in inventory["components"]}
    for name in ["pyhanko", "pyhanko-certvalidator", "asn1crypto", "certifi", "tzlocal",
                 "uritools", "oscrypto", "aiohttp"]:
        assert name in by_name, name
        assert by_name[name]["texts"], f"{name} has no license text"
        assert "GPL" not in by_name[name]["license"].upper(), name


def test_trust_changes_need_the_apps_own_origin(client, ca):
    """A form on another website can POST multipart data to 127.0.0.1 (no preflight), so the
    endpoints that change what is trusted refuse requests that browsers mark as cross-origin."""
    files = {"file": ("root.crt", pem(ca[1]))}
    for headers in ({"Origin": "http://evil.example"}, {"Origin": "null"},
                    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                    {"Origin": "http://localhost:3000"}):
        refused = client.post("/api/settings/trust", files=files, headers=headers)
        assert refused.status_code == 403, headers  # refused by the API-wide CSRF guard
    assert client.get("/api/settings/trust").json()["certificates"] == []
    own = {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}
    added = client.post("/api/settings/trust", files=files, headers=own).json()
    identifier = added["added"][0]["id"]
    foreign = client.delete(f"/api/settings/trust/{identifier}",
                            headers={"Origin": "http://evil.example"})
    assert foreign.status_code == 403
    assert len(client.get("/api/settings/trust").json()["certificates"]) == 1
    assert client.delete(f"/api/settings/trust/{identifier}", headers=own).status_code == 204


def test_signature_ui_text_exists_in_both_languages():
    import re
    from pathlib import Path

    static = Path(__file__).parents[1] / "src" / "pavrelio" / "static"
    source = (static / "sign-i18n.js").read_text(encoding="utf-8")
    turkish, english = source.split("Object.assign(MESSAGES.en")
    keys_tr = set(re.findall(r'^\s+"([\w.]+)":', turkish, re.M))
    keys_en = set(re.findall(r'^\s+"([\w.]+)":', english, re.M))
    assert keys_tr == keys_en and len(keys_tr) > 150
    html = (static / "index.html").read_text(encoding="utf-8")
    prefixes = ("sigmaker.", "sigplace.", "digisign.", "verify.", "trust.", "tool.sign",
                "tool.digisign", "tool.verify", "sign.")
    used = {key for key in re.findall(r'data-i18n(?:-[a-z]+)?="([\w.]+)"', html)
            if key.startswith(prefixes)}
    assert used and not used - keys_tr, sorted(used - keys_tr)
    # every code the verifier can report has a text (the UI builds the key from the code)
    codes = {
        "verify.trust.": ["trusted", "self_signed", "unknown_issuer", "expired", "not_yet_valid",
                          "revoked", "chain_constraints", "weak_algorithm", "not_trusted"],
        "verify.reason.": ["document_changed", "signature_invalid", "coverage_unclear",
                           "later_changes", "docmdp_violation", "revoked",
                           "unreadable_signature"],
        "verify.coverage.": ["entire_file", "revision", "partial", "unclear"],
        "verify.later.": ["none", "signature_maintenance", "form_filling", "annotations",
                          "other", "unknown"],
        "verify.kind.": ["approval", "certification", "timestamp"],
        "verify.level.": list(verify_service.LEVELS.values()),
        "verify.revocation.": ["not_checked_offline", "embedded", "revoked"],
        "verify.verdict.": ["trusted", "untrusted", "invalid"],
        "verify.integrity.": ["valid", "invalid"],
    }
    missing = [prefix + code for prefix, names in codes.items() for code in names
               if prefix + code not in keys_tr]
    assert not missing, missing
