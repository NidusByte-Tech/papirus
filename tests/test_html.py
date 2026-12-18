"""HTML -> PDF with a fake Chromium (no real browser needed; see test_html_real.py)."""

import json
import os
import socket
import stat
import sys
import threading
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from pavrelio import browser, html_service, i18n, office, settings, spool
from pavrelio.app import app, batches, results
from pavrelio.errors import PdfToolError
from pavrelio.spool import Blob

SCRIPT = r'''
import json, os, shutil, sys, time
from pathlib import Path
from urllib.parse import unquote, urlparse

# On Windows the .cmd launcher needs "<-loopback>" quoted (see the fake fixture): undo that.
args = [a[1:-1] if len(a) > 1 and a[0] == '"' and a[-1] == '"' else a for a in sys.argv[1:]]
mode = os.environ.get("FAKE_BROWSER_MODE", "ok")
log = os.environ.get("FAKE_BROWSER_LOG")
if "--version" in args:
    if os.environ.get("FAKE_BROWSER_NOVERSION"):
        sys.exit(0)
    print(os.environ.get("FAKE_BROWSER_VERSION", "Microsoft Edge 158.0.4370.61 "))
    sys.exit(0)
output = Path([a for a in args if a.startswith("--print-to-pdf=")][0].split("=", 1)[1])
from urllib.request import ProxyHandler, build_opener
url = args[-1]
site = sorted(Path.cwd().glob("site*"))[0]
page_entry = unquote(urlparse(url).path).split("/", 2)[2]
html = build_opener(ProxyHandler({})).open(url, timeout=15).read().decode("utf-8", "replace")
profile = [a for a in args if a.startswith("--user-data-dir=")][0].split("=", 1)[1]
(Path(profile) / "Default").mkdir(parents=True, exist_ok=True)
(Path(profile) / "Default" / "Preferences").write_text("{}")
entry = {
    "args": args, "cwd": os.getcwd(), "entry": page_entry, "site": site.name, "url": url,
    "profile": profile, "html": html,
    "siblings": sorted(
        str(p.relative_to(site)).replace(os.sep, "/") for p in site.rglob("*") if p.is_file()
    ),
    "xdg": os.environ.get("XDG_CONFIG_HOME"), "start": time.time(),
}
if os.environ.get("FAKE_BROWSER_PIDFILE"):
    Path(os.environ["FAKE_BROWSER_PIDFILE"]).write_text(str(os.getpid()))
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
shutil.copy(os.environ["FAKE_BROWSER_PDF"], output)
print(f"1234 bytes written to file {output}")
'''

HTML = (
    "<!doctype html><html><head><meta charset=utf-8><title>t</title></head>"
    "<body>Merhaba</body></html>"
)


def pdf_bytes(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=260)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_fake(folder: Path, name: str = "chromium") -> Path:
    """A fake browser: a Python script plus a launcher (.cmd on Windows, shebang on POSIX)."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_browser.py"
    script.write_text(SCRIPT, encoding="utf-8")
    if sys.platform == "win32":
        launcher = folder / f"{name}.cmd"
        launcher.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    else:
        launcher = folder / name
        launcher.write_text(f"#!{sys.executable}\n{SCRIPT}", encoding="utf-8")
        launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return launcher


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A working fake browser, selected through PAVRELIO_BROWSER; nothing else is detected."""
    launcher = make_fake(tmp_path / "bin")
    template = tmp_path / "template.pdf"
    template.write_bytes(pdf_bytes(2))
    log = tmp_path / "calls.jsonl"
    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(browser, "_auto_candidates", lambda: [])
    monkeypatch.setattr(browser, "ALLOWED_NAMES", browser.ALLOWED_NAMES | {launcher.name.lower()})
    monkeypatch.setenv("PAVRELIO_BROWSER", str(launcher))
    if sys.platform == "win32":
        # cmd.exe would read the "<" of "--proxy-bypass-list=<-loopback>" as a redirection; a
        # real browser is an .exe and never goes through cmd.
        original = html_service.build_argv
        monkeypatch.setattr(
            html_service, "build_argv",
            lambda *a, **k: [f'"{x}"' if "<" in x or ">" in x else x for x in original(*a, **k)],
        )
    monkeypatch.setenv("FAKE_BROWSER_PDF", str(template))
    monkeypatch.setenv("FAKE_BROWSER_LOG", str(log))
    for variable in ("FAKE_BROWSER_MODE", "FAKE_BROWSER_NOVERSION", "FAKE_BROWSER_VERSION",
                     "FAKE_BROWSER_PIDFILE"):
        monkeypatch.delenv(variable, raising=False)
    browser.find_browser(refresh=True)
    spool.cleanup()
    yield launcher
    browser.find_browser(refresh=True)


@pytest.fixture
def nothing(tmp_path, monkeypatch):
    """No browser anywhere."""
    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(browser, "_auto_candidates", lambda: [])
    monkeypatch.delenv("PAVRELIO_BROWSER", raising=False)
    browser.find_browser(refresh=True)
    yield
    browser.find_browser(refresh=True)


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    batches.clear()
    app.state.desktop = False
    results.clear()


def calls() -> list[dict]:
    path = Path(os.environ["FAKE_BROWSER_LOG"])
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def post(client, files, lang="tr", **fields):
    data = {key: str(value).lower() if isinstance(value, bool) else str(value)
            for key, value in fields.items()}
    return client.post(
        "/api/convert/html",
        files=[("files", item) for item in files],
        data=data,
        headers={"X-Lang": lang},
    )


def page(name="sayfa.html", html=HTML):
    return (name, html.encode("utf-8"), "text/html")


def make_zip(members: dict[str, bytes | str]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return output.getvalue()


def archive(name: str, members: dict[str, bytes | str]):
    return (name, make_zip(members), "application/zip")


# ───────────── Detection ─────────────

def test_detection_order_settings_then_env_then_auto(tmp_path, monkeypatch, nothing):
    first, second, third = (make_fake(tmp_path / n) for n in ("a", "b", "c"))
    monkeypatch.setattr(browser, "ALLOWED_NAMES", browser.ALLOWED_NAMES | {first.name.lower()})
    monkeypatch.setattr(browser, "_auto_candidates", lambda: [str(third)])
    found = browser.find_browser(refresh=True)
    assert (found.source, found.path, found.version, found.major) == (
        "auto", str(third), "158.0.4370.61", 158,
    )
    monkeypatch.setenv("PAVRELIO_BROWSER", str(second))
    found = browser.find_browser(refresh=True)
    assert (found.source, found.path) == ("env", str(second))
    settings.set_value("browser_path", str(first))
    found = browser.find_browser(refresh=True)
    assert (found.source, found.path) == ("settings", str(first))
    # A saved path that no longer works falls through to the next candidate.
    settings.set_value("browser_path", str(tmp_path / "gone" / first.name))
    assert browser.find_browser(refresh=True).source == "env"
    monkeypatch.setenv("FAKE_BROWSER_VERSION", "Some Other Program 1.0")
    assert browser.find_browser(refresh=True) is None


def test_result_is_cached_until_refresh(fake, monkeypatch):
    assert browser.find_browser().source == "env"
    monkeypatch.delenv("PAVRELIO_BROWSER")
    assert browser.find_browser() is not None
    assert browser.find_browser(refresh=True) is None


@pytest.mark.parametrize(("output", "expected"), [
    ("Microsoft Edge 158.0.4370.61 \n", ("158.0.4370.61", 158)),
    ("Google Chrome 120.0.6099.109 \n", ("120.0.6099.109", 120)),
    ("Chromium 119.0.6045.199 Built on Ubuntu\n", ("119.0.6045.199", 119)),
    ("Brave Browser 120.1.61.109\n", ("120.1.61.109", 120)),
    ("Chromium 112.0.5615.0 snap\n", ("112.0.5615.0", 112)),
    ("Mozilla Firefox 120.0\n", None),
    ("Some Other Program 1.0", None),
    ("", None),
])
def test_version_parsing(output, expected):
    assert browser.parse_version(output) == expected


@pytest.mark.parametrize(("banner", "usable"), [
    ("Google Chrome 111.0.5563.64", False),
    ("Google Chrome 112.0.5615.49", True),
    ("Microsoft Edge 99.0.1150.30", False),
])
def test_minimum_version(fake, monkeypatch, banner, usable):
    monkeypatch.setenv("FAKE_BROWSER_VERSION", banner)
    assert (browser.find_browser(refresh=True) is not None) is usable


def test_windows_gui_exe_without_version_output(fake, tmp_path, monkeypatch):
    """chrome.exe / msedge.exe may print nothing for --version: the version comes from the
    folder next to the exe, or the browser is accepted by its well-known file name."""
    monkeypatch.setenv("FAKE_BROWSER_NOVERSION", "1")
    assert browser.find_browser(refresh=True) is None  # nothing to learn the version from
    (fake.parent / "9.0.1.2").mkdir()
    (fake.parent / "120.0.6099.109").mkdir()
    (fake.parent / "not-a-version").mkdir()
    found = browser.find_browser(refresh=True)
    assert (found.version, found.major) == ("120.0.6099.109", 120)
    (fake.parent / "120.0.6099.109").rmdir()
    (fake.parent / "9.0.1.2").rmdir()
    assert browser.find_browser(refresh=True) is None

    exe = tmp_path / "msedge.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(browser, "_run", lambda *a, **k: office.RunResult(0, "", False))
    assert browser._probe(str(exe)) == ("", None)
    other = tmp_path / "other.exe"
    other.write_bytes(b"MZ")
    assert browser._probe(str(other)) is None


def test_file_version_from_visual_elements_manifest(tmp_path):
    exe = tmp_path / "chrome.exe"
    exe.write_bytes(b"MZ")
    (tmp_path / "chrome.VisualElementsManifest.xml").write_text(
        '<Application><VisualElements Square150x150Logo="121.0.6167.85\\VisualElements\\a.png"/>'
        "</Application>", encoding="utf-8",
    )
    assert browser.file_version(exe) == "121.0.6167.85"


def test_platform_defaults_are_plausible():
    assert all(isinstance(path, str) and path for path in browser._auto_candidates())


def test_windows_defaults_name_edge_and_chrome(monkeypatch):
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setenv("ProgramFiles(x86)", r"C:\Program Files (x86)")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\u\AppData\Local")
    paths = [p.replace("\\", "/") for p in browser._windows_candidates()]
    assert any(p.endswith("Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
               for p in paths)
    assert any(p.endswith("Program Files/Microsoft/Edge/Application/msedge.exe") for p in paths)
    assert any(p.endswith("Program Files/Google/Chrome/Application/chrome.exe") for p in paths)
    assert any(p.endswith("AppData/Local/Google/Chrome/Application/chrome.exe") for p in paths)


def test_mac_defaults(monkeypatch):
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="darwin"))
    paths = browser._auto_candidates()
    assert "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" in paths
    assert "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" in paths
    assert "/Applications/Chromium.app/Contents/MacOS/Chromium" in paths
    assert any(p.startswith(str(Path.home() / "Applications")) for p in paths)


def test_status_endpoint(client, fake, monkeypatch):
    body = client.get("/api/html/status").json()
    assert body == {
        "available": True, "version": "158.0.4370.61", "path": str(fake), "source": "env",
    }
    monkeypatch.delenv("PAVRELIO_BROWSER")
    assert client.get("/api/html/status").json()["available"] is True  # cached
    refreshed = client.get("/api/html/status?refresh=true").json()
    assert refreshed == {"available": False, "version": None, "path": None, "source": None}


# ───────────── Settings ─────────────

def settings_file(tmp_path: Path) -> Path:
    return tmp_path / "data" / "settings.json"


def test_settings_save_clear_and_persist(client, fake, tmp_path, monkeypatch):
    monkeypatch.delenv("PAVRELIO_BROWSER")
    browser.find_browser(refresh=True)
    assert client.get("/api/settings/browser").json()["available"] is False
    saved = client.post("/api/settings/browser", data={"path": str(fake)})
    assert saved.status_code == 200
    body = saved.json()
    assert body["available"] is True and body["source"] == "settings"
    assert body["configured_path"] == str(fake)
    assert json.loads(settings_file(tmp_path).read_text("utf-8")) == {"browser_path": str(fake)}
    assert client.get("/api/settings/browser").json()["configured_path"] == str(fake)
    cleared = client.post("/api/settings/browser", data={"path": ""}).json()
    assert cleared["available"] is False and cleared["configured_path"] is None
    assert json.loads(settings_file(tmp_path).read_text("utf-8")) == {}


def test_settings_validation_saves_nothing(client, fake, tmp_path, monkeypatch):
    monkeypatch.delenv("PAVRELIO_BROWSER")
    notes = tmp_path / "notes.txt"
    notes.write_text("hello")
    not_found = "Belirtilen dosya bulunamadı. Tam dosya yolunu yazın."
    cases = {
        str(tmp_path / "missing" / fake.name): not_found,
        "relative/chrome": not_found,
        str(notes): "Bu dosya Chrome, Edge veya Chromium tarayıcısı gibi görünmüyor.",
    }
    for value, message in cases.items():
        response = client.post("/api/settings/browser", data={"path": value})
        assert response.status_code == 422
        assert response.json()["detail"] == message
    monkeypatch.setenv("FAKE_BROWSER_VERSION", "Google Chrome 100.0.1")
    old = client.post("/api/settings/browser", data={"path": str(fake)})
    assert old.status_code == 422
    assert old.json()["detail"] == (
        "Bu dosya çalıştırılamadı veya desteklenen (112 ve üzeri) bir Chromium sürümü değil."
    )
    english = client.post(
        "/api/settings/browser", data={"path": str(notes)}, headers={"X-Lang": "en"}
    )
    assert english.json()["detail"] == (
        "This file does not look like a Chrome, Edge or Chromium browser."
    )
    assert not settings_file(tmp_path).exists() or json.loads(
        settings_file(tmp_path).read_text("utf-8")
    ) == {}


def test_settings_accepts_known_names_only(tmp_path):
    for name in ("chrome.exe", "msedge.exe", "chromium", "google-chrome-stable",
                 "microsoft-edge", "Google Chrome", "Microsoft Edge"):
        assert name.lower() in browser.ALLOWED_NAMES
    assert "firefox" not in browser.ALLOWED_NAMES
    assert "cmd.exe" not in browser.ALLOWED_NAMES


# ───────────── Conversion ─────────────

def test_single_page_gives_a_pdf_named_after_the_source(client, fake):
    response = post(client, [page("Rapor.html")])
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "Rapor.pdf" in response.headers["content-disposition"]
    assert len(PdfReader(BytesIO(response.content)).pages) == 2
    assert spool.spool_files() == []


def test_htm_extension_and_utf8_name(client, fake):
    response = post(client, [page("Çalışma Özeti.htm")])
    assert response.status_code == 200
    assert "UTF-8''%C3%87al%C4%B1%C5%9Fma%20%C3%96zeti.pdf" in response.headers[
        "content-disposition"]


def test_several_inputs_give_a_zip_with_unique_names(client, fake):
    response = post(client, [page("a.html"), page("A.htm"), page("b.html")])
    assert response.status_code == 200
    names = ZipFile(BytesIO(response.content)).namelist()
    assert names == ["a.pdf", "A-2.pdf", "b.pdf"]
    assert "sayfalar-pdfler.zip" in response.headers["content-disposition"]


def test_merge_into_one_pdf_in_input_order(client, fake):
    response = post(client, [page("a.html"), page("b.html")], merge=True)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert len(PdfReader(BytesIO(response.content)).pages) == 4
    assert [c["site"] for c in calls()] == ["site000", "site001"]


def test_browser_is_called_safely(client, fake):
    assert post(client, [page("Rapor.html")]).status_code == 200
    (call,) = calls()
    args = call["args"]
    assert args[0] == "--headless=new"
    for flag in (
        "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
        "--disable-sync", "--disable-background-networking", "--disable-component-update",
        "--disable-default-apps", "--no-pdf-header-footer", "--disable-breakpad",
    ):
        assert flag in args
    assert any(a.startswith("--disable-features=") and "Translate" in a for a in args)
    # The network is blocked: a dead proxy, only loopback bypasses it, nothing resolves.
    assert "--proxy-server=127.0.0.1:9" in args
    origin = args[-1].split("/")[2]
    assert f"--proxy-bypass-list=<-loopback>;{origin}" in args  # only the page's own server
    assert "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1" in args
    assert args[-1].startswith("http://127.0.0.1:") and args[-1].endswith("/page.html")
    assert not [a for a in args if a.startswith("file:")]
    assert not [a for a in args[:-1] if a.startswith(("http:", "https:"))]
    assert not [a for a in args if "scriptEnabled" in a]
    assert not [a for a in args if a.startswith("--virtual-time-budget")]  # JavaScript is off
    assert "--remote-debugging-port" not in " ".join(args)
    # Compare real paths: on macOS the temp folder /var/... is a symlink to /private/var/...
    spool_folder = os.path.realpath(spool.spool_dir())
    profile_arg = next(a for a in args if a.startswith("--user-data-dir="))
    assert call["profile"] == profile_arg.split("=", 1)[1]
    assert os.path.realpath(call["profile"]).startswith(spool_folder)
    assert os.path.realpath(call["cwd"]).startswith(spool_folder)
    assert os.path.realpath(call["xdg"]).startswith(spool_folder)
    assert "Rapor" not in call["url"]  # a neutral name, never the user's
    with pytest.raises(OSError):  # the page server is closed again
        socket.create_connection(("127.0.0.1", int(origin.split(":")[1])), timeout=2).close()
    assert not Path(call["profile"]).exists()  # the private profile is gone again
    assert spool.spool_files() == []


def test_javascript_option_changes_flags_and_policy(client, fake):
    assert post(client, [page()], javascript=False).status_code == 200
    assert post(client, [page()], javascript=True).status_code == 200
    off, on = calls()
    assert not [a for a in off["args"] if a.startswith("--virtual-time-budget")]
    assert "--virtual-time-budget=5000" in on["args"]
    assert "script-src 'none'" in off["html"]
    assert "script-src 'none'" not in on["html"] and "script-src 'self'" in on["html"]
    assert "connect-src 'none'" in off["html"]
    for policy in (off["html"], on["html"]):
        assert "default-src 'none'" in policy
        assert "http:" not in policy.split("Content-Security-Policy")[1].split(">")[0]


def test_print_css_is_injected(client, fake):
    assert post(client, [page()]).status_code == 200
    assert post(
        client, [page()], paper="letter", orientation="landscape", margins="none",
        background=False, scale=80,
    ).status_code == 200
    default, custom = calls()
    assert "@page { size: A4 portrait; margin: 20mm; }" in default["html"]
    assert "print-color-adjust: exact" in default["html"]
    assert "zoom" not in default["html"]
    assert "@page { size: letter landscape; margin: 0; }" in custom["html"]
    assert "print-color-adjust" not in custom["html"]
    assert "background: none !important" in custom["html"]
    assert "background: none" not in default["html"]
    assert "html { zoom: 0.8000; }" in custom["html"]
    # The page itself is intact, with the policy right after the charset declaration.
    assert "Merhaba</body>" in custom["html"]
    assert custom["html"].index("charset=utf-8>") < custom["html"].index("Content-Security-Policy")


@pytest.mark.parametrize("fields", [
    {"paper": "tabloid"}, {"orientation": "diagonal"}, {"margins": "huge"},
    {"scale": 10}, {"scale": 500}, {"scale": "nan"},
])
def test_invalid_options_are_refused(client, fake, fields):
    response = post(client, [page()], **fields)
    assert response.status_code in (400, 422)
    assert not Path(os.environ["FAKE_BROWSER_LOG"]).exists()


def test_prepare_html_placement():
    options = html_service.parse_options()
    no_head = html_service.prepare_html(b"<p>x</p>", options).decode()
    assert no_head.startswith('<meta http-equiv="Content-Security-Policy"')
    with_head = html_service.prepare_html(b"<!DOCTYPE html><HTML><HEAD><title>a</title>", options)
    text = with_head.decode()
    assert text.index("<HEAD>") < text.index("Content-Security-Policy") < text.index("<title>")
    header = html_service.prepare_html(b"<header>x</header>", options).decode()
    assert header.startswith("<meta")  # <header> is not <head>
    utf16 = html_service.prepare_html("<p>Çalışma</p>".encode("utf-16"), options)
    assert "Çalışma".encode() in utf16 and b'<meta charset="utf-8">' in utf16
    after_doctype = html_service.prepare_html(b"<!doctype html>\n<p>x</p>", options).decode()
    assert after_doctype.startswith("<!doctype html><meta http-equiv")
    # A charset declaration in the first bytes stays within the encoding prescan window.
    legacy = (b'<html><head><meta http-equiv="Content-Type" '
              b'content="text/html; charset=windows-1254">')
    assert html_service.prepare_html(legacy, options).index(b"charset=windows-1254") < 1024


def test_network_references_are_neutralised():
    n = html_service.neutralize_network_references
    assert n(b'<img src="//cdn.example.com/a.png">') == b'<img src="blocked://cdn.example.com/a.png">'
    assert n(b"a{background:url(//x.y/z.png)}") == b"a{background:url(blocked://x.y/z.png)}"
    assert n(b"a{background:url('\\\\host\\share\\a.png')}") == (
        b"a{background:url('blocked://host\\share\\a.png')}"
    )
    assert n(b"<img src='file://server/share/a.png'>") == b"<img src='blocked://server/share/a.png'>"
    assert n(b'<img srcset="a.png 1x, //cdn/b.png 2x">') == (
        b'<img srcset="a.png 1x, blocked://cdn/b.png 2x">'
    )
    # Local references, normal URLs and prose are left alone.
    for same in (
        b'<img src="file:///C:/a.png">', b'<img src="file://localhost/C:/a.png">',
        b'<a href="https://example.com/x">x</a>', b"<p>see //comment and http://x</p>",
        b'<img src="images/a.png">', b'<img src="/abs/a.png">', b'<script>x = "a" // c</script>',
    ):
        assert n(same) == same


def test_local_files_in_a_zip_are_available(client, fake):
    files = {
        "index.html": '<link rel="stylesheet" href="css/site.css"><img src="//cdn.x/a.png">',
        "css/site.css": "body { background: url(//cdn.example.com/bg.png); color: red }",
        "img/a.png": b"\x89PNG\r\n\x1a\n",
    }
    response = post(client, [archive("site.zip", files)])
    assert response.status_code == 200
    (call,) = calls()
    assert call["siblings"] == ["css/site.css", "img/a.png", "index.html"]
    assert "blocked://cdn.x/a.png" in call["html"]
    assert "Content-Security-Policy" in call["html"]
    assert "site.pdf" in response.headers["content-disposition"]


# ───────────── The page server ─────────────

def test_page_server_serves_only_files_inside_its_folder(tmp_path):
    root = tmp_path / "site"
    (root / "sub").mkdir(parents=True)
    (root / "index.html").write_text("<p>ok</p>")
    (root / "sub" / "a.css").write_text("p{}")
    (tmp_path / "secret.txt").write_text("TOP-SECRET")
    import urllib.error
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def fetch(path, method="GET", token=None):
        server_token = server.token if token is None else token
        url = f"http://127.0.0.1:{server.port}/{server_token}/{path}"
        request = urllib.request.Request(url, method=method)
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            return error.code, b"", error.headers

    with html_service.PageServer(root) as server:
        status, body, headers = fetch("index.html")
        assert (status, body) == (200, b"<p>ok</p>")
        assert headers["Content-Type"] == "text/html"
        assert fetch("sub/a.css")[2]["Content-Type"] == "text/css"
        assert fetch("index.html", "HEAD")[0] == 200
        assert fetch("index.html", "POST")[0] == 405
        assert fetch("index.html", "PUT")[0] == 405
        for attack in ("../secret.txt", "%2e%2e/secret.txt", "sub/../../secret.txt",
                       "..%2fsecret.txt", "sub%2f..%2f..%2fsecret.txt", "sub", "", "missing.html",
                       "..%5csecret.txt", "index.html%00.png"):
            assert fetch(attack)[0] == 404, attack
        assert fetch("index.html", token="wrong")[0] == 404
        assert fetch("index.html", token="")[0] == 404
        raw = f"http://127.0.0.1:{server.port}/index.html"
        with pytest.raises(urllib.error.HTTPError):  # no token at all
            opener.open(raw, timeout=5)
        assert server.resolve(f"/{server.token}/../secret.txt") is None
        port = server.port
    with pytest.raises(OSError):  # closed again after the block
        socket.create_connection(("127.0.0.1", port), timeout=2).close()


def test_page_server_refuses_symlinks(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (tmp_path / "secret.txt").write_text("TOP-SECRET")
    try:
        (root / "link.txt").symlink_to(tmp_path / "secret.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    with html_service.PageServer(root) as server:
        assert server.resolve(f"/{server.token}/link.txt") is None


def test_server_is_closed_after_a_timeout(client, fake, monkeypatch):
    seen = []
    original = html_service.PageServer.__init__

    def spy(self, root):
        original(self, root)
        seen.append(self.port)

    monkeypatch.setattr(html_service.PageServer, "__init__", spy)
    monkeypatch.setenv("FAKE_BROWSER_MODE", "hang")
    monkeypatch.setattr(html_service, "BASE_TIMEOUT", 2.0)
    assert post(client, [page()]).status_code == 422
    assert len(seen) == 1
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", seen[0]), timeout=2).close()


# ───────────── ZIP handling ─────────────

def entry_of(call: dict) -> str:
    return call["entry"]


def test_entry_selection_rules(client, fake):
    cases = [
        ({"only.html": "x"}, None, "only.html"),
        ({"index.html": "x", "other.html": "y"}, None, "index.html"),
        ({"INDEX.HTM": "x", "a/b.html": "y"}, None, "INDEX.HTM"),
        ({"site/index.html": "x", "site/b.html": "y", "site/c.html": "z"}, None, "site/index.html"),
        ({"index.html": "x", "sub/index.html": "y"}, None, "index.html"),
        ({"a.html": "x", "b.html": "y"}, "b.html", "b.html"),
        ({"a.html": "x", "sub/b.html": "y"}, "sub/b.html", "sub/b.html"),
        ({"a.html": "x", "sub/b.html": "y"}, "B.HTML", "sub/b.html"),  # unique file name
        ({"index.html": "x", "b.html": "y"}, "missing.html", "index.html"),  # falls back
        ({"__MACOSX/._index.html": "junk", "index.html": "x"}, None, "index.html"),
    ]
    for members, entry, expected in cases:
        Path(os.environ["FAKE_BROWSER_LOG"]).unlink(missing_ok=True)
        fields = {"entry": entry} if entry else {}
        response = post(client, [archive("s.zip", members)], **fields)
        assert response.status_code == 200, (members, entry, response.text)
        assert entry_of(calls()[0]) == expected, (members, entry)


def test_ambiguous_zip_asks_the_user_to_choose(client, fake):
    members = {"b.html": "x", "a/z.html": "y", "a.htm": "z", "style.css": "p{}"}
    response = post(client, [archive("two.zip", members)])
    assert response.status_code == 409
    body = response.json()
    assert body["detail"] == (
        "two.zip: ZIP içinde birden fazla HTML dosyası var. Dönüştürülecek dosyayı seçin."
    )
    assert body["candidates"] == ["a.htm", "a/z.html", "b.html"]
    english = post(client, [archive("two.zip", members)], lang="en")
    assert english.json()["detail"] == (
        "two.zip: the ZIP contains several HTML files. Choose the one to convert."
    )
    assert not Path(os.environ["FAKE_BROWSER_LOG"]).exists()
    assert spool.spool_files() == []
    chosen = post(client, [archive("two.zip", members)], entry="a/z.html")
    assert chosen.status_code == 200
    assert entry_of(calls()[0]) == "a/z.html"


def test_zip_without_a_page(client, fake):
    response = post(client, [archive("empty.zip", {"a.css": "p{}", "b.png": b"x"})])
    assert response.status_code == 422
    assert response.json()["detail"] == "empty.zip: ZIP içinde HTML dosyası bulunamadı."


def zip_with(info: ZipInfo, data: bytes = b"x", *others: tuple[str, bytes]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive_file:
        archive_file.writestr(info, data)
        for name, content in others:
            archive_file.writestr(name, content)
    return output.getvalue()


@pytest.mark.parametrize("name", [
    "../evil.html", "a/../../evil.html", "/abs/evil.html", "C:/evil.html", "C:evil.html",
    "..\\evil.html", "a/b:stream.html", "x/\x01.html",
])
def test_zip_slip_is_refused(client, fake, tmp_path, name):
    data = zip_with(ZipInfo(name), b"<p>x</p>", ("index.html", b"<p>ok</p>"))
    response = post(client, [("evil.zip", data, "application/zip")])
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "evil.zip: ZIP arşivi güvenli olmayan dosya yolları içeriyor."
    )
    assert not Path(os.environ["FAKE_BROWSER_LOG"]).exists()
    assert not (tmp_path / "evil.html").exists()
    assert not list(spool.spool_dir().rglob("evil.html"))
    assert spool.spool_files() == []


def test_zip_symlink_is_refused(client, fake):
    link = ZipInfo("link.html")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    data = zip_with(link, b"/etc/passwd", ("index.html", b"<p>ok</p>"))
    response = post(client, [("link.zip", data, "application/zip")])
    assert response.status_code == 422
    assert response.json()["detail"] == "link.zip: ZIP sembolik bağlantı içeriyor."
    assert spool.spool_files() == []


def test_zip_limits(client, fake, monkeypatch):
    many = {f"f{i}.png": b"x" for i in range(5)} | {"index.html": "x"}
    monkeypatch.setattr(html_service, "MAX_ZIP_FILES", 5)
    response = post(client, [archive("many.zip", many)])
    assert response.status_code == 422
    assert response.json()["detail"] == "many.zip: ZIP en fazla 5 dosya içerebilir."
    monkeypatch.setattr(html_service, "MAX_ZIP_FILES", 100)
    monkeypatch.setattr(html_service, "MAX_ZIP_BYTES", 1000)
    big = post(client, [archive("big.zip", {"index.html": "x", "a.bin": b"0" * 5000})])
    assert big.status_code == 422
    assert big.json()["detail"] == "big.zip: ZIP içeriği çok büyük."
    assert spool.spool_files() == []


def test_corrupt_and_mislabelled_inputs(client, fake):
    bad_zip = post(client, [("a.zip", b"PK\x03\x04 not really", "application/zip")])
    assert bad_zip.status_code == 422
    assert bad_zip.json()["detail"] == "a.zip: ZIP dosyası okunamadı."
    fake_zip = post(client, [("a.zip", b"<html></html>", "application/zip")])
    assert fake_zip.json()["detail"] == "a.zip dosya içeriği uzantısıyla uyuşmuyor."
    binary_html = post(client, [("a.html", b"\x89PNG\r\n\x1a\n" + b"\x00" * 30, "text/html")])
    assert binary_html.json()["detail"] == "a.html dosya içeriği uzantısıyla uyuşmuyor."
    empty_html = post(client, [("a.html", b"", "text/html")])
    assert empty_html.status_code == 422
    wrong = post(client, [("a.pdf", b"%PDF", "application/pdf")])
    assert wrong.json()["detail"] == (
        "a.pdf desteklenen bir HTML girdisi değil (HTML veya ZIP olmalı)."
    )
    assert spool.spool_files() == []


def test_size_and_count_limits(client, fake, monkeypatch):
    monkeypatch.setattr(html_service, "MAX_HTML_SIZE", 100)
    response = post(client, [page("big.html", "<p>" + "x" * 200 + "</p>")])
    assert response.status_code == 422
    assert response.json()["detail"] == "big.html: bu dosya en fazla 0 MB olabilir."
    monkeypatch.setattr(html_service, "MAX_HTML_FILES", 2)
    many = post(client, [page(f"{i}.html") for i in range(3)])
    assert many.status_code == 422
    assert many.json()["detail"] == "Tek seferde en fazla 2 HTML girdisi dönüştürülebilir."


# ───────────── Failures ─────────────

def test_unavailable_gives_a_friendly_message(client, nothing):
    response = post(client, [page()])
    assert response.status_code == 422
    assert response.json()["detail"] == browser.MISSING_MESSAGE
    english = post(client, [page()], lang="en")
    assert english.json()["detail"] == (
        "Converting HTML files to PDF needs a browser such as Chrome, Edge or Chromium, "
        "which was not found on this computer."
    )
    assert spool.spool_files() == []


@pytest.mark.parametrize("mode", ["fail", "empty", "garbage"])
def test_failed_conversions_are_user_safe(client, fake, monkeypatch, caplog, mode):
    monkeypatch.setenv("FAKE_BROWSER_MODE", mode)
    with caplog.at_level("WARNING", logger="pavrelio.html"):
        response = post(client, [page("a.html"), page("Bozuk Sayfa.html")])
    assert response.status_code == 422
    assert response.json()["detail"] == "a.html dönüştürülemedi."
    assert "boom" not in response.text and "secret" not in response.text
    english = post(client, [page("Bozuk.html")], lang="en")
    assert english.json()["detail"] == "Bozuk.html could not be converted."
    if mode == "fail":  # the browser's own output is logged, never returned
        assert "boom: secret internal detail" in caplog.text
    assert not Path(calls()[0]["profile"]).exists()
    assert spool.spool_files() == []


def test_later_failure_discards_earlier_results(fake, monkeypatch):
    original = html_service._verify_pdf
    seen = []

    def verify(path, label):
        seen.append(label)
        if len(seen) == 2:
            raise PdfToolError(f"{label} dönüştürülemedi.")
        original(path, label)

    monkeypatch.setattr(html_service, "_verify_pdf", verify)
    blobs = [("a.html", Blob.from_bytes(HTML.encode())), ("b.html", Blob.from_bytes(HTML.encode()))]
    try:
        with pytest.raises(PdfToolError, match="b.html"):
            html_service.convert_to_pdf(blobs, html_service.parse_options())
    finally:
        for _name, blob in blobs:
            blob.close()
    assert spool.spool_files() == []


def test_timeout_kills_the_whole_process_tree(client, fake, monkeypatch, tmp_path):
    pidfile = tmp_path / "pid.txt"
    monkeypatch.setenv("FAKE_BROWSER_MODE", "hang")
    monkeypatch.setenv("FAKE_BROWSER_PIDFILE", str(pidfile))
    monkeypatch.setattr(html_service, "BASE_TIMEOUT", 3.0)
    started = time.monotonic()
    response = post(client, [page("Yavas.html")])
    assert time.monotonic() - started < 60
    assert response.status_code == 422
    assert response.json()["detail"] == "Yavas.html dönüştürülürken süre aşıldı; işlem durduruldu."
    english = post(client, [page("Yavas.html")], lang="en")
    assert english.json()["detail"] == "Yavas.html took too long to convert and was stopped."
    pid = int(pidfile.read_text())
    for _ in range(50):  # the kill is asynchronous on some systems
        if not spool._pid_alive(pid):
            break
        time.sleep(0.1)
    assert not spool._pid_alive(pid), "the hung fake browser survived the timeout"
    assert spool.spool_files() == []


def test_javascript_pages_get_a_longer_timeout(fake, monkeypatch):
    seen = []
    original = office._run

    def spy(argv, timeout, scratch, env=None):
        seen.append(timeout)
        return original(argv, timeout, scratch, env)

    monkeypatch.setattr(office, "_run", spy)
    for javascript in (False, True):
        blob = Blob.from_bytes(HTML.encode())
        try:
            for result in html_service.convert_to_pdf(
                [("a.html", blob)], html_service.parse_options(javascript=javascript)
            ):
                result.close()
        finally:
            blob.close()
    assert seen == [html_service.BASE_TIMEOUT, html_service.SCRIPT_TIMEOUT]


def test_conversions_never_overlap(fake, monkeypatch):
    monkeypatch.setenv("FAKE_BROWSER_MODE", "slow")
    errors = []

    def work():
        blob = Blob.from_bytes(HTML.encode())
        try:
            options = html_service.parse_options()
            for result in html_service.convert_to_pdf([("a.html", blob)], options):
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


def test_root_gets_no_sandbox_only_when_root(monkeypatch, tmp_path):
    options = html_service.parse_options()
    monkeypatch.setattr(html_service.os, "name", "posix")
    monkeypatch.setattr(html_service.os, "geteuid", lambda: 1000, raising=False)
    url = "http://127.0.0.1:1234/t/p.html"
    plain = html_service.build_argv("b", tmp_path, tmp_path / "o.pdf", url, options)
    assert "--no-sandbox" not in plain
    monkeypatch.setattr(html_service.os, "geteuid", lambda: 0, raising=False)
    root = html_service.build_argv("b", tmp_path, tmp_path / "o.pdf", url, options)
    assert "--no-sandbox" in root


# ───────────── Desktop, batch, messages ─────────────

def test_desktop_mode_hands_the_result_over(client, fake):
    app.state.desktop = True
    response = post(client, [page()])
    assert response.status_code == 200
    assert response.headers["x-result-id"]


def test_batch_operation_converts_each_page(client, fake):
    response = client.post(
        "/api/batch",
        files=[("files", ("a.html", HTML.encode(), "text/html")),
               ("files", ("b.zip", make_zip({"index.html": HTML}), "application/zip")),
               ("files", ("c.pdf", b"%PDF-1.4", "application/pdf"))],
        data={"operation": "html", "options": json.dumps({"paper": "letter", "scale": 90})},
    )
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    for _ in range(300):
        status = client.get(f"/api/batch/{job_id}").json()
        if status["state"] in ("done", "failed", "cancelled"):
            break
        time.sleep(0.03)
    assert status["state"] == "done", status
    assert status["failed"] == 1  # the PDF is not an HTML input
    archive_file = ZipFile(BytesIO(client.get(f"/api/batch/{job_id}/result").content))
    assert sorted(n for n in archive_file.namelist() if n.endswith(".pdf")) == ["a.pdf", "b.pdf"]
    assert "size: letter portrait" in calls()[0]["html"]
    assert "zoom: 0.9000" in calls()[0]["html"]


def test_batch_without_a_browser_is_refused(client, nothing):
    response = client.post(
        "/api/batch", files=[("files", ("a.html", HTML.encode(), "text/html"))],
        data={"operation": "html", "options": "{}"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == browser.MISSING_MESSAGE


def test_every_html_message_is_translated():
    messages = [
        browser.MISSING_MESSAGE, browser.BAD_PATH_MESSAGE, browser.NOT_FOUND_MESSAGE,
        browser.NOT_RUNNABLE_MESSAGE, browser.NOT_SAVED_MESSAGE,
        html_service.NO_FILES, html_service.INVALID_OPTIONS,
        "Tek seferde en fazla 30 HTML girdisi dönüştürülebilir.",
        "a.pdf desteklenen bir HTML girdisi değil (HTML veya ZIP olmalı).",
        "a.html: bu dosya en fazla 64 MB olabilir.",
        "a.html dönüştürülemedi.",
        "a.html dönüştürülürken süre aşıldı; işlem durduruldu.",
        "a.zip: ZIP arşivi güvenli olmayan dosya yolları içeriyor.",
        "a.zip: ZIP en fazla 2000 dosya içerebilir.",
        "a.zip: ZIP içeriği çok büyük.",
        "a.zip: ZIP sembolik bağlantı içeriyor.",
        "a.zip: parolalı ZIP dosyaları desteklenmiyor.",
        "a.zip: ZIP dosyası okunamadı.",
        "a.zip: ZIP içindeki dosyalar açılamadı.",
        "a.zip: ZIP içinde HTML dosyası bulunamadı.",
        "a.zip: ZIP içinde birden fazla HTML dosyası var. Dönüştürülecek dosyayı seçin.",
        "HTML dosyası okunamadı.",
    ]
    for message in messages:
        assert i18n.known_message(message), message
        assert i18n.translate(message, "en") != message, message
    assert i18n.suffix("birlesik", "en") == "merged"
