"""HTML -> PDF with a real Chromium-based browser. Skipped unless one is installed (Edge ships
with Windows, CI installs Chrome on Linux)."""

import http.server
import threading
import time
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

from pavrelio import browser, html_service, spool
from pavrelio.app import app, results

BROWSER = browser.find_browser()
pytestmark = pytest.mark.skipif(
    BROWSER is None, reason="No Chromium-based browser (Edge, Chrome, Chromium) is installed"
)

TURKISH = "Çalışma ğüşıöç İstanbul"


@pytest.fixture(autouse=True)
def fresh_detection():
    """Other test modules fake the browser; look again at the real machine."""
    browser.find_browser(refresh=True)


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def png(color=(200, 30, 30), size=(120, 80)) -> bytes:
    output = BytesIO()
    Image.new("RGB", size, color).save(output, "PNG")
    return output.getvalue()


def text_of(pdf: bytes, page: int = 0) -> str:
    return pdfium.PdfDocument(pdf)[page].get_textpage().get_text_range()


def post(client, files, **fields):
    data = {key: str(value).lower() if isinstance(value, bool) else str(value)
            for key, value in fields.items()}
    return client.post("/api/convert/html", files=[("files", f) for f in files], data=data)


def site_zip(files: dict[str, bytes | str]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


PAGE = f"""<!doctype html><html lang="tr"><head><meta charset="utf-8"><title>Deneme</title>
<link rel="stylesheet" href="stil.css"></head>
<body><h1>{TURKISH}</h1><p id="p">Merhaba dünya</p><img src="resim.png" width="120" height="80">
<script>document.getElementById('p').textContent += ' SCRIPT-CALISTI';</script></body></html>"""
CSS = "body { font-family: sans-serif; } h1 { color: #1a7f70; background: #fffbe6; }"


def test_turkish_text_and_a_local_image_from_a_zip(client):
    archive = site_zip({"index.html": PAGE, "stil.css": CSS, "resim.png": png()})
    started = time.monotonic()
    response = post(client, [("site.zip", archive, "application/zip")])
    assert response.status_code == 200, response.text
    assert time.monotonic() - started < 60
    assert "site.pdf" in response.headers["content-disposition"]
    reader = PdfReader(BytesIO(response.content))
    assert len(reader.pages) == 1
    assert len(reader.pages[0].images) >= 1  # the local picture is in the PDF
    text = text_of(response.content)
    assert TURKISH in text
    assert "Merhaba dünya" in text
    assert "SCRIPT-CALISTI" not in text  # JavaScript is off by default
    assert spool.spool_files() == []


def test_javascript_runs_only_when_asked(client):
    archive = site_zip({"index.html": PAGE, "stil.css": CSS, "resim.png": png()})
    response = post(client, [("site.zip", archive, "application/zip")], javascript=True)
    assert response.status_code == 200, response.text
    assert "SCRIPT-CALISTI" in text_of(response.content)


def test_single_html_file_and_paper_options(client):
    html = f"<!doctype html><meta charset=utf-8><h1>{TURKISH}</h1>".encode()
    default = post(client, [("sayfa.html", html, "text/html")])
    assert default.status_code == 200
    assert "sayfa.pdf" in default.headers["content-disposition"]
    box = PdfReader(BytesIO(default.content)).pages[0].mediabox
    assert (round(float(box.width)), round(float(box.height))) == (595, 842)  # A4 portrait
    custom = post(
        client, [("sayfa.html", html, "text/html")],
        paper="letter", orientation="landscape", margins="none", scale=150,
    )
    box = PdfReader(BytesIO(custom.content)).pages[0].mediabox
    assert (round(float(box.width)), round(float(box.height))) == (792, 612)
    assert TURKISH in text_of(custom.content)


def test_long_pages_and_merge(client):
    body = "".join(f"<p>Satır {i}</p>" for i in range(200))
    long_page = f"<!doctype html><meta charset=utf-8>{body}".encode()
    short = b"<!doctype html><meta charset=utf-8><p>Kisa</p>"
    response = post(
        client, [("uzun.html", long_page, "text/html"), ("kisa.html", short, "text/html")],
        merge=True,
    )
    assert response.status_code == 200
    reader = PdfReader(BytesIO(response.content))
    assert len(reader.pages) >= 3
    assert "Kisa" in text_of(response.content, len(reader.pages) - 1)
    several = post(client, [("a.html", short, "text/html"), ("b.html", short, "text/html")])
    assert ZipFile(BytesIO(several.content)).namelist() == ["a.pdf", "b.pdf"]


def test_background_option(client):
    html = (b"<!doctype html><meta charset=utf-8>"
            b"<body style='margin:0;background:#cc0000'><p>x</p>")

    def corner_is_red(pdf: bytes) -> bool:
        image = pdfium.PdfDocument(pdf)[0].render(scale=0.3).to_pil().convert("RGB")
        red, green, blue = image.getpixel((image.width // 2, image.height // 2))
        return red > 150 and green < 80 and blue < 80

    with_background = post(client, [("a.html", html, "text/html")], margins="none")
    without = post(client, [("a.html", html, "text/html")], margins="none", background=False)
    assert corner_is_red(with_background.content)
    assert not corner_is_red(without.content)


class _Counter(http.server.BaseHTTPRequestHandler):
    requests: list[str] = []

    def do_GET(self):  # noqa: N802
        type(self).requests.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.end_headers()
        self.wfile.write(png())

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server():
    _Counter.requests = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Counter)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("javascript", [False, True])
def test_the_network_is_blocked(client, local_server, javascript):
    """Remote (and even loopback) resources must neither load nor slow the conversion down."""
    port = local_server
    page = f"""<!doctype html><meta charset="utf-8"><body><p>Ağ kapalı</p>
<img src="http://127.0.0.1:{port}/a.png"><img src="http://localhost:{port}/b.png">
<img src="//127.0.0.1:{port}/c.png"><img src="http://example.com/x.png">
<link rel="stylesheet" href="http://127.0.0.1:{port}/d.css">
<script>
  new Image().src = "http://127.0.0.1:{port}/e.png";
  fetch("http://127.0.0.1:{port}/f.json").catch(() => {{}});
  const x = new XMLHttpRequest(); x.open("GET", "http://127.0.0.1:{port}/g"); x.send();
</script>
<style>@import url("http://127.0.0.1:{port}/h.css");
p {{ background: url(http://127.0.0.1:{port}/i.png) }}</style>
</body>"""
    started = time.monotonic()
    response = post(client, [("a.html", page.encode(), "text/html")], javascript=javascript)
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.text
    assert elapsed < 60
    assert "Ağ kapalı" in text_of(response.content)
    time.sleep(0.5)
    assert _Counter.requests == [], f"the browser reached the network: {_Counter.requests}"


def test_browser_never_touches_a_profile_outside_the_spool(client, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    html = b"<!doctype html><meta charset=utf-8><p>x</p>"
    assert post(client, [("a.html", html, "text/html")]).status_code == 200
    assert not (tmp_path / "xdg").exists()
    assert spool.spool_files() == []


def test_html_service_reports_the_detected_browser():
    status = browser.browser_status()
    assert status["available"] is True
    assert html_service.BROWSER_FLAGS[0] == "--headless=new"
    assert BROWSER.major is None or BROWSER.major >= browser.MIN_MAJOR


# ───────────── Local files outside the upload must never end up in the PDF ─────────────

@pytest.mark.parametrize("javascript", [False, True])
def test_pages_cannot_embed_files_from_the_rest_of_the_disk(client, tmp_path, javascript):
    secret_text = tmp_path / "secret.txt"
    secret_text.write_text("ZEBRA-SECRET-TEXT-42 private notes")
    secret_css = tmp_path / "secret.css"
    secret_css.write_text('p::after { content: "ZEBRA-SECRET-CSS-42"; }')
    secret_png = tmp_path / "secret.png"
    secret_png.write_bytes(png((250, 0, 0), (321, 123)))
    secret_html = tmp_path / "secret.html"
    secret_html.write_text("<h1>ZEBRA-SECRET-HTML-42</h1>")
    uri = {name: path.as_uri() for name, path in {
        "txt": secret_text, "css": secret_css, "png": secret_png, "html": secret_html,
    }.items()}
    page = f"""<!doctype html><meta charset="utf-8"><body>
<p>Fatura</p>
<img src="{uri['png']}"><img src="../secret.png"><img src="/../secret.png">
<iframe src="{uri['txt']}"></iframe><iframe src="{uri['html']}"></iframe>
<iframe src="../secret.txt"></iframe><iframe src="..%2fsecret.txt"></iframe>
<object data="{uri['txt']}" type="text/plain"></object>
<embed src="{uri['html']}">
<link rel="stylesheet" href="{uri['css']}"><link rel="stylesheet" href="../secret.css">
<style>@import url("{uri['css']}");
body {{ background: url({uri['png']}) }}
p::before {{ content: "x"; background: url(../secret.png) }}
</style>
<link rel="stylesheet" href="local.css">
<script>
  for (const target of ["{uri['txt']}", "{uri['html']}", "../secret.txt"]) {{
    const frame = document.createElement("iframe"); frame.src = target; document.body.append(frame);
  }}
  const image = new Image(); image.src = "{uri['png']}"; document.body.append(image);
  fetch("{uri['txt']}").then(r => r.text()).then(t => document.body.append(t)).catch(() => {{}});
  const x = new XMLHttpRequest(); x.open("GET", "{uri['txt']}", false);
  try {{ x.send(); document.body.append(x.responseText); }} catch (e) {{}}
</script></body>"""
    archive = site_zip({"index.html": page, "local.css": 'p::after { content: "INSIDE-OK-7"; }'})
    response = post(client, [("fatura.zip", archive, "application/zip")], javascript=javascript)
    assert response.status_code == 200, response.text
    pdf = response.content
    everything = "".join(text_of(pdf, i) for i in range(len(PdfReader(BytesIO(pdf)).pages)))
    assert "INSIDE-OK-7" in everything  # files inside the upload do work (the test is not vacuous)
    assert "ZEBRA" not in everything
    assert "private notes" not in everything
    for pdf_page in PdfReader(BytesIO(pdf)).pages:  # broken-image icons are small; secret: 321x123
        for image in pdf_page.images:
            assert image.image.size != (321, 123), "the secret image was embedded"
            assert image.image.size[0] < 64, image.image.size


def test_page_server_is_gone_after_the_conversion(client, monkeypatch):
    ports = []
    original = html_service.PageServer.__init__

    def spy(self, root):
        original(self, root)
        ports.append(self.port)

    monkeypatch.setattr(html_service.PageServer, "__init__", spy)
    html = b"<!doctype html><meta charset=utf-8><p>x</p>"
    assert post(client, [("a.html", html, "text/html")]).status_code == 200
    assert len(ports) == 1
    import socket

    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", ports[0]), timeout=2).close()
