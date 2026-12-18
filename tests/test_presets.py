"""Ready-made processing presets (#39)."""

import copy
import json

import pytest
import test_batch
from test_batch import make_pdf, result_zip, run

from pavrelio import batch_service, presets_service
from pavrelio.batch_service import OPERATIONS
from pavrelio.errors import PdfToolError

client = test_batch.client  # the same fixture (TestClient + leftover-temp-file check)


def shipped() -> dict:
    return json.loads(presets_service.PRESETS_FILE.read_text(encoding="utf-8"))


@pytest.fixture
def engines_present(monkeypatch):
    """Pretend every external engine is installed (only the parsing is under test)."""
    for operation_id, operation in list(OPERATIONS.items()):
        if operation.check is not None:
            monkeypatch.setitem(
                OPERATIONS, operation_id,
                batch_service.Operation(**{**operation.__dict__, "check": None}),
            )


def test_the_shipped_file_parses():
    presets = presets_service.load()
    assert len(presets) >= 8
    assert len({preset.id for preset in presets}) == len(presets)


@pytest.mark.parametrize("language", ["tr", "en"])
def test_every_preset_is_a_valid_workflow(engines_present, language):
    for preset in presets_service.load():
        steps = presets_service.localized_steps(preset, language)
        for step in steps:
            if step["operation"] == "protect":
                step["options"]["user_password"] = "test"
        operation, params = batch_service.prepare("pipeline", {"steps": steps})
        assert operation.id == "pipeline" and len(params) == len(preset.steps), preset.id


def test_watermark_follows_the_language():
    preset = next(p for p in presets_service.load() if p.id == "confidential")
    tr = presets_service.localized_steps(preset, "tr")[0]["options"]["watermark"]
    en = presets_service.localized_steps(preset, "en")[0]["options"]["watermark"]
    assert (tr, en) == ("GİZLİ", "CONFIDENTIAL")


def test_api_lists_presets_in_both_languages(client):
    tr = client.get("/api/presets").json()["presets"]
    en = client.get("/api/presets", headers={"X-Lang": "en"}).json()["presets"]
    assert [p["id"] for p in tr] == [p["id"] for p in en]
    email = {p["id"]: p for p in en}["email-small"]
    assert email["name"] == "Shrink for e-mail" and email["available"] and email["missing"] == []
    assert email["kind"] == "pdf" and not email["needs_password"]
    confidential = {p["id"]: p for p in tr}["confidential"]
    assert confidential["needs_password"]
    assert "user_password" not in confidential["steps"][1]["options"]
    assert {p["id"]: p for p in tr}["office-archive"]["kind"] == "office"


def test_missing_engine_is_reported(monkeypatch, client):
    def missing():
        raise PdfToolError("Metin tanıma için Tesseract OCR bulunamadı.")

    ocr = OPERATIONS["ocr"]
    monkeypatch.setitem(
        OPERATIONS, "ocr", batch_service.Operation(**{**ocr.__dict__, "check": missing})
    )
    body = client.get("/api/presets", headers={"X-Lang": "en"}).json()["presets"]
    scan = {p["id"]: p for p in body}["scan-to-text"]
    assert not scan["available"]
    assert scan["missing"] and "Tesseract" in scan["missing"][0]
    assert "bulunamadı" not in scan["missing"][0]
    assert {p["id"]: p for p in body}["email-small"]["available"]


def test_a_preset_runs_end_to_end(client):
    preset = next(p for p in presets_service.load() if p.id == "print-ready")
    steps = presets_service.localized_steps(preset, "tr")
    job_id, status = run(client, "pipeline", [("A.pdf", make_pdf(2))], {"steps": steps})
    assert status["state"] == "done" and status["failed"] == 0
    _response, archive = result_zip(client, job_id)
    assert "A-islenmis.pdf" in archive.namelist()


def _broken(change):
    data = copy.deepcopy(shipped())
    change(data)
    return data


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda d: d.update(format="x"), "pavrelio-presets"),
        (lambda d: d["presets"].append(copy.deepcopy(d["presets"][0])), "duplicate id"),
        (lambda d: d["presets"][0].update(id="Bad Id"), "invalid"),
        (lambda d: d["presets"][0]["name"].pop("en"), "languages"),
        (lambda d: d["presets"][0].update(steps=[]), "steps"),
        (lambda d: d["presets"][0]["steps"][0].update(operation="nope"), "unknown operation"),
        (lambda d: d["presets"][0]["steps"][0]["options"].update(bogus=1), "unknown options"),
        (lambda d: d["presets"][0]["steps"][0]["options"].update(level={"tr": "x"}), "languages"),
        (lambda d: d["presets"][0]["steps"].append(
            {"operation": "protect", "options": {"user_password": "x"}}), "passwords"),
    ],
)
def test_broken_documents_are_refused(change, problem):
    with pytest.raises(ValueError, match=problem):
        presets_service.parse(_broken(change))
