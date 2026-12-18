"""Batch processing: one tool applied to many files in a background job."""

import json
import threading
import time
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from forms_helpers import make_form
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from scan_synth import blank_scan, pdf_from_images, scanned, text_page

from pavrelio import batch_service, browser, ghostscript, i18n, office, spool
from pavrelio.app import app, batches, results
from pavrelio.batch_service import OPERATIONS, Operation, Produced
from pavrelio.errors import PdfToolError
from pavrelio.ocr import find_tesseract
from pavrelio.security_service import encrypt_pdf

INVALID_EN = "The file is not a valid, readable PDF."


def make_pdf(pages: int = 2, text: str = "") -> bytes:
    output = BytesIO()
    if text:
        sheet = canvas.Canvas(output, pagesize=(200, 260))
        for _ in range(pages):
            sheet.drawString(20, 200, text)
            sheet.showPage()
        sheet.save()
        return output.getvalue()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=260)
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def client():
    app.state.desktop = False
    before = set(spool.spool_files())
    with TestClient(app) as test_client:
        yield test_client
        batches.clear()
    app.state.desktop = False
    results.clear()
    assert set(spool.spool_files()) - before == set(), "temp files left behind"


def start(client, operation, files, options=None, lang=None):
    headers = {"X-Lang": lang} if lang else {}
    return client.post(
        "/api/batch",
        files=[("files", (name, data, "application/pdf")) for name, data in files],
        data={"operation": operation, "options": json.dumps(options or {})},
        headers=headers,
    )


def wait(client, job_id, states=("done", "cancelled", "failed"), timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/api/batch/{job_id}").json()
        if body["state"] in states:
            return body
        time.sleep(0.03)
    raise AssertionError(f"job did not reach {states}: {body}")


def run(client, operation, files, options=None, lang=None):
    response = start(client, operation, files, options, lang)
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    status = wait(client, job_id)
    return job_id, status


def result_zip(client, job_id, lang=None):
    response = client.get(
        f"/api/batch/{job_id}/result", headers={"X-Lang": lang} if lang else {}
    )
    assert response.status_code == 200
    return response, ZipFile(BytesIO(response.content))


def three():
    return [("A.pdf", make_pdf(1)), ("B.pdf", make_pdf(2)), ("C.pdf", make_pdf(3))]


# ───────────── Every operation, end to end ─────────────

def _pdf_of(archive, name):
    return PdfReader(BytesIO(archive.read(name)))


def check_compress(archive, names):
    assert names == ["A-sikistirilmis.pdf", "B-sikistirilmis.pdf", "C-sikistirilmis.pdf"]
    assert len(_pdf_of(archive, names[1]).pages) == 2


def check_protect(archive, names):
    assert names[0] == "A-korumali.pdf"
    assert _pdf_of(archive, names[0]).is_encrypted


def check_repair(archive, names):
    assert names[0] == "A-onarildi.pdf"
    assert len(_pdf_of(archive, names[0]).pages) == 1


def check_crop(archive, names):
    assert names[0] == "A-kirpildi.pdf"
    box = _pdf_of(archive, names[0]).pages[0].cropbox
    assert round(float(box.width)) == round(200 - 20 * 72 / 25.4)


def check_stamp(archive, names):
    assert names[0] == "A-numarali.pdf"
    assert "1" in _pdf_of(archive, names[0]).pages[0].extract_text()


def check_metadata(archive, names):
    assert names[0] == "A.pdf"  # the single-file tool keeps the name too
    assert _pdf_of(archive, "B.pdf").metadata.title == "Doc B"


def check_rotate(archive, names):
    assert names[0] == "A-dondurulmus.pdf"
    assert [page.rotation for page in _pdf_of(archive, names[1]).pages] == [90, 90]


def check_images(archive, names):
    assert names[0] == "A-gorsel.png"  # one page: one image
    assert names[1] == "B-gorseller.zip"
    assert archive.read(names[0])[:4] == b"\x89PNG"


def check_extract(archive, names):
    assert names[0] == "A-metin.txt"
    assert "Merhaba" in archive.read(names[0]).decode("utf-8")


def check_ocr(archive, names):
    assert names[0] == "A-ocr.pdf"
    assert len(_pdf_of(archive, names[0]).pages) == 1


def check_office(archive, names):
    assert names == ["tablo.pdf"]
    assert PdfReader(BytesIO(archive.read("tablo.pdf"))).pages


def check_html(archive, names):
    assert names == ["sayfa.pdf"]
    assert PdfReader(BytesIO(archive.read("sayfa.pdf"))).pages


def check_scan(archive, names):
    assert names[0] == "A-iyilestirilmis.pdf"
    assert len(_pdf_of(archive, names[0]).pages) == 1  # the blank page is gone


def check_unlock(archive, names):
    assert names[0] == "A-parolasiz.pdf"
    assert not _pdf_of(archive, names[0]).is_encrypted


def check_pdfa(archive, names):
    assert names == ["A-pdfa.pdf"]
    assert _pdf_of(archive, names[0]).pages


# operation -> (options, input factory, checker)
def check_flatten(archive, names):
    import pikepdf
    assert names == ["F-duzlestirildi.pdf"]
    with pikepdf.open(BytesIO(archive.read(names[0]))) as pdf:
        assert "/AcroForm" not in pdf.Root


def check_powerpoint(archive, names):
    from pptx import Presentation
    assert names == ["A.pptx"]
    assert len(Presentation(BytesIO(archive.read("A.pptx"))).slides) == 2


def check_bookmarks_auto(archive, names):
    from test_bookmarks import read
    assert names == ["R-yer-imli.pdf"]
    listing = read(archive.read(names[0]))
    assert [n["title"] for n in listing["bookmarks"]][:2] == ["Chapter 1", "Chapter 2"]
    assert listing["show_on_open"]


def check_bookmarks_remove(archive, names):
    from test_bookmarks import read
    assert names == ["O-yer-imsiz.pdf"]
    assert read(archive.read(names[0]))["bookmarks"] == []


def check_attachments_remove(archive, names):
    from test_attachments import listing
    assert names == ["E-eksiz.pdf"]
    assert listing(archive.read(names[0]))["count"] == 0


def _report_pdf():
    from test_bookmarks import make_report
    return make_report(3)


def _bookmarked_pdf():
    from test_bookmarks import node, save, with_outline
    return save(with_outline(), [node("Eski", 1)])[0]


def _pdf_with_attachment():
    from test_attachments import add, blank
    return add(blank(), [("a.txt", b"hello")])[0]


CASES = {
    "bookmarks-auto": (
        {"max_levels": 2},
        lambda: [("R.pdf", _report_pdf())],
        check_bookmarks_auto,
    ),
    "bookmarks-remove": ({}, lambda: [("O.pdf", _bookmarked_pdf())], check_bookmarks_remove),
    "attachments-remove": ({}, lambda: [("E.pdf", _pdf_with_attachment())],
                           check_attachments_remove),
    "compress": ({"level": "strong"}, three, check_compress),
    "protect": ({"user_password": "pw"}, three, check_protect),
    "unlock": (
        {"password": "pw"},
        lambda: [("A.pdf", bytes(encrypt_pdf(make_pdf(1), "pw")))],
        check_unlock,
    ),
    "repair": ({}, three, check_repair),
    "crop": ({"mode": "margins", "left": 10, "right": 10}, three, check_crop),
    "stamp": ({"page_numbers": True}, three, check_stamp),
    "metadata": ({"title": "Doc {name}"}, three, check_metadata),
    "rotate": ({"angle": 90}, three, check_rotate),
    "images": ({"format": "png", "dpi": 72}, three, check_images),
    "extract": (
        {"mode": "text"},
        lambda: [("A.pdf", make_pdf(1, "Merhaba")), ("B.pdf", make_pdf(1, "Hello"))],
        check_extract,
    ),
    "ocr": ({"languages": "eng", "mode": "all"}, lambda: [("A.pdf", make_pdf(1))], check_ocr),
    "office": ({}, lambda: [("tablo.csv", b"a,b\n1,2\n")], check_office),
    "html": (
        {"paper": "a4", "margins": "narrow"},
        lambda: [("sayfa.html", b"<!doctype html><meta charset=utf-8><h1>Merhaba</h1>")],
        check_html,
    ),
    "scan": (
        {"remove_blank": True, "enhance": True, "mode": "bw", "dpi": 150},
        lambda: [("A.pdf", pdf_from_images([scanned(text_page()), blank_scan()]))],
        check_scan,
    ),
    "pdfa": ({"level": "2b"}, lambda: [("A.pdf", make_pdf(1))], check_pdfa),
    "flatten": ({}, lambda: [("F.pdf", make_form())], check_flatten),
    "powerpoint": (
        {"mode": "editable", "dpi": 72},
        lambda: [("A.pdf", make_pdf(2, "Merhaba"))],
        check_powerpoint,
    ),
}


def test_registry_is_covered_by_the_cases():
    assert set(CASES) == set(OPERATIONS)


@pytest.mark.parametrize("operation", sorted(CASES))
def test_every_operation_end_to_end(client, operation):
    if operation == "ocr" and find_tesseract() is None:
        pytest.skip("Tesseract is not installed")
    if operation == "pdfa":
        ghostscript.find_ghostscript(refresh=True)
        if ghostscript.find_ghostscript() is None:
            pytest.skip("Ghostscript is not installed")
    if operation == "office":
        office.find_soffice(refresh=True)
        if office.find_soffice() is None:
            pytest.skip("LibreOffice is not installed")
    if operation == "html":
        browser.find_browser(refresh=True)
        if browser.find_browser() is None:
            pytest.skip("No Chromium-based browser is installed")
    options, files, check = CASES[operation]
    job_id, status = run(client, operation, files(), options)
    assert status["state"] == "done", status
    assert status["failed"] == 0, status
    _response, archive = result_zip(client, job_id)
    names = [name for name in archive.namelist() if name != "rapor.txt"]
    assert "rapor.txt" in archive.namelist()
    check(archive, names)
    assert client.delete(f"/api/batch/{job_id}").status_code == 204


def test_each_operation_has_localized_zip_names():
    for operation in OPERATIONS.values():
        assert batch_service.zip_name(operation, "tr").startswith("toplu-")
        assert batch_service.zip_name(operation, "en").startswith("batch-")
        assert operation.names[0] and operation.names[1]


# ───────────── Status, names, report ─────────────

def test_status_shape_and_result_names(client):
    job_id, status = run(client, "compress", three())
    assert set(status) >= {"state", "total", "done", "failed", "current", "items"}
    assert status["state"] == "done"
    assert (status["total"], status["done"], status["failed"]) == (3, 3, 0)
    assert status["current"] is None
    first = status["items"][0]
    assert first["name"] == "A.pdf" and first["state"] == "done"
    assert first["output_name"] == "A-sikistirilmis.pdf" and first["size"] > 0
    assert "error" not in first
    response, archive = result_zip(client, job_id)
    assert "toplu-sikistir.zip" in response.headers["content-disposition"]
    assert response.headers["content-type"] == "application/zip"
    report = archive.read("rapor.txt").decode("utf-8")
    assert "A.pdf -> A-sikistirilmis.pdf" in report and "Toplu işlem raporu" in report


def test_names_are_localized_in_english(client):
    job_id, status = run(client, "compress", three(), lang="en")
    assert status["items"][0]["output_name"] == "A-compressed.pdf"
    response, archive = result_zip(client, job_id, lang="en")
    assert "batch-compress.zip" in response.headers["content-disposition"]
    assert sorted(archive.namelist()) == [
        "A-compressed.pdf", "B-compressed.pdf", "C-compressed.pdf", "report.txt",
    ]
    assert "Batch report" in archive.read("report.txt").decode("utf-8")


def test_duplicate_names_are_numbered(client):
    files = [("Rapor.pdf", make_pdf(1)), ("rapor.pdf", make_pdf(2)), ("Rapor.pdf", make_pdf(3))]
    job_id, status = run(client, "repair", files)
    assert [item["output_name"] for item in status["items"]] == [
        "Rapor-onarildi.pdf", "rapor-onarildi-2.pdf", "Rapor-onarildi-3.pdf",
    ]
    _response, archive = result_zip(client, job_id)
    assert len(archive.namelist()) == 4
    assert len(PdfReader(BytesIO(archive.read("rapor-onarildi-2.pdf"))).pages) == 2


def test_unique_entry_helper():
    taken: set[str] = set()
    assert batch_service.unique_entry("a.pdf", taken) == "a.pdf"
    assert batch_service.unique_entry("A.PDF", taken) == "A-2.PDF"
    assert batch_service.unique_entry("noext", taken) == "noext"
    assert batch_service.unique_entry("noext", taken) == "noext-2"


def test_path_like_upload_names_are_reduced_to_the_base_name(client):
    _job, status = run(client, "repair", [("C:\\Users\\x\\Evrak.pdf", make_pdf(1))])
    assert status["items"][0]["name"] == "Evrak.pdf"


# ───────────── Failures ─────────────

def test_a_failing_file_does_not_stop_the_others(client):
    files = [("a.pdf", make_pdf(1)), ("bozuk.pdf", b"not a pdf"), ("c.pdf", make_pdf(1))]
    job_id, status = run(client, "compress", files)
    assert status["state"] == "done"
    assert (status["done"], status["failed"]) == (3, 1)
    states = [item["state"] for item in status["items"]]
    assert states == ["done", "failed", "done"]
    assert status["items"][1]["error"] == "Dosya geçerli veya okunabilir bir PDF değil."
    _response, archive = result_zip(client, job_id)
    assert sorted(archive.namelist()) == [
        "a-sikistirilmis.pdf", "c-sikistirilmis.pdf", "rapor.txt",
    ]
    report = archive.read("rapor.txt").decode("utf-8")
    assert "[HATA] bozuk.pdf: Dosya geçerli veya okunabilir bir PDF değil." in report


def test_item_errors_are_localized(client):
    files = [("bozuk.pdf", b"nope"), ("ok.pdf", make_pdf(1))]
    job_id, status = run(client, "repair", files, lang="en")
    assert status["items"][0]["error"] == INVALID_EN
    _response, archive = result_zip(client, job_id, lang="en")
    assert f"[FAILED] bozuk.pdf: {INVALID_EN}" in archive.read("report.txt").decode("utf-8")


def test_wrong_password_is_reported_per_file(client):
    locked = bytes(encrypt_pdf(make_pdf(1), "right"))
    _job, status = run(client, "unlock", [("l.pdf", locked)], {"password": "wrong"}, lang="en")
    assert status["items"][0]["error"] == "Incorrect password. Please try again."


def test_unexpected_errors_do_not_leak_details(client, monkeypatch):
    def boom(*_args):
        raise RuntimeError("secret internals C:\\x\\y")

    monkeypatch.setitem(
        OPERATIONS, "repair",
        Operation("repair", "pdf", frozenset(), lambda _o: None, boom, names=("onar", "repair")),
    )
    _job, status = run(client, "repair", [("a.pdf", make_pdf(1))])
    assert status["items"][0]["error"] == "Bu dosya işlenemedi."
    assert "secret" not in json.dumps(status)


def test_oversize_file_fails_only_that_item(client, monkeypatch):
    monkeypatch.setattr(batch_service, "MEMORY_BOUND_LIMIT", 3000)
    big = make_pdf(1) + b"\n%" + b"x" * 5000
    _job, status = run(
        client, "stamp", [("big.pdf", big), ("ok.pdf", make_pdf(1))],
        {"page_numbers": True}, lang="en",
    )
    assert status["items"][0]["state"] == "failed"
    assert status["items"][0]["error"].startswith("This tool works with files up to")
    assert status["items"][1]["state"] == "done"


def test_non_office_file_fails_only_that_item(client):
    office.find_soffice(refresh=True)
    if office.find_soffice() is None:
        pytest.skip("LibreOffice is not installed")
    response = client.post(
        "/api/batch",
        files=[("files", ("x.exe", b"MZ", "application/octet-stream")),
               ("files", ("t.csv", b"a,b\n1,2\n", "text/csv"))],
        data={"operation": "office", "options": "{}"},
        headers={"X-Lang": "en"},
    )
    status = wait(client, response.json()["job_id"])
    assert status["items"][0]["state"] == "failed"
    assert "supported Office format" in status["items"][0]["error"]
    assert status["items"][1]["state"] == "done"


# ───────────── Option handling ─────────────

def test_metadata_only_changes_the_given_fields(client):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Author": "Keep Me"})
    buffer = BytesIO()
    writer.write(buffer)
    job_id, _status = run(
        client, "metadata", [("Plan.pdf", buffer.getvalue())], {"title": "{name} / {name}"}
    )
    _response, archive = result_zip(client, job_id)
    info = PdfReader(BytesIO(archive.read("Plan.pdf"))).metadata
    assert info.title == "Plan / Plan" and info.author == "Keep Me"


def test_rotate_adds_to_the_existing_rotation():
    source = PdfWriter()
    page = source.add_blank_page(width=100, height=100)
    page.rotate(90)
    buffer = BytesIO()
    source.write(buffer)
    result = batch_service.rotate_pdf(buffer.getvalue(), 270, spool_result=False)
    assert PdfReader(BytesIO(result)).pages[0].rotation == 0
    with pytest.raises(PdfToolError):
        batch_service.prepare("rotate", {"angle": 45})


@pytest.mark.parametrize(
    ("operation", "options", "english"),
    [
        ("nope", {}, "Invalid batch operation."),
        ("protect", {}, "The open password cannot be empty."),
        ("rotate", {"angle": 45}, "Invalid rotation angle: 45"),
        ("compress", {"level": "x"}, "Invalid compression level."),
        ("metadata", {"title": "  "}, "Enter at least one document property to update."),
        ("stamp", {}, "Choose page numbers or a watermark."),
        ("extract", {"mode": "x"}, "Invalid extraction mode."),
    ],
)
def test_invalid_options_are_refused_before_anything_runs(client, operation, options, english):
    response = start(client, operation, [("a.pdf", make_pdf(1))], options, lang="en")
    assert response.status_code == 422
    assert response.json()["detail"] == english
    assert batches._jobs == {}  # noqa: SLF001


def test_options_must_be_a_json_object(client):
    response = client.post(
        "/api/batch",
        files=[("files", ("a.pdf", make_pdf(1), "application/pdf"))],
        data={"operation": "repair", "options": "[1,2"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Geçersiz toplu işlem ayarları."
    response = start(client, "repair", [("a.pdf", make_pdf(1))], [1, 2])
    assert response.status_code == 422


def test_unknown_option_keys_are_ignored(client):
    _job, status = run(client, "repair", [("a.pdf", make_pdf(1))], {"password": "x", "zzz": 1})
    assert status["state"] == "done"


def test_passwords_never_appear_in_the_status(client):
    job_id, status = run(client, "protect", three(), {"user_password": "TopSecret-123"})
    assert "TopSecret" not in json.dumps(status)
    assert batches.get(job_id).params is not None  # kept only until the job is deleted
    client.delete(f"/api/batch/{job_id}")


# ───────────── Limits ─────────────

def test_file_count_limit(client, monkeypatch):
    assert batch_service.MAX_FILES == 200
    assert batch_service.MAX_TOTAL_BYTES == 20 * 1024 ** 3
    monkeypatch.setattr(batch_service, "MAX_FILES", 3)
    response = start(client, "repair", [(f"{i}.pdf", make_pdf(1)) for i in range(4)], lang="en")
    assert response.status_code == 422
    assert response.json()["detail"] == "A batch can contain at most 3 files."
    ok = start(client, "repair", [(f"{i}.pdf", make_pdf(1)) for i in range(3)])
    assert ok.status_code == 200
    wait(client, ok.json()["job_id"])


def test_total_size_limit_cleans_up(client, monkeypatch):
    monkeypatch.setattr(batch_service, "MAX_TOTAL_BYTES", 1024 ** 3)
    file = make_pdf(1)
    monkeypatch.setattr(batch_service, "MAX_TOTAL_BYTES", len(file) * 2 + 10)
    response = start(client, "repair", [(f"{i}.pdf", file) for i in range(3)], lang="en")
    assert response.status_code == 422
    assert response.json()["detail"].startswith("The total size of a batch can be at most")
    assert batches._jobs == {}  # noqa: SLF001
    # the client fixture asserts that the uploaded copies were deleted again


def test_request_size_header_limit_matches_the_batch_total():
    from pavrelio import app as app_module

    assert batch_service.MAX_TOTAL_BYTES // app_module.MAX_FILE_SIZE == 10


# ───────────── Queue, cancel ─────────────

class Gate:
    """A fake operation whose files wait until the test lets them go."""

    def __init__(self, monkeypatch):
        self.release = threading.Event()
        self.started = threading.Event()
        self.seen: list[str] = []
        monkeypatch.setitem(
            OPERATIONS, "slow",
            Operation("slow", "pdf", frozenset(), lambda _o: None, self._run,
                      names=("yavas", "slow")),
        )

    def _run(self, _blob, name, _params, _lang):
        self.seen.append(name)
        self.started.set()
        assert self.release.wait(30)
        return Produced(b"%PDF-fake", "pdf", "korumali")


def test_cancel_stops_before_the_next_file(client, monkeypatch):
    gate = Gate(monkeypatch)
    response = start(client, "slow", [(f"{i}.pdf", make_pdf(1)) for i in range(4)])
    job_id = response.json()["job_id"]
    assert gate.started.wait(10)
    running = client.get(f"/api/batch/{job_id}").json()
    assert running["state"] == "running" and running["current"] == "0.pdf"
    assert running["items"][0]["state"] == "running"
    assert client.get(f"/api/batch/{job_id}/result").status_code == 422  # not finished yet
    assert client.post(f"/api/batch/{job_id}/cancel").status_code == 200
    gate.release.set()
    status = wait(client, job_id)
    assert status["state"] == "cancelled"
    assert [item["state"] for item in status["items"]] == [
        "done", "cancelled", "cancelled", "cancelled",
    ]
    assert gate.seen == ["0.pdf"]
    _response, archive = result_zip(client, job_id)
    assert sorted(archive.namelist()) == ["0-korumali.pdf", "rapor.txt"]
    assert "[İPTAL] 1.pdf" in archive.read("rapor.txt").decode("utf-8")


def test_queue_limit_and_order(client, monkeypatch):
    gate = Gate(monkeypatch)
    first = start(client, "slow", [("1.pdf", make_pdf(1))]).json()["job_id"]
    assert gate.started.wait(10)
    queued = [
        start(client, "slow", [(f"q{i}.pdf", make_pdf(1))]).json()["job_id"] for i in range(3)
    ]
    states = [client.get(f"/api/batch/{job}").json() for job in queued]
    assert [body["state"] for body in states] == ["queued"] * 3
    assert [body["position"] for body in states] == [1, 2, 3]
    full = start(client, "slow", [("x.pdf", make_pdf(1))], lang="en")
    assert full.status_code == 422
    assert full.json()["detail"] == "The batch queue is full; wait for one to finish."
    assert start(client, "slow", [("x.pdf", make_pdf(1))]).json()["detail"].startswith(
        "Toplu işlem kuyruğu dolu"
    )
    gate.release.set()
    for job in [first, *queued]:
        assert wait(client, job)["state"] == "done"
    assert gate.seen == ["1.pdf", "q0.pdf", "q1.pdf", "q2.pdf"]
    # a slot is free again
    assert start(client, "slow", [("y.pdf", make_pdf(1))]).status_code == 200


def test_cancelling_a_queued_job(client, monkeypatch):
    gate = Gate(monkeypatch)
    first = start(client, "slow", [("1.pdf", make_pdf(1))]).json()["job_id"]
    assert gate.started.wait(10)
    queued = start(client, "slow", [("q.pdf", make_pdf(1))]).json()["job_id"]
    body = client.post(f"/api/batch/{queued}/cancel").json()
    assert body["state"] == "cancelled" and body["items"][0]["state"] == "cancelled"
    gate.release.set()
    assert wait(client, first)["state"] == "done"
    assert "q.pdf" not in gate.seen
    _response, archive = result_zip(client, queued)
    assert archive.namelist() == ["rapor.txt"]


# ───────────── Cleanup ─────────────

def test_delete_removes_everything(client):
    job_id, _status = run(client, "compress", three())
    assert client.get(f"/api/batch/{job_id}").status_code == 200
    assert client.delete(f"/api/batch/{job_id}").status_code == 204
    assert client.get(f"/api/batch/{job_id}").status_code == 404
    assert client.get(f"/api/batch/{job_id}/result").status_code == 404
    assert client.get(f"/api/batch/{job_id}", headers={"X-Lang": "en"}).json()["detail"] == (
        "Batch job not found."
    )
    assert client.delete(f"/api/batch/{job_id}").status_code == 204  # idempotent
    assert batches._jobs == {}  # noqa: SLF001


def test_delete_while_running_stops_and_cleans_up(client, monkeypatch):
    gate = Gate(monkeypatch)
    before = set(spool.spool_files())
    job_id = start(client, "slow", [(f"{i}.pdf", make_pdf(1)) for i in range(3)]).json()["job_id"]
    assert gate.started.wait(10)
    assert client.delete(f"/api/batch/{job_id}").status_code == 204
    assert client.get(f"/api/batch/{job_id}").status_code == 404
    gate.release.set()
    deadline = time.time() + 10
    while time.time() < deadline and set(spool.spool_files()) - before:
        time.sleep(0.05)
    assert set(spool.spool_files()) - before == set()
    assert gate.seen == ["0.pdf"]


def test_finished_jobs_expire_after_the_ttl(client):
    batches.ttl = 0.3
    try:
        job_id, _status = run(client, "repair", three())
        assert client.get(f"/api/batch/{job_id}").status_code == 200
        time.sleep(1.2)  # the sweep timer fires on its own
        assert client.get(f"/api/batch/{job_id}").status_code == 404
        assert batches._jobs == {}  # noqa: SLF001
    finally:
        batches.ttl = batch_service.TTL_SECONDS


def test_sweep_only_removes_finished_expired_jobs(client, monkeypatch):
    gate = Gate(monkeypatch)
    done_id, _status = run(client, "repair", [("d.pdf", make_pdf(1))])
    running = start(client, "slow", [("r.pdf", make_pdf(1))]).json()["job_id"]
    assert gate.started.wait(10)
    far_future = time.time() + batch_service.TTL_SECONDS + 5
    assert batches.sweep(far_future) == 1  # only the finished one
    assert client.get(f"/api/batch/{done_id}").status_code == 404
    assert client.get(f"/api/batch/{running}").status_code == 200
    gate.release.set()
    wait(client, running)


def test_ttl_defaults():
    assert batch_service.TTL_SECONDS == 2 * 3600
    assert batch_service.MAX_QUEUED == 3


# ───────────── Desktop hand-off ─────────────

def test_desktop_result_goes_through_the_save_hand_off(client):
    app.state.desktop = True
    job_id, _status = run(client, "repair", three())
    response = client.get(f"/api/batch/{job_id}/result")
    result_id = response.headers["x-result-id"]
    stored = results.get(result_id)
    assert stored is not None and stored.name == "toplu-onar.zip"
    assert ZipFile(BytesIO(stored.blob.read())).testzip() is None
    again = client.get(f"/api/batch/{job_id}/result")  # the job keeps its own copy
    assert again.status_code == 200 and again.headers["x-result-id"] != result_id


def test_the_result_can_be_downloaded_twice(client):
    job_id, _status = run(client, "repair", three())
    first = result_zip(client, job_id)[0].content
    assert result_zip(client, job_id)[0].content == first


def test_error_messages_have_english_translations():
    for message in (
        batch_service.QUEUE_FULL, batch_service.NOT_FINISHED, batch_service.NOT_FOUND,
        batch_service.INVALID_OPERATION, batch_service.INVALID_OPTIONS,
        batch_service.NOT_PROCESSED, batch_service.NO_PROPERTIES,
        batch_service.too_many_files(), batch_service.too_much_data(),
    ):
        assert i18n.known_message(message), message
        assert i18n.translate(message, "en") != message
    assert i18n.suffix("dondurulmus", "en") == "rotated"
