"""Compare PDFs (roadmap #23): words, pages and pixels."""

import io
import json

import pikepdf
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from pavrelio import compare_service as compare
from pavrelio import i18n, workers
from pavrelio.app import app
from pavrelio.errors import PdfToolError

PAGE = (400, 500)


def make_doc(pages, picture=None, rotate=0):
    """``pages``: lists of text lines (a line per row); ``picture``: {page: (x, y, rgb)}."""
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=PAGE)
    if rotate:
        sheet = canvas.Canvas(buffer, pagesize=PAGE[::-1])
    for number, lines in enumerate(pages, start=1):
        sheet.setFont("Helvetica", 11)
        for row, line in enumerate(lines):
            if rotate:  # content turned so that it reads upright once the page is rotated by 90
                sheet.saveState()
                sheet.translate(54 + row * 16, 40)
                sheet.rotate(90)
                sheet.drawString(0, 0, line)
                sheet.restoreState()
            else:
                sheet.drawString(40, 460 - row * 16, line)
        if picture and number in picture:
            x, y, colour = picture[number]
            sheet.drawImage(ImageReader(Image.new("RGB", (60, 40), colour)), x, y, 120, 80)
        sheet.showPage()
    sheet.save()
    data = buffer.getvalue()
    if rotate:
        with pikepdf.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                page.Rotate = rotate
            out = io.BytesIO()
            pdf.save(out)
            data = out.getvalue()
    return data


BASE = [
    ["The quick brown fox jumps over the lazy dog", "Second line of the first page"],
    ["Page two begins here", "and continues with more words"],
]


def kinds(report):
    return [(c["kind"], c["page_old"], c["page_new"]) for c in report["changes"]]


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client


def test_identical_documents_have_no_changes():
    report = compare.compare_pdfs(make_doc(BASE), make_doc(BASE), "both")
    assert report["identical"] and report["changes"] == []
    assert report["summary"]["total"] == 0 and report["summary"]["words_old"] > 10
    assert [p["status"] for p in report["pairs"]] == ["same", "same"]


def test_changed_word_is_found_with_boxes_on_both_sides():
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    report = compare.compare_pdfs(make_doc(BASE), make_doc(new), "text")
    assert kinds(report) == [("changed", 1, 1)]
    change = report["changes"][0]
    assert change["old"][0]["text"] == "brown" and change["new"][0]["text"] == "red"
    (ox0, oy0, ox1, oy1), = change["old"][0]["boxes"]
    (nx0, ny0, nx1, ny1), = change["new"][0]["boxes"]
    assert 40 < ox0 < ox1 < 150 and 30 < oy0 < oy1 < 50  # first line: 500 - 460 + ...
    assert abs(oy0 - ny0) < 1 and nx0 == ox0
    assert report["summary"]["changed"] == 1 and report["pairs"][0]["status"] == "changed"


def test_insertions_and_deletions_name_their_pages():
    new = [
        ["The quick brown fox jumps over the dog", BASE[0][1]],  # "lazy" deleted on page 1
        ["Page two begins right here", "and continues with more words"],  # "right" inserted
    ]
    report = compare.compare_pdfs(make_doc(BASE), make_doc(new), "text")
    assert kinds(report) == [("deleted", 1, None), ("inserted", None, 2)]
    assert report["changes"][0]["old"][0]["text"] == "lazy"
    assert report["changes"][1]["new"][0]["text"] == "right"
    assert report["summary"]["deleted"] == 1 and report["summary"]["inserted"] == 1


def test_rewrapped_text_is_not_a_change():
    text = ("Lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor "
            "incididunt ut labore et dolore magna aliqua Ut enim ad minim veniam quis nostrud "
            "exercitation ullamco laboris nisi ut aliquip ex ea commodo consequat")
    words = text.split() * 4

    def wrap(width, per_page):
        lines, current = [], ""
        for word in words:
            if current and len(current) + len(word) + 1 > width:
                lines.append(current)
                current = word
            else:
                current = f"{current} {word}".strip()
        lines.append(current)
        return [lines[i:i + per_page] for i in range(0, len(lines), per_page)]

    old, new = make_doc(wrap(70, 4)), make_doc(wrap(38, 6))
    assert len(wrap(70, 4)) != len(wrap(38, 6))
    report = compare.compare_pdfs(old, new, "text")
    assert report["identical"], report["changes"]


def test_pages_added_and_removed():
    third = ["A brand new third page", "with its own text"]
    added = compare.compare_pdfs(make_doc(BASE), make_doc([*BASE, third]), "text")
    assert kinds(added) == [("page_added", None, 3)]
    assert added["summary"]["pages_added"] == 1 and added["summary"]["inserted"] == 0
    assert added["pairs"][-1] == {"old": None, "new": 3, "status": "added"}
    removed = compare.compare_pdfs(make_doc([*BASE, third]), make_doc(BASE), "text")
    assert kinds(removed) == [("page_removed", 3, None)]
    middle = compare.compare_pdfs(make_doc(BASE), make_doc([BASE[0], third, BASE[1]]), "text")
    assert kinds(middle) == [("page_added", None, 2)]
    assert [p["old"] for p in middle["pairs"]] == [1, None, 2]


def test_visual_only_change_is_caught_in_visual_mode():
    text = [["Same words on both versions"]]
    old = make_doc(text, picture={1: (50, 200, (200, 30, 30))})
    new = make_doc(text, picture={1: (230, 200, (200, 30, 30))})
    assert compare.compare_pdfs(old, new, "text")["identical"]
    for mode in ("visual", "both"):
        report = compare.compare_pdfs(old, new, mode)
        visual = [c for c in report["changes"] if c["kind"] == "visual"]
        assert visual and report["summary"]["visual"] == len(visual)
        boxes = [box for c in visual for box in c["new"][0]["boxes"]]
        assert any(box[0] < 60 and box[2] > 280 for box in boxes) or len(boxes) >= 2
        assert all(c["page_new"] == 1 for c in visual)
        left = [b for b in boxes if b[2] < 180]
        right = [b for b in boxes if b[0] > 200]
        assert left and right  # where it was and where it is now


def test_visual_mode_ignores_identical_pages_and_small_differences():
    old = make_doc(BASE, picture={1: (50, 200, (100, 100, 100))})
    assert compare.compare_pdfs(old, old, "visual")["identical"]
    slightly = make_doc(BASE, picture={1: (50, 200, (110, 100, 100))})
    assert compare.compare_pdfs(old, slightly, "visual", tolerance=40)["identical"]
    assert not compare.compare_pdfs(old, slightly, "visual", tolerance=2)["identical"]


def test_both_mode_does_not_report_text_changes_twice():
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    report = compare.compare_pdfs(make_doc(BASE), make_doc(new), "both")
    assert [c["kind"] for c in report["changes"]] == ["changed"]
    visual = compare.compare_pdfs(make_doc(BASE), make_doc(new), "visual")
    assert [c["kind"] for c in visual["changes"]] == ["visual"]


def test_page_range_and_size_change():
    new = [BASE[0], ["Page two begins here", "and ends with other words"]]
    only_first = compare.compare_pdfs(make_doc(BASE), make_doc(new), "text", "1")
    assert only_first["identical"] and only_first["old"]["compared"] == 1
    second = compare.compare_pdfs(make_doc(BASE), make_doc(new), "text", "2")
    assert kinds(second) == [("changed", 2, 2), ("changed", 2, 2)]
    bigger = io.BytesIO()
    with pikepdf.open(io.BytesIO(make_doc(BASE))) as pdf:
        pdf.pages[0].MediaBox = [0, 0, 500, 600]
        pdf.save(bigger)
    resized = compare.compare_pdfs(make_doc(BASE), bigger.getvalue(), "text")
    assert [c["kind"] for c in resized["changes"]] == ["size"]


def test_rotated_pages_report_displayed_boxes():
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    report = compare.compare_pdfs(make_doc(BASE, rotate=90), make_doc(new, rotate=90), "text")
    (x0, y0, x1, y1), = report["changes"][0]["new"][0]["boxes"]
    assert 40 < x0 < x1 < 120 and 30 < y0 < y1 < 60  # displayed: upright text, first line


def test_invalid_input():
    with pytest.raises(PdfToolError, match="Geçersiz karşılaştırma modu"):
        compare.compare_pdfs(make_doc(BASE), make_doc(BASE), "sideways")
    with pytest.raises(PdfToolError):
        compare.compare_pdfs(b"%PDF nope", make_doc(BASE), "text")


def test_many_pages_use_the_worker_pool(monkeypatch):
    pages = [[f"Page {n} has its own words", f"and line {n}"] for n in range(1, 10)]
    changed = [list(p) for p in pages]
    changed[6][0] = "Page 7 has different words"
    old, new = make_doc(pages), make_doc(changed)
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    serial = compare.compare_pdfs(old, new, "both")
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    before = workers.status()["parallel_jobs"]
    parallel = compare.compare_pdfs(old, new, "both")
    workers.shutdown(wait=True)
    assert workers.status()["parallel_jobs"] >= before + 2  # words and pixels
    assert parallel == serial
    assert {c["page_new"] for c in parallel["changes"]} == {7}


def test_report_pdf_opens_with_summary_and_highlights():
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    old_data, new_data = make_doc(BASE), make_doc(new)
    report = compare.compare_pdfs(old_data, new_data, "both")
    result = compare.build_report(new_data, report, "en")
    with pikepdf.open(io.BytesIO(result)) as pdf:
        assert len(pdf.pages) == 3  # summary + the two pages of the new document
        annots = pdf.pages[1].Annots
        assert [str(a.Subtype) for a in annots] == ["/Highlight"]
        assert "/AP" in annots[0] and float(annots[0].C[1]) > 0.5  # green
        assert len(pdf.pages[2].get("/Annots", [])) == 0
    document = pdfium.PdfDocument(result)
    try:
        text = document[0].get_textpage().get_text_range()
        assert "comparison report" in text.lower() and "brown" in text
        assert len(document) == 3
    finally:
        document.close()
    tr = compare.build_report(new_data, report, "tr")
    assert "karşılaştırma" in pdfium.PdfDocument(tr)[0].get_textpage().get_text_range()


def test_report_highlights_rotated_pages_in_the_right_place():
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    old_data, new_data = make_doc(BASE, rotate=90), make_doc(new, rotate=90)
    result = compare.build_report(
        new_data, compare.compare_pdfs(old_data, new_data, "text"), "en"
    )
    with pikepdf.open(io.BytesIO(result)) as pdf:
        rect = [float(v) for v in pdf.pages[1].Annots[0].Rect]
    assert rect[2] - rect[0] < 20 and 5 < rect[3] - rect[1] < 60  # user space: narrow and tall


# ───────────── API ─────────────

def post(client, url, old, new, lang=None, **data):
    headers = {"X-Lang": lang} if lang else {}
    return client.post(
        url,
        files={"old": ("eski.pdf", old, "application/pdf"),
               "new": ("yeni.pdf", new, "application/pdf")},
        data={k: str(v) for k, v in data.items()},
        headers=headers,
    )


def test_compare_endpoint(client):
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    response = post(client, "/api/compare", make_doc(BASE), make_doc(new), mode="text")
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["changed"] == 1 and body["mode"] == "text"
    assert body["changes"][0]["new"][0]["text"] == "red"
    default = post(client, "/api/compare", make_doc(BASE), make_doc(BASE)).json()
    assert default["identical"] and default["mode"] == "both"


def test_compare_endpoint_uses_registered_documents(client):
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    ids = []
    for data in (make_doc(BASE), make_doc(new)):
        ids.append(client.post("/api/documents",
                               files={"file": ("d.pdf", data, "application/pdf")}).json()["id"])
    response = client.post("/api/compare", data={"old_id": ids[0], "new_id": ids[1],
                                                 "mode": "text"})
    assert response.json()["summary"]["changed"] == 1
    assert client.post("/api/compare", data={"old_id": "x", "new_id": ids[1]}).status_code == 422
    assert client.post("/api/compare").status_code == 422


def test_compare_errors_are_translated(client):
    response = post(client, "/api/compare", make_doc(BASE), make_doc(BASE), lang="en",
                    mode="sideways")
    assert response.status_code == 422 and response.json()["detail"] == "Invalid comparison mode."
    broken = post(client, "/api/compare", b"junk", make_doc(BASE), lang="en")
    assert broken.status_code == 422


def test_report_endpoint_and_filenames(client):
    new = [["The quick red fox jumps over the lazy dog", BASE[0][1]], BASE[1]]
    response = post(client, "/api/compare/report", make_doc(BASE), make_doc(new), mode="both")
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    assert "yeni-karsilastirma.pdf" in response.headers["content-disposition"]
    with pikepdf.open(io.BytesIO(response.content)) as pdf:
        assert len(pdf.pages) == 3
    english = post(client, "/api/compare/report", make_doc(BASE), make_doc(new), lang="en")
    assert "yeni-comparison.pdf" in english.headers["content-disposition"]


def test_compare_keeps_the_csrf_guard(client):
    blocked = post(client, "/api/compare", make_doc(BASE), make_doc(BASE))
    assert blocked.status_code == 200
    cross = client.post(
        "/api/compare", files={"old": ("a.pdf", make_doc(BASE), "application/pdf"),
                               "new": ("b.pdf", make_doc(BASE), "application/pdf")},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert cross.status_code == 403


def test_compare_is_limited_per_file(client, monkeypatch):
    import pavrelio.app as application

    monkeypatch.setattr(application, "MEMORY_BOUND_LIMIT", 500)
    response = post(client, "/api/compare", make_doc(BASE), make_doc(BASE), lang="en")
    assert response.status_code == 422 and "up to" in response.json()["detail"]


def test_messages_and_suffix_have_english():
    assert i18n.suffix("karsilastirma", "en") == "comparison"
    for message in (compare.INVALID_MODE, compare.TOO_LARGE, compare.NOTHING_TO_COMPARE):
        assert i18n.known_message(message) and i18n.translate(message, "en") != message
    json.dumps(compare.compare_pdfs(make_doc(BASE), make_doc(BASE)))  # plain JSON data
