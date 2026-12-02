"""Office -> PDF with a fake ``soffice`` (no real LibreOffice needed; see test_office_real.py)."""

import json
import os
import stat
import sys
import threading
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlparse
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from pavrelio import i18n, office, settings, spool
from pavrelio.app import app, results
from pavrelio.errors import PdfToolError
from pavrelio.spool import Blob

SCRIPT = r'''
import json, os, shutil, sys, time
from pathlib import Path
from urllib.parse import unquote, urlparse

args = sys.argv[1:]
mode = os.environ.get("FAKE_SOFFICE_MODE", "ok")
log = os.environ.get("FAKE_SOFFICE_LOG")
if "--version" in args:
    if os.environ.get("FAKE_SOFFICE_BADVERSION"):
        print("Some Other Program 1.0")
    else:
        print("LibreOffice 24.8.2.1 480(Build:1)")
    sys.exit(0)
outdir = Path(args[args.index("--outdir") + 1])
source = Path(args[-1])
profile = [a for a in args if a.startswith("-env:UserInstallation=")]
profile_dir = None
if profile:
    profile_dir = Path(unquote(urlparse(profile[0].split("=", 1)[1]).path.lstrip("/")))
    if os.name != "nt":
        profile_dir = Path("/") / profile_dir
    (profile_dir / "user").mkdir(parents=True, exist_ok=True)
    (profile_dir / "user" / "registrymodifications.xcu").write_text("<x/>")
entry = {
    "args": args, "cwd": os.getcwd(), "source_exists": source.exists(),
    "profile_dir": str(profile_dir) if profile_dir else None, "start": time.time(),
    "ld": os.environ.get("LD_LIBRARY_PATH"),
}
if os.environ.get("FAKE_SOFFICE_PIDFILE"):
    Path(os.environ["FAKE_SOFFICE_PIDFILE"]).write_text(str(os.getpid()))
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
    (outdir / (source.stem + ".pdf")).write_bytes(b"this is not a pdf")
    sys.exit(0)
shutil.copy(os.environ["FAKE_SOFFICE_PDF"], outdir / (source.stem + ".pdf"))
'''

DOCX = b"PK\x03\x04" + b"\x00" * 40
XLSX = b"PK\x03\x04" + b"\x01" * 40
PPT = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 40
RTF = rb"{\rtf1\ansi Hello}"


def pdf_bytes(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=260)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_fake(folder: Path, name: str = "soffice") -> Path:
    """A fake soffice: a Python script plus a launcher (.cmd on Windows, shebang on POSIX)."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_soffice.py"
    script.write_text(SCRIPT, encoding="utf-8")
    if sys.platform == "win32":
        launcher = folder / f"{name}.cmd"
        launcher.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    else:
        launcher = folder / name
        launcher.write_text(f'#!{sys.executable}\n{SCRIPT}', encoding="utf-8")
        launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return launcher


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A working fake soffice, selected through PAVRELIO_SOFFICE; nothing else is detected."""
    launcher = make_fake(tmp_path / "bin")
    template = tmp_path / "template.pdf"
    template.write_bytes(pdf_bytes(2))
    log = tmp_path / "calls.jsonl"
    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(office, "_auto_candidates", lambda: [])
    monkeypatch.setattr(office, "ALLOWED_NAMES", office.ALLOWED_NAMES | {launcher.name.lower()})
    monkeypatch.setenv("PAVRELIO_SOFFICE", str(launcher))
    monkeypatch.setenv("FAKE_SOFFICE_PDF", str(template))
    monkeypatch.setenv("FAKE_SOFFICE_LOG", str(log))
    for variable in ("FAKE_SOFFICE_MODE", "FAKE_SOFFICE_BADVERSION", "FAKE_SOFFICE_PIDFILE"):
        monkeypatch.delenv(variable, raising=False)
    office.find_soffice(refresh=True)
    spool.cleanup()
    yield launcher
    office.find_soffice(refresh=True)


@pytest.fixture
def nothing(tmp_path, monkeypatch):
    """No LibreOffice anywhere."""
    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(office, "_auto_candidates", lambda: [])
    monkeypatch.delenv("PAVRELIO_SOFFICE", raising=False)
    office.find_soffice(refresh=True)
    yield
    office.find_soffice(refresh=True)


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def calls() -> list[dict]:
    path = Path(os.environ["FAKE_SOFFICE_LOG"])
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def post(client, files, merge=False, lang="tr"):
    return client.post(
        "/api/convert/office",
        files=[("files", item) for item in files],
        data={"merge": str(merge).lower()},
        headers={"X-Lang": lang},
    )


def doc(name="Rapor.docx", data=DOCX):
    return (name, data, "application/octet-stream")


# ───────────── Detection ─────────────

def test_detection_order_settings_then_env_then_auto(tmp_path, monkeypatch, nothing):
    first, second, third = (make_fake(tmp_path / n) for n in ("a", "b", "c"))
    monkeypatch.setattr(office, "ALLOWED_NAMES", office.ALLOWED_NAMES | {first.name.lower()})
    monkeypatch.setattr(office, "_auto_candidates", lambda: [str(third)])
    found = office.find_soffice(refresh=True)
    assert (found.source, found.path, found.version) == ("auto", str(third), "24.8.2.1")

    monkeypatch.setenv("PAVRELIO_SOFFICE", str(second))
    found = office.find_soffice(refresh=True)
    assert (found.source, found.path) == ("env", str(second))

    settings.set_value("libreoffice_path", str(first))
    found = office.find_soffice(refresh=True)
    assert (found.source, found.path) == ("settings", str(first))

    # A saved path that no longer works falls through to the next candidate.
    settings.set_value("libreoffice_path", str(tmp_path / "gone" / first.name))
    assert office.find_soffice(refresh=True).source == "env"
    monkeypatch.setenv("FAKE_SOFFICE_BADVERSION", "1")  # every candidate answers wrongly
    assert office.find_soffice(refresh=True) is None


def test_result_is_cached_until_refresh(fake, monkeypatch):
    assert office.find_soffice().source == "env"
    monkeypatch.delenv("PAVRELIO_SOFFICE")
    assert office.find_soffice() is not None  # cached
    assert office.find_soffice(refresh=True) is None


def test_status_endpoint(client, fake, monkeypatch):
    body = client.get("/api/office/status").json()
    assert body == {
        "available": True, "version": "24.8.2.1", "path": str(fake), "source": "env",
    }
    monkeypatch.delenv("PAVRELIO_SOFFICE")
    assert client.get("/api/office/status").json()["available"] is True  # cached
    refreshed = client.get("/api/office/status?refresh=true").json()
    assert refreshed == {"available": False, "version": None, "path": None, "source": None}


def test_platform_defaults_are_plausible():
    # The real (unpatched) lists: only checks that they build without touching anything.
    assert all(isinstance(path, str) and path for path in office._auto_candidates())


def test_version_parsing():
    match = office.VERSION_RE.search("LibreOffice 7.6.4.1 60(Build:1)\n")
    assert match and match.group(1) == "7.6.4.1"
    assert office.VERSION_RE.search("Some Other Program 1.0") is None


# ───────────── Settings ─────────────

def settings_file(tmp_path: Path) -> Path:
    return tmp_path / "data" / "settings.json"


def test_settings_save_clear_and_persist(client, fake, tmp_path, monkeypatch):
    monkeypatch.delenv("PAVRELIO_SOFFICE")
    office.find_soffice(refresh=True)
    assert client.get("/api/settings/office").json()["available"] is False

    saved = client.post("/api/settings/office", data={"path": str(fake)})
    assert saved.status_code == 200
    body = saved.json()
    assert body["available"] is True and body["source"] == "settings"
    assert body["configured_path"] == str(fake)
    assert json.loads(settings_file(tmp_path).read_text("utf-8")) == {
        "libreoffice_path": str(fake)
    }
    assert [p.name for p in settings_file(tmp_path).parent.iterdir()] == ["settings.json"]
    assert client.get("/api/settings/office").json()["configured_path"] == str(fake)

    cleared = client.post("/api/settings/office", data={"path": ""}).json()
    assert cleared["available"] is False and cleared["configured_path"] is None
    assert json.loads(settings_file(tmp_path).read_text("utf-8")) == {}


def test_settings_validation_saves_nothing(client, fake, tmp_path, monkeypatch):
    monkeypatch.delenv("PAVRELIO_SOFFICE")
    notes = tmp_path / "notes.txt"
    notes.write_text("hello")
    not_found = "Belirtilen dosya bulunamadı. Tam dosya yolunu yazın."
    cases = {
        str(tmp_path / "missing" / fake.name): not_found,
        "relative/soffice": not_found,
        str(notes): "Bu dosya LibreOffice programı (soffice) gibi görünmüyor.",
    }
    for value, message in cases.items():
        response = client.post("/api/settings/office", data={"path": value})
        assert response.status_code == 422
        assert response.json()["detail"] == message
    monkeypatch.setenv("FAKE_SOFFICE_BADVERSION", "1")
    response = client.post("/api/settings/office", data={"path": str(fake)})
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Bu dosya çalıştırılamadı veya LibreOffice sürümü doğrulanamadı."
    )
    assert not settings_file(tmp_path).exists()
    english = client.post(
        "/api/settings/office", data={"path": str(notes)}, headers={"X-Lang": "en"}
    )
    assert english.json()["detail"] == (
        "This file does not look like the LibreOffice program (soffice)."
    )


def test_settings_accepts_known_names_only(tmp_path):
    for good in ("soffice", "soffice.exe", "SOFFICE.EXE", "libreoffice", "libreoffice7.6",
                 "org.libreoffice.LibreOffice", "soffice.bin"):
        assert office._allowed_name(tmp_path / good), good
    for bad in ("soffice.sh", "notepad.exe", "libreoffice-evil", "swriter", "soffice.cmd"):
        assert not office._allowed_name(tmp_path / bad), bad


def test_corrupt_settings_file_is_ignored_and_repaired(client, fake, tmp_path, monkeypatch):
    monkeypatch.delenv("PAVRELIO_SOFFICE")
    for junk in (b"{not json", b"\xff\xfe\x00", b"[1, 2]", b'{"libreoffice_path": 5}', b""):
        settings_file(tmp_path).write_bytes(junk)
        body = client.get("/api/settings/office").json()
        assert body["configured_path"] is None
    settings_file(tmp_path).write_bytes(b"{not json")
    assert client.post("/api/settings/office", data={"path": str(fake)}).status_code == 200
    assert json.loads(settings_file(tmp_path).read_text("utf-8"))["libreoffice_path"] == str(fake)


def test_settings_ignore_unknown_keys(tmp_path, monkeypatch, nothing):
    settings_file(tmp_path).write_text(
        json.dumps({"libreoffice_path": "/x/soffice", "other": "x"}), encoding="utf-8"
    )
    assert settings.load() == {"libreoffice_path": "/x/soffice"}
    with pytest.raises(KeyError):
        settings.set_value("other", "x")


# ───────────── Input checks ─────────────

def test_extension_and_magic_byte_checks(client, fake):
    unsupported = post(client, [doc("virus.exe", b"MZ")])
    assert unsupported.status_code == 422
    assert unsupported.json()["detail"] == "virus.exe desteklenen bir Office biçimi değil."
    no_extension = post(client, [doc("README", b"text")])
    assert no_extension.status_code == 422

    for name, data in (
        ("a.docx", b"%PDF-1.7 not a docx"),
        ("a.docx", PPT),  # an OLE2 container (e.g. an encrypted docx) is not a zip package
        ("a.doc", DOCX),
        ("a.xls", DOCX),
        ("a.ppt", RTF),
        ("a.rtf", PPT),
        ("a.odt", b"hello"),
        ("a.csv", DOCX),
        ("a.csv", b"a\x00b\x00"),
        ("a.csv", b""),
        ("a.xlsx", b""),
    ):
        response = post(client, [doc(name, data)])
        assert response.status_code == 422, (name, data)
        assert response.json()["detail"] == f"{name} dosya içeriği uzantısıyla uyuşmuyor."
    assert not Path(os.environ["FAKE_SOFFICE_LOG"]).exists()  # nothing reached LibreOffice
    english = post(client, [doc("a.docx", b"hello")], lang="en")
    assert english.json()["detail"] == "a.docx: the file content does not match its extension."
    assert spool.spool_files() == []


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("a.doc", PPT), ("a.doc", RTF), ("a.docx", DOCX), ("a.odt", DOCX), ("a.rtf", RTF),
        ("a.xls", PPT), ("a.xlsx", XLSX), ("a.ods", XLSX), ("a.csv", "ad;not\nÇ;1".encode()),
        ("a.csv", b"\xef\xbb\xbfa,b\n1,2"), ("a.ppt", PPT), ("a.pptx", XLSX), ("a.odp", XLSX),
        ("A.DOCX", DOCX),
    ],
)
def test_accepted_formats_convert(client, fake, name, data):
    response = post(client, [doc(name, data)])
    assert response.status_code == 200, response.text
    assert len(PdfReader(BytesIO(response.content)).pages) == 2


def test_macro_formats_are_refused(client, fake):
    for name in ("a.docm", "b.XLSM", "c.pptm", "d.xltm", "e.potm"):
        response = post(client, [doc(name, DOCX)])
        assert response.status_code == 422
        assert response.json()["detail"] == (
            f"{name}: makro içeren biçimler desteklenmiyor. Makrosuz kaydedip tekrar deneyin."
        )
    english = post(client, [doc("a.docm", DOCX)], lang="en")
    assert english.json()["detail"] == (
        "a.docm: macro-enabled formats are not supported. Save without macros and try again."
    )
    assert not Path(os.environ["FAKE_SOFFICE_LOG"]).exists()


def test_size_limit(client, fake, monkeypatch):
    assert office.MAX_OFFICE_SIZE == 256 * 1024 * 1024  # the real cap
    monkeypatch.setattr(office, "MAX_OFFICE_SIZE", 1024 * 1024)
    ok = post(client, [doc("small.docx", DOCX + b"\x00" * (1024 * 1024 - len(DOCX)))])
    assert ok.status_code == 200
    big = post(client, [doc("big.docx", DOCX + b"\x00" * (1024 * 1024))])
    assert big.status_code == 422
    assert big.json()["detail"] == "big.docx: Office belgeleri en fazla 1 MB olabilir."
    english = post(client, [doc("big.docx", DOCX + b"\x00" * (1024 * 1024))], lang="en")
    assert english.json()["detail"] == "big.docx: Office documents can be at most 1 MB."
    assert spool.spool_files() == []


def test_file_count_limit(client, fake):
    response = post(client, [doc(f"f{n}.docx") for n in range(31)])
    assert response.status_code == 422
    assert response.json()["detail"] == "Tek seferde en fazla 30 Office dosyası dönüştürülebilir."
    response = post(client, [doc(f"f{n}.docx") for n in range(31)], lang="en")
    assert response.json()["detail"] == "You can convert at most 30 Office files at once."
    assert client.post("/api/convert/office").status_code == 422  # no files at all


# ───────────── Conversion results ─────────────

def test_single_file_gives_a_pdf_named_after_the_source(client, fake):
    response = post(client, [doc("Rapor Ünlü.docx")])
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "filename*=UTF-8''Rapor%20%C3%9Cnl%C3%BC.pdf" in response.headers["content-disposition"]
    assert len(PdfReader(BytesIO(response.content)).pages) == 2
    assert spool.spool_files() == []


def test_several_files_give_a_zip_with_unique_names(client, fake):
    response = post(client, [doc("a.docx"), doc("a.xlsx", XLSX), doc("b.ppt", PPT)])
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "belgeler-pdfler.zip" in response.headers["content-disposition"]
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.namelist() == ["a.pdf", "a-2.pdf", "b.pdf"]
        for name in archive.namelist():
            assert len(PdfReader(BytesIO(archive.read(name))).pages) == 2
    english = post(client, [doc("a.docx"), doc("b.docx")], lang="en")
    assert "documents-pdfs.zip" in english.headers["content-disposition"]
    assert spool.spool_files() == []


def test_merge_into_one_pdf_in_input_order(client, fake):
    response = post(client, [doc("x.docx"), doc("y.xlsx", XLSX), doc("z.pptx", XLSX)], merge=True)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "belgeler-birlesik.pdf" in response.headers["content-disposition"]
    assert len(PdfReader(BytesIO(response.content)).pages) == 6
    english = post(client, [doc("x.docx"), doc("y.docx")], merge=True, lang="en")
    assert "documents-merged.pdf" in english.headers["content-disposition"]
    order = [Path(entry["args"][-1]).name for entry in calls()[:3]]
    assert order == ["doc000.docx", "doc001.xlsx", "doc002.pptx"]
    assert spool.spool_files() == []


def test_merge_with_one_file_is_just_that_pdf(client, fake):
    response = post(client, [doc("only.docx")], merge=True)
    assert response.status_code == 200
    assert "only.pdf" in response.headers["content-disposition"]
    assert len(PdfReader(BytesIO(response.content)).pages) == 2


def test_desktop_mode_hands_the_result_over(client, fake):
    app.state.desktop = True
    response = post(client, [doc("Rapor.docx")])
    assert response.headers["x-result-id"]
    results.clear()


def test_libreoffice_is_called_safely(client, fake):
    assert post(client, [doc("Rapor.docx")]).status_code == 200
    (call,) = calls()
    args = call["args"]
    assert args[0].startswith("-env:UserInstallation=file:///")
    for flag in ("--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo"):
        assert flag in args
    assert args[args.index("--convert-to") + 1] == "pdf"
    assert not [a for a in args if "macro" in a.lower() or a.startswith("--accept")]
    assert call["source_exists"] is True
    assert Path(args[-1]).suffix == ".docx" and "Rapor" not in args[-1]  # neutral input name
    # Compare real paths: on macOS the temp folder /var/... is a symlink to /private/var/...
    spool_folder = os.path.realpath(spool.spool_dir())
    outdir = args[args.index("--outdir") + 1]
    assert os.path.realpath(outdir).startswith(spool_folder)
    assert os.path.realpath(call["profile_dir"]).startswith(spool_folder)
    assert os.path.realpath(call["cwd"]).startswith(spool_folder)
    assert not Path(call["profile_dir"]).exists()  # the private profile is gone again
    assert spool.spool_files() == []


def test_csv_import_options_follow_the_separator(client, fake):
    assert post(client, [doc("a.csv", "Ad;Not\nÇalışma;5\nğüşı;6".encode())]).status_code == 200
    assert post(client, [doc("b.csv", b"a,b\n1,2\n3,4")]).status_code == 200
    first, second = calls()
    assert "--infilter=CSV:59,34,76,1" in first["args"]
    assert "--infilter=CSV:44,34,76,1" in second["args"]


def test_frozen_app_does_not_leak_its_libraries(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundle/lib")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    monkeypatch.setenv("QT_PLUGIN_PATH", "/bundle/qt")
    env = office._clean_env()
    assert env["LD_LIBRARY_PATH"] == "/usr/local/lib"
    assert "QT_PLUGIN_PATH" not in env
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG")
    assert "LD_LIBRARY_PATH" not in office._clean_env()


# ───────────── Failures ─────────────

def test_unavailable_gives_a_friendly_message(client, nothing):
    response = post(client, [doc()])
    assert response.status_code == 422
    assert response.json()["detail"] == office.MISSING_MESSAGE
    english = post(client, [doc()], lang="en")
    assert english.json()["detail"] == (
        "Converting Office files to PDF needs LibreOffice, which was not found on this computer."
    )
    assert spool.spool_files() == []


@pytest.mark.parametrize("mode", ["fail", "empty", "garbage"])
def test_failed_conversions_are_user_safe(client, fake, monkeypatch, caplog, mode):
    monkeypatch.setenv("FAKE_SOFFICE_MODE", mode)
    with caplog.at_level("WARNING", logger="pavrelio.office"):
        response = post(client, [doc("a.docx"), doc("Bozuk Belge.docx")])
    assert response.status_code == 422
    assert response.json()["detail"] == "a.docx dönüştürülemedi."
    assert "boom" not in response.text and "secret" not in response.text
    english = post(client, [doc("Bozuk.docx")], lang="en")
    assert english.json()["detail"] == "Bozuk.docx could not be converted."
    if mode == "fail":  # LibreOffice's own output is logged, never returned
        assert "boom: secret internal detail" in caplog.text
    assert not Path(calls()[0]["profile_dir"]).exists()
    assert spool.spool_files() == []


def test_later_failure_discards_earlier_results(fake, monkeypatch):
    original = office._verify_pdf
    seen = []

    def verify(path, label):
        seen.append(label)
        if len(seen) == 2:
            raise PdfToolError(f"{label} dönüştürülemedi.")
        original(path, label)

    monkeypatch.setattr(office, "_verify_pdf", verify)
    blobs = [("a.docx", Blob.from_bytes(DOCX)), ("b.docx", Blob.from_bytes(DOCX))]
    try:
        with pytest.raises(PdfToolError, match="b.docx"):
            office.convert_to_pdf(blobs)
    finally:
        for _name, blob in blobs:
            blob.close()
    assert spool.spool_files() == []


def pid_alive(pid: int) -> bool:
    return spool._pid_alive(pid)


def test_timeout_kills_the_whole_process_tree(client, fake, monkeypatch, tmp_path):
    pidfile = tmp_path / "pid.txt"
    monkeypatch.setenv("FAKE_SOFFICE_MODE", "hang")
    monkeypatch.setenv("FAKE_SOFFICE_PIDFILE", str(pidfile))
    monkeypatch.setattr(office, "BASE_TIMEOUT", 3.0)
    monkeypatch.setattr(office, "PER_MB_TIMEOUT", 0.0)
    started = time.monotonic()
    response = post(client, [doc("Yavas.docx")])
    assert time.monotonic() - started < 60
    assert response.status_code == 422
    assert response.json()["detail"] == "Yavas.docx dönüştürülürken süre aşıldı; işlem durduruldu."
    english = post(client, [doc("Yavas.docx")], lang="en")
    assert english.json()["detail"] == "Yavas.docx took too long to convert and was stopped."
    pid = int(pidfile.read_text())
    for _ in range(50):  # the kill is asynchronous on some systems
        if not pid_alive(pid):
            break
        time.sleep(0.1)
    assert not pid_alive(pid), "the hung fake soffice survived the timeout"
    assert spool.spool_files() == []


def test_timeout_scales_with_size_and_is_capped():
    assert office.timeout_for(0) == office.BASE_TIMEOUT
    assert office.timeout_for(10 * 1024 * 1024) == office.BASE_TIMEOUT + 10 * office.PER_MB_TIMEOUT
    assert office.timeout_for(10**12) == office.MAX_TIMEOUT


def test_conversions_never_overlap(fake, monkeypatch):
    monkeypatch.setenv("FAKE_SOFFICE_MODE", "slow")
    errors = []

    def work():
        blob = Blob.from_bytes(DOCX)
        try:
            for result in office.convert_to_pdf([("a.docx", blob)]):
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
    assert spool.spool_files() == []


# ───────────── Messages and names ─────────────

def test_every_office_message_is_translated():
    messages = [
        office.MISSING_MESSAGE, office.BAD_PATH_MESSAGE, office.NOT_FOUND_MESSAGE,
        office.NOT_RUNNABLE_MESSAGE, office.NOT_SAVED_MESSAGE,
        "En az bir Office dosyası seçin.",
        "Tek seferde en fazla 30 Office dosyası dönüştürülebilir.",
        "a.docx desteklenen bir Office biçimi değil.",
        "a.docx dönüştürülemedi.",
        "a.docx dönüştürülürken süre aşıldı; işlem durduruldu.",
    ]
    for message in messages:
        assert i18n.known_message(message), message
        assert i18n.translate(message, "en") != message
    assert i18n.suffix("birlesik", "en") == "merged"
    assert i18n.suffix("pdfler", "en") == "pdfs"


def test_display_name_is_message_safe():
    assert office.display_name("C:\\Users\\x\\Rapor.docx") == "Rapor.docx"
    assert office.display_name("/tmp/a/b.docx") == "b.docx"
    assert office.display_name("a\r\nb.docx") == "a b.docx"
    assert office.display_name(None) == "Dosya"
    assert len(office.display_name("x" * 500 + ".docx")) <= 80


def test_unique_names():
    assert office.unique_names(["a.pdf", "A.pdf", "a.pdf", "b.pdf"]) == [
        "a.pdf", "A-2.pdf", "a-3.pdf", "b.pdf",
    ]


def test_profile_uri_matches_the_private_folder(fake):
    blob = Blob.from_bytes(DOCX)
    try:
        for result in office.convert_to_pdf([("a.docx", blob)]):
            result.close()
    finally:
        blob.close()
    (call,) = calls()
    uri = call["args"][0].split("=", 1)[1]
    assert urlparse(uri).scheme == "file"
    assert unquote(urlparse(uri).path).rstrip("/").endswith("profile")
