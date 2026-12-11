"""Bookmarks: read, write, reorder, auto-generate (roadmap #35)."""

import io
import json

import pikepdf
import pytest
from fastapi.testclient import TestClient
from forms_helpers import finish, make_form
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from pavrelio import bookmarks_detect, bookmarks_service, i18n, spool
from pavrelio.app import app
from pavrelio.errors import PdfToolError

TURKISH = "Şükrü Çağlar ığ İÖ"


def node(title, page=None, children=(), **extra):
    result = {"title": title, "page": page, "view": "top", "open": False,
              "children": list(children)}
    result.update(extra)
    return result


def blank(pages=5):
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page(page_size=(200, 300))
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


def with_outline(pages=5):
    """A file whose outline was written by pikepdf: nesting, a closed item, a named destination,
    a /GoTo action, a URI action and a /GoToR action."""
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page(page_size=(200, 300))
        names = pikepdf.NameTree.new(pdf)
        names["kisim-2"] = pikepdf.Array([pdf.pages[1].obj, pikepdf.Name.XYZ, 10, 250, 0])
        pdf.Root.Names = pikepdf.Dictionary(Dests=names.obj)
        with pdf.open_outline() as outline:
            first = pikepdf.OutlineItem("Giriş", 0, "Fit")
            first.children.append(pikepdf.OutlineItem("Alt başlık", 0, "FitH", top=100))
            first.children.append(pikepdf.OutlineItem("Adlandırılmış", destination="kisim-2"))
            first.is_closed = False
            second = pikepdf.OutlineItem("İkinci bölüm", 2, "XYZ", left=10, top=200, zoom=1.5)
            second.children.append(pikepdf.OutlineItem("Gizli çocuk", 3))
            second.is_closed = True
            outline.root.extend([first, second])
        items = pdf.Root.Outlines
        goto = pdf.make_indirect(pikepdf.Dictionary(
            Title=pikepdf.String("GoTo eylemi"),
            A=pikepdf.Dictionary(S=pikepdf.Name.GoTo,
                                 D=pikepdf.Array([pdf.pages[4].obj, pikepdf.Name.Fit])),
        ))
        link = pdf.make_indirect(pikepdf.Dictionary(
            Title=pikepdf.String("Web"),
            A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String("https://example.org/a")),
        ))
        remote = pdf.make_indirect(pikepdf.Dictionary(
            Title=pikepdf.String("Başka dosya"),
            A=pikepdf.Dictionary(S=pikepdf.Name.GoToR, F=pikepdf.String("other.pdf"),
                                 D=pikepdf.Array([0, pikepdf.Name.Fit])),
        ))
        last = items.Last
        for extra in (goto, link, remote):
            extra.Parent = items
            last.Next = extra
            extra.Prev = last
            last = extra
        items.Last = last
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


def titles(nodes):
    return [(n["title"], titles(n["children"])) for n in nodes]


def read(data):
    return bookmarks_service.read_bookmarks(data)


def save(data, tree, **options):
    result, report = bookmarks_service.save_bookmarks(data, tree, **options)
    return bytes(result), report


# ───────────── Reading ─────────────

def test_reads_nesting_destinations_and_state():
    listing = read(with_outline())
    tree = listing["bookmarks"]
    assert listing["count"] == 8 and listing["pages"] == 5 and not listing["show_on_open"]
    assert [n["title"] for n in tree] == [
        "Giriş", "İkinci bölüm", "GoTo eylemi", "Web", "Başka dosya"]
    first, second, goto, web, remote = tree
    assert first["page"] == 1 and first["view"] == "fit" and first["open"] is True
    sub, named = first["children"]
    assert (sub["page"], sub["view"], sub["top"]) == (1, "fit-width", 100.0)
    assert (named["title"], named["page"], named["view"]) == ("Adlandırılmış", 2, "xyz")
    assert (named["top"], named["left"]) == (250.0, 10.0)  # zoom 0 means "keep", read as none
    assert named["zoom"] is None
    assert second["page"] == 3 and second["open"] is False and second["zoom"] == 1.5
    assert second["children"][0]["page"] == 4
    assert goto["page"] == 5 and goto["view"] == "fit"
    assert web["page"] is None and web["external"] == {"type": "uri", "uri": "https://example.org/a"}
    assert remote["page"] is None and remote["external"]["type"] == "other"
    assert remote["action_ref"]


def test_no_outline_and_style_flags():
    assert read(blank())["bookmarks"] == []
    with pikepdf.open(io.BytesIO(with_outline())) as pdf:
        item = pdf.Root.Outlines.First
        item.F = 3
        item.C = pikepdf.Array([1, 0, 0])
        out = io.BytesIO()
        pdf.save(out)
    first = read(out.getvalue())["bookmarks"][0]
    assert first["bold"] and first["italic"] and first["color"] == "#ff0000"


def test_loops_in_the_outline_do_not_hang():
    with pikepdf.open(io.BytesIO(with_outline())) as pdf:
        first = pdf.Root.Outlines.First
        first.Next.Next = first  # a cycle
        out = io.BytesIO()
        pdf.save(out)
    assert len(read(out.getvalue())["bookmarks"]) >= 2


# ───────────── Writing ─────────────

def test_round_trip_keeps_everything():
    original = with_outline()
    before = read(original)["bookmarks"]
    saved, report = save(original, before, show_on_open=None)
    after = read(saved)["bookmarks"]

    def strip(nodes):  # the kept action reference differs by object number
        return [{**n, "action_ref": bool(n["action_ref"]), "children": strip(n["children"])}
                for n in nodes]
    assert strip(after) == strip(before)
    assert report["bookmarks"] == 8
    with pikepdf.open(io.BytesIO(saved)) as pdf:
        remote = pdf.Root.Outlines.Last
        assert str(remote.A.S) == "/GoToR"  # the foreign action survives untouched
        assert str(remote.Title) == "Başka dosya"


def test_pypdf_reads_the_written_outline():
    tree = [
        node("Bölüm 1", 1, [node("Alt 1.1", 2), node("Alt 1.2", 3)], open=True),
        node("Bölüm 2", 4),
    ]
    saved, _ = save(blank(), tree)
    reader = PdfReader(io.BytesIO(saved))
    outline = reader.outline
    assert outline[0].title == "Bölüm 1" and reader.get_destination_page_number(outline[0]) == 0
    assert [(o.title, reader.get_destination_page_number(o)) for o in outline[1]] == [
        ("Alt 1.1", 1), ("Alt 1.2", 2)]
    assert outline[2].title == "Bölüm 2" and reader.get_destination_page_number(outline[2]) == 3


def test_open_closed_counts_and_links():
    tree = [
        node("A", 1, [node("A1", 1, [node("A1x", 1)], open=True), node("A2", 2)], open=True),
        node("B", 2, [node("B1", 2), node("B2", 3)], open=False),
        node("C", 3),
    ]
    saved, _ = save(blank(), tree)
    with pikepdf.open(io.BytesIO(saved)) as pdf:
        root = pdf.Root.Outlines
        assert int(root.Count) == 6  # visible: A, A1, A1x, A2, B, C (B's children are hidden)
        a, b, c = root.First, root.First.Next, root.First.Next.Next
        assert root.Last == c and a.Parent == root and c.Prev == b and b.Prev == a
        assert int(a.Count) == 3  # A1, A1x, A2 are visible below an open A
        assert int(b.Count) == -2  # closed: the two children are hidden
        assert "/Count" not in c
        assert a.First.Next.Title == "A2" and a.Last == a.First.Next
        assert int(a.First.Count) == 1


def test_turkish_titles_are_encoded_correctly():
    saved, _ = save(blank(), [node(TURKISH, 1), node("Çalışma planı", 1), node("Plain", 1)])
    with pikepdf.open(io.BytesIO(saved)) as pdf:
        first = pdf.Root.Outlines.First
        assert bytes(first.Title).startswith(b"\xfe\xff")  # UTF-16BE with a BOM
        assert str(first.Title) == TURKISH
        assert bytes(first.Next.Next.Title) == b"Plain"  # PDFDocEncoding, no BOM
    assert [o.title for o in PdfReader(io.BytesIO(saved)).outline] == [
        TURKISH, "Çalışma planı", "Plain"]


def test_views_become_destination_arrays():
    tree = [
        node("top", 1, view="top"),
        node("fit", 2, view="fit"),
        node("width", 3, view="fit-width", top=120),
        node("height", 4, view="fit-height", left=15),
        node("xyz", 5, view="xyz", top=50, left=20, zoom=2),
    ]
    saved, _ = save(blank(), tree)
    with pikepdf.open(io.BytesIO(saved)) as pdf:
        dests = []
        item = pdf.Root.Outlines.First
        while item is not None:
            dests.append([str(d) if i == 1 else d for i, d in enumerate(item.Dest)][1:])
            item = item.get("/Next")
    assert dests[0][0] == "/XYZ" and (float(dests[0][1]), float(dests[0][2])) == (0, 300)
    assert dests[0][3] is None  # "top" keeps the current zoom
    assert dests[1] == ["/Fit"]
    assert dests[2][0] == "/FitH" and float(dests[2][1]) == 120
    assert dests[3][0] == "/FitV" and float(dests[3][1]) == 15
    assert dests[4][0] == "/XYZ" and float(dests[4][3]) == 2
    again = read(saved)["bookmarks"]
    assert [n["view"] for n in again] == ["top", "fit", "fit-width", "fit-height", "xyz"]


def test_reorder_and_nest():
    saved, _ = save(with_outline(), read(with_outline())["bookmarks"])
    tree = read(saved)["bookmarks"]
    # move "İkinci bölüm" (with its child) into "Giriş", ahead of the others, and drop the rest
    first, second = tree[0], tree[1]
    first["children"].insert(0, second)
    reordered, _ = save(saved, [first])
    result = read(reordered)["bookmarks"]
    assert titles(result) == [("Giriş", [
        ("İkinci bölüm", [("Gizli çocuk", [])]), ("Alt başlık", []), ("Adlandırılmış", [])])]
    assert result[0]["children"][0]["open"] is False


def test_clear_removes_outline_and_page_mode():
    saved, _ = save(with_outline(), read(with_outline())["bookmarks"], show_on_open=True)
    assert read(saved)["show_on_open"]
    cleared, report = bookmarks_service.remove_bookmarks(saved)
    with pikepdf.open(io.BytesIO(bytes(cleared))) as pdf:
        assert "/Outlines" not in pdf.Root
        assert str(pdf.Root.get("/PageMode", "")) != "/UseOutlines"
    assert report["bookmarks"] == 0 and read(bytes(cleared))["bookmarks"] == []


def test_page_mode_flag():
    tree = [node("A", 1)]
    on, _ = save(blank(), tree, show_on_open=True)
    assert read(on)["show_on_open"]
    kept, _ = save(on, tree, show_on_open=None)  # leave the flag alone
    assert read(kept)["show_on_open"]
    off, _ = save(on, tree, show_on_open=False)
    assert not read(off)["show_on_open"]
    empty, _ = save(blank(), [], show_on_open=True)  # nothing to show
    assert not read(empty)["show_on_open"]


def test_unrelated_parts_are_untouched():
    data = finish(make_form(pages=2))
    saved, _ = save(data, [node("Form", 1)])
    with pikepdf.open(io.BytesIO(data)) as before, pikepdf.open(io.BytesIO(saved)) as after:
        assert len(before.pages) == len(after.pages)
        assert [str(f.T) for f in before.Root.AcroForm.Fields] == [
            str(f.T) for f in after.Root.AcroForm.Fields]


@pytest.mark.parametrize("tree", [
    "no", [1], [node("")], [node("   ")], [node("x", 9)], [node("x", 0)], [node("x", "a")],
    [node("x", 1, view="spin")], [node("x", 1, color="red")],
])
def test_invalid_trees_are_refused(tree):
    with pytest.raises(PdfToolError) as caught:
        save(blank(), tree)
    assert i18n.known_message(str(caught.value))


def test_limits():
    deep = node("d", 1)
    for _ in range(bookmarks_service.MAX_DEPTH + 2):
        deep = node("d", 1, [deep])
    with pytest.raises(PdfToolError):
        save(blank(), [deep])
    many = [node(f"n{i}", 1) for i in range(bookmarks_service.MAX_NODES + 1)]
    with pytest.raises(PdfToolError):
        save(blank(), many)


def test_signed_files_need_consent():
    signed = finish(make_form(), signature=True)
    with pytest.raises(PdfToolError) as caught:
        save(signed, [node("x", 1)])
    assert "dijital imza" in str(caught.value)
    assert i18n.known_message(str(caught.value))
    result, report = save(signed, [node("x", 1)], allow_breaking_signatures=True)
    assert report["signatures"] == 1 and read(result)["count"] == 1
    assert read(signed)["signatures"] == 1


# ───────────── Generated bookmarks ─────────────

def make_report(pages=4, header=True):
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=A4)
    for number in range(pages):
        if header:
            sheet.setFont("Helvetica", 9)
            sheet.drawString(72, 815, "Annual report 2025")  # running header
            sheet.drawString(72, 25, f"Page {number + 1}")
        sheet.setFont("Helvetica-Bold", 22)
        sheet.drawString(72, 760, f"Chapter {number + 1}")
        sheet.setFont("Helvetica-Bold", 15)
        sheet.drawString(72, 720, f"Section {number + 1}.1")
        sheet.setFont("Helvetica", 11)
        for line in range(10):
            sheet.drawString(72, 690 - line * 15, f"Body text line {line} on page {number + 1}.")
        sheet.setFont("Helvetica-Bold", 15)
        sheet.drawString(72, 500, f"Section {number + 1}.2")
        sheet.setFont("Helvetica", 11)
        for line in range(10):
            sheet.drawString(72, 470 - line * 15, f"More body text {line} on page {number + 1}.")
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def test_headings_become_a_nested_proposal():
    proposal = bookmarks_detect.propose_tree(make_report())
    tree = proposal["bookmarks"]
    assert proposal["body_size"] == 11.0
    assert [n["title"] for n in tree] == [f"Chapter {i}" for i in range(1, 5)]
    assert [(c["title"], c["page"]) for c in tree[1]["children"]] == [
        ("Section 2.1", 2), ("Section 2.2", 2)]
    assert tree[0]["page"] == 1 and tree[0]["view"] == "xyz" and tree[0]["top"] > 700
    assert proposal["count"] == 12
    # running header and page number are not headings
    flat = json.dumps(tree)
    assert "Annual report" not in flat and "Page 1" not in flat


def test_level_cap_and_page_range():
    one = bookmarks_detect.propose_tree(make_report(), max_levels=1)["bookmarks"]
    assert [n["title"] for n in one] == [f"Chapter {i}" for i in range(1, 5)]
    assert all(not n["children"] for n in one)
    part = bookmarks_detect.propose_tree(make_report(), pages="2-3")["bookmarks"]
    assert [n["title"] for n in part] == ["Chapter 2", "Chapter 3"]


def test_no_headings_is_a_clear_error():
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=A4)
    sheet.setFont("Helvetica", 11)
    for line in range(20):
        sheet.drawString(72, 780 - line * 15, f"Just a plain paragraph line number {line}.")
    sheet.showPage()
    sheet.save()
    with pytest.raises(PdfToolError) as caught:
        bookmarks_detect.propose_tree(buffer.getvalue())
    assert i18n.translate(str(caught.value), "en") == "No headings were found in this PDF."


def test_one_bookmark_per_page_or_group():
    every = bookmarks_service.page_bookmarks(5, 1, "Sayfa {n}")
    assert [(n["title"], n["page"]) for n in every] == [(f"Sayfa {i}", i) for i in range(1, 6)]
    grouped = bookmarks_service.page_bookmarks(5, 2, "Page {n}")
    assert [(n["title"], n["page"]) for n in grouped] == [
        ("Page 1–2", 1), ("Page 3–4", 3), ("Page 5–5", 5)]


# ───────────── API ─────────────

@pytest.fixture
def client():
    app.state.desktop = False
    before = set(spool.spool_files())
    with TestClient(app) as test_client:
        yield test_client
    assert set(spool.spool_files()) - before == set(), "temp files left behind"


def upload(data, name="rapor.pdf"):
    return {"file": (name, data, "application/pdf")}


def test_list_by_file_and_by_document(client):
    data = with_outline()
    by_file = client.post("/api/bookmarks/list", files=upload(data))
    assert by_file.status_code == 200 and by_file.json()["count"] == 8
    document = client.post("/api/documents", files=upload(data)).json()["id"]
    by_id = client.post("/api/bookmarks/list", data={"document_id": document})
    assert by_id.json() == by_file.json()
    client.delete(f"/api/documents/{document}")
    assert client.post("/api/bookmarks/list", data={"document_id": "nope"}).status_code == 422
    assert client.post("/api/bookmarks/list").status_code == 422


def test_save_endpoint_names_and_header_in_both_languages(client):
    tree = json.dumps([node("Bölüm", 1, [node("Alt", 2)], open=True)])
    tr = client.post("/api/bookmarks/save", files=upload(blank()),
                     data={"tree": tree, "show_on_open": "true"})
    assert tr.status_code == 200
    assert "rapor-yer-imli.pdf" in tr.headers["content-disposition"]
    assert json.loads(tr.headers["x-pavrelio-bookmarks"]) == {"bookmarks": 2, "signatures": 0}
    assert read(tr.content)["show_on_open"]
    en = client.post("/api/bookmarks/save", files=upload(blank()), data={"tree": tree},
                     headers={"X-Lang": "en"})
    assert "rapor-bookmarked.pdf" in en.headers["content-disposition"]
    removed = client.post("/api/bookmarks/save", files=upload(tr.content), data={"tree": "[]"},
                          headers={"X-Lang": "en"})
    assert "rapor-unbookmarked.pdf" in removed.headers["content-disposition"]


def test_save_endpoint_errors_are_translated(client):
    bad = client.post("/api/bookmarks/save", files=upload(blank()), data={"tree": "{oops"},
                      headers={"X-Lang": "en"})
    assert bad.status_code == 422 and bad.json()["detail"] == "Invalid bookmark list."
    page = client.post("/api/bookmarks/save", files=upload(blank()),
                       data={"tree": json.dumps([node("x", 99)])}, headers={"X-Lang": "en"})
    assert page.json()["detail"] == "Invalid bookmark page: 99"
    signed = client.post("/api/bookmarks/save", files=upload(finish(make_form(), signature=True)),
                         data={"tree": json.dumps([node("x", 1)])}, headers={"X-Lang": "en"})
    assert signed.status_code == 422 and "digital signatures" in signed.json()["detail"]
    allowed = client.post("/api/bookmarks/save", files=upload(finish(make_form(), signature=True)),
                          data={"tree": json.dumps([node("x", 1)]),
                                "allow_breaking_signatures": "true"})
    assert allowed.status_code == 200


def test_detect_endpoint(client):
    headings = client.post("/api/bookmarks/detect", files=upload(make_report()))
    assert headings.status_code == 200 and headings.json()["count"] == 12
    document = client.post("/api/documents", files=upload(make_report())).json()["id"]
    by_id = client.post("/api/bookmarks/detect", data={"document_id": document, "max_levels": "1"})
    assert by_id.json()["count"] == 4
    pages_tr = client.post("/api/bookmarks/detect", files=upload(blank()),
                           data={"mode": "pages", "every": "2"})
    assert [n["title"] for n in pages_tr.json()["bookmarks"]] == [
        "Sayfa 1–2", "Sayfa 3–4", "Sayfa 5–5"]
    pages_en = client.post("/api/bookmarks/detect", files=upload(blank()),
                           data={"mode": "pages"}, headers={"X-Lang": "en"})
    assert pages_en.json()["bookmarks"][0]["title"] == "Page 1"
    missing = client.post("/api/bookmarks/detect", files=upload(blank()), headers={"X-Lang": "en"})
    assert missing.status_code == 422
    assert missing.json()["detail"] == "No headings were found in this PDF."
    assert client.post("/api/bookmarks/detect", files=upload(blank()),
                       data={"mode": "magic"}).status_code == 422
    client.delete(f"/api/documents/{document}")


def test_csrf_still_blocks_other_origins(client):
    for path in ("/api/bookmarks/save", "/api/bookmarks/detect", "/api/bookmarks/list"):
        response = client.post(path, files=upload(blank()), headers={"Origin": "https://evil.example"})
        assert response.status_code == 403
        same = client.post(path, files=upload(blank()), headers={"Origin": "http://testserver"})
        assert same.status_code in {200, 422}
