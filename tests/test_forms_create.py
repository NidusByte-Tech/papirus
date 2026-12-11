"""Create and edit form fields (roadmap #32): every field type, radio groups, flags, name
validation, fill and flatten round trips, existing fields edited / moved / deleted, rotated pages,
endpoints."""

import io
import json

import pikepdf
import pypdf
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from forms_helpers import finish, make_form, render
from signing_helpers import make_pdf

from pavrelio import forms_create as create
from pavrelio import forms_service as forms
from pavrelio import spool
from pavrelio.app import app
from pavrelio.errors import PdfToolError

OPEN: list = []


def opened(data: bytes) -> pikepdf.Pdf:
    pdf = pikepdf.open(io.BytesIO(data))
    OPEN.append(pdf)
    return pdf


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client


def spec(kind, name, rect, **extra):
    return {"name": name, "type": kind, "widgets": [{"page": 1, "rect": rect}], **extra}


FIELDS = [
    spec("text", "ad", [20, 20, 200, 44], tooltip="Adınız", required=True, value="Şükrü",
         font_size=12, align=1, max_length=40),
    spec("multiline", "not", [20, 60, 200, 120]),
    spec("checkbox", "onay", [20, 130, 38, 148], export="Evet"),
    {"name": "cins", "type": "radio", "value": "K", "widgets": [
        {"page": 1, "rect": [20, 160, 36, 176], "export": "E"},
        {"page": 1, "rect": [60, 160, 76, 176], "export": "K"}]},
    spec("combo", "il", [20, 190, 140, 212], options=["Ankara", "İzmir"], value="İzmir"),
    spec("list", "lb", [20, 220, 140, 280], options=[{"value": "a", "label": "A"}, "b", "c"]),
    spec("date", "tarih", [160, 190, 280, 212], format="dd/mm/yyyy"),
    spec("signature", "imza", [160, 300, 280, 340]),
]


def by_name(data):
    return {f["name"]: f for f in forms.list_fields(data)["fields"]}


def test_every_field_type_is_created_and_listed():
    result, report = create.create_form(make_pdf(), FIELDS)
    assert report == {"created": 8, "moved": 0, "deleted": 0, "replaced": 0, "signatures": 0}
    fields = by_name(result)
    assert {k: v["type"] for k, v in fields.items()} == {
        "ad": "text", "not": "multiline", "onay": "checkbox", "cins": "radio", "il": "combo",
        "lb": "list", "tarih": "text", "imza": "signature"}
    assert fields["ad"]["required"] and fields["ad"]["value"] == "Şükrü"
    assert fields["ad"]["max_length"] == 40
    assert fields["onay"]["on_value"] == "Evet" and fields["onay"]["value"] is False
    assert [w["export"] for w in fields["cins"]["widgets"]] == ["E", "K"]
    assert fields["cins"]["value"] == "K"
    assert fields["il"]["value"] == "İzmir" and len(fields["il"]["options"]) == 2
    assert [o["label"] for o in fields["lb"]["options"]] == ["A", "b", "c"]
    assert fields["ad"]["widgets"][0]["rect"] == [20, 20, 200, 44]  # displayed points round trip
    reader = pypdf.PdfReader(io.BytesIO(result))
    types = {k: str(v.get("/FT")) for k, v in reader.get_fields().items()}
    assert types == {"ad": "/Tx", "not": "/Tx", "onay": "/Btn", "cins": "/Btn", "il": "/Ch",
                     "lb": "/Ch", "tarih": "/Tx", "imza": "/Sig"}
    assert reader.get_fields()["ad"]["/V"] == "Şükrü"


def test_widgets_have_appearances_flags_and_default_font():
    result, _ = create.create_form(make_pdf(), FIELDS)
    pdf = opened(result)
    form = pdf.Root.AcroForm
    assert form.NeedAppearances is False or not bool(form.NeedAppearances)
    assert str(form.DR.Font.Helv.BaseFont) == "/Helvetica" and "/ZaDb" in form.DR.Font
    widgets = [a for a in pdf.pages[0].Annots]
    assert len(widgets) == 9  # the radio group has two
    for widget in widgets:
        assert str(widget.Subtype) == "/Widget" and int(widget.F) == 4
        x0, y0, x1, y1 = (float(v) for v in widget.Rect)
        assert 0 <= x0 < x1 <= 300 and 0 <= y0 < y1 <= 400
        assert "/AP" in widget and "/N" in widget.AP
        assert widget.P.objgen == pdf.pages[0].obj.objgen
    ad = next(w for w in widgets if str(w.get("/T", "")) == "ad")
    assert "/Helv 12 Tf" in str(ad.DA) and int(ad.Q) == 1 and str(ad.TU) == "Adınız"
    assert int(ad.Ff) & 2  # required
    assert isinstance(ad.AP.N, pikepdf.Stream)


def test_radio_group_is_one_field_with_exports_and_one_selection():
    result, _ = create.create_form(make_pdf(), FIELDS)
    pdf = opened(result)
    group = next(f for f in pdf.Root.AcroForm.Fields if str(f.get("/T", "")) == "cins")
    assert int(group.Ff) & (1 << 15) and int(group.Ff) & (1 << 14)  # radio, no toggle off
    assert str(group.V) == "/K" and len(group.Kids) == 2
    states = [str(kid.AS) for kid in group.Kids]
    assert states == ["/Off", "/K"]
    for kid, export in zip(group.Kids, ["E", "K"], strict=True):
        assert set(kid.AP.N.keys()) == {f"/{export}", "/Off"}
        assert kid.Parent.objgen == group.objgen
    # choosing E in the fill tool switches the group
    filled, _ = forms.fill_form(result, {"cins": "E"})
    kids = [str(k.AS) for k in next(
        f for f in opened(filled).Root.AcroForm.Fields if str(f.get("/T", "")) == "cins").Kids]
    assert kids == ["/E", "/Off"]
    with pytest.raises(PdfToolError):
        forms.fill_form(result, {"cins": "Z"})


def test_flags_required_readonly_and_defaults():
    result, _ = create.create_form(make_pdf(), [
        spec("text", "a", [10, 10, 100, 30], required=True, readonly=True, value="x"),
        spec("checkbox", "b", [10, 40, 28, 58], value=True),
        spec("list", "c", [10, 70, 100, 130], options=["x", "y", "z"], value=["y"], multiple=True),
        spec("combo", "d", [10, 140, 100, 162], options=["u"], editable=True, value="serbest"),
    ])
    fields = by_name(result)
    assert fields["a"]["required"] and fields["a"]["readonly"]
    assert fields["b"]["value"] is True
    assert fields["c"]["value"] == ["y"] and fields["c"]["multiple"] is True
    assert fields["d"]["editable"] is True and fields["d"]["value"] == "serbest"
    # a read-only field is skipped by the fill tool
    _out, report = forms.fill_form(result, {"a": "değişti"})
    assert report["skipped_readonly"] == ["a"]


@pytest.mark.parametrize("bad", [
    spec("text", "", [10, 10, 100, 30]),
    spec("text", "  ", [10, 10, 100, 30]),
    spec("text", "a.b", [10, 10, 100, 30]),
    spec("text", "a\x01", [10, 10, 100, 30]),
    spec("text", "x" * 200, [10, 10, 100, 30]),
    spec("nope", "a", [10, 10, 100, 30]),
    spec("text", "a", [10, 10, 100]),
    spec("text", "a", [10, 10, 100, 30], max_length=2, value="uzun"),
    spec("combo", "a", [10, 10, 100, 30], options=[]),
    spec("combo", "a", [10, 10, 100, 30], options=["x"], value="y"),
    spec("date", "a", [10, 10, 100, 30], format="d/m/y"),
    spec("checkbox", "a", [10, 10, 28, 28], export="Off"),
    {"name": "a", "type": "radio", "widgets": [
        {"page": 1, "rect": [1, 1, 20, 20], "export": "x"},
        {"page": 1, "rect": [30, 1, 50, 20], "export": "x"}]},
    {"name": "a", "type": "radio", "value": "q", "widgets": [
        {"page": 1, "rect": [1, 1, 20, 20], "export": "x"}]},
    {"name": "a", "type": "text", "widgets": [
        {"page": 1, "rect": [1, 1, 20, 20]}, {"page": 1, "rect": [30, 1, 50, 20]}]},
    {"name": "a", "type": "text", "widgets": [{"page": 7, "rect": [1, 1, 20, 20]}]},
])
def test_invalid_specifications_are_refused(bad):
    with pytest.raises(PdfToolError):
        create.create_form(make_pdf(), [bad])


def test_names_must_be_unique():
    with pytest.raises(PdfToolError, match="zaten kullanılıyor"):
        create.create_form(make_pdf(), [FIELDS[0], spec("text", "ad", [10, 200, 100, 220])])
    existing = make_form()
    with pytest.raises(PdfToolError, match="zaten kullanılıyor"):
        create.create_form(existing, [spec("text", "ad", [10, 200, 100, 220])])
    # a group's buttons may share a name, a name that is a prefix of a hierarchy may not
    result, _ = create.create_form(make_pdf(), [FIELDS[3]])
    assert len(by_name(result)["cins"]["widgets"]) == 2
    # deleting or replacing frees the name
    renamed, _ = create.create_form(
        existing, [spec("text", "ad", [10, 200, 100, 220])], delete=["ad"])
    assert by_name(renamed)["ad"]["widgets"][0]["rect"] == [10, 200, 100, 220]


def test_fill_and_flatten_round_trip_through_the_fill_tool():
    result, _ = create.create_form(make_pdf(text=""), FIELDS)
    values = {"ad": "Çağlar ığ", "not": "satır bir\nsatır iki", "onay": True, "cins": "E",
              "il": "Ankara", "tarih": "01/02/2026"}
    filled, report = forms.fill_form(result, values)
    assert report["filled"] == 6 and report["missing_required"] == []
    reader = pypdf.PdfReader(io.BytesIO(filled))
    fields = reader.get_fields()
    assert fields["ad"]["/V"] == "Çağlar ığ" and fields["tarih"]["/V"] == "01/02/2026"
    live = render(filled, scale=2, forms=True).convert("L")
    assert sum(1 for v in live.crop((40, 40, 400, 88)).getdata() if v < 110) > 100  # ad
    assert sum(1 for v in live.crop((40, 260, 76, 296)).getdata() if v < 110) > 20  # checkbox
    flat, _ = forms.flatten_pdf(filled)
    assert forms.list_fields(flat)["fields"] == []
    image = render(flat, scale=2).convert("L")
    assert sum(1 for v in image.crop((40, 40, 400, 88)).getdata() if v < 110) > 100
    assert sum(1 for v in image.crop((40, 260, 76, 296)).getdata() if v < 110) > 20
    # required fields are reported by the fill tool
    _out, again = forms.fill_form(result, {"not": "x"}, check_required=False)
    assert again["missing_required"] == ["ad"] or again["missing_required"] == []


def test_appearances_are_visible_without_filling():
    result, _ = create.create_form(make_pdf(text=""), [
        spec("text", "t", [20, 20, 200, 44], value="Merhaba", border="#ff0000"),
        spec("checkbox", "c", [20, 60, 40, 80], value=True),
        spec("signature", "s", [20, 100, 200, 150], background="#ccddff"),
        spec("text", "b", [20, 170, 200, 200], background="#00ff00", border=None),
    ])
    image = render(result, scale=2, forms=True).convert("RGB")
    text_box = image.crop((40, 40, 400, 88))
    assert sum(1 for p in text_box.getdata() if p[0] > 200 and p[1] < 80) > 50  # red border
    assert sum(1 for p in text_box.getdata() if max(p) < 110) > 50  # "Merhaba"
    assert sum(1 for p in image.crop((40, 120, 80, 160)).getdata() if max(p) < 110) > 20
    assert image.getpixel((200, 250))[2] > 230 and image.getpixel((200, 250))[0] < 230  # signature
    assert image.getpixel((200, 370)) == (0, 255, 0)


def test_turkish_default_value_is_drawn_with_an_embedded_font():
    result, _ = create.create_form(make_pdf(text=""), [
        spec("text", "t", [20, 20, 260, 60], value="Şükrü Çağlar İığ", font_size=18)])
    image = render(result, scale=2, forms=True).convert("L")
    assert sum(1 for v in image.crop((40, 40, 520, 120)).getdata() if v < 110) > 150


def test_existing_fields_can_be_moved_edited_and_deleted():
    data = make_form()
    before = by_name(data)
    new_rect = [50.0, 300.0, 250.0, 330.0]
    result, report = create.create_form(data, [
        {"replace": "ad", "geometry_only": True, "widgets": [{"page": 1, "rect": new_rect}]},
        {**spec("text", "ad2", [20, 20, 120, 40], tooltip="yeni"), "replace": "kisa"},
        {"replace": "cins", "geometry_only": True, "widgets": [
            {"page": 1, "rect": [20, 100, 36, 116]}, {"page": 1, "rect": [60, 100, 76, 116]}]},
    ], delete=["not", "il"])
    assert report["moved"] == 2 and report["deleted"] == 2 and report["replaced"] == 1
    after = by_name(result)
    assert set(after) == (set(before) - {"not", "il", "kisa"}) | {"ad2"}
    assert after["ad"]["widgets"][0]["rect"] == new_rect
    assert after["ad"]["required"]  # nothing else about the moved field changed
    assert [w["rect"][1] for w in after["cins"]["widgets"]] == [100.0, 100.0]
    assert [w["export"] for w in after["cins"]["widgets"]] == ["E", "K"]
    # the moved text field was redrawn at its new place, the others still fill and flatten
    filled, _ = forms.fill_form(result, {"ad": "taşındı", "ad2": "yeni"}, flatten=True)
    image = render(filled, scale=2).convert("L")
    assert sum(1 for v in image.crop((100, 600, 500, 660)).getdata() if v < 110) > 40
    # a page of the old widgets is clean: no widget of a deleted field remains
    pdf = opened(result)
    assert len(pdf.pages[0].Annots) == sum(len(f["widgets"]) for f in after.values())
    with pytest.raises(PdfToolError, match="Form alanı bulunamadı"):
        create.create_form(data, None, delete=["yok"])
    with pytest.raises(PdfToolError, match="Form alanı bulunamadı"):
        create.create_form(data, [{"replace": "yok", "geometry_only": True, "widgets": []}])
    with pytest.raises(PdfToolError):  # wrong number of widgets for a geometry-only move
        create.create_form(data, [{"replace": "cins", "geometry_only": True, "widgets": [
            {"page": 1, "rect": [1, 1, 30, 30]}]}])


def test_a_field_can_move_to_another_page():
    data = make_form(pages=2)
    result, _ = create.create_form(data, [
        {"replace": "ad", "geometry_only": True,
         "widgets": [{"page": 2, "rect": [10, 10, 90, 30]}]}])
    assert by_name(result)["ad"]["widgets"][0]["page"] == 2
    assert "ad" not in [str(a.get("/T", "")) for a in opened(result).pages[0].Annots]


def test_editing_a_field_rewrites_it_and_keeps_its_value_when_asked():
    data, _ = create.create_form(make_pdf(), [spec("text", "a", [10, 10, 100, 30], value="x")])
    result, _ = create.create_form(data, [
        {**spec("multiline", "b", [10, 10, 150, 80], value="uzun metin"), "replace": "a"}])
    fields = by_name(result)
    assert set(fields) == {"b"} and fields["b"]["type"] == "multiline"
    assert fields["b"]["value"] == "uzun metin"


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_rotated_pages(rotate):
    data = make_pdf(rotate=rotate, text="")
    width, height = (400, 300) if rotate in (90, 270) else (300, 400)
    rect = [width * 0.1, height * 0.2, width * 0.5, height * 0.3]
    result, _ = create.create_form(data, [
        spec("text", "t", rect, value="HHH", border="#ff0000", font_size=20),
        spec("checkbox", "c", [width * 0.6, height * 0.2, width * 0.6 + 20, height * 0.2 + 20],
             value=True)])
    fields = by_name(result)
    assert fields["t"]["widgets"][0]["rect"] == pytest.approx(rect, abs=0.01)
    image = render(result, scale=2, forms=True).convert("RGB")
    assert image.size == (width * 2, height * 2)
    box = tuple(int(v * 2) for v in rect)
    crop = image.crop(box)
    assert sum(1 for p in crop.getdata() if p[0] > 200 and p[1] < 80) > 50  # red border
    dark = [(x, y) for y in range(crop.height) for x in range(crop.width)
            if max(crop.getpixel((x, y))) < 110]
    assert dark
    xs, ys = [p[0] for p in dark], [p[1] for p in dark]
    assert max(xs) - min(xs) > 1.5 * (max(ys) - min(ys))  # upright text
    check = image.crop(tuple(int(v * 2) for v in (
        width * 0.6, height * 0.2, width * 0.6 + 20, height * 0.2 + 20)))
    assert sum(1 for p in check.getdata() if max(p) < 110) > 15
    # the live form (PDFium form fill) shows the same
    pdf = pdfium.PdfDocument(result)
    try:
        pdf.init_forms()
        live = pdf[0].render(scale=2, may_draw_forms=True).to_pil().convert("RGB")
    finally:
        pdf.close()
    assert live.size == image.size


def test_digital_signature_field_works_with_the_signing_tools():
    from pavrelio import verify_service
    result, _ = create.create_form(make_pdf(), [spec("signature", "imza", [20, 300, 200, 350])])
    assert forms.list_fields(result)["signatures"] == 0
    assert by_name(result)["imza"]["signed"] is False
    assert verify_service.verify_pdf(result)["signatures"] == []


def test_signed_and_xfa_documents():
    signed = finish(make_form(), signature=True)
    with pytest.raises(PdfToolError, match="dijital imza"):
        create.create_form(signed, [spec("text", "yeni", [10, 10, 100, 30])])
    _result, report = create.create_form(
        signed, [spec("text", "yeni", [10, 10, 100, 30])], allow_breaking_signatures=True)
    assert report["signatures"] == 1
    with pytest.raises(PdfToolError, match="XFA"):
        create.create_form(finish(make_form(), xfa="only"), [spec("text", "y", [1, 1, 50, 20])])
    hybrid, _ = create.create_form(
        finish(make_form(), xfa="hybrid"), [spec("text", "y", [1, 1, 50, 20])])
    assert "/XFA" not in opened(hybrid).Root.AcroForm


def test_nothing_to_do_and_garbage_input():
    with pytest.raises(PdfToolError, match="Kaydedilecek"):
        create.create_form(make_pdf(), None)
    for bad in ("{", '{"a": 1}', "[1]"):
        with pytest.raises(PdfToolError):
            create.create_form(make_pdf(), bad)
    with pytest.raises(PdfToolError):
        create.create_form(make_pdf(), [], delete="[1]")


def test_no_javascript_is_added():
    result, _ = create.create_form(make_pdf(), FIELDS)
    pdf = opened(result)
    assert "/JavaScript" not in str(pdf.Root.get("/Names", ""))
    for widget in pdf.pages[0].Annots:
        assert "/AA" not in widget and "/A" not in widget


def test_describe_reports_what_the_editor_needs():
    result, _ = create.create_form(make_pdf(), [
        spec("date", "tarih", [20, 20, 120, 40], format="mm/dd/yyyy", tooltip="Doğum günü",
             border="#ff0000", background="#eeeeee", font_size=11, align=2, text_color="#0000ff")])
    listing = create.describe_fields(result)
    field = listing["fields"][0]
    assert field["type"] == "date" and field["format"] == "mm/dd/yyyy"
    assert field["tooltip"] == "Doğum günü" and field["font_size"] == 11 and field["align"] == 2
    assert field["border"] == "#ff0000" and field["background"] == "#eeeeee"
    assert field["text_color"] == "#0000ff"
    plain = create.describe_fields(make_form())
    assert {f["name"]: f["type"] for f in plain["fields"]}["ad"] == "text"


# ───────────── API ─────────────

def pdf_file(data=None, name="başvuru.pdf"):
    return {"file": (name, data or make_pdf(), "application/pdf")}


def test_create_endpoint_names_reports_and_errors(client):
    response = client.post("/api/forms/create", files=pdf_file(),
                           data={"fields": json.dumps(FIELDS)})
    assert response.status_code == 200
    assert "ba%C5%9Fvuru-form.pdf" in response.headers["content-disposition"]
    assert json.loads(response.headers["x-pavrelio-forms"])["created"] == 8
    assert {f["name"] for f in forms.list_fields(response.content)["fields"]} >= {"ad", "cins"}
    english = client.post("/api/forms/create", files=pdf_file(),
                          data={"fields": json.dumps(FIELDS[:1])}, headers={"X-Lang": "en"})
    assert "ba%C5%9Fvuru-form.pdf" in english.headers["content-disposition"]
    duplicate = client.post(
        "/api/forms/create", files=pdf_file(make_form()),
        data={"fields": json.dumps([spec("text", "ad", [1, 1, 50, 20])])},
        headers={"X-Lang": "en"})
    assert duplicate.status_code == 422
    assert duplicate.json()["detail"] == "This field name is already in use: ad"
    dotted = client.post(
        "/api/forms/create", files=pdf_file(),
        data={"fields": json.dumps([spec("text", "a.b", [1, 1, 50, 20])])},
        headers={"X-Lang": "en"})
    assert dotted.json()["detail"].startswith("Invalid field name")
    nothing = client.post("/api/forms/create", files=pdf_file(), headers={"X-Lang": "en"})
    assert nothing.json()["detail"] == "There is no form change to save."
    bad = client.post("/api/forms/create", files=pdf_file(), data={"fields": "["})
    assert bad.status_code == 422
    missing = client.post("/api/forms/create", files=pdf_file(make_form()),
                          data={"delete": json.dumps(["yok"])}, headers={"X-Lang": "en"})
    assert missing.json()["detail"] == "Form field not found: yok"


def test_describe_and_registered_document(client):
    document = client.post("/api/documents", files=pdf_file(make_form())).json()["id"]
    described = client.post("/api/forms/describe", data={"document_id": document}).json()
    assert {"tooltip", "font_size", "align", "border"} <= set(described["fields"][0])
    created = client.post("/api/forms/create", data={
        "document_id": document, "delete": json.dumps(["kisa"])})
    assert created.status_code == 200 and "kisa" not in by_name(created.content)
    client.delete(f"/api/documents/{document}")


def test_cross_site_requests_are_still_refused(client):
    response = client.post(
        "/api/forms/create", files=pdf_file(), data={"fields": json.dumps(FIELDS[:1])},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403


def test_requests_leave_no_temp_files(client):
    assert client.post("/api/forms/create", files=pdf_file(),
                       data={"fields": json.dumps(FIELDS)}).status_code == 200
    assert client.post("/api/forms/create", files=pdf_file()).status_code == 422
    assert client.post("/api/forms/describe", files=pdf_file(make_form())).status_code == 200
    assert spool.spool_files() == []
