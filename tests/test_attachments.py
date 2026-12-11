"""Attachments: list, add, delete, rename, extract (roadmap #36)."""

import hashlib
import io
import json
import zipfile

import pikepdf
import pytest
from fastapi.testclient import TestClient
from forms_helpers import finish, make_form

from pavrelio import attachments_service as att
from pavrelio import i18n, spool
from pavrelio.app import app
from pavrelio.errors import PdfToolError


def blank(pages=2):
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page(page_size=(200, 300))
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


def add(data, files, metadata=None, **options):
    result, report = att.save_attachments(data, files, metadata, **options)
    return bytes(result), report


def listing(data):
    return att.list_attachments(data)


def by_name(data):
    return {item["name"]: item for item in listing(data)["attachments"]}


def with_annotation_attachment(data=None, name="not.txt", content=b"annotation bytes"):
    with pikepdf.open(io.BytesIO(data or blank())) as pdf:
        stream = pdf.make_stream(content)
        stream.Params = pikepdf.Dictionary(Size=len(content))
        spec = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Filespec, F=pikepdf.String(name), UF=pikepdf.String(name),
            Desc=pikepdf.String("bir not eki"), EF=pikepdf.Dictionary(F=stream),
        ))
        annot = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.FileAttachment,
            Rect=pikepdf.Array([10, 10, 30, 30]), FS=spec, Contents=pikepdf.String("not"),
        ))
        pdf.pages[1].obj.Annots = pikepdf.Array([annot])
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


# ───────────── Add and list ─────────────

def test_add_and_list_with_metadata():
    saved, report = add(
        blank(), [("rapor.csv", b"a,b\n1,2\n"), ("görsel.png", b"\x89PNG....")],
        [{"description": "Ham veri", "relationship": "Data"}, {}],
    )
    assert report["added"] == 2 and report["signatures"] == 0 and not report["pdfa_broken"]
    items = by_name(saved)
    csv = items["rapor.csv"]
    assert csv["source"] == "embedded" and csv["size"] == 8 and csv["mime"] == "text/csv"
    assert csv["description"] == "Ham veri" and csv["relationship"] == "Data"
    assert csv["checksum"] == hashlib.md5(b"a,b\n1,2\n", usedforsecurity=False).hexdigest()
    assert csv["created"] and csv["modified"] and csv["readable"] and not csv["dangerous"]
    png = items["görsel.png"]
    assert png["mime"] == "image/png" and png["relationship"] is None
    assert listing(saved)["count"] == 2 and listing(blank())["count"] == 0


def test_af_relationship_goes_into_the_catalog_af_array():
    saved, _ = add(blank(), [("a.xml", b"<x/>"), ("b.bin", b"123")],
                   [{"relationship": "Source"}, {}])
    with pikepdf.open(io.BytesIO(saved)) as pdf:
        af = pdf.Root.AF
        assert len(af) == 1
        assert str(af[0].AFRelationship) == "/Source" and str(af[0].UF) == "a.xml"
        names = pikepdf.NameTree(pdf.Root.Names.EmbeddedFiles)
        assert sorted(names.keys()) == ["a.xml", "b.bin"]
        assert str(names["a.xml"].Type) == "/Filespec"
    deleted, _ = add(saved, [], delete=["a.xml"])
    with pikepdf.open(io.BytesIO(deleted)) as pdf:
        assert "/AF" not in pdf.Root  # the entry went away with its file
    with pytest.raises(PdfToolError):
        add(blank(), [("a", b"1")], [{"relationship": "Whatever"}])


def test_unknown_name_and_duplicate_names():
    saved, _ = add(blank(), [("a.txt", b"1")])
    again, _ = add(saved, [("a.txt", b"2"), ("A.TXT", b"3")])
    assert sorted(by_name(again)) == ["A-3.TXT", "a-2.txt", "a.txt"]
    with pytest.raises(PdfToolError) as caught:
        add(saved, [], delete=["yok.txt"])
    assert i18n.translate(str(caught.value), "en") == "Attachment not found: yok.txt"


def test_delete_rename_and_extract_round_trip():
    saved, _ = add(blank(), [("bir.txt", b"1"), ("iki.txt", b"22"), ("üç.txt", b"333")])
    changed, report = add(saved, [("dört.txt", b"4444")], [{"description": "yeni"}],
                          delete=["bir.txt"], renames={"iki.txt": "ikinci belge.txt"})
    assert (report["added"], report["deleted"], report["renamed"]) == (1, 1, 1)
    assert sorted(by_name(changed)) == ["dört.txt", "ikinci belge.txt", "üç.txt"]
    data, name, kind = att.extract_attachments(changed, ["ikinci belge.txt"])
    assert (data, name, kind) == (b"22", "ikinci belge.txt", "file")
    with pytest.raises(PdfToolError):
        add(changed, [], renames={"üç.txt": "dört.txt"})  # name already taken
    with pytest.raises(PdfToolError):
        add(changed, [])  # nothing to do


def test_delete_everything_leaves_no_empty_tree():
    saved, _ = add(blank(), [("a.txt", b"1")])
    empty, _ = add(saved, [], delete=["a.txt"])
    assert listing(empty)["count"] == 0
    with pikepdf.open(io.BytesIO(empty)) as pdf:
        assert "/EmbeddedFiles" not in pdf.Root.get("/Names", {})


def test_extract_zip_and_single(tmp_path):
    saved, _ = add(blank(), [("a.txt", b"first"), ("b.txt", b"second")])
    archive, name, kind = att.extract_attachments(saved, None)
    assert (name, kind) == ("attachments.zip", "zip")
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        files = {n: zipped.read(n) for n in zipped.namelist()}
    assert files == {"a.txt": b"first", "b.txt": b"second"}
    blob, _name, _kind = att.extract_attachments(saved, ["b.txt"], spool=True)
    assert blob.read() == b"second"
    blob.close()
    with pytest.raises(PdfToolError):
        att.extract_attachments(blank(), None)  # nothing to extract


def test_annotation_attachments_are_listed_extracted_and_removed():
    data = with_annotation_attachment()
    saved, _ = add(data, [("extra.txt", b"x")])
    items = by_name(saved)
    note = items["not.txt"]
    assert note["source"] == "annotation" and note["page"] == 2 and note["id"] == "annot:2:0"
    assert note["description"] == "bir not eki" and note["size"] == len(b"annotation bytes")
    assert items["extra.txt"]["source"] == "embedded"
    payload, name, _kind = att.extract_attachments(saved, ["annot:2:0"])
    assert payload == b"annotation bytes" and name == "not.txt"
    renamed, _ = add(saved, [], renames={"annot:2:0": "yeni.txt"})
    assert "yeni.txt" in by_name(renamed)
    gone, report = add(saved, [], delete=["annot:2:0"])
    assert report["deleted"] == 1 and sorted(by_name(gone)) == ["extra.txt"]
    with pikepdf.open(io.BytesIO(gone)) as pdf:
        assert len(pdf.pages[1].obj.Annots) == 0
    cleared, info = att.remove_all(saved)
    assert info["deleted"] == 2 and listing(bytes(cleared))["count"] == 0


# ───────────── Names ─────────────

@pytest.mark.parametrize(("raw", "safe"), [
    ("../../evil.txt", "evil.txt"),
    ("..\\..\\windows\\system32\\evil.dll", "evil.dll"),
    ("C:\\Users\\x\\rapor.pdf", "rapor.pdf"),
    ("/etc/passwd", "passwd"),
    ("CON", "_CON"),
    ("con.txt", "_con.txt"),
    ("NUL.tar.gz", "_NUL.tar.gz"),
    ("com1", "_com1"),
    ("LPT9.log", "_LPT9.log"),
    ("aux", "_aux"),
    ("  nokta.", "nokta"),
    ("a<b>:c|d?.txt", "a_b__c_d_.txt"),
    ("..", "attachment"),
    ("", "attachment"),
    (None, "attachment"),
    ("ş ğ ı İ.txt", "ş ğ ı İ.txt"),
    (".gitignore", "gitignore"),
    ("tab\tname\x00.txt", "tab_name_.txt"),
])
def test_safe_filename(raw, safe):
    assert att.safe_filename(raw) == safe


def test_very_long_names_are_capped_and_keep_the_extension():
    name = att.safe_filename("x" * 400 + ".pdf")
    assert len(name) <= att.MAX_NAME and name.endswith(".pdf")
    assert len(att.safe_filename("y" * 400)) <= att.MAX_NAME
    assert len(att.safe_filename("a." + "e" * 100)) <= att.MAX_NAME


def test_unique_names_are_case_insensitive():
    taken = set()
    assert [att.unique_name(n, taken) for n in ("a.txt", "A.TXT", "a.txt", "b")] == [
        "a.txt", "A-2.TXT", "a-3.txt", "b"]


def test_hostile_names_in_a_pdf_are_sanitised_when_extracting():
    with pikepdf.open(io.BytesIO(blank())) as pdf:
        names = pikepdf.NameTree.new(pdf)
        for key, content in (("../../evil.txt", b"1"), ("CON", b"2"), ("..\\x\\evil.txt", b"3")):
            stream = pdf.make_stream(content)
            spec = pdf.make_indirect(pikepdf.Dictionary(
                Type=pikepdf.Name.Filespec, F=pikepdf.String(key), UF=pikepdf.String(key),
                EF=pikepdf.Dictionary(F=stream)))
            names[key] = spec
        pdf.Root.Names = pikepdf.Dictionary(EmbeddedFiles=names.obj)
        out = io.BytesIO()
        pdf.save(out)
    hostile = out.getvalue()
    items = listing(hostile)["attachments"]
    assert sorted(item["safe_name"] for item in items) == ["_CON", "evil.txt", "evil.txt"]
    archive, _name, _kind = att.extract_attachments(hostile, None)
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        entries = zipped.namelist()
    assert sorted(entries) == ["_CON", "evil-2.txt", "evil.txt"]
    assert all("/" not in n and "\\" not in n and ".." not in n for n in entries)


@pytest.mark.parametrize("name", ["setup.exe", "a.JS", "x.bat", "x.cmd", "x.ps1", "x.vbs", "x.scr",
                                  "x.lnk", "x.hta", "x.jar", "x.msi", "x.com", "x.dll",
                                  "invoice.pdf.exe"])
def test_dangerous_types_are_flagged(name):
    saved, _ = add(blank(), [(name, b"MZ")])
    (item,) = listing(saved)["attachments"]
    assert item["dangerous"] is True and att.is_dangerous(item["safe_name"])


def test_harmless_types_are_not_flagged():
    names = ("a.pdf", "a.txt", "exe", "a.exe.txt")
    saved, _ = add(blank(), [(name, b"x") for name in names])
    assert not any(item["dangerous"] for item in listing(saved)["attachments"])


# ───────────── Limits, signatures, PDF/A ─────────────

def test_file_count_limit():
    with pytest.raises(PdfToolError) as caught:
        add(blank(), [(f"f{i}.txt", b"x") for i in range(att.MAX_FILES + 1)])
    assert i18n.translate(str(caught.value), "en") == "You can attach at most 50 files at once."
    many, _ = add(blank(), [(f"f{i}.txt", b"x") for i in range(att.MAX_FILES)])
    assert listing(many)["count"] == att.MAX_FILES


def test_signed_files_need_consent():
    signed = finish(make_form(), signature=True)
    with pytest.raises(PdfToolError) as caught:
        add(signed, [("a.txt", b"1")])
    assert "dijital imza" in str(caught.value) and i18n.known_message(str(caught.value))
    result, report = add(signed, [("a.txt", b"1")], allow_breaking_signatures=True)
    assert report["signatures"] == 1 and listing(result)["count"] == 1
    assert listing(signed)["signatures"] == 1
    with pytest.raises(PdfToolError):
        att.remove_all(signed)


def pdfa_file(part):
    with pikepdf.open(io.BytesIO(blank())) as pdf:
        xmp = (f'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/'
               f'02/22-rdf-syntax-ns#"><rdf:Description xmlns:pdfaid="http://www.aiim.org/pdfa/ns/'
               f'id/" pdfaid:part="{part}" pdfaid:conformance="B"/></rdf:RDF></x:xmpmeta>')
        metadata = pdf.make_stream(xmp.encode())
        metadata.Type, metadata.Subtype = pikepdf.Name.Metadata, pikepdf.Name.XML
        pdf.Root.Metadata = metadata
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


def test_pdfa_conformance_warning():
    two = pdfa_file(2)
    assert listing(two)["pdfa"] == "2B"
    _saved, report = add(two, [("a.xml", b"<x/>")])
    assert report["pdfa"] == "2B" and report["pdfa_broken"] is True
    three = pdfa_file(3)
    _saved, report = add(three, [("a.xml", b"<x/>")], [{"relationship": "Source"}])
    assert report["pdfa"] == "3B" and report["pdfa_broken"] is False
    assert listing(blank())["pdfa"] is None


def test_non_pdf_and_broken_attachment_streams():
    with pytest.raises(PdfToolError):
        att.list_attachments(b"not a pdf")
    data = with_annotation_attachment()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        annot = pdf.pages[1].obj.Annots[0]
        del annot.FS.EF  # a file spec without a stream
        out = io.BytesIO()
        pdf.save(out)
    (item,) = listing(out.getvalue())["attachments"]
    assert item["readable"] is False and item["size"] is None
    with pytest.raises(PdfToolError):
        att.extract_attachments(out.getvalue(), None)


# ───────────── API ─────────────

@pytest.fixture
def client():
    app.state.desktop = False
    before = set(spool.spool_files())
    with TestClient(app) as test_client:
        yield test_client
    assert set(spool.spool_files()) - before == set(), "temp files left behind"


def upload(data, name="rapor.pdf"):
    return ("file", (name, data, "application/pdf"))


def attach(*files):
    return [("files", (name, content, "application/octet-stream")) for name, content in files]


def test_endpoint_round_trip_in_both_languages(client):
    response = client.post(
        "/api/attachments/save",
        files=[upload(blank()), *attach(("../ek.txt", b"hello"), ("b.bin", b"\x00\x01"))],
        data={"metadata": json.dumps([{"description": "d", "relationship": "Supplement"}, {}])},
    )
    assert response.status_code == 200
    assert "rapor-ekli.pdf" in response.headers["content-disposition"]
    report = json.loads(response.headers["x-pavrelio-attachments"])
    assert report["added"] == 2 and report["pdfa_broken"] is False
    saved = response.content
    en = client.post("/api/attachments/save", files=[upload(blank()), *attach(("a.txt", b"1"))],
                     headers={"X-Lang": "en"})
    assert "rapor-with-attachments.pdf" in en.headers["content-disposition"]

    info = client.post("/api/attachments/list", files=[upload(saved)]).json()
    assert info["count"] == 2 and info["max_files"] == 50 and info["max_file_mb"] == 100
    ek = next(item for item in info["attachments"] if item["name"] == "ek.txt")
    assert ek["description"] == "d" and ek["relationship"] == "Supplement"

    document = client.post("/api/documents", files=[upload(saved)]).json()["id"]
    by_id = client.post("/api/attachments/list", data={"document_id": document}).json()
    assert by_id == info

    one = client.post("/api/attachments/extract", data={"document_id": document,
                                                        "names": json.dumps(["ek.txt"])})
    assert one.status_code == 200 and one.content == b"hello"
    assert one.headers["content-type"].startswith("application/octet-stream")
    assert 'filename="ek.txt"' in one.headers["content-disposition"]
    assert one.headers["content-disposition"].startswith("attachment")
    assert one.headers["x-content-type-options"] == "nosniff"
    everything = client.post("/api/attachments/extract",
                             data={"document_id": document, "all": "true"})
    assert "ekler.zip" in everything.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(everything.content)) as zipped:
        assert sorted(zipped.namelist()) == ["b.bin", "ek.txt"]
    english = client.post("/api/attachments/extract", files=[upload(saved)],
                          data={"all": "true"}, headers={"X-Lang": "en"})
    assert "rapor-attachments.zip" in english.headers["content-disposition"]

    removed = client.post(
        "/api/attachments/save", files=[upload(saved)],
        data={"delete": json.dumps(["ek.txt"]), "renames": json.dumps({"b.bin": "yeni.bin"})})
    assert removed.status_code == 200
    assert "rapor-duzenlenmis.pdf" in removed.headers["content-disposition"]
    assert sorted(by_name(removed.content)) == ["yeni.bin"]
    client.delete(f"/api/documents/{document}")


def test_endpoint_errors_are_translated(client):
    def fail(**kwargs):
        response = client.post("/api/attachments/save", headers={"X-Lang": "en"}, **kwargs)
        assert response.status_code == 422
        return response.json()["detail"]

    assert fail(files=[upload(blank())]) == "There is nothing to add, delete or rename."
    assert fail(files=[upload(blank())], data={"delete": "{"}) == "Invalid attachment details."
    assert fail(files=[upload(blank())], data={"delete": json.dumps(["x"])}) == \
        "Attachment not found: x"
    assert fail(files=[upload(blank()), *attach(("a", b"1"))],
                data={"metadata": json.dumps([{"relationship": "No"}])}) == \
        "Invalid attachment relationship."
    assert "digital signatures" in fail(files=[upload(finish(make_form(), signature=True)),
                                               *attach(("a", b"1"))])
    ok = client.post("/api/attachments/save",
                     files=[upload(finish(make_form(), signature=True)), *attach(("a", b"1"))],
                     data={"allow_breaking_signatures": "true"})
    assert ok.status_code == 200
    missing = client.post("/api/attachments/extract", files=[upload(blank())],
                          data={"names": "[]"}, headers={"X-Lang": "en"})
    assert missing.json()["detail"] == "Select at least one attachment."
    none = client.post("/api/attachments/extract", files=[upload(blank())], data={"all": "true"},
                       headers={"X-Lang": "en"})
    assert none.json()["detail"] == "This PDF has no attachments."


def test_endpoint_size_and_count_limits(client, monkeypatch):
    many = attach(*[(f"f{i}", b"x") for i in range(att.MAX_FILES + 1)])
    response = client.post("/api/attachments/save", files=[upload(blank()), *many],
                           headers={"X-Lang": "en"})
    assert response.status_code == 422 and "at most 50 files" in response.json()["detail"]

    monkeypatch.setattr(att, "MAX_FILE_BYTES", 1024)
    big = client.post("/api/attachments/save",
                      files=[upload(blank()), *attach(("big.bin", b"x" * 2048))],
                      headers={"X-Lang": "en"})
    assert big.status_code == 422
    assert big.json()["detail"] == "big.bin: an attached file can be at most 0 MB."
    monkeypatch.setattr(att, "MAX_FILE_BYTES", 100 * 1024 * 1024)

    monkeypatch.setattr(att, "MAX_TOTAL_BYTES", 3000)
    total = client.post("/api/attachments/save",
                        files=[upload(blank()), *attach(("a", b"x" * 2000), ("b", b"y" * 2000))])
    assert total.status_code == 422 and "toplamı" in total.json()["detail"]


def test_csrf_still_blocks_other_origins(client):
    for path in ("/api/attachments/save", "/api/attachments/list", "/api/attachments/extract"):
        evil = client.post(path, files=[upload(blank())], headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403
        same = client.post(path, files=[upload(blank())], headers={"Origin": "http://testserver"})
        assert same.status_code in {200, 422}
