"""PDF -> PDF/A with a fake ``gs`` (no real Ghostscript needed; see test_ghostscript_real.py)."""

import json
import os
import stat
import sys
import threading
import time
from io import BytesIO
from pathlib import Path

import pikepdf
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from pavrelio import ghostscript, i18n, settings, spool
from pavrelio.app import app, results
from pavrelio.errors import PdfToolError
from pavrelio.spool import Blob

SCRIPT = r'''
import json, os, sys, time
from pathlib import Path
import pikepdf

args = sys.argv[1:]
mode = os.environ.get("FAKE_GS_MODE", "ok")
log = os.environ.get("FAKE_GS_LOG")
if "--version" in args:
    print(os.environ.get("FAKE_GS_VERSION", "10.04.0"))
    sys.exit(0)
output = Path([a for a in args if a.startswith("-sOutputFile=")][0].split("=", 1)[1])
definition = Path(args[-2])
source = Path(args[-1])
part = int([a for a in args if a.startswith("-dPDFA=")][0].split("=")[1])
permit = [a.split("=", 1)[1] for a in args if a.startswith("--permit-file-read=")]
entry = {
    "args": args, "cwd": os.getcwd(), "start": time.time(),
    "definition": definition.read_text(), "source_exists": source.exists(),
    "permitted_icc_exists": bool(permit) and Path(permit[0]).is_file(),
    "env_gs_options": os.environ.get("GS_OPTIONS"),
}
if os.environ.get("FAKE_GS_PIDFILE"):
    Path(os.environ["FAKE_GS_PIDFILE"]).write_text(str(os.getpid()))
if mode == "hang":
    if log:
        with open(log, "a") as stream:
            stream.write(json.dumps(entry) + "\n")
    time.sleep(600)
if mode == "slow":
    time.sleep(0.6)
entry["end"] = time.time()
if log:
    with open(log, "a") as stream:
        stream.write(json.dumps(entry) + "\n")
if mode == "fail":
    print("boom: secret internal detail", file=sys.stderr)
    sys.exit(1)
if mode == "empty":
    sys.exit(0)
if mode == "garbage":
    output.write_bytes(b"this is not a pdf")
    sys.exit(0)
pdf = pikepdf.open(source)
if mode != "nometa":
    with pdf.open_metadata(set_pikepdf_as_editor=False) as meta:
        meta["pdfaid:part"] = "1" if mode == "wrongpart" else str(part)
        meta["pdfaid:conformance"] = "B"
if mode != "nointent":
    icc = pdf.make_stream(Path(permit[0]).read_bytes())
    icc.N = 3
    intent = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.OutputIntent, S=pikepdf.Name.GTS_PDFA1,
        OutputConditionIdentifier=pikepdf.String("sRGB"), DestOutputProfile=icc))
    pdf.Root.OutputIntents = pikepdf.Array([intent])
if mode == "js":
    pdf.Root.OpenAction = pikepdf.Dictionary(
        S=pikepdf.Name.JavaScript, JS=pikepdf.String("app.alert(1)"))
pdf.save(output)
'''


def pdf_bytes(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=260)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_fake(folder: Path, name: str = "gs") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_gs.py"
    script.write_text(SCRIPT, encoding="utf-8")
    if sys.platform == "win32":
        launcher = folder / f"{name}.cmd"
        launcher.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    else:
        launcher = folder / name
        launcher.write_text(f'#!{sys.executable}\n{SCRIPT}', encoding="utf-8")
        launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return launcher


ENV_KEYS = ("FAKE_GS_MODE", "FAKE_GS_VERSION", "FAKE_GS_PIDFILE", "GS_OPTIONS")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    launcher = make_fake(tmp_path / "bin")
    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(ghostscript, "_auto_candidates", lambda: [])
    monkeypatch.setattr(ghostscript, "ALLOWED_NAMES", ghostscript.ALLOWED_NAMES | {launcher.name})
    monkeypatch.setenv("PAVRELIO_GHOSTSCRIPT", str(launcher))
    monkeypatch.setenv("FAKE_GS_LOG", str(tmp_path / "calls.jsonl"))
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    ghostscript.find_ghostscript(refresh=True)
    spool.cleanup()
    yield launcher
    ghostscript.find_ghostscript(refresh=True)


@pytest.fixture
def nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(ghostscript, "_auto_candidates", lambda: [])
    monkeypatch.delenv("PAVRELIO_GHOSTSCRIPT", raising=False)
    ghostscript.find_ghostscript(refresh=True)
    yield
    ghostscript.find_ghostscript(refresh=True)


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def calls() -> list[dict]:
    path = Path(os.environ["FAKE_GS_LOG"])
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def post(client, data=None, level="2b", lang="tr", name="Rapor.pdf"):
    return client.post(
        "/api/pdfa", files={"file": (name, data or pdf_bytes(), "application/pdf")},
        data={"level": level}, headers={"X-Lang": lang},
    )


# ───────────── Detection ─────────────

def test_detection_order_and_version_requirement(tmp_path, monkeypatch, nothing):
    first, second, third = (make_fake(tmp_path / n) for n in ("a", "b", "c"))
    monkeypatch.setattr(ghostscript, "ALLOWED_NAMES", ghostscript.ALLOWED_NAMES | {first.name})
    monkeypatch.setattr(ghostscript, "_auto_candidates", lambda: [str(third)])
    found = ghostscript.find_ghostscript(refresh=True)
    assert (found.source, found.path, found.version) == ("auto", str(third), "10.04.0")
    monkeypatch.setenv("PAVRELIO_GHOSTSCRIPT", str(second))
    assert ghostscript.find_ghostscript(refresh=True).source == "env"
    settings.set_value("ghostscript_path", str(first))
    assert ghostscript.find_ghostscript(refresh=True).source == "settings"
    settings.set_value("ghostscript_path", str(tmp_path / "gone" / first.name))
    assert ghostscript.find_ghostscript(refresh=True).source == "env"  # falls through

    monkeypatch.setenv("FAKE_GS_VERSION", "9.50")  # every candidate too old
    assert ghostscript.find_ghostscript(refresh=True) is None
    status = ghostscript.ghostscript_status()
    assert status["available"] is False and status["too_old"] == "9.50"
    with pytest.raises(PdfToolError, match="9.50 çok eski"):
        ghostscript.convert_to_pdfa(Blob.from_bytes(pdf_bytes()))
    monkeypatch.setenv("FAKE_GS_VERSION", "not a version")
    assert ghostscript.find_ghostscript(refresh=True) is None
    assert ghostscript.ghostscript_status()["too_old"] is None


def test_version_parsing_and_minimum():
    assert ghostscript.parse_version("10.04.0\n") == (10, 4, 0)
    assert ghostscript.parse_version("9.55") == (9, 55)
    assert ghostscript.parse_version("GPL Ghostscript 10.0") is None
    assert ghostscript._too_old("9.54.0") and ghostscript._too_old("9.9")
    assert not ghostscript._too_old("9.55.0") and not ghostscript._too_old("10.0.0")


def test_windows_folders_sort_highest_version_first():
    keys = {
        name: ghostscript._version_key(rf"C:\Program Files\gs\{name}\bin\gswin64c.exe")
        for name in ("gs9.56.1", "gs10.04.0", "gs10.3.1", "gs9.9")
    }
    expected = ["gs10.04.0", "gs10.3.1", "gs9.56.1", "gs9.9"]
    assert sorted(keys, key=keys.get, reverse=True) == expected


def test_platform_defaults_build_without_touching_anything():
    assert all(isinstance(path, str) and path for path in ghostscript._auto_candidates())


def test_status_endpoint_and_cache(client, fake, monkeypatch):
    body = client.get("/api/pdfa/status").json()
    assert body == {
        "available": True, "version": "10.04.0", "path": str(fake), "source": "env",
        "too_old": None, "min_version": "9.55",
    }
    monkeypatch.delenv("PAVRELIO_GHOSTSCRIPT")
    assert client.get("/api/pdfa/status").json()["available"] is True  # cached
    refreshed = client.get("/api/pdfa/status?refresh=true").json()
    assert refreshed["available"] is False and refreshed["path"] is None


# ───────────── Settings ─────────────

def test_settings_save_clear_and_validation(client, fake, tmp_path, monkeypatch):
    monkeypatch.delenv("PAVRELIO_GHOSTSCRIPT")
    ghostscript.find_ghostscript(refresh=True)
    saved = client.post("/api/settings/ghostscript", data={"path": str(fake)})
    assert saved.status_code == 200
    body = saved.json()
    assert body["available"] and body["source"] == "settings"
    assert body["configured_path"] == str(fake)
    saved_file = tmp_path / "data" / "settings.json"
    assert json.loads(saved_file.read_text("utf-8")) == {"ghostscript_path": str(fake)}
    assert client.get("/api/settings/ghostscript").json()["configured_path"] == str(fake)
    cleared = client.post("/api/settings/ghostscript", data={"path": ""}).json()
    assert cleared["available"] is False and cleared["configured_path"] is None

    notes = tmp_path / "notes.txt"
    notes.write_text("x")
    not_found = "Belirtilen dosya bulunamadı. Tam dosya yolunu yazın."
    cases = {
        str(tmp_path / "missing" / fake.name): not_found,
        "relative/gs": not_found,
        str(notes): "Bu dosya Ghostscript programı (gs) gibi görünmüyor.",
    }
    for value, message in cases.items():
        response = client.post("/api/settings/ghostscript", data={"path": value})
        assert (response.status_code, response.json()["detail"]) == (422, message)
    monkeypatch.setenv("FAKE_GS_VERSION", "garbage")
    response = client.post("/api/settings/ghostscript", data={"path": str(fake)})
    assert response.json()["detail"] == (
        "Bu dosya çalıştırılamadı veya Ghostscript sürümü doğrulanamadı."
    )
    monkeypatch.setenv("FAKE_GS_VERSION", "9.27")
    response = client.post(
        "/api/settings/ghostscript", data={"path": str(fake)}, headers={"X-Lang": "en"}
    )
    assert response.json()["detail"] == "Ghostscript 9.27 is too old; PDF/A needs at least 9.55."
    assert json.loads(saved_file.read_text("utf-8")) == {}  # nothing was saved


def test_settings_accept_only_known_program_names(tmp_path):
    for name in ("gs", "gs.exe", "gswin64c.exe", "gswin32c.exe"):
        assert name in ghostscript.ALLOWED_NAMES
    assert "gswin64.exe" not in ghostscript.ALLOWED_NAMES  # the GUI twin
    assert "gs.sh" not in ghostscript.ALLOWED_NAMES


# ───────────── Conversion ─────────────

def test_conversion_argv_definition_and_report(client, fake):
    response = post(client)
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].count("Rapor-pdfa.pdf") >= 1
    report = json.loads(response.headers["x-pavrelio-pdfa"])
    assert report["label"] == "PDF/A-2b" and report["part"] == 2 and report["conformance"] == "B"
    assert report["output_intent"] is True and report["javascript"] == 0
    assert report["gs_version"] == "10.04.0" and report["pages"] == 2
    with pikepdf.open(BytesIO(response.content)) as pdf:
        assert len(pdf.pages) == 2

    (entry,) = calls()
    args = entry["args"]
    assert args[0] == "-dSAFER"  # first, always
    for required in ("-dBATCH", "-dNOPAUSE", "-dNOOUTERSAVE", "-sDEVICE=pdfwrite", "-dPDFA=2",
                     "-dPDFACompatibilityPolicy=1", "-sColorConversionStrategy=RGB",
                     "-sProcessColorModel=DeviceRGB"):
        assert required in args
    assert "-dNOSAFER" not in args and not any("shell" in a.lower() for a in args)
    assert entry["permitted_icc_exists"] is True and entry["source_exists"] is True
    assert "/ICCProfile (" in entry["definition"] and "/GTS_PDFA1" in entry["definition"]
    assert "/DestOutputProfile {icc_PDFA}" in entry["definition"]
    assert entry["env_gs_options"] is None
    assert spool.spool_files() == []

    english = post(client, lang="en", name="Report.pdf")
    assert "Report-pdfa.pdf" in english.headers["content-disposition"]


def test_levels_and_invalid_level(client, fake):
    for level, part in (("1b", 1), ("3b", 3)):
        response = post(client, level=level)
        assert response.status_code == 200
        assert json.loads(response.headers["x-pavrelio-pdfa"])["part"] == part
    assert "-dPDFA=3" in calls()[-1]["args"]
    bad = post(client, level="4z")
    assert bad.status_code == 422 and bad.json()["detail"] == "Geçersiz PDF/A düzeyi seçildi."
    assert len(calls()) == 2


def test_gs_environment_overrides_are_not_inherited(client, fake, monkeypatch):
    monkeypatch.setenv("GS_OPTIONS", "-dNOSAFER")
    assert post(client).status_code == 200
    assert calls()[-1]["env_gs_options"] is None


def test_failures_are_user_safe(client, fake, monkeypatch):
    for mode in ("fail", "empty"):
        monkeypatch.setenv("FAKE_GS_MODE", mode)
        response = post(client)
        assert response.status_code == 422, mode
        assert response.json()["detail"] == "PDF/A dönüşümü başarısız oldu."
        assert "secret" not in response.text
    monkeypatch.setenv("FAKE_GS_MODE", "garbage")  # exit 0 but no readable PDF: self-check
    assert post(client).json()["detail"] == ghostscript.SELF_CHECK_MESSAGE
    monkeypatch.setenv("FAKE_GS_MODE", "fail")
    english = post(client, lang="en")
    assert english.json()["detail"] == "The PDF/A conversion failed."
    assert spool.spool_files() == []


def test_self_check_rejects_output_that_is_not_pdfa(client, fake, monkeypatch):
    for mode in ("nometa", "nointent", "wrongpart", "js"):
        monkeypatch.setenv("FAKE_GS_MODE", mode)
        response = post(client)
        assert response.status_code == 422, mode
        assert response.json()["detail"] == (
            "PDF/A çıktısı doğrulanamadı; bu yüzden dosya verilmedi."
        )
    assert spool.spool_files() == []


def test_encrypted_and_broken_input_never_reach_ghostscript(client, fake, tmp_path):
    output = BytesIO()
    with pikepdf.open(BytesIO(pdf_bytes())) as pdf:
        pdf.save(output, encryption=pikepdf.Encryption(user="a", owner="b"))
    response = post(client, output.getvalue())
    assert response.status_code == 422
    assert response.json()["detail"] == "Bu PDF parola korumalı. Önce parolayı kaldırın."
    assert post(client, b"not a pdf").status_code == 422
    assert not Path(os.environ["FAKE_GS_LOG"]).exists()


def test_missing_and_old_ghostscript_messages(client, nothing, monkeypatch):
    response = post(client)
    assert response.status_code == 422
    assert response.json()["detail"] == ghostscript.MISSING_MESSAGE
    assert post(client, lang="en").json()["detail"] == (
        "Converting to PDF/A needs Ghostscript, which was not found on this computer."
    )


def test_timeout_kills_the_process(client, fake, monkeypatch, tmp_path):
    pidfile = tmp_path / "pid.txt"
    monkeypatch.setenv("FAKE_GS_MODE", "hang")
    monkeypatch.setenv("FAKE_GS_PIDFILE", str(pidfile))
    monkeypatch.setattr(ghostscript, "BASE_TIMEOUT", 3.0)
    monkeypatch.setattr(ghostscript, "PER_MB_TIMEOUT", 0.0)
    started = time.monotonic()
    response = post(client)
    assert time.monotonic() - started < 60
    assert response.status_code == 422
    assert response.json()["detail"] == "PDF/A dönüşümü süre aşımına uğradı; işlem durduruldu."
    pid = int(pidfile.read_text())
    for _ in range(50):
        if not spool._pid_alive(pid):
            break
        time.sleep(0.1)
    assert not spool._pid_alive(pid), "the hung fake gs survived the timeout"
    assert spool.spool_files() == []


def test_timeout_scales_with_size_and_is_capped():
    assert ghostscript.timeout_for(0) == ghostscript.BASE_TIMEOUT
    assert ghostscript.timeout_for(10**12) == ghostscript.MAX_TIMEOUT


def test_runs_never_overlap(fake, monkeypatch):
    monkeypatch.setenv("FAKE_GS_MODE", "slow")
    errors = []

    def work():
        blob = Blob.from_bytes(pdf_bytes())
        try:
            result, _report = ghostscript.convert_to_pdfa(blob)
            result.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            blob.close()

    threads = [threading.Thread(target=work) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not errors
    entries = sorted(calls(), key=lambda entry: entry["start"])
    assert len(entries) == 3
    for earlier, later in zip(entries, entries[1:], strict=False):
        assert earlier["end"] <= later["start"] + 0.05


def test_large_files_use_the_spool_path(client, fake, monkeypatch):
    monkeypatch.setattr(spool, "threshold", lambda: 100)  # everything is spooled to disk
    assert post(client).status_code == 200
    assert spool.spool_files() == []


# ───────────── PostScript prologue ─────────────

def test_postscript_string_escaping():
    assert ghostscript.ps_string(r"C:\Users\a (b)\x.icc") == "(C:/Users/a \\(b\\)/x.icc)"
    assert ghostscript.ps_string("a\nb") == "(a\\012b)"
    # Non-ASCII folders (Ghostscript 9.55 on Linux failed on "Çalışma"): UTF-8 bytes as octal
    # escapes, so the generated PDFA_def.ps stays pure ASCII and names the real file.
    escaped = ghostscript.ps_string("/tmp/Çalışma (kopya)/srgb.icc")
    assert escaped == r"(/tmp/\303\207al\304\261\305\237ma \(kopya\)/srgb.icc)"
    assert escaped.isascii()
    text = ghostscript.pdfa_definition(r"C:\tmp\a)b\srgb.icc")
    assert "/ICCProfile (C:/tmp/a\\)b/srgb.icc) def" in text


def test_icc_profile_ships_with_the_package():
    data = ghostscript.ICC_PROFILE.read_bytes()
    assert data[36:40] == b"acsp" and data[12:16] == b"mntr" and data[16:20] == b"RGB "
    assert (ghostscript.ICC_PROFILE.parents[1] / "licenses" / "ICC-sRGB2014.txt").is_file()


# ───────────── Batch, messages and names ─────────────

def test_batch_operation(client, fake):
    files = [("files", (f"a{i}.pdf", pdf_bytes(1), "application/pdf")) for i in range(2)]
    started = client.post(
        "/api/batch", files=files, data={"operation": "pdfa", "options": '{"level": "3b"}'}
    )
    assert started.status_code == 200, started.text
    job = started.json()["job_id"]
    for _ in range(100):
        status = client.get(f"/api/batch/{job}").json()
        if status["state"] not in {"queued", "running"}:
            break
        time.sleep(0.2)
    assert status["state"] == "done", status
    assert [item["state"] for item in status["items"]] == ["done", "done"]
    assert all("-dPDFA=3" in entry["args"] for entry in calls())
    client.delete(f"/api/batch/{job}")


def test_batch_operation_needs_ghostscript(client, nothing):
    response = client.post(
        "/api/batch", files=[("files", ("a.pdf", pdf_bytes(1), "application/pdf"))],
        data={"operation": "pdfa", "options": "{}"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == ghostscript.MISSING_MESSAGE


def test_every_message_is_translated():
    for message in (
        ghostscript.MISSING_MESSAGE, ghostscript.BAD_PATH_MESSAGE,
        ghostscript.NOT_RUNNABLE_MESSAGE, ghostscript.INVALID_LEVEL, ghostscript.FAILED_MESSAGE,
        ghostscript.TIMEOUT_MESSAGE, ghostscript.SELF_CHECK_MESSAGE,
        ghostscript.too_old_message("9.50"),
    ):
        assert i18n.known_message(message), message
        assert i18n.translate(message, "en") != message


def test_output_name_suffix():
    assert i18n.suffix("pdfa", "tr") == "pdfa" and i18n.suffix("pdfa", "en") == "pdfa"


def test_csrf_guard_covers_the_pdfa_and_settings_endpoints(client, fake):
    headers = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}
    assert client.post(
        "/api/pdfa", files={"file": ("a.pdf", pdf_bytes(), "application/pdf")}, headers=headers
    ).status_code == 403
    assert client.post(
        "/api/settings/ghostscript", data={"path": ""}, headers=headers
    ).status_code == 403
    assert not Path(os.environ["FAKE_GS_LOG"]).exists()


def test_self_check_reads_ghostscripts_single_quoted_xmp(tmp_path):
    """Ghostscript writes pdfaid:part='2' (single quotes); the self-check must accept it."""
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page()
    xmp = (
        b"<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?>"
        b"<x:xmpmeta xmlns:x='adobe:ns:meta/'><rdf:RDF "
        b"xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>"
        b"<rdf:Description rdf:about='' xmlns:pdfaid='http://www.aiim.org/pdfa/ns/id/' "
        b"pdfaid:part='2' pdfaid:conformance='B'/></rdf:RDF></x:xmpmeta>"
        b"<?xpacket end='w'?>"
    )
    pdf.Root.Metadata = pdf.make_stream(xmp, Type=pikepdf.Name.Metadata,
                                        Subtype=pikepdf.Name.XML)
    icc = pdf.make_stream(ghostscript.ICC_PROFILE.read_bytes(), N=3)
    pdf.Root.OutputIntents = pikepdf.Array([pikepdf.Dictionary(
        Type=pikepdf.Name.OutputIntent, S=pikepdf.Name.GTS_PDFA1, DestOutputProfile=icc,
        OutputConditionIdentifier=pikepdf.String("sRGB"))])
    path = tmp_path / "gs.pdf"
    pdf.save(path)
    report = ghostscript.self_check(path, "2b")
    assert report["part"] == 2 and str(report["conformance"]).upper() == "B"
