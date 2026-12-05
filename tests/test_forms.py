"""Fill and flatten PDF forms (roadmap #24, #25)."""

import io
import json

import pikepdf
import pytest
from fastapi.testclient import TestClient
from forms_helpers import TEXT_RECT, dark_pixels, finish, make_form, mean_difference, render

from pavrelio import forms_service as forms
from pavrelio import i18n
from pavrelio.app import app
from pavrelio.errors import PdfToolError

TURKISH = "Şükrü Çağlar ığ İÖ"


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client


def by_name(listing):
    return {item["name"]: item for item in listing["fields"]}


def test_every_field_type_is_listed():
    listing = forms.list_fields(make_form())
    fields = by_name(listing)
    assert listing["xfa"] == "none" and listing["pages"] == 1 and listing["signatures"] == 0
    assert fields["ad"]["type"] == "text" and fields["ad"]["required"]
    assert fields["not"]["type"] == "multiline"
    assert fields["onay"]["type"] == "checkbox" and fields["onay"]["value"] is False
    assert fields["onay"]["on_value"] == "Yes"
    assert fields["cins"]["type"] == "radio"
    assert [o["value"] for o in fields["cins"]["options"]] == ["E", "K"]
    assert [w["export"] for w in fields["cins"]["widgets"]] == ["E", "K"]
    assert fields["il"]["type"] == "combo" and fields["il"]["value"] == "Ankara"
    assert len(fields["il"]["options"]) == 2
    assert fields["lb"]["type"] == "list" and fields["lb"]["value"] == ["a"]
    assert fields["kilit"]["readonly"] and fields["kilit"]["value"] == "sabit"
    assert fields["kisa"]["max_length"] == 5
    assert not fields["ad"]["readonly"]


def test_widget_rectangles_are_displayed_points():
    listing = forms.list_fields(make_form())
    rect = by_name(listing)["ad"]["widgets"][0]
    assert rect["page"] == 1
    assert rect["rect"] == [20.0, 46.0, 220.0, 70.0]  # 400 - 354, 400 - 330
    rotated = forms.list_fields(make_form(rotate=90))
    x0, y0, x1, y1 = by_name(rotated)["ad"]["widgets"][0]["rect"]
    assert (x1 - x0, y1 - y0) == (24.0, 200.0)  # the page is displayed turned


def test_signature_and_pages():
    data = finish(make_form(pages=2), signature=True)
    listing = forms.list_fields(data)
    fields = by_name(listing)
    assert fields["imza"]["type"] == "signature" and fields["imza"]["readonly"]
    assert fields["imza"]["signed"] is True
    assert listing["signatures"] == 1 and listing["pages"] == 2
    assert fields["ek0"]["widgets"][0]["page"] == 2


def test_fill_and_reopen_values():
    values = {"ad": TURKISH, "not": "bir\niki", "onay": True, "cins": "K", "il": "İzmir",
              "lb": ["b"]}
    result, report = forms.fill_form(make_form(), values)
    assert report["filled"] == 6 and not report["flattened"]
    fields = by_name(forms.list_fields(result))
    assert fields["ad"]["value"] == TURKISH
    assert fields["not"]["value"] == "bir\niki"
    assert fields["onay"]["value"] is True
    assert fields["cins"]["value"] == "K"
    assert fields["il"]["value"] == "İzmir"
    assert fields["lb"]["value"] == ["b"]
    with pikepdf.open(io.BytesIO(result)) as pdf:
        assert "/NeedAppearances" not in pdf.Root.AcroForm


def test_turkish_text_appearance_is_drawn():
    data = make_form()
    assert dark_pixels(render(data, forms=True), TEXT_RECT) == 0
    result, _report = forms.fill_form(data, {"ad": TURKISH})
    assert dark_pixels(render(result, forms=True), TEXT_RECT) > 40
    with pikepdf.open(io.BytesIO(result)) as pdf:
        widget = next(a for a in pdf.pages[0].Annots if str(a.get("/T")) == "ad")
        appearance = widget.AP.N
        subtypes = {str(font.get("/Subtype")) for font in appearance.Resources.Font.values()}
        assert subtypes & {"/TrueType", "/Type0"}  # an embedded Unicode font subset


def test_latin_text_keeps_a_standard_font():
    result, _report = forms.fill_form(make_form(), {"ad": "Plain text"})
    with pikepdf.open(io.BytesIO(result)) as pdf:
        widget = next(a for a in pdf.pages[0].Annots if str(a.get("/T")) == "ad")
        fonts = [str(font.BaseFont) for font in widget.AP.N.Resources.Font.values()]
        assert fonts and all(name.startswith("/Helvetica") for name in fonts)


def test_checkbox_and_radio_use_their_export_values():
    result, _report = forms.fill_form(make_form(), {"onay": True, "cins": "K"})
    with pikepdf.open(io.BytesIO(result)) as pdf:
        onay = next(a for a in pdf.pages[0].Annots if str(a.get("/T")) == "onay")
        assert onay.AS == "/Yes" and onay.V == "/Yes"
        radios = [a for a in pdf.pages[0].Annots if "/Parent" in a
                  and str(a.Parent.get("/T")) == "cins"]
        assert sorted(str(a.AS) for a in radios) == ["/K", "/Off"]
        assert radios[0].Parent.V == "/K"
    cleared, _ = forms.fill_form(result, {"onay": False, "cins": ""})
    fields = by_name(forms.list_fields(cleared))
    assert fields["onay"]["value"] is False and fields["cins"]["value"] == ""


def test_custom_on_state_name_is_kept():
    data = make_form()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        widget = next(a for a in pdf.pages[0].Annots if str(a.get("/T")) == "onay")
        widget.AP.N["/Evet"] = widget.AP.N["/Yes"]
        del widget.AP.N["/Yes"]
        widget.AP.D = pikepdf.Dictionary()
        out = io.BytesIO()
        pdf.save(out)
    fields = by_name(forms.list_fields(out.getvalue()))
    assert fields["onay"]["on_value"] == "Evet"
    result, _ = forms.fill_form(out.getvalue(), {"onay": "true"})
    with pikepdf.open(io.BytesIO(result)) as pdf:
        widget = next(a for a in pdf.pages[0].Annots if str(a.get("/T")) == "onay")
        assert widget.AS == "/Evet" and widget.V == "/Evet"


def test_read_only_fields_are_left_alone():
    result, report = forms.fill_form(make_form(), {"kilit": "degisti", "ad": "x"})
    assert report["skipped_readonly"] == ["kilit"] and report["filled"] == 1
    assert by_name(forms.list_fields(result))["kilit"]["value"] == "sabit"


def test_required_fields_are_reported_and_can_block():
    _result, report = forms.fill_form(make_form(), {"not": "x"})
    assert report["missing_required"] == ["ad"]
    with pytest.raises(PdfToolError, match="Zorunlu alanlar boş: ad"):
        forms.fill_form(make_form(), {"not": "x"}, check_required=True)
    _result, report = forms.fill_form(make_form(), {"ad": "ok"}, check_required=True)
    assert report["missing_required"] == []


def test_invalid_values_are_refused():
    with pytest.raises(PdfToolError, match="en fazla 5 karakter"):
        forms.fill_form(make_form(), {"kisa": "altı kar"})
    with pytest.raises(PdfToolError, match="Form alanı bulunamadı"):
        forms.fill_form(make_form(), {"yok": "x"})
    with pytest.raises(PdfToolError, match="geçersiz seçenek"):
        forms.fill_form(make_form(), {"cins": "Z"})
    with pytest.raises(PdfToolError, match="geçersiz seçenek"):
        forms.fill_form(make_form(), {"il": "Mars"})
    with pytest.raises(PdfToolError, match="Geçersiz form değerleri"):
        forms.fill_form(make_form(), "{not json")
    with pytest.raises(PdfToolError, match="Geçersiz form değerleri"):
        forms.fill_form(make_form(), {})


def test_xfa_only_is_detected_and_hybrid_is_cleaned():
    only_pdf = pikepdf.new()
    only_pdf.add_blank_page()
    only_pdf.Root.AcroForm = pikepdf.Dictionary(
        Fields=pikepdf.Array(),
        XFA=pikepdf.Array([pikepdf.String("t"), pikepdf.Stream(only_pdf, b"x")]),
    )
    out = io.BytesIO()
    only_pdf.save(out)
    assert forms.list_fields(out.getvalue())["xfa"] == "only"
    with pytest.raises(PdfToolError, match="XFA"):
        forms.fill_form(out.getvalue(), {"a": "b"})
    with pytest.raises(PdfToolError, match="XFA"):
        forms.flatten_pdf(out.getvalue())
    hybrid = finish(make_form(), xfa="hybrid")
    assert forms.list_fields(hybrid)["xfa"] == "hybrid"
    result, report = forms.fill_form(hybrid, {"ad": "x"})
    assert report["xfa_removed"] is True
    with pikepdf.open(io.BytesIO(result)) as pdf:
        assert "/XFA" not in pdf.Root.AcroForm
    assert forms.list_fields(result)["xfa"] == "none"


def test_flatten_removes_fields_and_keeps_the_look():
    result, report = forms.fill_form(make_form(), {"ad": TURKISH, "onay": True}, flatten=True)
    assert report["flattened"]
    with pikepdf.open(io.BytesIO(result)) as pdf:
        assert "/AcroForm" not in pdf.Root
        assert all("/Annots" not in page.obj or len(page.Annots) == 0 for page in pdf.pages)
    assert forms.list_fields(result)["fields"] == []
    assert dark_pixels(render(result), TEXT_RECT) > 40  # drawn without any form support


def test_flatten_only_uses_existing_values():
    filled, _ = forms.fill_form(make_form(), {"ad": TURKISH})
    result, report = forms.flatten_pdf(filled)
    assert report["flattened"] and forms.list_fields(result)["fields"] == []
    assert dark_pixels(render(result), TEXT_RECT) > 40


def test_flatten_rotated_page_matches_the_live_form():
    data = make_form(rotate=90)
    filled, _ = forms.fill_form(data, {"ad": TURKISH, "onay": True, "cins": "E"})
    live = render(filled, forms=True)
    flat = render(forms.flatten_pdf(filled)[0])
    assert live.size == flat.size
    assert mean_difference(live, flat) < 2.0
    assert dark_pixels(flat, (0, 0, 400, 400), margin=0) > 100  # the page is not blank


def test_other_annotations_survive_unless_flatten_all():
    with pikepdf.open(io.BytesIO(make_form())) as pdf:
        appearance = pdf.make_stream(b"1 0 0 rg 0 0 40 20 re f")
        appearance.Type, appearance.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        appearance.BBox = pikepdf.Array([0, 0, 40, 20])
        note = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Square,
            Rect=pikepdf.Array([300, 100, 340, 120]), F=4, AP=pikepdf.Dictionary(N=appearance)))
        pdf.pages[0].Annots.append(note)
        out = io.BytesIO()
        pdf.save(out)
    kept, _ = forms.flatten_pdf(out.getvalue())
    with pikepdf.open(io.BytesIO(kept)) as pdf:
        assert [str(a.Subtype) for a in pdf.pages[0].Annots] == ["/Square"]
    gone, _ = forms.flatten_pdf(out.getvalue(), flatten_all=True)
    with pikepdf.open(io.BytesIO(gone)) as pdf:
        assert "/Annots" not in pdf.pages[0].obj


def test_signed_documents_need_confirmation():
    signed = finish(make_form(), signature=True)
    with pytest.raises(PdfToolError, match="dijital imza"):
        forms.flatten_pdf(signed)
    with pytest.raises(PdfToolError, match="dijital imza"):
        forms.fill_form(signed, {"ad": "x"})
    result, report = forms.flatten_pdf(signed, allow_breaking_signatures=True)
    assert report["signatures"] == 1 and forms.list_fields(result)["fields"] == []


def test_nothing_to_flatten_or_fill():
    plain = pikepdf.new()
    plain.add_blank_page()
    out = io.BytesIO()
    plain.save(out)
    with pytest.raises(PdfToolError, match="düzleştirilecek"):
        forms.flatten_pdf(out.getvalue())
    with pytest.raises(PdfToolError, match="doldurulacak"):
        forms.fill_form(out.getvalue(), {"a": "b"})


# ───────────── API ─────────────

def post_fill(client, data, values=None, lang=None, **fields):
    headers = {"X-Lang": lang} if lang else {}
    return client.post(
        "/api/forms/fill",
        files={"file": ("başvuru.pdf", data, "application/pdf")},
        data={"values": json.dumps(values or {}), **{k: str(v).lower() for k, v in fields.items()}},
        headers=headers,
    )


def test_fields_endpoint_with_upload_and_registered_document(client):
    data = make_form()
    listing = client.post("/api/forms/fields",
                          files={"file": ("f.pdf", data, "application/pdf")}).json()
    assert {f["name"] for f in listing["fields"]} >= {"ad", "onay", "cins"}
    document = client.post("/api/documents", files={"file": ("f.pdf", data, "application/pdf")})
    again = client.post("/api/forms/fields", data={"document_id": document.json()["id"]}).json()
    assert again == listing
    missing = client.post("/api/forms/fields", data={"document_id": "nope"})
    assert missing.status_code == 422
    assert client.post("/api/forms/fields").status_code == 422


def test_fill_endpoint_names_and_report(client):
    response = post_fill(client, make_form(), {"ad": TURKISH})
    assert response.status_code == 200
    assert response.headers["content-disposition"].count("dolduruldu") >= 1
    report = json.loads(response.headers["x-pavrelio-forms"])
    assert report["filled"] == 1 and report["missing_required"] == []
    en = post_fill(client, make_form(), {"ad": "x"}, lang="en")
    assert "filled" in en.headers["content-disposition"]
    both = post_fill(client, make_form(), {"ad": "x"}, flatten=True, lang="en")
    assert "filled-flattened" in both.headers["content-disposition"]
    only = post_fill(client, make_form(), None, flatten=True, lang="en")
    assert "flattened" in only.headers["content-disposition"]
    assert forms.list_fields(only.content)["fields"] == []
    tr = post_fill(client, make_form(), None, flatten=True)
    assert "duzlestirildi" in tr.headers["content-disposition"]


def test_fill_endpoint_errors_are_translated(client):
    nothing = post_fill(client, make_form(), None)
    assert nothing.status_code == 422
    bad = post_fill(client, make_form(), {"yok": "x"}, lang="en")
    assert bad.json()["detail"] == "Form field not found: yok"
    signed = post_fill(client, finish(make_form(), signature=True), None, lang="en", flatten=True)
    assert signed.status_code == 422 and "digital signatures" in signed.json()["detail"]
    allowed = post_fill(client, finish(make_form(), signature=True), None, flatten=True,
                        allow_breaking_signatures=True)
    assert allowed.status_code == 200
    short = post_fill(client, make_form(), {"kisa": "uzun metin"}, lang="en")
    assert "at most 5 characters" in short.json()["detail"]
    required = post_fill(client, make_form(), {"not": "x"}, check_required=True, lang="en")
    assert required.json()["detail"] == "Required fields are empty: ad"


def test_forms_endpoints_keep_the_csrf_guard(client):
    for url in ("/api/forms/fields", "/api/forms/fill"):
        blocked = client.post(
            url, files={"file": ("f.pdf", make_form(), "application/pdf")},
            data={"values": "{}"},
            headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        )
        assert blocked.status_code == 403


def test_messages_and_suffixes_have_english():
    assert i18n.suffix("dolduruldu", "en") == "filled"
    assert i18n.suffix("duzlestirildi", "en") == "flattened"
    for message in (forms.XFA_ONLY, forms.NO_FORM, forms.NO_FLATTEN, forms.SIGNED,
                    forms.INVALID_VALUES):
        assert i18n.known_message(message), message
        assert i18n.translate(message, "en") != message
