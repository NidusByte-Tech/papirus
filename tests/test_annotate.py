"""Annotations and markup (roadmap #34): every type with real appearance streams, rotated and
cropped pages (rendered with PDFium), list / edit / delete, flatten, signature guard, endpoints."""

import io
import json

import pikepdf
import pypdf
import pytest
from fastapi.testclient import TestClient
from forms_helpers import finish, make_form, render
from signing_helpers import make_pdf

from pavrelio import annotate_service as annotate
from pavrelio import fonts, spool
from pavrelio.app import app
from pavrelio.errors import PdfToolError

PAGE = (300, 400)


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client


OPEN: list = []  # keeps the pikepdf documents alive while a test inspects their objects


def opened(data: bytes) -> pikepdf.Pdf:
    pdf = pikepdf.open(io.BytesIO(data))
    OPEN.append(pdf)
    return pdf


def annots(data: bytes, page: int = 0) -> list:
    return list(opened(data).pages[page].obj.get("/Annots", []))


def subtypes(data: bytes) -> list[str]:
    return [str(a.Subtype) for a in annots(data)]


ALL_ITEMS = [
    {"type": "highlight", "page": 1, "quads": [[20, 28, 75, 43], [20, 50, 80, 64]]},
    {"type": "underline", "page": 1, "quads": [[20, 100, 100, 112]], "color": "#00aa00"},
    {"type": "strikeout", "page": 1, "quads": [[20, 130, 100, 142]]},
    {"type": "note", "page": 1, "x": 200, "y": 200, "contents": "Not: Şükrü", "author": "Ayşe"},
    {"type": "freetext", "page": 1, "rect": [30, 200, 180, 260], "text": "Merhaba dünya"},
    {"type": "ink", "page": 1, "strokes": [[[10, 300], [50, 320], [90, 300]]], "width": 3},
    {"type": "rect", "page": 1, "rect": [150, 50, 250, 90], "fill": "#ffff00", "opacity": 0.5},
    {"type": "ellipse", "page": 1, "rect": [150, 100, 250, 140]},
    {"type": "line", "page": 1, "points": [10, 10, 100, 40]},
    {"type": "arrow", "page": 1, "points": [10, 350, 200, 380]},
    {"type": "stamp", "page": 1, "rect": [100, 330, 250, 370], "text": "ONAYLANDI"},
]


def test_every_type_is_a_real_annotation_with_appearance():
    result, report = annotate.annotate_pdf(make_pdf(), ALL_ITEMS, author="Test")
    assert report["added"] == len(ALL_ITEMS)
    found = annots(result)
    kinds = [str(a.Subtype) for a in found]
    assert kinds == [
        "/Highlight", "/Underline", "/StrikeOut", "/Text", "/Popup", "/FreeText", "/Ink",
        "/Square", "/Circle", "/Line", "/Line", "/Stamp",
    ]
    for annot in found:
        x0, y0, x1, y1 = (float(v) for v in annot.Rect)
        assert 0 <= x0 < x1 <= PAGE[0] and 0 <= y0 < y1 <= PAGE[1], annot.Subtype
        if str(annot.Subtype) == "/Popup":
            continue
        assert int(annot.F) == 4  # print
        assert "/M" in annot and "/NM" in annot
        form = annot.AP.N
        assert str(form.Subtype) == "/Form" and "/BBox" in form
        assert str(annot.T) == ("Ayşe" if str(annot.Subtype) == "/Text" else "Test")
    reader = pypdf.PdfReader(io.BytesIO(result))
    assert len(reader.pages[0]["/Annots"]) == len(found)


def test_text_markup_quadpoints_are_ordered_top_left_first():
    result, _ = annotate.annotate_pdf(make_pdf(), [ALL_ITEMS[0]])
    highlight = annots(result)[0]
    # displayed rect [20, 28, 75, 43] on a 400 pt tall page -> user y 357..372
    first = [float(v) for v in highlight.QuadPoints[:8]]
    assert first == [20, 372, 75, 372, 20, 357, 75, 357]  # TL TR BL BR
    assert len(highlight.QuadPoints) == 16  # two lines
    assert [float(v) for v in highlight.Rect] == [20, 336, 80, 372]
    assert [round(float(v), 2) for v in highlight.C] == [1.0, 0.92, 0.23]
    assert float(highlight.CA) == 0.5


def test_note_has_popup_and_arrow_has_line_endings():
    result, _ = annotate.annotate_pdf(make_pdf(), [ALL_ITEMS[3], ALL_ITEMS[9], ALL_ITEMS[5]])
    note, popup, arrow, ink = annots(result)
    assert str(note.Name) == "/Comment" and popup.Parent.objgen == note.objgen
    assert note.Popup.objgen == popup.objgen and not bool(popup.Open)
    assert [str(v) for v in arrow.LE] == ["/None", "/ClosedArrow"]
    assert [float(v) for v in arrow.L] == [10, 50, 200, 20]
    assert len(ink.InkList) == 1 and len(ink.InkList[0]) == 6


def test_freetext_has_da_and_default_font_resource():
    result, _ = annotate.annotate_pdf(
        make_pdf(), [{**ALL_ITEMS[4], "font_size": 16, "color": "#0000ff"}])
    text = annots(result)[0]
    assert "/Helv 16 Tf" in str(text.DA) and "0.0000 0.0000 1.0000 rg" in str(text.DA)
    helv = opened(result).Root.AcroForm.DR.Font.Helv
    assert str(helv.BaseFont) == "/Helvetica"


def red_at(image, x, y, scale=2) -> bool:
    r, g, b = image.getpixel((int(x * scale), int(y * scale)))
    return r > 200 and g < 80 and b < 80


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
@pytest.mark.parametrize("crop", [False, True])
def test_placement_on_rotated_and_cropped_pages(rotate, crop):
    data = make_pdf(rotate=rotate)
    if crop:
        with pikepdf.open(io.BytesIO(data)) as pdf:
            pdf.pages[0].CropBox = [20, 30, 280, 380]
            out = io.BytesIO()
            pdf.save(out)
            data = out.getvalue()
    # a displayed rectangle with a corner marker offset, so a wrong mapping shows
    width, height = (260, 350) if crop else PAGE
    if rotate in (90, 270):
        width, height = height, width
    rect = [width * 0.1, height * 0.2, width * 0.4, height * 0.3]
    item = {"type": "rect", "page": 1, "rect": rect, "fill": "#ff0000", "stroke": "none"}
    result, _ = annotate.annotate_pdf(data, [item])
    image = render(result, scale=2)
    assert image.size == (round(width * 2), round(height * 2))
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    assert red_at(image, cx, cy)
    assert red_at(image, rect[0] + 3, rect[1] + 3) and red_at(image, rect[2] - 3, rect[3] - 3)
    assert not red_at(image, rect[2] + 8, cy) and not red_at(image, cx, rect[3] + 8)
    assert not red_at(image, rect[0] - 8, cy) and not red_at(image, cx, rect[1] - 8)
    # the listing reports the same displayed rectangle
    listed = annotate.list_annotations(result)["annotations"][0]
    assert listed["rect"] == pytest.approx(rect, abs=0.01)
    assert listed["type"] == "Square"


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_freetext_stays_upright_on_rotated_pages(rotate):
    data = make_pdf(rotate=rotate, text="")
    width, height = (400, 300) if rotate in (90, 270) else PAGE
    rect = [20, 20, 200, 60]
    item = {"type": "freetext", "page": 1, "rect": rect, "text": "HHHH", "font_size": 24}
    result, _ = annotate.annotate_pdf(data, [item])
    image = render(result, scale=2).convert("L")
    assert image.size == (width * 2, height * 2)
    crop = image.crop((rect[0] * 2, rect[1] * 2, rect[2] * 2, rect[3] * 2))
    dark = [(x, y) for y in range(crop.height) for x in range(crop.width)
            if crop.getpixel((x, y)) < 110]
    assert dark
    xs, ys = [p[0] for p in dark], [p[1] for p in dark]
    # upright text is wider than tall; text drawn sideways would be taller than wide
    assert max(xs) - min(xs) > 1.5 * (max(ys) - min(ys))


def test_turkish_freetext_renders_and_embeds_a_unicode_font():
    text = "Şükrü İğne ığ"
    result, _ = annotate.annotate_pdf(
        make_pdf(text=""), [{"type": "freetext", "page": 1, "rect": [20, 20, 260, 70],
                             "text": text, "font_size": 20}])
    annot = annots(result)[0]
    assert str(annot.Contents) == text
    image = render(result, scale=2).convert("L")
    crop = image.crop((40, 40, 520, 140))
    assert sum(1 for v in crop.getdata() if v < 110) > 150
    if fonts.unicode_font() != fonts.FALLBACK_FONT:
        resources = annot.AP.N.Resources
        embedded = [f for f in resources.Font.values() if "/FontDescriptor" in f
                    or "/DescendantFonts" in f or "/FirstChar" in f]
        assert embedded
    read = pypdf.PdfReader(io.BytesIO(result)).pages[0]["/Annots"][0].get_object()
    assert read["/Contents"] == text


def test_highlight_covers_the_text_it_was_made_from():
    data = make_pdf(text="Merhaba dunya")
    words = annotate.page_words(data, 1)["words"]
    assert [w["text"] for w in words][:2] == ["Merhaba", "dunya"]
    before = render(data, scale=2).convert("RGB")
    result, _ = annotate.annotate_pdf(
        data, [{"type": "highlight", "page": 1, "quads": [words[0]["box"]], "opacity": 1}])
    after = render(result, scale=2).convert("RGB")
    x0, y0, x1, y1 = (int(v * 2) for v in words[0]["box"])
    yellow = sum(1 for p in after.crop((x0, y0, x1, y1)).getdata() if p[0] > 200 and p[2] < 120)
    dark_before = sum(1 for p in before.crop((x0, y0, x1, y1)).getdata() if max(p) < 110)
    dark_after = sum(1 for p in after.crop((x0, y0, x1, y1)).getdata() if max(p) < 110)
    assert yellow > 200 and dark_before > 50
    assert dark_after >= dark_before * 0.8  # multiply blend keeps the text visible


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_word_boxes_are_displayed_points(rotate):
    data = make_pdf(rotate=rotate, text="Hello")
    page = annotate.page_words(data, 1)
    width, height = (400, 300) if rotate in (90, 270) else PAGE
    assert (page["width"], page["height"]) == (width, height)
    box = page["words"][0]["box"]
    assert 0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height
    image = render(data, scale=2).convert("L")
    crop = image.crop(tuple(int(v * 2) for v in box))
    assert sum(1 for v in crop.getdata() if v < 110) > 20  # the box really sits on the text
    with pytest.raises(PdfToolError):
        annotate.page_words(data, 9)


def test_list_edit_and_delete_existing_annotations():
    data, _ = annotate.annotate_pdf(make_pdf(2), [
        ALL_ITEMS[3], ALL_ITEMS[4], {**ALL_ITEMS[6], "page": 2}], author="Ali")
    listing = annotate.list_annotations(data)
    assert listing["pages"] == 2 and listing["signatures"] == 0
    kinds = {a["type"]: a for a in listing["annotations"]}
    assert set(kinds) == {"Text", "FreeText", "Square"}  # the popup is not listed
    note = kinds["Text"]
    assert (note["page"], note["author"], note["contents"]) == (1, "Ayşe", "Not: Şükrü")
    assert note["date"].startswith("20") and note["rect"] == [200, 200, 220, 220]
    # edit the note and the text box, delete the square
    before = opened(data).pages[0].Annots
    old_ap = [bytes(a.AP.N.read_bytes()) for a in before if str(a.Subtype) == "/FreeText"][0]
    edited, report = annotate.annotate_pdf(
        data, None, [kinds["Square"]["id"]],
        {note["id"]: {"contents": "Yeni not"}, kinds["FreeText"]["id"]: {"contents": "Başka"}})
    assert report == {"added": 0, "deleted": 1, "edited": 2, "flattened": 0, "signatures": 0}
    again = {a["type"]: a for a in annotate.list_annotations(edited)["annotations"]}
    assert set(again) == {"Text", "FreeText"}
    assert again["Text"]["contents"] == "Yeni not" and again["FreeText"]["contents"] == "Başka"
    new_ap = [bytes(a.AP.N.read_bytes()) for a in annots(edited)
              if str(a.Subtype) == "/FreeText"][0]
    assert new_ap != old_ap  # the text box was redrawn
    assert not annots(edited, 1)


def test_deleting_a_note_removes_its_popup():
    data, _ = annotate.annotate_pdf(make_pdf(), [ALL_ITEMS[3], ALL_ITEMS[6]])
    note = next(a for a in annotate.list_annotations(data)["annotations"] if a["type"] == "Text")
    result, _ = annotate.annotate_pdf(data, None, [note["id"]])
    assert subtypes(result) == ["/Square"]


@pytest.mark.parametrize("bad", ["9:0", "1:99", "x", "1:0 ", 5])
def test_unknown_annotation_ids_are_refused(bad):
    data, _ = annotate.annotate_pdf(make_pdf(), [ALL_ITEMS[6]])
    with pytest.raises(PdfToolError, match="Açıklama bulunamadı"):
        annotate.annotate_pdf(data, None, [bad])


def test_flatten_burns_new_annotations_into_the_page():
    base, _ = annotate.annotate_pdf(make_pdf(), [{**ALL_ITEMS[7], "fill": "#00ff00"}])
    item = {"type": "rect", "page": 1, "rect": [150, 50, 250, 90], "fill": "#ff0000"}
    result, report = annotate.annotate_pdf(base, [item], flatten=True)
    assert report["flattened"] == 1
    assert subtypes(result) == ["/Circle"]  # the old one is kept, the new one was burnt in
    image = render(result, scale=2)
    assert red_at(image, 200, 70)
    full, report = annotate.annotate_pdf(result, None, flatten=True, flatten_all=True)
    assert report["flattened"] == 1 and not annots(full)
    assert red_at(render(full, scale=2), 200, 70)
    r, g, b = render(full, scale=2).getpixel((400, 240))
    assert g > 200 and r < 80 and b < 80  # the circle's green fill is burnt in as well


def test_flatten_keeps_links_and_form_widgets():
    data = make_form()
    result, _ = annotate.annotate_pdf(data, [ALL_ITEMS[6]], flatten=True)
    assert all(s == "/Widget" for s in subtypes(result)) and subtypes(result)
    assert "/AcroForm" in opened(result).Root


def test_flatten_without_changes_needs_annotations_to_burn():
    result, report = annotate.annotate_pdf(make_pdf(), None, flatten=True)
    assert report["flattened"] == 0
    with pytest.raises(PdfToolError, match="Kaydedilecek"):
        annotate.annotate_pdf(make_pdf(), None)


def test_signed_documents_are_guarded():
    signed = finish(make_form(), signature=True)
    with pytest.raises(PdfToolError, match="dijital imza"):
        annotate.annotate_pdf(signed, [ALL_ITEMS[6]])
    result, report = annotate.annotate_pdf(signed, [ALL_ITEMS[6]], allow_breaking_signatures=True)
    assert report["signatures"] == 1 and "/Square" in subtypes(result)
    assert annotate.list_annotations(signed)["signatures"] == 1


@pytest.mark.parametrize("item", [
    {"type": "nope", "page": 1},
    {"type": "rect", "page": 1, "rect": [1, 2, 3]},
    {"type": "rect", "page": 9, "rect": [1, 2, 30, 30]},
    {"type": "rect", "page": 1, "rect": [1, 2, "x", 30]},
    {"type": "highlight", "page": 1, "quads": []},
    {"type": "freetext", "page": 1, "rect": [1, 2, 80, 30], "text": "  "},
    {"type": "ink", "page": 1, "strokes": [[]]},
    {"type": "line", "page": 1, "points": [1, 2, 3]},
    {"type": "rect", "page": 1, "rect": [1, 2, 80, 30], "fill": "red"},
    {"type": "stamp", "page": 1, "rect": [1, 2, 80, 30], "text": ""},
    "x",
])
def test_invalid_items_are_refused(item):
    with pytest.raises(PdfToolError):
        annotate.annotate_pdf(make_pdf(), [item])


def test_items_outside_the_page_are_moved_inside():
    result, _ = annotate.annotate_pdf(make_pdf(), [
        {"type": "rect", "page": 1, "rect": [250, 380, 400, 500]},
        {"type": "note", "page": 1, "x": 299, "y": 399}])
    for annot in annots(result):
        x0, y0, x1, y1 = (float(v) for v in annot.Rect)
        assert x0 >= 0 and y0 >= 0 and x1 <= 300 and y1 <= 400


# ───────────── API ─────────────

def pdf_file(data=None, name="rapor.pdf"):
    return {"file": (name, data or make_pdf(), "application/pdf")}


def post(client, items, lang=None, data=None, **fields):
    headers = {"X-Lang": lang} if lang else {}
    return client.post(
        "/api/annotate", files=pdf_file(data),
        data={"items": json.dumps(items), **{k: str(v) for k, v in fields.items()}},
        headers=headers,
    )


def test_annotate_endpoint_names_report_and_translation(client):
    response = post(client, ALL_ITEMS, author="Ali")
    assert response.status_code == 200
    assert "rapor-aciklamali.pdf" in response.headers["content-disposition"]
    report = json.loads(response.headers["x-pavrelio-annotate"])
    assert report["added"] == len(ALL_ITEMS)
    assert "/Highlight" in subtypes(response.content)
    english = post(client, ALL_ITEMS[:1], lang="en")
    assert "rapor-annotated.pdf" in english.headers["content-disposition"]
    nothing = post(client, [])
    assert nothing.status_code == 422
    assert nothing.json()["detail"] == "Kaydedilecek bir değişiklik yok."
    nothing_en = post(client, [], lang="en")
    assert nothing_en.json()["detail"] == "There is nothing to save."
    bad = post(client, [{"type": "rect", "page": 1}], lang="en")
    assert bad.json()["detail"] == "Invalid editing data."
    missing = post(client, None, delete=json.dumps(["1:7"]), lang="en")
    assert missing.json()["detail"] == "Annotation not found: 1:7"
    unknown = post(client, [{"type": "zzz", "page": 1}], lang="en")
    assert unknown.json()["detail"] == "Unsupported annotation type: zzz"
    broken = client.post("/api/annotate", files=pdf_file(), data={"items": "{"})
    assert broken.status_code == 422


def test_listing_words_and_image_endpoints(client):
    data, _ = annotate.annotate_pdf(make_pdf(text="Hello world"), [ALL_ITEMS[3]])
    document = client.post("/api/documents", files=pdf_file(data)).json()["id"]
    by_post = client.post("/api/annotations", data={"document_id": document}).json()
    by_get = client.get("/api/annotations", params={"document_id": document}).json()
    assert by_post == by_get and by_post["annotations"][0]["type"] == "Text"
    upload = client.post("/api/annotations", files=pdf_file(data)).json()
    assert upload == by_post
    words = client.post("/api/annotate/words", data={"document_id": document, "page": "1"}).json()
    assert [w["text"] for w in words["words"]] == ["Hello", "world", "1"]
    assert client.post("/api/annotate/words", data={"document_id": document, "page": "5"}
                       ).status_code == 422
    picture = client.get(f"/api/documents/{document}/pages/1/image", params={"width": 1600})
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg"
    assert picture.headers["cache-control"] == "no-store"
    from PIL import Image
    assert Image.open(io.BytesIO(picture.content)).size[0] == 1600
    assert client.get("/api/documents/nope/pages/1/image").status_code == 404
    assert client.get(f"/api/documents/{document}/pages/1/image",
                      params={"width": 99999}).status_code == 422
    assert client.get("/api/annotations", params={"document_id": "nope"}).status_code == 422
    by_id = client.post("/api/annotate", data={
        "document_id": document, "items": json.dumps([ALL_ITEMS[6]])})
    assert by_id.status_code == 200 and "annotated" not in by_id.headers["content-disposition"]
    client.delete(f"/api/documents/{document}")


def test_cross_site_requests_are_still_refused(client):
    response = client.post(
        "/api/annotate", files=pdf_file(), data={"items": json.dumps(ALL_ITEMS[:1])},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    ok = client.post(
        "/api/annotate", files=pdf_file(), data={"items": json.dumps(ALL_ITEMS[:1])},
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"})
    assert ok.status_code == 200


def test_requests_leave_no_temp_files(client):
    assert post(client, ALL_ITEMS).status_code == 200
    assert post(client, []).status_code == 422
    assert client.post("/api/annotations", files=pdf_file()).status_code == 200
    words = client.post("/api/annotate/words", files=pdf_file(), data={"page": "1"})
    assert words.status_code == 200
    assert spool.spool_files() == []


def test_saving_again_without_new_items_changes_nothing():
    """The UI continues on the saved file: its annotations come back as existing ones and a second
    save with no pending items is refused instead of adding them twice."""
    saved, _ = annotate.annotate_pdf(make_pdf(), ALL_ITEMS[:2])
    listed = annotate.list_annotations(saved)["annotations"]
    assert len(listed) == 2
    with pytest.raises(PdfToolError, match="Kaydedilecek"):
        annotate.annotate_pdf(saved, [], [], {})
    assert len(annotate.list_annotations(saved)["annotations"]) == 2
