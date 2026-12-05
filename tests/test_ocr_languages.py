"""Opt-in OCR language packs: pinned catalog, verified downloads, merged tessdata for OCR.
No real network (a fake opener); one optional real download is skipped by default."""

import hashlib
import os
import re
import threading
import time
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader

from pavrelio import i18n, ocr, ocr_languages, spool
from pavrelio.app import app, results
from pavrelio.errors import PdfToolError
from pavrelio.ocr_languages import Language

PAYLOAD = (b"fake-traineddata-" * 100)[:1500]


def language(code="zzz", data=PAYLOAD):
    return Language(code, "Deneme", "Test", len(data), hashlib.sha256(data).hexdigest())


class FakeResponse:
    def __init__(self, data, url="https://raw.githubusercontent.com/x", length=True, gate=None):
        self._stream = BytesIO(data)
        self._url = url
        self._gate = gate
        self.headers = {"Content-Length": str(len(data))} if length else {}

    def read(self, size=-1):
        if self._gate is not None:
            self._gate.wait(10)
        return self._stream.read(size)

    def geturl(self):
        return self._url

    def close(self):
        pass


@pytest.fixture
def packs(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(ocr_languages, "data_dir", lambda: data)
    monkeypatch.setattr(ocr_languages, "CATALOG", {"zzz": language()})
    monkeypatch.setattr(ocr_languages, "_jobs", {})
    monkeypatch.setattr(ocr_languages, "_cancel", {})
    return data / "tessdata"


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def wait_for(code, states=("installed", "error", "idle"), timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = ocr_languages.language_state(code)
        if state["state"] in states:
            return state
        time.sleep(0.02)
    raise AssertionError("download did not finish")


def serve(monkeypatch, data=PAYLOAD, **kwargs):
    seen = []

    def fake_open(url, timeout=ocr_languages.TIMEOUT):
        seen.append(url)
        return FakeResponse(data, **kwargs)

    monkeypatch.setattr(ocr_languages, "_open", fake_open)
    return seen


# ───────────── The pinned catalog ─────────────

def test_catalog_is_pinned_and_well_formed():
    catalog = ocr_languages.CATALOG
    assert 30 <= len(catalog) <= 60
    for code in ("ara", "aze", "bul", "ces", "chi_sim", "chi_tra", "dan", "deu", "ell", "fas",
                 "fin", "fra", "heb", "hin", "hun", "ind", "ita", "jpn", "kmr", "kor", "nld",
                 "nor", "pol", "por", "ron", "rus", "slk", "spa", "srp", "swe", "tha", "ukr",
                 "vie"):
        assert code in catalog, code
    for code, entry in catalog.items():
        assert code == entry.code and re.fullmatch(r"[a-z][a-z_]{2,15}", code)
        assert re.fullmatch(r"[0-9a-f]{64}", entry.sha256), code
        assert 100_000 < entry.size < 20_000_000, code
        assert entry.tr and entry.en
    assert not set(catalog) & set(ocr_languages.BUNDLED)
    assert re.fullmatch(r"[0-9a-f]{40}", ocr_languages.PINNED_COMMIT)
    url = ocr_languages.URL_TEMPLATE.format(code="aze")
    assert url == (
        "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"
        f"{ocr_languages.PINNED_COMMIT}/aze.traineddata"
    )


# ───────────── Download ─────────────

def test_successful_download_is_verified_and_installed(packs, monkeypatch):
    seen = serve(monkeypatch)
    state = ocr_languages.start_download("zzz")
    assert state["state"] == "downloading" and state["total"] == len(PAYLOAD)
    done = wait_for("zzz")
    assert done["state"] == "installed" and done["installed"] and done["progress"] == 1.0
    assert (packs / "zzz.traineddata").read_bytes() == PAYLOAD
    assert [p.name for p in packs.iterdir()] == ["zzz.traineddata"]  # no .part left
    assert seen == [ocr_languages.URL_TEMPLATE.format(code="zzz")]
    assert ocr_languages.installed_codes() == {"zzz"}
    again = ocr_languages.start_download("zzz")  # idempotent: nothing is fetched twice
    assert again["installed"] and len(seen) == 1


def test_hash_mismatch_deletes_the_file(packs, monkeypatch):
    serve(monkeypatch, data=b"X" * len(PAYLOAD))  # right size, wrong content
    ocr_languages.start_download("zzz")
    state = wait_for("zzz")
    assert state["state"] == "error" and state["error"] == ocr_languages.VERIFY_FAILED
    assert list(packs.iterdir()) == []
    assert ocr_languages.installed_codes() == set()


def test_truncated_download_is_rejected(packs, monkeypatch):
    serve(monkeypatch, data=PAYLOAD[:-10], length=False)
    ocr_languages.start_download("zzz")
    assert wait_for("zzz")["error"] == ocr_languages.VERIFY_FAILED
    assert list(packs.iterdir()) == []


def test_size_cap_stops_oversized_downloads(packs, monkeypatch):
    serve(monkeypatch, data=PAYLOAD + b"more", length=False)  # no Content-Length: counted
    ocr_languages.start_download("zzz")
    assert wait_for("zzz")["error"] == ocr_languages.TOO_BIG
    assert list(packs.iterdir()) == []
    serve(monkeypatch, data=PAYLOAD + b"more", length=True)  # declared too large up front
    ocr_languages.start_download("zzz")
    assert wait_for("zzz")["error"] == ocr_languages.TOO_BIG


def test_network_errors_are_user_safe(packs, monkeypatch):
    def offline(url, timeout=0):
        raise urllib.error.URLError("secret host detail")

    monkeypatch.setattr(ocr_languages, "_open", offline)
    ocr_languages.start_download("zzz")
    state = wait_for("zzz")
    assert state["error"] == ocr_languages.DOWNLOAD_FAILED
    assert "secret" not in str(state)


def test_unknown_language_is_refused(packs):
    with pytest.raises(PdfToolError, match="bulunamadı"):
        ocr_languages.start_download("qqq")
    with pytest.raises(PdfToolError):
        ocr_languages.start_download("../evil")


def test_only_https_github_hosts_are_allowed():
    ocr_languages.check_url("https://raw.githubusercontent.com/a/b")
    ocr_languages.check_url("https://media.githubusercontent.com/a")
    for bad in ("http://raw.githubusercontent.com/a", "https://evil.example/a",
                "https://raw.githubusercontent.com.evil.example/a", "file:///etc/passwd",
                "https://github.com.evil.example/x", "ftp://raw.githubusercontent.com/a"):
        with pytest.raises(urllib.error.URLError):
            ocr_languages.check_url(bad)


def test_redirect_to_another_host_is_refused():
    handler = ocr_languages._SafeRedirect()
    request = urllib.request.Request("https://raw.githubusercontent.com/a")
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example/x")
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(request, None, 302, "Found", {}, "http://raw.githubusercontent.com/x")
    allowed = handler.redirect_request(
        request, None, 302, "Found", {}, "https://media.githubusercontent.com/x"
    )
    assert allowed is not None


def test_open_sends_user_agent_timeout_and_checks_final_url(monkeypatch):
    captured = {}

    class Opener:
        def __init__(self, url):
            self.url = url

        def open(self, request, timeout=None):
            captured.update(request=request, timeout=timeout)
            return FakeResponse(b"", url=self.url)

    monkeypatch.setattr(
        ocr_languages.urllib.request, "build_opener", lambda *_h: Opener("https://raw.githubusercontent.com/z")
    )
    response = ocr_languages._open("https://raw.githubusercontent.com/z")
    assert response.geturl().startswith("https://raw.githubusercontent.com")
    from pavrelio import __version__

    assert captured["request"].get_header("User-agent") == f"Pavrelio/{__version__}"
    assert captured["timeout"] == ocr_languages.TIMEOUT
    monkeypatch.setattr(
        ocr_languages.urllib.request, "build_opener", lambda *_h: Opener("https://evil.example/z")
    )
    with pytest.raises(urllib.error.URLError):
        ocr_languages._open("https://raw.githubusercontent.com/z")
    with pytest.raises(urllib.error.URLError):
        ocr_languages._open("http://raw.githubusercontent.com/z")


def test_cancel_while_downloading(packs, monkeypatch):
    gate = threading.Event()
    serve(monkeypatch, gate=gate)
    ocr_languages.start_download("zzz")
    assert ocr_languages.language_state("zzz")["state"] == "downloading"
    ocr_languages.remove("zzz")  # cancels
    gate.set()
    assert wait_for("zzz")["state"] == "idle"
    assert not list(packs.glob("*")) or list(packs.glob("*")) == []


# ───────────── Remove, status, endpoints ─────────────

def test_remove_and_bundled_protection(packs, monkeypatch):
    serve(monkeypatch)
    ocr_languages.start_download("zzz")
    wait_for("zzz")
    ocr_languages.remove("zzz")
    assert ocr_languages.installed_codes() == set()
    assert ocr_languages.language_state("zzz")["state"] == "idle"
    for code in ocr_languages.BUNDLED:
        with pytest.raises(PdfToolError, match="kaldırılamaz"):
            ocr_languages.remove(code)
    with pytest.raises(PdfToolError):
        ocr_languages.remove("qqq")


def test_endpoints_download_list_and_delete(client, packs, monkeypatch):
    serve(monkeypatch)
    listing = client.get("/api/ocr/languages").json()
    assert listing["bundled"] == ["eng", "tur", "osd"]
    (row,) = listing["languages"]
    assert row["code"] == "zzz" and row["installed"] is False and row["state"] == "idle"
    assert row["name"] == "Deneme" and row["size"] == len(PAYLOAD)
    assert client.get("/api/ocr/languages", headers={"X-Lang": "en"}).json()["languages"][0][
        "name"
    ] == "Test"

    started = client.post("/api/ocr/languages/zzz")
    assert started.status_code == 202 and started.json()["code"] == "zzz"
    wait_for("zzz")
    row = client.get("/api/ocr/languages").json()["languages"][0]
    assert row["installed"] and row["state"] == "installed"

    assert client.post("/api/ocr/languages/nope").status_code == 422
    assert client.delete("/api/ocr/languages/eng").json()["detail"] == (
        "Bu dil uygulamayla birlikte gelir; kaldırılamaz."
    )
    assert client.delete("/api/ocr/languages/eng", headers={"X-Lang": "en"}).json()["detail"] == (
        "This language comes with the app and cannot be removed."
    )
    assert client.delete("/api/ocr/languages/zzz").status_code == 204
    assert client.get("/api/ocr/languages").json()["languages"][0]["installed"] is False


def test_error_message_is_translated_in_the_listing(client, packs, monkeypatch):
    serve(monkeypatch, data=b"Y" * len(PAYLOAD))
    client.post("/api/ocr/languages/zzz")
    wait_for("zzz")
    row = client.get("/api/ocr/languages", headers={"X-Lang": "en"}).json()["languages"][0]
    assert row["error"] == (
        "The downloaded language pack could not be verified; the file was deleted."
    )


def test_csrf_guard_covers_post_and_delete(client, packs, monkeypatch):
    calls = serve(monkeypatch)
    headers = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}
    assert client.post("/api/ocr/languages/zzz", headers=headers).status_code == 403
    assert client.delete("/api/ocr/languages/zzz", headers=headers).status_code == 403
    assert client.post("/api/ocr/languages/zzz", headers={"Origin": "null"}).status_code == 403
    time.sleep(0.2)
    assert calls == [] and not packs.exists()


def test_every_message_is_translated():
    for message in (
        ocr_languages.UNKNOWN_MESSAGE, ocr_languages.BUNDLED_MESSAGE,
        ocr_languages.DOWNLOAD_FAILED, ocr_languages.VERIFY_FAILED, ocr_languages.TOO_BIG,
        ocr_languages.NOT_SAVED,
    ):
        assert i18n.known_message(message), message


# ───────────── OCR uses the user's languages ─────────────

ENGINE = ocr.find_tesseract()
needs_tesseract = pytest.mark.skipif(
    ENGINE is None or "eng" not in ENGINE.languages or not ENGINE.data_dir,
    reason="Tesseract with English data is not installed",
)


def scanned_pdf() -> bytes:
    from pavrelio.tools_service import images_to_pdf

    image = Image.new("RGB", (1240, 400), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=72)
    except TypeError:
        font = ImageFont.load_default()
    draw.text((60, 140), "HELLO OCR WORLD", fill="black", font=font)
    output = BytesIO()
    image.save(output, format="PNG")
    return images_to_pdf([("scan.png", output.getvalue())], "fit", "auto", "none")


@needs_tesseract
def test_ocr_status_and_ocr_run_use_a_user_installed_language(packs, monkeypatch):
    eng = Path(ENGINE.data_dir) / "eng.traineddata"
    data = eng.read_bytes()
    monkeypatch.setattr(ocr_languages, "CATALOG", {"zzz": language("zzz", data)})
    packs.mkdir(parents=True)
    (packs / "zzz.traineddata").write_bytes(data)  # a user-installed copy of English as "zzz"

    status = ocr.ocr_status()
    by_code = {item["code"]: item for item in status["languages"]}
    assert by_code["zzz"]["source"] == "user" and by_code["eng"]["source"] == "bundled"
    assert by_code["zzz"]["name"] == "Deneme"
    assert ocr.ocr_status("en")["languages"][-1]["name"] == "Test"

    scanned = scanned_pdf()
    result, recognised, _skipped = ocr.ocr_pdf(scanned, ["zzz"])
    assert recognised == 1
    text = PdfReader(BytesIO(result)).pages[0].extract_text().upper()
    assert "OCR" in text or "HELLO" in text
    # Mixed bundled + user languages work too, and the engine's own folder stays untouched.
    mixed, recognised, _ = ocr.ocr_pdf(scanned, ["eng", "zzz"])
    assert recognised == 1
    assert not (Path(ENGINE.data_dir) / "zzz.traineddata").exists()
    assert spool.spool_files() == []


@needs_tesseract
def test_unknown_language_still_falls_back(packs):
    result, recognised, _ = ocr.ocr_pdf(scanned_pdf(), ["qqq"])  # falls back to English
    assert recognised == 1


@needs_tesseract
def test_merged_folder_contains_only_what_is_needed(packs, tmp_path):
    data = (Path(ENGINE.data_dir) / "eng.traineddata").read_bytes()
    packs.mkdir(parents=True)
    (packs / "zzz.traineddata").write_bytes(data)
    folder = tmp_path / "run"
    folder.mkdir()
    merged = ocr._merged_engine(ENGINE, ["zzz"], folder)
    names = {p.name for p in Path(merged.tessdata).iterdir()}
    assert "zzz.traineddata" in names and "eng.traineddata" not in names
    assert "pdf.ttf" in names or not (Path(ENGINE.data_dir) / "pdf.ttf").exists()
    assert ocr._merged_engine(ENGINE, ["eng"], folder) is ENGINE  # nothing to merge


# ───────────── Optional: the real repository ─────────────

@pytest.mark.skipif(
    os.environ.get("PAVRELIO_NETWORK_TESTS") != "1", reason="real-network test (opt-in)"
)
def test_real_download_of_a_small_language(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr_languages, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(ocr_languages, "_jobs", {})
    ocr_languages.start_download("vie")
    state = wait_for("vie", timeout=120)
    assert state["state"] == "installed", state
    ocr_languages.remove("vie")
