"""Edit PDF content (roadmap #33): listing objects, adding text / images / shapes, deleting and
replacing text, images and paths; rotated and cropped pages (rendered with PDFium), the signature
guard, verification and the endpoints."""

import io
import json

import pdfplumber
import pikepdf
import pypdf
import pytest
from fastapi.testclient import TestClient
from forms_helpers import finish, render
from PIL import Image, ImageChops
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from pavrelio import edit_objects, edit_service, fonts, spool
from pavrelio.app import app
from pavrelio.errors import PdfToolError

SCALE = 2.0
SIZE = (300, 400)
TURKISH = "Şükrü ğüş İstanbul"


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client


def png(color=(0, 160, 0), size=(20, 20)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def make_doc(pages: int = 1) -> bytes:
    """Helvetica lines, a Turkish line in an embedded subset TrueType font, a red bold line, a
    blue rectangle, a green image; later pages draw the same image (a shared XObject)."""
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=SIZE, invariant=1)
    picture = ImageReader(io.BytesIO(png()))
    for number in range(pages):
        sheet.setFillColorRGB(0, 0, 0)
        sheet.setFont("Helvetica", 14)
        sheet.drawString(30, 360, "Merhaba dunya hello")
        sheet.drawString(30, 335, "Alt satir kalir")
        sheet.setFont(fonts.unicode_font(), 12)
        sheet.drawString(30, 300, TURKISH)
        sheet.setFillColorRGB(1, 0, 0)
        sheet.setFont("Helvetica-Bold", 10)
        sheet.drawString(30, 270, "Red bold line")
        sheet.setStrokeColorRGB(0, 0, 1)
        sheet.rect(30, 150, 100, 50, stroke=1, fill=0)
        sheet.drawImage(picture, 150, 150, 60, 60)
        if number:
            sheet.setFillColorRGB(0, 0, 0)
            sheet.setFont("Helvetica", 10)
            sheet.drawString(30, 100, f"sayfa {number + 1}")
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def listing(data: bytes, page: int = 1) -> dict:
    return edit_objects.list_objects(data, page)


def line(data: bytes, text: str, page: int = 1) -> dict:
    return next(entry for entry in listing(data, page)["texts"] if entry["text"] == text)


def words(data: bytes, page: int = 0) -> list[tuple[str, float, float]]:
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [(w["text"], round(w["x0"], 1), round(w["top"], 1))
                for w in pdf.pages[page].extract_words()]


def text_of(data: bytes, page: int = 0) -> str:
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return pdf.pages[page].extract_text() or ""


def pypdf_text(data: bytes, page: int = 0) -> str:
    return pypdf.PdfReader(io.BytesIO(data)).pages[page].extract_text() or ""


def apply(data, items, images=None, **options):
    return edit_service.apply_edits(data, items, images or [], **options)


def changed_box(before: bytes, after: bytes):
    """Bounding box (pixels) of everything that differs between two renderings."""
    return ImageChops.difference(render(before, SCALE), render(after, SCALE)).getbbox()


def inside(box, rect, tolerance: float = 3.0) -> bool:
    x0, y0, x1, y1 = (v * SCALE for v in rect)
    return (box[0] >= x0 - tolerance and box[1] >= y0 - tolerance
            and box[2] <= x1 + tolerance and box[3] <= y1 + tolerance)


# ───────────── Listing ─────────────

def test_lists_lines_fonts_images_and_paths():
    result = listing(make_doc())
    assert (result["width"], result["height"]) == SIZE
    by_text = {entry["text"]: entry for entry in result["texts"]}
    assert set(by_text) == {"Merhaba dunya hello", "Alt satir kalir", TURKISH, "Red bold line"}
    plain = by_text["Merhaba dunya hello"]
    assert plain["font"] == "Helvetica" and plain["encoding"] == "full"
    assert plain["size"] == 14.0 and plain["color"] == "#000000" and not plain["embedded"]
    x0, y0, x1, y1 = plain["box"]
    assert 29 < x0 < 31 and 25 < y0 < 40 and 100 < x1 < 190 and y1 < 48
    assert plain["baseline"] == [30.0, 40.0]
    turkish = by_text[TURKISH]
    assert turkish["embedded"] and turkish["subset"] and turkish["encoding"] == "subset"
    assert set("şükrğ İstanbul") - {" "} <= set(turkish["charset"]) | {"ş", "ü"}
    assert "Z" not in turkish["charset"]
    red = by_text["Red bold line"]
    assert red["color"] == "#ff0000" and red["bold"] and red["family"] == "sans"
    [image] = result["images"]
    assert image["id"] == "i0" and image["pixels"] == [20, 20]
    assert [round(v) for v in image["box"]] == [150, 190, 210, 250]
    [path] = result["paths"]
    assert [round(v) for v in path["box"]] == [30, 200, 130, 250]


def test_lines_split_at_a_gap_and_follow_the_font():
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=SIZE, invariant=1)
    sheet.setFont("Helvetica", 12)
    sheet.drawString(20, 300, "Ad")
    sheet.drawString(150, 300, "Soyad")
    sheet.drawString(20, 280, "same ")
    sheet.setFont("Helvetica-Bold", 12)
    sheet.drawString(50, 280, "bold")
    sheet.showPage()
    sheet.save()
    texts = [entry["text"] for entry in listing(buffer.getvalue())["texts"]]
    assert texts == ["Ad", "Soyad", "same", "bold"]


def test_rotated_and_cropped_pages_use_displayed_points():
    data = make_doc()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.pages[0].Rotate = 90
        pdf.pages[0].CropBox = pikepdf.Array([10, 20, 290, 380])
        buffer = io.BytesIO()
        pdf.save(buffer)
    rotated = buffer.getvalue()
    result = listing(rotated)
    assert (result["width"], result["height"]) == (360, 280)
    entry = line(rotated, "Merhaba dunya hello")
    # displayed: x grows with user y, y grows with user x (90 degrees clockwise)
    x0, y0, x1, y1 = entry["box"]
    assert 330 < x0 < 345 and 18 < y0 < 22 and y1 > 120
    assert round(entry["angle"]) == -90
    # deleting through the rotated listing removes exactly this line and nothing else
    out, report = apply(
        rotated, [{"type": "delete", "page": 1, "target": "text", "id": entry["id"]}])
    assert report["deleted"] == 1
    assert "Merhaba" not in text_of(out) and "kalir" in text_of(out)
    assert "Merhaba" not in pypdf_text(out)


# ───────────── Adding ─────────────

def test_add_text_turkish_is_extractable_and_placed():
    data = make_doc()
    rect = [40, 150, 260, 190]
    out, report = apply(data, [{
        "type": "add_text", "page": 1, "rect": rect, "size": 14,
        "text": "Yeni: ığüşöç İĞÜŞÖÇ", "color": "#336699"}])
    assert report["added"] == 1 and report["verified"]
    assert "Yeni: ığüşöç İĞÜŞÖÇ" in text_of(out) and "ığüşöç" in pypdf_text(out)
    box = changed_box(data, out)
    assert box is not None and inside(box, rect, 6)  # capital accents may rise above the box
    [added] = [w for w in words(out) if w[0] == "Yeni:"]
    assert 39 <= added[1] <= 42 and 146 <= added[2] <= 165


def test_add_text_winansi_uses_a_standard_font_and_wraps():
    out, report = apply(make_doc(), [{
        "type": "add_text", "page": 1, "rect": [30, 260, 130, 380], "size": 12, "font": "serif",
        "bold": True, "text": "Plain latin text that has to wrap over lines"}])
    [result] = report["results"]
    assert result["font"] == "Times-Bold" and not result["embedded"]
    assert text_of(out).count("\n") >= 5
    assert "wrap" in text_of(out).replace("\n", " ")


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_add_text_is_upright_on_rotated_pages(rotate):
    data = finish(make_doc(), rotate)
    rect = [40, 150, 200, 190]
    out, _ = apply(data, [{"type": "add_text", "page": 1, "rect": rect, "text": "Yenimetin"}])
    box = changed_box(data, out)
    assert box is not None and inside(box, rect, 4)
    assert box[2] - box[0] > 2 * (box[3] - box[1])  # drawn upright: wide, not tall
    assert "Yenimetin" in pypdf_text(out)


def test_add_image_with_transparency_and_aspect():
    picture = Image.new("RGBA", (40, 20), (255, 0, 0, 255))
    for x in range(20, 40):
        for y in range(20):
            picture.putpixel((x, y), (255, 0, 0, 0))
    buffer = io.BytesIO()
    picture.save(buffer, "PNG")
    data = make_doc()
    out, report = apply(data, [{
        "type": "add_image", "page": 1, "rect": [100, 20, 200, 100], "image": 0,
        "keep_aspect": True}], [buffer.getvalue()])
    assert report["added"] == 1
    with pikepdf.open(io.BytesIO(out)) as pdf:
        images = [x for x in pdf.pages[0].Resources.XObject.values()
                  if x.get("/Subtype") == "/Image" and "/SMask" in x]
        assert len(images) == 1
    image = render(out, SCALE)
    # keep aspect: 100 x 50 pt picture centred in the box (displayed y 20..100 -> 35..85)
    left = image.getpixel((int(125 * SCALE), int(60 * SCALE)))
    right = image.getpixel((int(175 * SCALE), int(60 * SCALE)))
    above = image.getpixel((int(125 * SCALE), int(25 * SCALE)))
    assert left[0] > 200 and left[1] < 60  # opaque half is red
    assert right == (255, 255, 255)  # transparent half shows the page
    assert above == (255, 255, 255)  # outside the fitted picture
    stretched, _ = apply(data, [{
        "type": "add_image", "page": 1, "rect": [100, 20, 200, 100], "image": 0,
        "keep_aspect": False}], [buffer.getvalue()])
    assert render(stretched, SCALE).getpixel((int(125 * SCALE), int(25 * SCALE)))[0] > 200


def test_add_jpeg_is_embedded_without_recompression():
    buffer = io.BytesIO()
    Image.new("RGB", (30, 30), (10, 20, 200)).save(buffer, "JPEG")
    out, _ = apply(make_doc(), [{"type": "add_image", "page": 1, "rect": [100, 20, 160, 80],
                                 "image": 0}], [buffer.getvalue()])
    with pikepdf.open(io.BytesIO(out)) as pdf:
        jpeg = [x for x in pdf.pages[0].Resources.XObject.values()
                if x.get("/Filter") == "/DCTDecode"]
        assert len(jpeg) == 1
    assert render(out, SCALE).getpixel((int(130 * SCALE), int(50 * SCALE)))[2] > 150
    with pytest.raises(PdfToolError, match="okunamadı"):
        apply(make_doc(), [{"type": "add_image", "page": 1, "rect": [1, 1, 50, 50], "image": 0}],
              [b"not an image"])


def test_add_shapes_are_vector_with_opacity():
    data = make_doc()
    items = [
        {"type": "add_shape", "page": 1, "shape": "rect", "rect": [20, 20, 120, 60],
         "stroke": "#ff0000", "fill": "#00ff00", "width": 3},
        {"type": "add_shape", "page": 1, "shape": "ellipse", "rect": [150, 20, 250, 80],
         "fill": "#0000ff", "opacity": 0.5},
        {"type": "add_shape", "page": 1, "shape": "line", "points": [[20, 90], [280, 90]],
         "stroke": "#000000", "width": 4, "dash": "dashed"},
    ]
    out, report = apply(data, items)
    assert report["added"] == 3
    image = render(out, SCALE)
    assert image.getpixel((int(70 * SCALE), int(40 * SCALE))) == (0, 255, 0)
    blue = image.getpixel((int(200 * SCALE), int(50 * SCALE)))
    assert blue[2] == 255 and 100 < blue[0] < 160  # half transparent over white
    with pikepdf.open(io.BytesIO(out)) as pdf:
        assert "/ExtGState" in pdf.pages[0].Resources
    for bad in ({"shape": "rect", "rect": [1, 1, 20, 20]}, {"shape": "star", "stroke": "#000000"}):
        with pytest.raises(PdfToolError):
            apply(data, [{"type": "add_shape", "page": 1, **bad}])


def test_additions_keep_existing_content_and_balance_unbalanced_streams():
    with pikepdf.open(io.BytesIO(make_doc())) as pdf:
        # a top level cm and a q that is never closed: new content must not inherit them
        original = pdf.pages[0].Contents.read_bytes()
        pdf.pages[0].Contents = pdf.make_stream(b"q 0.5 0 0 0.5 0 0 cm\n" + original)
        buffer = io.BytesIO()
        pdf.save(buffer)
    out, _ = apply(buffer.getvalue(), [{
        "type": "add_shape", "page": 1, "shape": "rect", "rect": [20, 20, 120, 60],
        "fill": "#00ff00"}])
    assert render(out, SCALE).getpixel((int(70 * SCALE), int(40 * SCALE))) == (0, 255, 0)


# ───────────── Deleting ─────────────

def test_delete_text_line_removes_glyphs_and_keeps_neighbours():
    data = make_doc()
    target = line(data, "Merhaba dunya hello")
    out, report = apply(data, [{"type": "delete", "page": 1, "target": "text",
                                "id": target["id"], "expect": target["text"]}])
    assert report["deleted"] == 1 and report["verified"]
    assert "Merhaba" not in text_of(out) and "dunya" not in pypdf_text(out)
    before = {w[0]: w for w in words(data)}
    after = {w[0]: w for w in words(out)}
    for kept in ("Alt", "satir", "kalir", "Red", "bold", "line"):
        assert before[kept] == after[kept]
    assert "Şükrü" in text_of(out)
    # no cover is drawn: the content stream holds no filled rectangle
    with pikepdf.open(io.BytesIO(out)) as pdf:
        stream = pdf.pages[0].Contents.read_bytes() if not isinstance(
            pdf.pages[0].Contents, pikepdf.Array) else b"".join(
            s.read_bytes() for s in pdf.pages[0].Contents)
        assert b" re f" not in stream and b" re\nf" not in stream
    box = changed_box(data, out)
    assert box is not None and inside(box, target["box"], 4)


def test_delete_subset_font_line():
    data = make_doc()
    target = line(data, TURKISH)
    out, _ = apply(data, [{"type": "delete", "page": 1, "target": "text", "id": target["id"]}])
    assert "Şükrü" not in text_of(out) and "stanbul" not in pypdf_text(out)
    assert "Merhaba" in text_of(out)


def test_delete_image_keeps_a_shared_xobject_on_another_page():
    data = make_doc(pages=2)
    with pikepdf.open(io.BytesIO(data)) as pdf:
        names = [next(k for k, v in pdf.pages[p].Resources.XObject.items()) for p in (0, 1)]
        shared = [pdf.pages[p].Resources.XObject[names[p]].objgen for p in (0, 1)]
        assert shared[0] == shared[1]
    [image] = listing(data, 1)["images"]
    out, report = apply(data, [{"type": "delete", "page": 1, "target": "image",
                                "id": image["id"]}])
    assert report["deleted"] == 1
    assert listing(out, 1)["images"] == [] and len(listing(out, 2)["images"]) == 1
    first, second = render(out, SCALE), None
    pdf = pikepdf.open(io.BytesIO(out))
    assert first.getpixel((int(180 * SCALE), int(220 * SCALE))) == (255, 255, 255)
    from forms_helpers import pdfium
    document = pdfium.PdfDocument(out)
    second = document[1].render(scale=SCALE).to_pil().convert("RGB")
    document.close()
    pdf.close()
    green = second.getpixel((int(180 * SCALE), int(220 * SCALE)))
    assert green[1] > 120 and green[0] < 60


def test_delete_path_group_and_clip_survives():
    data = make_doc()
    [path] = listing(data)["paths"]
    out, report = apply(data, [{"type": "delete", "page": 1, "target": "path", "id": path["id"]}])
    assert report["deleted"] == 1 and listing(out)["paths"] == []
    assert render(out, SCALE).getpixel((int(30 * SCALE), int(175 * SCALE))) == (255, 255, 255)
    assert "Merhaba" in text_of(out) and len(listing(out)["images"]) == 1


def test_delete_inside_a_form_xobject_copies_it():
    with pikepdf.open(io.BytesIO(make_doc())) as pdf:
        page = pdf.pages[0]
        original = page.Contents.read_bytes()
        form = pdf.make_stream(original)
        form.Type, form.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        form.BBox = pikepdf.Array([0, 0, 300, 400])
        form.Resources = page.Resources
        page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Fm1=form))
        page.Contents = pdf.make_stream(b"/Fm1 Do")
        pdf.pages.append(pdf.pages[0])  # a second page draws the same form
        buffer = io.BytesIO()
        pdf.save(buffer)
    data = buffer.getvalue()
    target = line(data, "Merhaba dunya hello")
    out, _ = apply(data, [{"type": "delete", "page": 1, "target": "text", "id": target["id"]}])
    assert "Merhaba" not in text_of(out, 0) and "Merhaba" in text_of(out, 1)


# ───────────── Replacing ─────────────

def test_replace_in_place_with_helvetica_keeps_position():
    data = make_doc()
    target = line(data, "Merhaba dunya hello")
    out, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                "text": "Selam hello", "expect": target["text"]}])
    [result] = report["results"]
    assert result["method"] == "in_place" and not result["overflow"]
    assert report["in_place"] == 1 and report["new_font"] == 0
    assert "Selam hello" in text_of(out) and "Merhaba" not in text_of(out)
    assert "Merhaba" not in pypdf_text(out) and "dunya" not in pypdf_text(out)
    before, after = words(data), words(out)
    assert next(w for w in before if w[0] == "Merhaba")[1:] == next(
        w for w in after if w[0] == "Selam")[1:]
    for kept in ("Alt", "kalir", "Red"):
        assert next(w for w in before if w[0] == kept) == next(w for w in after if w[0] == kept)
    with pdfplumber.open(io.BytesIO(out)) as pdf:  # same font and size
        chars = [c for c in pdf.pages[0].chars if c["text"] == "S"]
        assert chars[0]["fontname"].endswith("Helvetica") and round(chars[0]["size"]) == 14
    box = changed_box(data, out)
    assert box is not None and inside(box, target["box"], 4)


def test_replace_in_subset_font_with_available_characters_is_in_place():
    data = make_doc()
    target = line(data, TURKISH)
    out, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                "text": "ğüş Şükrü"}])
    assert report["results"][0]["method"] == "in_place"
    assert "ğüş Şükrü" in text_of(out) and "İstanbul" not in text_of(out)
    with pikepdf.open(io.BytesIO(out)) as pdf:  # no new font was needed
        fonts_used = {str(f.get("/BaseFont")) for f in pdf.pages[0].Resources.Font.values()}
    assert len([name for name in fonts_used if "+" in name]) == 1


def test_replace_with_missing_glyphs_falls_back_and_says_so():
    data = make_doc()
    target = line(data, TURKISH)
    out, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                "text": "WXYZ Qüvvet"}])
    [result] = report["results"]
    assert result["method"] == "replaced_with_new_font"
    assert report["new_font"] == 1 and report["in_place"] == 0
    assert "WXYZ Qüvvet" in text_of(out) and "Şükrü" not in text_of(out)
    assert "Şükrü" not in pypdf_text(out)
    [moved] = [w for w in words(out) if w[0] == "WXYZ"]
    old = next(w for w in words(data) if w[0] == "Şükrü")
    assert abs(moved[1] - old[1]) < 1.5 and abs(moved[2] - old[2]) < 3


def test_replace_helvetica_with_turkish_letters_uses_a_unicode_face_in_the_same_style():
    data = make_doc()
    target = line(data, "Red bold line")
    out, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                "text": "Kırmızı ğ"}])
    assert report["results"][0]["method"] == "replaced_with_new_font"
    assert "Kırmızı ğ" in text_of(out) and "Red bold" not in text_of(out)
    pixel_color = None
    image = render(out, SCALE)
    box = target["box"]
    for x in range(int(box[0] * SCALE), int(box[2] * SCALE)):
        for y in range(int(box[1] * SCALE), int(box[3] * SCALE)):
            value = image.getpixel((x, y))
            if value[0] > 200 and value[1] < 80 and value[2] < 80:
                pixel_color = value
                break
    assert pixel_color is not None  # the colour of the line is kept


def test_replace_reports_overflow():
    data = make_doc()
    target = line(data, "Alt satir kalir")
    out, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                "text": "Alt satir kalir ve cok daha uzun bir metin oldu artik"}])
    [result] = report["results"]
    assert result["overflow"] and result["extra_points"] > 50
    assert report["overflow"] == 1
    assert "cok daha uzun" in text_of(out)
    short, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                  "text": "Alt"}])
    assert not report["results"][0]["overflow"]
    huge, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                 "text": "x" * 200}])
    assert report["results"][0]["off_page"]


def test_replace_with_empty_text_deletes_and_stale_ids_are_refused():
    data = make_doc()
    target = line(data, "Alt satir kalir")
    out, report = apply(data, [{"type": "replace_text", "page": 1, "id": target["id"],
                                "text": "  "}])
    assert report["results"][0]["method"] == "deleted" and "Alt satir" not in text_of(out)
    with pytest.raises(PdfToolError, match="bulunamadı"):
        apply(data, [{"type": "replace_text", "page": 1, "id": "t999-1000", "text": "x"}])
    with pytest.raises(PdfToolError, match="bulunamadı"):
        apply(data, [{"type": "replace_text", "page": 1, "id": target["id"], "text": "x",
                      "expect": "başka bir metin"}])
    with pytest.raises(PdfToolError, match="bulunamadı"):
        apply(data, [{"type": "delete", "page": 1, "target": "image", "id": "i9"}])
    with pytest.raises(PdfToolError):  # the same line twice
        apply(data, [{"type": "delete", "page": 1, "target": "text", "id": target["id"]},
                     {"type": "replace_text", "page": 1, "id": target["id"], "text": "x"}])


def test_everything_together_on_two_pages():
    data = make_doc(pages=2)
    first = line(data, "Merhaba dunya hello")
    second = line(data, "sayfa 2", 2)
    out, report = apply(data, [
        {"type": "replace_text", "page": 1, "id": first["id"], "text": "Bir"},
        {"type": "delete", "page": 2, "target": "text", "id": second["id"]},
        {"type": "add_text", "page": 2, "rect": [30, 150, 200, 180], "text": "Ek metin"},
    ])
    assert report["pages"] == 2 and report["items"] == 3
    assert [r["method"] for r in report["results"]] == ["in_place", "deleted", "added"]
    assert "Bir" in text_of(out, 0) and "sayfa 2" not in text_of(out, 1)
    assert "Ek metin" in text_of(out, 1)
    assert len(pypdf.PdfReader(io.BytesIO(out)).pages) == 2


# ───────────── Safety ─────────────

def signed_doc() -> bytes:
    with pikepdf.open(io.BytesIO(make_doc())) as pdf:
        widget = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Sig,
            T=pikepdf.String("imza"), Rect=pikepdf.Array([240, 20, 290, 40]), F=4,
            V=pikepdf.Dictionary(Type=pikepdf.Name.Sig, Filter=pikepdf.Name.Adobe_PPKLite,
                                 SubFilter=pikepdf.Name("/adbe.pkcs7.detached"),
                                 Contents=pikepdf.String(b"\x00" * 8),
                                 ByteRange=pikepdf.Array([0, 0, 0, 0])),
            P=pdf.pages[0].obj))
        pdf.pages[0].obj.Annots = pikepdf.Array([widget])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([widget]), SigFlags=3)
        buffer = io.BytesIO()
        pdf.save(buffer)
        return buffer.getvalue()


def test_signature_guard_and_consent():
    signed = signed_doc()
    items = [{"type": "add_shape", "page": 1, "shape": "rect", "rect": [1, 1, 40, 40],
              "fill": "#ff0000"}]
    with pytest.raises(PdfToolError, match="dijital imza"):
        apply(signed, items)
    out, report = apply(signed, items, allow_breaking_signatures=True)
    assert report["signatures"] == 1 and out


def test_encrypted_input_is_refused():
    buffer = io.BytesIO()
    with pikepdf.open(io.BytesIO(make_doc())) as pdf:
        pdf.save(buffer, encryption=pikepdf.Encryption(user="a", owner="b"))
    with pytest.raises(PdfToolError, match="parola"):
        apply(buffer.getvalue(), [{"type": "add_text", "page": 1, "rect": [1, 1, 80, 30],
                                   "text": "x"}])


def test_invalid_items_and_limits():
    data = make_doc()
    for items in ([], [{"type": "zzz", "page": 1}], [{"type": "add_text", "page": 9,
                  "rect": [1, 1, 50, 50], "text": "x"}],
                  [{"type": "add_text", "page": 1, "rect": [1, 1, 50], "text": "x"}],
                  [{"type": "add_text", "page": 1, "rect": [1, 1, 50, 50], "text": "x",
                    "size": 9999}],
                  [{"type": "add_text", "page": 1, "rect": [1, 1, 50, 50], "text": "x",
                    "font": "comic"}],
                  [{"type": "add_text", "page": 1, "rect": [1, 1, 50, 50], "text": "   "}],
                  ["nope"]):
        with pytest.raises(PdfToolError):
            apply(data, items)
    with pytest.raises(PdfToolError):
        edit_objects.list_objects(data, 7)


def test_invisible_ocr_text_is_not_listed():
    with pikepdf.open(io.BytesIO(make_doc())) as pdf:
        stream = pdf.pages[0].Contents.read_bytes()
        pdf.pages[0].Contents = pdf.make_stream(
            stream + b"\nBT /F1 12 Tf 3 Tr 30 50 Td (hidden ocr) Tj ET")
        buffer = io.BytesIO()
        pdf.save(buffer)
    assert "hidden ocr" not in [e["text"] for e in listing(buffer.getvalue())["texts"]]


# ───────────── API ─────────────

def pdf_file(data=None, name="rapor.pdf"):
    return {"file": (name, data or make_doc(), "application/pdf")}


def test_endpoints_translate_and_name_the_result(client):
    data = make_doc()
    objects = client.post("/api/edit/objects", files=pdf_file(data), data={"page": "1"})
    assert objects.status_code == 200 and objects.headers["cache-control"] == "no-store"
    texts = objects.json()["texts"]
    target = next(t for t in texts if t["text"] == "Merhaba dunya hello")
    items = [
        {"type": "replace_text", "page": 1, "id": target["id"], "text": "Selam"},
        {"type": "add_image", "page": 1, "rect": [100, 300, 160, 360], "image": 0},
    ]
    response = client.post(
        "/api/edit/apply", files=[("file", ("rapor.pdf", data, "application/pdf")),
                                  ("images", ("a.png", png(), "image/png"))],
        data={"items": json.dumps(items)})
    assert response.status_code == 200
    assert "rapor-duzenlendi.pdf" in response.headers["content-disposition"]
    report = json.loads(response.headers["x-pavrelio-edit"])
    assert report["in_place"] == 1 and report["added"] == 1 and report["verified"]
    assert "Selam" in text_of(response.content)
    english = client.post("/api/edit/apply", files=pdf_file(data),
                          data={"items": json.dumps(items[:1])}, headers={"X-Lang": "en"})
    assert "rapor-edited.pdf" in english.headers["content-disposition"]
    nothing = client.post("/api/edit/apply", files=pdf_file(data), data={"items": "[]"},
                          headers={"X-Lang": "en"})
    assert nothing.status_code == 422 and nothing.json()["detail"] == "There is nothing to save."
    stale = client.post("/api/edit/apply", files=pdf_file(data), headers={"X-Lang": "en"},
                        data={"items": json.dumps([{"type": "delete", "page": 1,
                                                    "target": "text", "id": "t5-6"}])})
    assert stale.json()["detail"] == (
        "The text line to edit was not found; the page may have changed.")
    bad_image = client.post(
        "/api/edit/apply", files=[("file", ("rapor.pdf", data, "application/pdf")),
                                  ("images", ("a.png", b"zzz", "image/png"))],
        data={"items": json.dumps(items[1:])}, headers={"X-Lang": "en"})
    assert bad_image.json()["detail"] == "The added image could not be read. Use PNG or JPEG."
    signed = client.post("/api/edit/apply", files=pdf_file(signed_doc()),
                         data={"items": json.dumps(items[:1])})
    assert signed.status_code == 422
    allowed = client.post("/api/edit/apply", files=pdf_file(signed_doc()),
                          data={"items": json.dumps(items[:1]),
                                "allow_breaking_signatures": "true"})
    assert allowed.status_code == 200


def test_registered_document_and_csrf(client):
    document = client.post("/api/documents", files=pdf_file()).json()["id"]
    by_id = client.post("/api/edit/objects", data={"document_id": document, "page": "1"})
    assert by_id.status_code == 200 and len(by_id.json()["texts"]) == 4
    assert client.post("/api/edit/objects", data={"document_id": document, "page": "9"}
                       ).status_code == 422
    items = json.dumps([{"type": "add_text", "page": 1, "rect": [30, 30, 150, 60], "text": "Hi"}])
    ok = client.post("/api/edit/apply", data={"document_id": document, "items": items})
    assert ok.status_code == 200
    refused = client.post(
        "/api/edit/apply", files=pdf_file(), data={"items": items},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert refused.status_code == 403
    client.delete(f"/api/documents/{document}")


def test_requests_leave_no_temp_files(client):
    items = json.dumps([{"type": "add_text", "page": 1, "rect": [30, 150, 150, 180],
                         "text": "Hi"}])
    post = client.post
    assert post("/api/edit/apply", files=pdf_file(), data={"items": items}).status_code == 200
    assert post("/api/edit/apply", files=pdf_file(), data={"items": "[]"}).status_code == 422
    bad = json.dumps([{"type": "delete", "page": 1, "target": "text", "id": "t1-2"}])
    assert client.post("/api/edit/apply", files=pdf_file(), data={"items": bad}).status_code == 422
    assert client.post("/api/edit/objects", files=pdf_file(), data={"page": "1"}).status_code == 200
    assert spool.spool_files() == []
