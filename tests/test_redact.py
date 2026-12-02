"""Redaction: the content under the chosen areas must be gone from the file, not just covered."""

import io
import json
import re

import pdfplumber
import pikepdf
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from pavrelio import fonts, office, redact_search, redact_service
from pavrelio.app import app, results
from pavrelio.errors import PdfToolError
from pavrelio.redact_engine import (
    FontCache,
    Glyph,
    build_text,
    collect_page,
    display_to_user,
    user_to_display,
)
from pavrelio.redact_search import (
    fold,
    parse_spec,
    preset_spans,
    valid_iban,
    valid_luhn,
    valid_tckn,
)
from pavrelio.redact_service import (
    SAFE_FAILURE,
    _reachable_streams,
    find_matches,
    redact_pdf,
)
from pavrelio.spool import Blob

client = TestClient(app)
UNICODE_FONT = fonts.unicode_font()
needs_unicode = pytest.mark.skipif(
    UNICODE_FONT == fonts.FALLBACK_FONT, reason="no Unicode TrueType font on this machine"
)


# ───────────── Helpers ─────────────

def rl_pdf(draw, size=(400, 400), pages: int = 1, font: str = "Helvetica") -> bytes:
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=size)
    for number in range(pages):
        sheet.setFont(font, 14)
        draw(sheet, number)
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def manual_pdf(content: bytes, size=(300, 400), rotate: int = 0, extra=None) -> bytes:
    """One page drawn by a hand-written content stream (Helvetica as /F1)."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica,
        Encoding=pikepdf.Name.WinAnsiEncoding,
    ))
    page = pdf.add_blank_page(page_size=size)
    page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
    page.Contents = pdf.make_stream(content)
    if rotate:
        page.Rotate = rotate
    if extra:
        extra(pdf, page)
    out = io.BytesIO()
    pdf.save(out, object_stream_mode=pikepdf.ObjectStreamMode.disable, compress_streams=False)
    return out.getvalue()


def plumber_text(data: bytes, page: int = 0) -> str:
    with pdfplumber.open(io.BytesIO(data)) as doc:
        return doc.pages[page].extract_text() or ""


def pypdf_text(data: bytes, page: int = 0) -> str:
    return PdfReader(io.BytesIO(data)).pages[page].extract_text() or ""


def words(data: bytes, page: int = 0) -> dict[str, tuple[float, float]]:
    with pdfplumber.open(io.BytesIO(data)) as doc:
        return {w["text"]: (w["x0"], w["top"]) for w in doc.pages[page].extract_words()}


def decoded_strings(data: bytes) -> str:
    """Every string shown by any content stream in the file (decoded as Latin-1) plus the text
    the glyphs stand for - the file is searched at the level of the content-stream operators."""
    chunks: list[str] = []
    with pikepdf.open(io.BytesIO(data)) as pdf:
        for obj in pdf.objects:
            if not isinstance(obj, pikepdf.Stream):
                continue
            if obj.get("/Subtype") in ("/Image", "/XML") or obj.get("/Type") in (
                "/XRef", "/ObjStm", "/Metadata",
            ):
                continue
            try:
                instructions = pikepdf.parse_content_stream(obj)
            except Exception:
                continue
            for item in instructions:
                operator = str(item.operator)
                if operator in ("Tj", "'", '"') and item.operands:
                    chunks.append(bytes(item.operands[-1]).decode("latin-1"))
                elif operator == "TJ":
                    chunks.extend(
                        bytes(e).decode("latin-1") for e in item.operands[0]
                        if isinstance(e, pikepdf.String)
                    )
        fonts_cache = FontCache()
        for page in pdf.pages:
            chunks.append("".join(g.text for g in collect_page(pdf, page, fonts_cache)))
    return "\n".join(chunks)


def assert_gone(data: bytes, secret: str, page: int = 0) -> None:
    low = secret.lower().replace(" ", "")
    for text in (plumber_text(data, page), pypdf_text(data, page), decoded_strings(data)):
        assert low not in re.sub(r"\s+", "", text).lower(), text


def search(data: bytes, terms: str, pages: str = "all", **options) -> dict:
    return find_matches(data, parse_spec(terms, **options), pages)


def boxes_of(result: dict, *ids) -> list[dict]:
    return [
        {"page": m["page"], **box}
        for m in result["matches"] if not ids or m["id"] in ids
        for box in m["boxes"]
    ]


def terms_of(result: dict) -> list[dict]:
    return [{"page": m["page"], "text": m["text"]} for m in result["matches"]]


def redact_matches(data: bytes, terms: str, **options):
    found = search(data, terms)
    assert found["matches"], "nothing found to redact"
    output, report = redact_pdf(
        data, boxes_of(found), terms=terms_of(found), **options
    )
    return (output if isinstance(output, bytes) else output.read()), report, found


# ───────────── Validators, presets, folding ─────────────

def test_tckn_checksum():
    assert valid_tckn("10000000146")
    assert valid_tckn("12345678950")
    assert not valid_tckn("10000000147")  # last digit
    assert not valid_tckn("10000000156")  # tenth digit
    assert not valid_tckn("01234567890")  # starts with 0
    assert not valid_tckn("1234567890")  # too short
    assert not valid_tckn("12345678901")


def test_iban_mod97():
    assert valid_iban("TR33 0006 1005 1978 6457 8413 26")
    assert valid_iban("TR330006100519786457841326")
    assert valid_iban("DE89 3704 0044 0532 0130 00")
    assert valid_iban("GB82 WEST 1234 5698 7654 32")
    assert not valid_iban("TR33 0006 1005 1978 6457 8413 27")  # check digits
    assert not valid_iban("TR33 0006 1005 1978 6457 8413 2")  # wrong length for TR
    assert not valid_iban("DE89 3704 0044 0532 0130 01")


def test_luhn():
    assert valid_luhn("4111111111111111")
    assert valid_luhn("4532015112830366")
    assert valid_luhn("378282246310005")  # amex
    assert not valid_luhn("4111111111111112")
    assert not valid_luhn("1234567890123456")
    assert not valid_luhn("411111111111")  # too short


def spans_text(name: str, text: str) -> list[str]:
    return [text[s:e] for s, e in preset_spans(name, text)]


def test_presets_find_only_valid_numbers():
    text = "A 10000000146 B 10000000147 C"
    assert spans_text("tckn", text) == ["10000000146"]
    text = "Kart 4111 1111 1111 1111 ve 4111 1111 1111 1112."
    assert spans_text("card", text) == ["4111 1111 1111 1111"]
    # trailing capitals that are not part of the IBAN must not make it invalid
    assert spans_text("iban", "IBAN: TR33 0006 1005 1978 6457 8413 26 SONRA") == [
        "TR33 0006 1005 1978 6457 8413 26"
    ]
    assert spans_text("iban", "IBAN: TR33 0006 1005 1978 6457 8413 99") == []
    assert spans_text("email", "yaz: ahmet.yilmaz+x@mail.example.com.tr, tamam") == [
        "ahmet.yilmaz+x@mail.example.com.tr"
    ]
    assert spans_text("email", "no at sign here, a@b") == []


@pytest.mark.parametrize("phone", [
    "+90 532 123 45 67", "0532 123 45 67", "0 (212) 555 12 34", "0532-123-45-67",
    "+905321234567", "532 123 45 67", "+44 20 7946 0958",
])
def test_phone_formats(phone):
    assert spans_text("phone", f"Tel: {phone}.") == [phone]


def test_phone_ignores_short_numbers():
    assert spans_text("phone", "No 12345 ve 2024") == []


def test_date_formats():
    text = "Doğum: 15.03.1985, 2024-12-01 ve 3 Mart 2021 tarihinde, 99.99.2020 değil."
    assert spans_text("date", text) == ["15.03.1985", "2024-12-01", "3 Mart 2021"]


def test_turkish_case_folding():
    assert fold("İSTANBUL") == fold("istanbul") == fold("ıstanbul") == fold("ISTANBUL")
    assert fold("ŞAHİN ÇAĞLAR") == "şahin çağlar"
    assert fold("Öğrenci") == fold("ÖĞRENCİ")


def test_literal_options():
    spec = parse_spec("istanbul", case_insensitive=True)
    assert [s[:2] for s in redact_search.find_spans(spec, ["Ankara İSTANBUL ıstanbul"])[0]] == [
        (7, 15), (16, 24)
    ]
    exact = parse_spec("Istanbul", case_insensitive=False)
    assert redact_search.find_spans(exact, ["Istanbul istanbul"])[0] == [(0, 8, "term:Istanbul")]
    whole = parse_spec("ali", whole_word=True)
    assert [s[:2] for s in redact_search.find_spans(whole, ["Ali balıkçı ali, kalite"])[0]] == [
        (0, 3), (12, 15)
    ]
    # a literal term may wrap onto the next line
    wrapped = parse_spec("ahmet yılmaz")
    assert redact_search.find_spans(wrapped, ["Sn. Ahmet\nYılmaz geldi"])[0][0][:2] == (4, 16)


def test_spec_validation():
    with pytest.raises(PdfToolError, match="en az bir kelime"):
        parse_spec("  \n ", presets="")
    with pytest.raises(PdfToolError, match="hazır tür"):
        parse_spec("", presets="nope")
    with pytest.raises(PdfToolError, match="En fazla 200"):
        parse_spec("\n".join(f"t{i}" for i in range(201)))
    with pytest.raises(PdfToolError, match="en fazla 200 karakter"):
        parse_spec("x" * 201)


# ───────────── Regular expressions ─────────────

def test_regex_invalid_and_unsafe():
    with pytest.raises(PdfToolError, match="Geçersiz düzenli ifade"):
        parse_spec("[abc", regex=True)
    with pytest.raises(PdfToolError, match="güvenli biçimde çalıştırılamaz"):
        parse_spec("(a+)+$", regex=True)
    with pytest.raises(PdfToolError, match="güvenli biçimde çalıştırılamaz"):
        parse_spec(r"(\w+)\1", regex=True)
    with pytest.raises(PdfToolError, match="en fazla 200 karakter"):
        parse_spec("a" * 201, regex=True)


def test_regex_runs_and_matches():
    spec = parse_spec(r"\bAYŞE\s+\w+", regex=True)
    spans = redact_search.find_spans(spec, ["Müdür Ayşe Kaya burada"])[0]
    assert spans and spans[0][:2] == (6, 15)


def test_regex_timeout_kills_catastrophic_pattern():
    # passes the static check (a branch, not a nested repeat) but backtracks exponentially
    spec = parse_spec(r"(a|aa)+$", regex=True)
    with pytest.raises(PdfToolError, match="çok yavaş"):
        redact_search.run_user_regexes(
            [(r"(a|aa)+$", 0)], ["a" * 60 + "b"], timeout=1.0
        )
    assert spec.regex


def test_regex_endpoint_messages_in_both_languages():
    data = rl_pdf(lambda c, n: c.drawString(50, 300, "hello"))
    files = {"file": ("a.pdf", data, "application/pdf")}
    tr = client.post("/api/redact/preview", files=files, data={"terms": "(a+)+", "regex": "true"})
    assert tr.status_code == 422 and "güvenli biçimde" in tr.json()["detail"]
    en = client.post(
        "/api/redact/preview", files=files, data={"terms": "(a+)+", "regex": "true"},
        headers={"X-Lang": "en"},
    )
    assert "cannot be run safely" in en.json()["detail"]
    bad = client.post(
        "/api/redact/preview", files=files, data={"terms": "[", "regex": "true"},
        headers={"X-Lang": "en"},
    )
    assert bad.json()["detail"] == "Invalid regular expression: ["


# ───────────── Text layer ─────────────

def test_build_text_handles_ligatures_and_combining_marks():
    def glyph(text, x):
        quad = ((x, 0), (x + 5, 0), (x + 5, 10), (x, 10))
        return Glyph(text, quad, (x, 0), (x + 5, 0), 10.0)

    ligature, dot = chr(0xFB01), chr(0x0307)  # "fi" as one glyph; a combining dot above
    page = build_text([glyph(ligature, 0), glyph("s", 5), glyph("I", 10), glyph(dot, 15)])
    assert page.text == "fis" + chr(0x130)  # the ligature expands, I + dot composes to İ
    # both letters of the ligature belong to glyph 0, so a match on "f" selects that glyph
    assert page.owners == [(0,), (0,), (1,), (2, 3)]


def test_unexpected_errors_end_in_the_safe_error(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(redact_service, "redact_page", boom)
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "x"))
    with pytest.raises(PdfToolError, match="doğrulanamadı"):
        redact_pdf(data, [[1, 0, 0, 50, 50]])


def test_search_finds_text_and_boxes():
    def draw(c, n):
        c.drawString(50, 350, "Name: Ahmet Yilmaz is here")
        c.drawString(50, 320, "Mail: ahmet@example.com, TC 10000000146")

    data = rl_pdf(draw)
    result = search(data, "ahmet yilmaz", presets="email,tckn")
    kinds = sorted(m["kind"] for m in result["matches"])
    assert kinds == ["email", "tckn", "term"]
    term = next(m for m in result["matches"] if m["kind"] == "term")
    assert term["text"] == "Ahmet Yilmaz" and term["preview"].startswith("A")
    assert "hmet" not in term["preview"]  # masked
    box = term["boxes"][0]
    # displayed coordinates: origin top-left, y down; baseline at y=350 -> 50 from the top
    assert 90 < box["x0"] < 100 and 35 < box["y0"] < 45 and box["y1"] < 60
    assert result["warnings"] == []


def test_search_across_two_lines():
    def draw(c, n):
        c.drawString(50, 350, "Sayin Ahmet")
        c.drawString(50, 335, "Yilmaz beyin")

    result = search(rl_pdf(draw), "ahmet yilmaz")
    assert len(result["matches"]) == 1
    assert len(result["matches"][0]["boxes"]) == 2  # one per line


@needs_unicode
def test_turkish_search_and_removal():
    def draw(c, n):
        c.setFont(UNICODE_FONT, 14)
        c.drawString(50, 350, "Müşteri: ŞAHİN ÇAĞLAR İstanbul'da")
        c.drawString(50, 320, "ıspanak ve ISPARTA")

    data = rl_pdf(draw)
    result = search(data, "şahin çağlar\nistanbul\nısparta")
    assert sorted(m["text"] for m in result["matches"]) == ["ISPARTA", "İstanbul", "ŞAHİN ÇAĞLAR"]
    output, _report, _found = redact_matches(data, "şahin çağlar\nistanbul\nısparta")
    for secret in ("ŞAHİN", "İstanbul", "ISPARTA"):
        assert secret.lower() not in plumber_text(output).lower()
    assert "Müşteri" in plumber_text(output) and "ıspanak" in plumber_text(output)


# ───────────── Removal ─────────────

def test_text_is_removed_and_the_rest_stays_in_place():
    def draw(c, n):
        c.drawString(50, 350, "Name: Ahmet Yilmaz is here")
        c.drawString(50, 320, "Nothing secret on this line")

    data = rl_pdf(draw)
    before = words(data)
    output, report, _ = redact_matches(data, "ahmet yilmaz")
    assert_gone(output, "ahmetyilmaz")
    assert_gone(output, "Yilmaz")
    after = words(output)
    for word in ("Name:", "is", "here", "Nothing", "secret", "line"):
        assert abs(after[word][0] - before[word][0]) < 0.5, word
        assert abs(after[word][1] - before[word][1]) < 0.5, word
    assert report["verified"] and report["text_items"] == 1 and report["glyphs"] == 12
    assert report["fallbacks"] == 0
    assert set(report["checks"]) >= {"trace", "pdfplumber", "pypdf"}


def test_tj_array_with_kerning_keeps_surrounding_positions():
    content = (
        b"BT /F1 12 Tf 50 300 Td [(Hel) -120 (lo ) 50 (Secret) -30 ( World) 200 (again)] TJ ET"
    )
    data = manual_pdf(content)
    before = words(data)
    assert "(Secret)" not in before
    output, report, _ = redact_matches(data, "secret")
    assert_gone(output, "Secret")
    after = words(output)
    for word in ("Hello", "Worldagain"):
        assert abs(after[word][0] - before[word][0]) < 0.3, (word, after, before)
    assert report["glyphs"] == 6


def test_word_and_char_spacing_and_quote_operators():
    content = (
        b"BT /F1 12 Tf 14 TL 50 300 Td 2 Tc 5 Tw (aa Secret bb) Tj (next Secret) ' "
        b"1 1 (third Secret) \" ET"
    )
    data = manual_pdf(content)
    before = words(data)
    output, _, _ = redact_matches(data, "secret")
    assert_gone(output, "Secret")
    after = words(output)
    for word in ("aa", "bb", "next"):
        assert abs(after[word][0] - before[word][0]) < 0.3
        assert abs(after[word][1] - before[word][1]) < 0.3
    assert abs(after["third"][0] - 50.0) < 0.3 and abs(after["third"][1] - 118.484) < 0.3


def test_rise_scale_and_matrix_text():
    content = (
        b"BT /F1 10 Tf 80 Tz 0.866 0.5 -0.5 0.866 60 100 Tm 3 Ts (Rotated Secret text) Tj ET"
    )
    data = manual_pdf(content)
    output, _, _ = redact_matches(data, "secret")
    assert_gone(output, "Secret")
    assert "rotated" in decoded_strings(output).lower()


def form_pdf(pages: int = 2, text: bytes = b"Secret inside form") -> bytes:
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica,
        Encoding=pikepdf.Name.WinAnsiEncoding,
    ))
    form = pdf.make_stream(
        b"BT /F1 12 Tf 20 20 Td (" + text + b") Tj ET\nBT /F1 12 Tf 20 50 Td (public line) Tj ET",
        Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Form,
        BBox=[0, 0, 300, 100],
        Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
    )
    for _ in range(pages):
        page = pdf.add_blank_page(page_size=(300, 400))
        page.Resources = pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=font), XObject=pikepdf.Dictionary(Fm1=form)
        )
        page.Contents = pdf.make_stream(b"q 1 0 0 1 0 200 cm /Fm1 Do Q")
    out = io.BytesIO()
    pdf.save(out, object_stream_mode=pikepdf.ObjectStreamMode.disable, compress_streams=False)
    return out.getvalue()


def test_text_in_form_xobject_is_found_and_removed():
    data = form_pdf(pages=1)
    result = search(data, "secret")
    assert len(result["matches"]) == 1
    box = result["matches"][0]["boxes"][0]
    assert 170 < box["y0"] < 185  # y=220 on the page -> 180 from the top
    output, report, _ = redact_matches(data, "secret")
    assert_gone(output, "Secret")
    assert "public line" in plumber_text(output)
    assert report["text_items"] == 1


def test_shared_form_is_copied_so_the_other_page_keeps_its_text():
    data = form_pdf(pages=2)
    found = search(data, "secret", pages="1")
    assert len(found["matches"]) == 1
    output, _report = redact_pdf(data, boxes_of(found), terms=terms_of(found))
    assert "secret" not in plumber_text(output, 0).lower()
    assert "secret" not in pypdf_text(output, 0).lower()
    assert "Secret inside form" in plumber_text(output, page=1)  # untouched
    assert "public line" in plumber_text(output, page=1)
    with pikepdf.open(io.BytesIO(output)) as pdf:
        first = pdf.pages[0].Resources.XObject
        second = pdf.pages[1].Resources.XObject
        assert {n: o.objgen for n, o in second.items()} != {n: o.objgen for n, o in first.items()}
        # the original form is not reachable from the redacted page any more
        original = bytes(second.Fm1.read_bytes())
        for stream in _reachable_streams(pdf.pages[0]):
            assert bytes(stream.read_bytes()) != original
            assert b"Secret" not in bytes(stream.read_bytes())


def test_form_placed_twice_only_the_covered_placement_changes():
    pdf = pikepdf.open(io.BytesIO(form_pdf(pages=1)))
    pdf.pages[0].Contents = pdf.make_stream(
        b"q 1 0 0 1 0 200 cm /Fm1 Do Q q 1 0 0 1 0 0 cm /Fm1 Do Q"
    )
    buffer = io.BytesIO()
    pdf.save(buffer)
    data = buffer.getvalue()
    result = search(data, "secret")
    assert len(result["matches"]) == 2
    top = min(result["matches"], key=lambda m: m["boxes"][0]["y0"])
    output, _ = redact_pdf(data, boxes_of(result, top["id"]), terms=terms_of(result)[:1])
    text = plumber_text(output)
    assert text.count("Secret") == 1 and text.count("public line") == 2


def image_pdf(pages: int = 1, filt=None, smask: bool = False, size=(300, 400)) -> bytes:
    """A 10 x 10 image placed at (50, 50) with 10 pt per pixel; pixel (i, j) = (20i, 20j, 100)."""
    pdf = pikepdf.Pdf.new()
    raw = bytearray()
    for j in range(10):
        for i in range(10):
            raw += bytes((20 * i, 20 * j, 100))
    keys = dict(
        Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=10, Height=10,
        ColorSpace=pikepdf.Name.DeviceRGB, BitsPerComponent=8,
    )
    if smask:
        alpha = pdf.make_stream(
            bytes((i * 25 + j) % 256 for j in range(10) for i in range(10)),
            Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=10, Height=10,
            ColorSpace=pikepdf.Name.DeviceGray, BitsPerComponent=8,
        )
        keys["SMask"] = alpha
    if filt == "jpeg":
        buffer = io.BytesIO()
        Image.frombytes("RGB", (10, 10), bytes(raw)).save(buffer, "JPEG", quality=100)
        image = pdf.make_stream(
            buffer.getvalue(), Filter=pikepdf.Name.DCTDecode, **keys
        )
    else:
        image = pdf.make_stream(bytes(raw), **keys)
    for _ in range(pages):
        page = pdf.add_blank_page(page_size=size)
        page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im1=image))
        page.Contents = pdf.make_stream(b"q 100 0 0 100 50 50 cm /Im1 Do Q")
    out = io.BytesIO()
    pdf.save(out, object_stream_mode=pikepdf.ObjectStreamMode.disable)
    return out.getvalue()


def page_images(data: bytes, page: int = 0) -> list[Image.Image]:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        found = []
        for stream in _reachable_streams(pdf.pages[page]):
            if stream.get("/Subtype") == "/Image":
                found.append(pikepdf.PdfImage(stream).as_pil_image().convert("RGB"))
        return found


# Pixel columns 2-5 and rows 3-6 -> user x 70..110, y 80..120 -> displayed y 280..320.
IMAGE_BOX = {"page": 1, "x0": 70, "y0": 280, "x1": 110, "y1": 320}


def test_image_pixels_under_the_area_are_black_and_the_rest_is_unchanged():
    data = image_pdf()
    output, report = redact_pdf(data, [IMAGE_BOX])
    assert report["images"] == 1 and report["verified"]
    (image,) = page_images(output)
    for j in range(10):
        for i in range(10):
            pixel = image.getpixel((i, j))
            if 2 <= i <= 5 and 3 <= j <= 6:
                assert pixel == (0, 0, 0), (i, j)
            else:
                assert pixel == (20 * i, 20 * j, 100), (i, j)


def test_image_shared_with_an_unredacted_page_keeps_the_original_there():
    data = image_pdf(pages=2)
    output, _ = redact_pdf(data, [IMAGE_BOX])
    first, second = page_images(output, 0)[0], page_images(output, 1)[0]
    assert first.getpixel((3, 4)) == (0, 0, 0)
    assert second.getpixel((3, 4)) == (60, 80, 100)
    with pikepdf.open(io.BytesIO(output)) as pdf:
        original = pdf.pages[1].Resources.XObject.Im1.read_bytes()
        assert all(
            bytes(s.read_bytes()) != bytes(original)
            for s in _reachable_streams(pdf.pages[0]) if s.get("/Subtype") == "/Image"
        )


def test_jpeg_image_is_decoded_painted_and_reencoded():
    output, report = redact_pdf(image_pdf(filt="jpeg"), [IMAGE_BOX])
    assert report["images"] == 1
    (image,) = page_images(output)
    assert max(image.getpixel((3, 4))) < 12
    far = image.getpixel((8, 8))
    assert all(abs(a - b) < 14 for a, b in zip(far, (160, 160, 100), strict=True))


def test_soft_mask_is_made_opaque_under_the_area():
    output, _ = redact_pdf(image_pdf(smask=True), [IMAGE_BOX])
    with pikepdf.open(io.BytesIO(output)) as pdf:
        image = next(s for s in _reachable_streams(pdf.pages[0]) if s.get("/Subtype") == "/Image"
                     and "/SMask" in s)
        alpha = pikepdf.PdfImage(image.SMask).as_pil_image().convert("L")
    assert alpha.getpixel((3, 4)) == 255
    assert alpha.getpixel((8, 1)) == (8 * 25 + 1) % 256


def test_stencil_mask_loses_its_painted_bits_under_the_area():
    pdf = pikepdf.Pdf.new()
    stencil = pdf.make_stream(
        bytes([0b00000000] * 10 + [0] * 0).ljust(20, b"\x00"),
        Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=10, Height=10,
        ImageMask=True, BitsPerComponent=1,
    )
    page = pdf.add_blank_page(page_size=(300, 400))
    page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im1=stencil))
    page.Contents = pdf.make_stream(b"0 g q 100 0 0 100 50 50 cm /Im1 Do Q")
    buffer = io.BytesIO()
    pdf.save(buffer)
    output, report = redact_pdf(buffer.getvalue(), [IMAGE_BOX])
    assert report["images"] == 1
    with pikepdf.open(io.BytesIO(output)) as result:
        image = next(
            s for s in _reachable_streams(result.pages[0]) if s.get("/Subtype") == "/Image"
        )
        bits = pikepdf.PdfImage(image).as_pil_image().convert("L")
    assert bits.getpixel((3, 4)) == 255  # not painted
    assert bits.getpixel((0, 0)) == 0  # still painted


def test_unreadable_image_is_dropped_and_reported():
    def break_image(pdf, page):
        image = page.Resources.XObject.Im1
        image.Filter = pikepdf.Name.JBIG2Decode  # no decoder available -> cannot paint

    pdf = pikepdf.open(io.BytesIO(image_pdf()))
    pdf.pages[0].Resources.XObject.Im1.Filter = pikepdf.Name.JBIG2Decode
    buffer = io.BytesIO()
    pdf.save(buffer)
    output, report = redact_pdf(buffer.getvalue(), [IMAGE_BOX])
    assert report["images_dropped"] == 1 and "image-dropped" in report["fallback_kinds"]
    with pikepdf.open(io.BytesIO(output)) as result:
        assert not list(s for s in _reachable_streams(result.pages[0])
                        if s.get("/Subtype") == "/Image")


def test_inline_image_under_the_area_is_dropped():
    content = b"q 100 0 0 100 50 50 cm BI /W 2 /H 2 /CS /G /BPC 8 ID \x00\x80\xff\x10 EI Q"
    output, report = redact_pdf(manual_pdf(content), [IMAGE_BOX])
    assert "inline-image-dropped" in report["fallback_kinds"]
    with pikepdf.open(io.BytesIO(output)) as pdf:
        ops = [str(i.operator) for i in pikepdf.parse_content_stream(pdf.pages[0])]
    assert "INLINE IMAGE" not in ops


def test_area_redaction_removes_text_without_any_search():
    def draw(c, n):
        c.drawString(50, 350, "Top secret header")
        c.drawString(50, 200, "Account 12345 balance")
        c.drawString(50, 50, "Footer stays")

    data = rl_pdf(draw)
    # displayed y of the middle line baseline is 200 from the bottom -> 200 from the top
    area = {"page": 1, "x0": 40, "y0": 180, "x1": 360, "y1": 215}
    output, report = redact_pdf(data, [area])
    assert "12345" not in plumber_text(output) and "Account" not in plumber_text(output)
    assert "Top secret header" in plumber_text(output) and "Footer stays" in plumber_text(output)
    assert_gone(output, "balance")
    assert report["text_items"] == 1


def test_area_on_all_pages_hits_every_page():
    def draw(c, n):
        c.drawString(50, 380, f"Header page {n + 1}")
        c.drawString(50, 200, "Body text")

    data = rl_pdf(draw, pages=3)
    area = {"page": "all", "x0": 40, "y0": 5, "x1": 360, "y1": 30}
    output, report = redact_pdf(data, [area])
    assert report["pages"] == 3
    for page in range(3):
        assert "Header" not in plumber_text(output, page)
        assert "Body text" in plumber_text(output, page)


def test_partially_covered_glyph_is_removed():
    data = manual_pdf(b"BT /F1 20 Tf 50 300 Td (ABCDEF) Tj ET")
    with pdfplumber.open(io.BytesIO(data)) as doc:
        chars = doc.pages[0].chars
    third = chars[2]
    # cover just the right 30 % of "C": the glyph (and only it) must go
    area = {"page": 1, "x0": third["x0"] + 0.7 * (third["x1"] - third["x0"]),
            "y0": third["top"], "x1": third["x1"] + 0.3, "y1": third["bottom"]}
    output, _ = redact_pdf(data, [area])
    assert plumber_text(output).replace(" ", "") == "ABDEF"


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
@pytest.mark.parametrize("cropped", [False, True])
def test_rotation_and_cropbox_displayed_coordinates(rotate, cropped):
    def draw(c, n):
        c.drawString(60, 300, "Hello secret world")
        c.drawString(60, 100, "keep this safe")

    def prepare(pdf, page):
        if cropped:
            page.CropBox = [20, 30, 280, 350]

    data = rl_pdf(draw, size=(300, 400))
    with pikepdf.open(io.BytesIO(data)) as pdf:
        page = pdf.pages[0]
        if rotate:
            page.Rotate = rotate
        prepare(pdf, page)
        buffer = io.BytesIO()
        pdf.save(buffer)
    data = buffer.getvalue()

    found = search(data, "secret")
    (box,) = found["matches"][0]["boxes"]
    geometry = client.post(
        "/api/documents", files={"file": ("a.pdf", data, "application/pdf")}
    ).json()
    shown = client.get(f"/api/documents/{geometry['id']}/pages/1/geometry").json()
    assert shown["rotate"] == rotate
    assert 0 <= box["x0"] < box["x1"] <= shown["width"]
    assert 0 <= box["y0"] < box["y1"] <= shown["height"]

    output, report = redact_pdf(data, boxes_of(found), terms=terms_of(found))
    assert report["verified"]
    assert_gone(output, "secret")
    assert "keep" in plumber_text(output).lower() or "keep" in pypdf_text(output).lower()

    # PDFium is the independent oracle: the displayed box must be black in the rendering, and the
    # other line must still be drawn (some non-black pixel in its neighbourhood).
    document = pdfium.PdfDocument(output)
    try:
        bitmap = document[0].render(scale=1).to_pil().convert("L")
    finally:
        document.close()
    assert abs(bitmap.width - shown["width"]) < 1.5 and abs(bitmap.height - shown["height"]) < 1.5
    x0, y0, x1, y1 = (int(box[k]) for k in ("x0", "y0", "x1", "y1"))
    inner = bitmap.crop((x0 + 2, y0 + 2, x1 - 2, y1 - 2))
    assert max(inner.getdata()) < 40, "the cover is not where the displayed box says"
    outside = bitmap.crop((x0 - 6, y0 - 6, x1 + 6, y1 + 6))
    assert max(outside.getdata()) > 200  # white margin around the black box


def test_display_mapping_round_trips():
    box = (20.0, 30.0, 280.0, 350.0)
    for rotation in (0, 90, 180, 270):
        for point in ((25.0, 40.0), (200.0, 300.0)):
            shown = user_to_display(box, rotation, *point)
            assert display_to_user(box, rotation, *shown) == pytest.approx(point)


def test_missing_font_falls_back_to_removing_the_whole_run():
    content = (
        b"BT /F9 12 Tf 50 300 Td (Secret stuff here) Tj ET "
        b"BT /F1 12 Tf 50 100 Td (safe) Tj ET"
    )
    data = manual_pdf(content)
    area = {"page": 1, "x0": 45, "y0": 90, "x1": 140, "y1": 112}
    output, report = redact_pdf(data, [area])
    assert "Secret" not in decoded_strings(output)
    assert report["fallbacks"] >= 1 and "text-approximate" in report["fallback_kinds"]
    assert "safe" in plumber_text(output)


def test_invisible_ocr_text_is_removed_too():
    content = b"BT /F1 12 Tf 3 Tr 50 300 Td (Hidden secret layer) Tj ET"
    data = manual_pdf(content)
    result = search(data, "secret")
    assert result["matches"]
    output, _ = redact_pdf(data, boxes_of(result), terms=terms_of(result))
    assert "secret" not in decoded_strings(output).lower()


def test_marked_content_actual_text_is_stripped():
    content = (
        b"/Span << /ActualText (the Secret word) /MCID 0 >> BDC "
        b"BT /F1 12 Tf 50 300 Td (the Secret word) Tj ET EMC"
    )
    data = manual_pdf(content)
    result = search(data, "secret")
    output, _ = redact_pdf(data, boxes_of(result), terms=terms_of(result))
    with pikepdf.open(io.BytesIO(output)) as pdf:
        content = pdf.pages[0].Contents[0].read_bytes() if isinstance(
            pdf.pages[0].Contents, pikepdf.Array) else pdf.pages[0].Contents.read_bytes()
    assert b"Secret" not in content and b"ActualText" not in content


# ───────────── Document level ─────────────

def structured_pdf() -> bytes:
    def prepare(pdf, page):
        pdf.docinfo["/Title"] = "Secret plan"
        pdf.docinfo["/Author"] = "someone"
        xmp = pdf.make_stream(
            b"<x:xmpmeta><dc:title>Secret plan</dc:title></x:xmpmeta>",
            Type=pikepdf.Name.Metadata, Subtype=pikepdf.Name.XML,
        )
        pdf.Root.Metadata = xmp
        first = pdf.make_indirect(pikepdf.Dictionary(Title=pikepdf.String("Introduction")))
        second = pdf.make_indirect(pikepdf.Dictionary(Title=pikepdf.String("Secret chapter")))
        outlines = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Outlines))
        for item in (first, second):
            item.Parent = outlines
            item.Dest = [page.obj, pikepdf.Name.Fit]
        first.Next, second.Prev = second, first
        outlines.First, outlines.Last, outlines.Count = first, second, 2
        pdf.Root.Outlines = outlines
        pdf.Root.OpenAction = pikepdf.Dictionary(
            S=pikepdf.Name.JavaScript, JS=pikepdf.String("app.alert('Secret')")
        )
        pdf.attach_file = None
        page.Thumb = pdf.make_stream(b"thumb")
        page.PieceInfo = pikepdf.Dictionary(App=pikepdf.Dictionary(Data=pikepdf.String("Secret")))

    content = (
        b"BT /F1 12 Tf 50 300 Td (The Secret is here) Tj ET "
        b"BT /F1 12 Tf 50 200 Td (public) Tj ET"
    )
    data = manual_pdf(content, extra=prepare)
    with pikepdf.open(io.BytesIO(data)) as pdf:
        spec = pikepdf.AttachedFileSpec(pdf, b"secret attachment", filename="secret.txt")
        pdf.attachments["secret.txt"] = spec
        buffer = io.BytesIO()
        pdf.save(buffer, object_stream_mode=pikepdf.ObjectStreamMode.disable,
                 compress_streams=False)
    return buffer.getvalue()


def whole_file_text(data: bytes) -> str:
    """Every object of the file, streams decoded, as one string."""
    parts = []
    with pikepdf.open(io.BytesIO(data)) as pdf:
        for obj in pdf.objects:
            try:
                parts.append(bytes(obj.read_bytes()).decode("latin-1") if isinstance(
                    obj, pikepdf.Stream) else repr(obj))
            except Exception:
                parts.append(repr(obj))
    return "\n".join(parts) + data.decode("latin-1")


def test_metadata_bookmarks_scripts_attachments_and_thumbnails_are_stripped():
    data = structured_pdf()
    assert "Secret" in whole_file_text(data)
    output, report, _ = redact_matches(data, "secret")
    text = whole_file_text(output)
    assert "secret" not in text.lower() and "Secret" not in text
    with pikepdf.open(io.BytesIO(output)) as pdf:
        assert "/Info" not in pdf.trailer
        assert "/Metadata" not in pdf.Root
        assert "/OpenAction" not in pdf.Root
        assert "/Thumb" not in pdf.pages[0].obj and "/PieceInfo" not in pdf.pages[0].obj
        assert not pdf.attachments
        titles = []
        node = pdf.Root.Outlines.get("/First")
        while node is not None:
            titles.append(str(node.Title))
            node = node.get("/Next")
        assert titles == ["Introduction"]
        assert int(pdf.Root.Outlines.Count) == 1
    assert report["bookmarks"] == 1 and report["metadata_removed"]


def test_metadata_can_be_kept_when_it_holds_nothing_removed():
    data = structured_pdf()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.docinfo["/Title"] = "Quarterly report"
        del pdf.Root["/Metadata"]
        buffer = io.BytesIO()
        pdf.save(buffer)
    output, _, _ = redact_matches(buffer.getvalue(), "secret", strip_metadata=False)
    with pikepdf.open(io.BytesIO(output)) as pdf:
        assert str(pdf.docinfo["/Title"]) == "Quarterly report"


def test_metadata_left_in_place_that_repeats_the_secret_is_refused():
    data = structured_pdf()
    with pytest.raises(PdfToolError, match="doğrulanamadı"):
        redact_matches(data, "secret", strip_metadata=False)


def test_widget_value_and_annotations_are_removed():
    def prepare(pdf, page):
        link = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Link, Rect=[40, 290, 250, 320],
            A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String("http://x/secret-link")),
        ))
        note = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Text, Rect=[10, 10, 30, 30],
            Contents=pikepdf.String("harmless note"),
        ))
        leaky = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Text, Rect=[10, 50, 30, 70],
            Contents=pikepdf.String("remember: the Secret is 42"),
        ))
        field = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Tx,
            T=pikepdf.String("f1"), V=pikepdf.String("field value"), Rect=[40, 295, 120, 315],
        ))
        page.Annots = pikepdf.Array([link, note, leaky, field])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([field]))

    data = manual_pdf(b"BT /F1 12 Tf 50 300 Td (The Secret is here) Tj ET", extra=prepare)
    output, report, _ = redact_matches(data, "secret")
    text = whole_file_text(output)
    assert "secret-link" not in text and "field value" not in text and "remember" not in text
    with pikepdf.open(io.BytesIO(output)) as pdf:
        remaining = [str(a.Subtype) for a in pdf.pages[0].Annots]
        assert remaining == ["/Text"]  # only the harmless note
        assert str(pdf.pages[0].Annots[0].Contents) == "harmless note"
        assert len(pdf.Root.AcroForm.Fields) == 0
    assert report["annotations"] == 3


def test_incremental_update_history_is_not_carried_over():
    base = manual_pdf(
        b"BT /F1 12 Tf 50 300 Td (old secret 4711 text) Tj ET "
        b"BT /F1 12 Tf 50 200 Td (visible) Tj ET"
    )
    with pikepdf.open(io.BytesIO(base)) as pdf:
        contents_id = pdf.pages[0].Contents.objgen[0]
        info = pdf.make_indirect(pikepdf.Dictionary(Title=pikepdf.String("old secret 4711 title")))
        pdf.trailer.Info = info
        buffer = io.BytesIO()
        pdf.save(buffer, object_stream_mode=pikepdf.ObjectStreamMode.disable,
                 compress_streams=False)
        base = buffer.getvalue()
    with pikepdf.open(io.BytesIO(base)) as pdf:
        contents_id = pdf.pages[0].Contents.objgen[0]
        info_id = pdf.trailer.Info.objgen[0]
        root_id = pdf.Root.objgen[0]
        size = int(pdf.trailer.Size)
    previous = int(re.search(rb"startxref\s+(\d+)", base).group(1))
    new_content = (
        b"BT /F1 12 Tf 50 200 Td (visible) Tj ET "
        b"BT /F1 12 Tf 50 100 Td (second Ahmet line) Tj ET"
    )
    body = (
        b"\n" + f"{contents_id} 0 obj\n<< /Length {len(new_content)} >>\nstream\n".encode()
        + new_content + b"\nendstream\nendobj\n"
    )
    updated = base + body
    offsets = {contents_id: len(base) + 1}
    info_obj = f"{info_id} 0 obj\n<< /Title (clean title) >>\nendobj\n".encode()
    offsets[info_id] = len(updated)
    updated += info_obj
    xref_at = len(updated)
    xref = b"xref\n"
    for number in sorted(offsets):
        xref += f"{number} 1\n{offsets[number]:010d} 00000 n \n".encode()
    updated += xref + (
        f"trailer\n<< /Size {size} /Root {root_id} 0 R /Info {info_id} 0 R /Prev {previous} >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode()
    assert b"4711" in updated  # the secret is still in the old revision
    assert "second Ahmet line" in plumber_text(updated)  # and the new revision is what is shown
    output, _, _ = redact_matches(updated, "ahmet")
    assert b"4711" not in output and b"old secret" not in output
    assert "4711" not in whole_file_text(output)
    assert output.count(b"%%EOF") == 1 and b"/Prev" not in output


def test_unrelated_text_and_objects_are_left_alone():
    data = rl_pdf(lambda c, n: (c.drawString(50, 350, "secret"), c.drawString(50, 300, "other")),
                  pages=2)
    output, _ = redact_pdf(data, [{"page": 1, "x0": 0, "y0": 0, "x1": 400, "y1": 100}])
    assert "secret" not in plumber_text(output, 0)
    assert plumber_text(output, 1) == plumber_text(data, 1)


# ───────────── Verification ─────────────

def test_verification_failure_returns_an_error_and_no_file(monkeypatch):
    real = redact_service.redact_page

    def lazy(pdf, page, rects, fonts_, **options):
        return real(pdf, page, [], fonts_, **options)  # draws a cover, removes nothing

    monkeypatch.setattr(redact_service, "redact_page", lazy)
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "Name: Ahmet Yilmaz"))
    found = search(data, "ahmet")
    area = {"page": 1, "x0": 0, "y0": 20, "x1": 400, "y1": 60}
    with pytest.raises(PdfToolError, match="doğrulanamadı"):
        redact_pdf(data, [area], terms=terms_of(found))
    held = len(results._items) if hasattr(results, "_items") else None
    response = client.post(
        "/api/redact",
        files={"file": ("a.pdf", data, "application/pdf")},
        data={"boxes": json.dumps([area]), "terms": json.dumps(terms_of(found))},
        headers={"X-Lang": "en"},
    )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")
    assert "content-disposition" not in response.headers
    assert "could not be verified" in response.json()["detail"]
    assert response.content[:4] != b"%PDF"
    if held is not None:
        assert len(results._items) == held


def test_verification_catches_text_under_a_box_even_without_search_terms(monkeypatch):
    real = redact_service.redact_page
    monkeypatch.setattr(
        redact_service, "redact_page",
        lambda pdf, page, rects, fonts_, **options: real(pdf, page, [], fonts_, **options),
    )
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "Ahmet"))
    with pytest.raises(PdfToolError):
        redact_pdf(data, [{"page": 1, "x0": 0, "y0": 20, "x1": 400, "y1": 60}])


def test_page_with_unparsable_content_is_refused(monkeypatch):
    from pavrelio import redact_engine

    def broken(_stream):
        raise pikepdf.PdfError("cannot parse")

    monkeypatch.setattr(redact_engine.pikepdf, "parse_content_stream", broken)
    data = manual_pdf(b"BT /F1 12 Tf 50 300 Td (x) Tj ET")
    with pytest.raises(PdfToolError, match="güvenle işlenemedi"):
        redact_pdf(data, [{"page": 1, "x0": 0, "y0": 0, "x1": 300, "y1": 400}])


def test_fill_colour_and_label():
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "Ahmet Yilmaz secret"))
    found = search(data, "ahmet yilmaz")
    for fill, language, word in (("black", "tr", "KARARTILDI"), ("white", "en", "REDACTED")):
        output, _ = redact_pdf(
            data, boxes_of(found), terms=terms_of(found), fill=fill, label=True, language=language
        )
        with pikepdf.open(io.BytesIO(output)) as pdf:
            content = b"".join(s.read_bytes() for s in pdf.pages[0].Contents)
        assert word.encode() in content
        assert (b"1 g" if fill == "white" else b"0 g") in content
        assert "Ahmet" not in plumber_text(output).replace(word, "")
    with pytest.raises(PdfToolError, match="Geçersiz karartma rengi"):
        redact_pdf(data, boxes_of(found), fill="red")


def test_invalid_boxes():
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "x"))
    for bad in ("not json", "{}", '[{"page": 1}]', '[{"page":1,"x0":5,"y0":5,"x1":5,"y1":9}]',
                '[{"page":1,"x0":"a","y0":5,"x1":9,"y1":9}]',
                '[{"page":1,"x0":1e300,"y0":5,"x1":9,"y1":9}]'):
        with pytest.raises(PdfToolError, match="Geçersiz karartma alanı"):
            redact_pdf(data, bad)
    with pytest.raises(PdfToolError, match="sayfa yok"):
        redact_pdf(data, [{"page": 4, "x0": 0, "y0": 0, "x1": 9, "y1": 9}])
    with pytest.raises(PdfToolError, match="en az bir alan"):
        redact_pdf(data, [])


def test_compact_box_form_is_accepted():
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "Ahmet"))
    output, report = redact_pdf(data, [[1, 40, 30, 200, 60]])
    assert report["text_items"] == 1


# ───────────── Endpoints ─────────────

def test_endpoints_round_trip_with_names_and_header():
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "Mail: ahmet@example.com"))
    registered = client.post(
        "/api/documents", files={"file": ("Rapor.pdf", data, "application/pdf")}
    ).json()
    preview = client.post(
        "/api/redact/preview", data={"document_id": registered["id"], "presets": "email"}
    )
    assert preview.status_code == 200
    match = preview.json()["matches"][0]
    assert match["kind"] == "email" and "•" in match["preview"]
    body = {
        "boxes": json.dumps([{"page": match["page"], **match["boxes"][0]}]),
        "terms": json.dumps([{"page": match["page"], "text": match["text"]}]),
    }
    for header, expected_name, expected_type in (
        ({}, "Rapor-karartildi.pdf", None), ({"X-Lang": "en"}, "Rapor-redacted.pdf", None)
    ):
        response = client.post(
            "/api/redact", files={"file": ("Rapor.pdf", data, "application/pdf")}, data=body,
            headers=header,
        )
        assert response.status_code == 200
        assert expected_name in response.headers["content-disposition"]
        report = json.loads(response.headers["x-pavrelio-redact"])
        assert report["verified"] is True and report["text_items"] == 1
        assert response.headers["x-pavrelio-redact"].isascii()
        assert "ahmet" not in plumber_text(response.content).lower()
        assert expected_type is None
    client.delete(f"/api/documents/{registered['id']}")


def test_preview_by_file_and_missing_document():
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "secret"))
    ok = client.post(
        "/api/redact/preview", files={"file": ("a.pdf", data, "application/pdf")},
        data={"terms": "SECRET", "pages": "1"},
    )
    assert ok.status_code == 200 and len(ok.json()["matches"]) == 1
    gone = client.post("/api/redact/preview", data={"document_id": "nope", "terms": "x"},
                       headers={"X-Lang": "en"})
    assert gone.status_code == 404 and gone.json()["detail"] == "Document preview not found."
    nothing = client.post("/api/redact/preview", data={"terms": "x"}, headers={"X-Lang": "en"})
    assert nothing.status_code == 422
    empty = client.post(
        "/api/redact/preview", files={"file": ("a.pdf", data, "application/pdf")},
        data={"terms": ""}, headers={"X-Lang": "en"},
    )
    assert empty.json()["detail"].startswith("Enter at least one word")


def test_endpoint_error_messages_in_english():
    data = rl_pdf(lambda c, n: c.drawString(50, 350, "x"))
    files = {"file": ("a.pdf", data, "application/pdf")}
    for form, text in (
        ({"boxes": "[]"}, "Select at least one area or match to redact."),
        ({"boxes": "garbage"}, "Invalid redaction area."),
        ({"boxes": '[[1,0,0,5,5]]', "fill": "red"}, "Invalid redaction colour."),
        ({"boxes": '[[9,0,0,5,5]]'}, "There is no page 9. This file has 1 pages."),
    ):
        response = client.post("/api/redact", files=files, data=form, headers={"X-Lang": "en"})
        assert response.status_code == 422 and response.json()["detail"] == text


def test_encrypted_input_asks_to_remove_the_password_first():
    pdf = pikepdf.open(io.BytesIO(rl_pdf(lambda c, n: c.drawString(50, 350, "secret"))))
    buffer = io.BytesIO()
    pdf.save(buffer, encryption=pikepdf.Encryption(user="pw", owner="pw"))
    files = {"file": ("a.pdf", buffer.getvalue(), "application/pdf")}
    response = client.post(
        "/api/redact", files=files, data={"boxes": "[[1,0,0,50,50]]"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Bu PDF parola korumalı. Önce parolayı kaldırın."
    en = client.post(
        "/api/redact/preview", files=files, data={"terms": "x"}, headers={"X-Lang": "en"}
    )
    assert en.json()["detail"] == "This PDF is password protected. Remove the password first."


def test_size_limit_message_names_the_limit(monkeypatch):
    import pavrelio.app as app_module

    monkeypatch.setattr(app_module, "MEMORY_BOUND_LIMIT", 2 * 1024 * 1024)
    big = rl_pdf(lambda c, n: c.drawString(50, 350, "x")) + b"\n%" + b"0" * (3 * 1024 * 1024)
    response = client.post(
        "/api/redact", files={"file": ("a.pdf", big, "application/pdf")},
        data={"boxes": "[[1,0,0,5,5]]"}, headers={"X-Lang": "en"},
    )
    assert response.status_code == 422
    assert "up to 2 MB" in response.json()["detail"]
    tr = client.post(
        "/api/redact/preview", files={"file": ("a.pdf", big, "application/pdf")},
        data={"terms": "x"},
    )
    assert "en fazla 2 MB" in tr.json()["detail"]


def test_image_inside_a_form_is_redacted_in_a_copy_of_the_form():
    pdf = pikepdf.open(io.BytesIO(image_pdf(pages=2)))
    image = pdf.pages[0].Resources.XObject.Im1
    form = pdf.make_stream(
        b"q 100 0 0 100 50 50 cm /Im1 Do Q",
        Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Form, BBox=[0, 0, 300, 400],
        Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im1=image)),
    )
    for page in pdf.pages:
        page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Fm1=form))
        page.Contents = pdf.make_stream(b"/Fm1 Do")
    buffer = io.BytesIO()
    pdf.save(buffer)
    data = buffer.getvalue()
    output, report = redact_pdf(data, [IMAGE_BOX])
    assert report["images"] == 1
    first, second = page_images(output, 0)[0], page_images(output, 1)[0]
    assert first.getpixel((3, 4)) == (0, 0, 0)
    assert second.getpixel((3, 4)) == (60, 80, 100)


def test_no_unredacted_copy_of_an_image_stays_in_the_file():
    data = image_pdf()
    with pikepdf.open(io.BytesIO(data)) as source:
        original = bytes(source.pages[0].Resources.XObject.Im1.read_bytes())
    output, _ = redact_pdf(data, [IMAGE_BOX])
    with pikepdf.open(io.BytesIO(output)) as result:
        for obj in result.objects:
            if isinstance(obj, pikepdf.Stream) and obj.get("/Subtype") == "/Image":
                assert bytes(obj.read_bytes()) != original
    assert original not in output


def test_verification_notices_an_original_that_was_not_removed(monkeypatch):
    from pavrelio.redact_engine import Scope

    monkeypatch.setattr(Scope, "prune", lambda self, used: None)  # leaves the original behind
    with pytest.raises(PdfToolError, match="doğrulanamadı"):
        redact_pdf(image_pdf(), [IMAGE_BOX])


def test_form_without_its_own_resources_uses_the_page_resources():
    pdf = pikepdf.open(io.BytesIO(manual_pdf(b"/Fm1 Do")))
    form = pdf.make_stream(
        b"BT /F1 12 Tf 20 20 Td (Secret one) Tj ET BT /F1 12 Tf 20 60 Td (keep two) Tj ET",
        Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Form, BBox=[0, 0, 300, 400],
    )
    pdf.pages[0].Resources.XObject = pikepdf.Dictionary(Fm1=form)
    buffer = io.BytesIO()
    pdf.save(buffer)
    output, _, _ = redact_matches(buffer.getvalue(), "secret")
    assert "secret" not in plumber_text(output).lower()
    assert "keep two" in plumber_text(output)


def test_wrapped_number_is_found_across_a_line_break():
    def draw(c, n):
        c.drawString(50, 350, "Tel: +90 532 ")
        c.drawString(50, 335, "123 45 67 sonra")

    result = search(rl_pdf(draw), "", presets="phone")
    assert [m["text"] for m in result["matches"]] == ["+90 532 123 45 67"]
    assert len(result["matches"][0]["boxes"]) == 2


@pytest.mark.skipif(office.find_soffice() is None, reason="LibreOffice (soffice) is not installed")
def test_real_world_pdf_from_libreoffice():
    rtf = (
        rb"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}\f0\fs24 "
        rb"Musteri: Ahmet Y\u305?lmaz\par IBAN TR33 0006 1005 1978 6457 8413 26\par "
        rb"Ahmet Y\u305?lmaz, 10000000146 numaral\u305? kimlik\par}"
    )
    (blob,) = office.convert_to_pdf([("a.rtf", Blob.from_bytes(rtf))])
    data = blob.read()
    blob.close()
    output, report, found = redact_matches(data, "ahmet yılmaz")
    assert len(found["matches"]) == 2 and report["verified"]
    assert "Ahmet" not in plumber_text(output) and "Musteri" in plumber_text(output)
    assert_gone(output, "Yılmaz")


def test_ui_markup_and_strings_exist():
    page = client.get("/").text
    assert 'data-tool="redact"' in page and 'id="redact-find"' in page
    script = client.get("/static/app.js").text
    assert "/api/redact" in script and "redact:" in script
    catalogue = client.get("/static/i18n.js").text
    for key in ("tool.redact", "redact.title", "redact.button", "redact.warning"):
        assert catalogue.count(f'"{key}"') == 2  # Turkish and English


def test_safe_failure_message_is_translated():
    from pavrelio.i18n import known_message

    assert known_message(SAFE_FAILURE)
