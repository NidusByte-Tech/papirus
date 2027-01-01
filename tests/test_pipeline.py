"""Workflows (#38): several batch operations chained per file."""

import re
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import test_batch
from pypdf import PdfReader
from test_batch import make_pdf, result_zip, run, start, three

from papirus import batch_service, browser, i18n, office, spool
from papirus.batch_service import OPERATIONS, Operation, Produced
from papirus.errors import PdfToolError
from papirus.spool import Blob

client = test_batch.client  # the same fixture (TestClient + leftover-temp-file check)


def steps(*pairs):
    return {"steps": [{"operation": op, "options": options} for op, options in pairs]}


def test_rotate_then_protect_chains_the_outputs(client):
    options = steps(("rotate", {"angle": 90}), ("protect", {"user_password": "s3cret"}))
    job_id, status = run(client, "pipeline", three(), options)
    assert status["state"] == "done" and status["failed"] == 0
    assert status["operation"] == "pipeline" and status["steps"] == ["rotate", "protect"]
    assert status["result_name"] == "toplu-is-akisi.zip"
    _response, archive = result_zip(client, job_id)
    names = sorted(n for n in archive.namelist() if n != "rapor.txt")
    assert names == ["A-islenmis.pdf", "B-islenmis.pdf", "C-islenmis.pdf"]
    reader = PdfReader(BytesIO(archive.read("B-islenmis.pdf")))
    assert reader.is_encrypted
    reader.decrypt("s3cret")
    assert len(reader.pages) == 2 and reader.pages[0].rotation == 90
    report = archive.read("rapor.txt").decode("utf-8")
    assert "dondur → parola-koy" in report


def test_english_names_and_report(client):
    options = steps(("rotate", {"angle": 180}), ("repair", {}))
    job_id, status = run(client, "pipeline", [("A.pdf", make_pdf(1))], options, lang="en")
    assert status["result_name"] == "batch-workflow.zip"
    response, archive = result_zip(client, job_id, lang="en")
    assert "batch-workflow.zip" in response.headers["content-disposition"]
    assert "A-processed.pdf" in archive.namelist()
    assert "rotate → repair" in archive.read("report.txt").decode("utf-8")


def test_a_non_pdf_last_step_keeps_its_own_name(client):
    options = steps(("rotate", {"angle": 90}), ("images", {"format": "png", "dpi": 72}))
    job_id, status = run(client, "pipeline", [("A.pdf", make_pdf(1))], options)
    assert status["state"] == "done" and status["failed"] == 0
    _response, archive = result_zip(client, job_id)
    image = [n for n in archive.namelist() if n.endswith(".png")]
    assert image == ["A-gorsel.png"]


def test_a_single_step_workflow_behaves_like_the_operation(client):
    job_id, _status = run(client, "pipeline", three(), steps(("rotate", {"angle": 90})))
    _response, archive = result_zip(client, job_id)
    assert "A-dondurulmus.pdf" in archive.namelist()


def test_a_failing_step_fails_only_that_file_and_names_the_step(client):
    files = [("A.pdf", make_pdf(1)), ("bad.pdf", b"%PDF-1.4 not really")]
    options = steps(("rotate", {"angle": 90}), ("repair", {}))
    _job_id, status = run(client, "pipeline", files, options, lang="en")
    rows = {item["name"]: item for item in status["items"]}
    assert rows["A.pdf"]["state"] == "done"
    assert rows["bad.pdf"]["state"] == "failed"
    assert rows["bad.pdf"]["error"].startswith("Step 1: ")
    assert "adım" not in rows["bad.pdf"]["error"]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({}, "Add at least one step to the workflow."),
        ({"steps": []}, "Add at least one step to the workflow."),
        ({"steps": "rotate"}, "Add at least one step to the workflow."),
        (steps(*[("repair", {})] * 13), "A workflow can have at most 12 steps."),
        (steps(("repair", {}), ("nope", {})), "Step 2: Invalid batch operation."),
        ({"steps": [{"operation": "pipeline"}]}, "Step 1: Invalid batch operation."),
        ({"steps": [42]}, "Step 1: Invalid batch operation."),
        (steps(("rotate", {"angle": 45})), "Step 1: Invalid rotation angle: 45"),
        (steps(("protect", {})), "Step 1: The open password cannot be empty."),
        (steps(("images", {}), ("repair", {})),
         "Step 1: A step that does not produce a PDF can only be the last step."),
        (steps(("repair", {}), ("html", {})),
         "Step 2: This conversion can only be the first step."),
        (steps(("repair", {}), ("office", {})),
         "Step 2: This conversion can only be the first step."),
    ],
)
def test_invalid_workflows_are_refused_before_upload(client, monkeypatch, options, message):
    # A missing program is reported before a wrong order: act as if both are installed.
    monkeypatch.setattr(office, "find_soffice", lambda refresh=False: object())
    monkeypatch.setattr(browser, "find_browser", lambda refresh=False: object())
    response = start(client, "pipeline", [("A.pdf", make_pdf(1))], options, lang="en")
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == message


def test_turkish_step_errors():
    with pytest.raises(PdfToolError) as caught:
        batch_service.prepare("pipeline", steps(("repair", {}), ("rotate", {"angle": 1})))
    assert str(caught.value) == "2. adım: Geçersiz döndürme açısı: 1"
    assert i18n.known_message(str(caught.value))


def test_intermediate_files_are_deleted(monkeypatch):
    """Every intermediate result is closed once the next step has read it, also on failure."""
    created: list[Blob] = []
    paths: list = []

    def make_step(op_id: str, fail: bool = False) -> Operation:
        def run_step(blob, _name, _params, _lang):
            assert blob.read().startswith(b"%PDF")
            if fail:
                raise PdfToolError("Bu dosya işlenemedi.")
            path = _spooled(blob.read())
            out = Blob.from_path(path)
            created.append(out)
            paths.append(path)
            return Produced(out, "pdf", "x")
        return Operation(op_id, "pdf", frozenset(), lambda _o: None, run_step)

    def _spooled(data: bytes):
        path = spool.new_path(".pdf")
        path.write_bytes(data)
        return path

    monkeypatch.setitem(OPERATIONS, "t1", make_step("t1"))
    monkeypatch.setitem(OPERATIONS, "t2", make_step("t2"))
    monkeypatch.setitem(OPERATIONS, "boom", make_step("boom", fail=True))
    source = Blob.from_bytes(make_pdf(1))

    operation, params = batch_service.prepare("pipeline", steps(("t1", {}), ("t2", {}), ("t1", {})))
    produced = operation.run(source, "a.pdf", params, "tr")
    assert len(created) == 3
    assert not paths[0].exists() and not paths[1].exists()
    assert paths[2].exists() and produced.data is created[2]
    produced.data.close()

    created.clear()
    paths.clear()
    operation, params = batch_service.prepare("pipeline", steps(("t1", {}), ("boom", {})))
    with pytest.raises(PdfToolError) as caught:
        operation.run(source, "a.pdf", params, "tr")
    assert str(caught.value) == "2. adım: Bu dosya işlenemedi."
    assert len(paths) == 1 and not paths[0].exists()


def test_a_later_step_checks_its_own_size_limit(monkeypatch, client):
    monkeypatch.setattr(batch_service, "MEMORY_BOUND_LIMIT", 600)
    big = make_pdf(40)
    assert len(big) > 600
    options = steps(("rotate", {"angle": 90}), ("stamp", {"page_numbers": True}))
    _job_id, status = run(client, "pipeline", [("A.pdf", big)], options, lang="en")
    item = status["items"][0]
    assert item["state"] == "failed"
    assert item["error"] == "Step 2: This tool works with files up to 0 MB."


def test_upload_limit_follows_the_first_step():
    operation, params = batch_service.prepare(
        "pipeline", steps(("stamp", {"page_numbers": True}), ("repair", {}))
    )
    assert operation.limit(params) == batch_service.MEMORY_BOUND_LIMIT
    operation, params = batch_service.prepare(
        "pipeline", steps(("repair", {}), ("stamp", {"page_numbers": True}))
    )
    assert operation.limit(params) == batch_service.MAX_FILE_SIZE


def test_every_operation_declares_whether_it_makes_a_pdf():
    assert {op.id for op in OPERATIONS.values() if not op.pdf_output} == {
        "images", "extract", "powerpoint"
    }


def test_workflow_zip_is_valid(client):
    job_id, _status = run(client, "pipeline", three(), steps(("repair", {}), ("rotate", {})))
    response, _archive = result_zip(client, job_id)
    assert ZipFile(BytesIO(response.content)).testzip() is None


def test_a_step_with_nothing_to_do_passes_the_file_on(client):
    """No form to flatten / not encrypted: inside a workflow the file goes on unchanged."""
    options = steps(("rotate", {"angle": 90}), ("flatten", {}), ("unlock", {}))
    job_id, status = run(client, "pipeline", [("A.pdf", make_pdf(2))], options)
    assert status["state"] == "done" and status["failed"] == 0, status
    _response, archive = result_zip(client, job_id)
    reader = PdfReader(BytesIO(archive.read("A-islenmis.pdf")))
    assert len(reader.pages) == 2 and reader.pages[0].rotation == 90


def test_nothing_to_do_as_first_and_only_real_step(client):
    options = steps(("flatten", {}), ("attachments-remove", {}))
    job_id, status = run(client, "pipeline", [("A.pdf", make_pdf(1))], options)
    assert status["failed"] == 0, status
    _response, archive = result_zip(client, job_id)
    assert len(PdfReader(BytesIO(archive.read("A-islenmis.pdf"))).pages) == 1


def test_a_single_flatten_still_reports_nothing_to_do(client):
    _job_id, status = run(client, "pipeline", [("A.pdf", make_pdf(1))], steps(("flatten", {})))
    assert status["failed"] == 1


def test_step_summary_controls_exist_in_the_page():
    """Step summaries take their labels from the form: a renamed control would show raw names."""
    static = Path(batch_service.__file__).parent / "static"
    script = (static / "workflow.js").read_text(encoding="utf-8")
    page = (static / "index.html").read_text(encoding="utf-8")
    table = script.split("const WORKFLOW_CONTROLS = {", 1)[1].split("\n};", 1)[0]
    controls = re.findall(r'\w+: "([^"]+)"', table)
    assert len(controls) > 50
    markup = [f'id="{c[1:]}"' if c.startswith("#") else f'data-setting="{c}"' for c in controls]
    assert [attribute for attribute in markup if attribute not in page] == []
