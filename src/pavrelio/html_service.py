"""Local HTML -> PDF through an already installed Chromium-based browser (see ``browser.py``).

Only **local** pages are converted: a ``.html`` / ``.htm`` file, or a ``.zip`` holding a page and
its local assets (CSS, images, fonts). The browser is run headless, one process at a time, from
a fixed argument list (no shell), with a private throw-away profile inside Pavrelio's spool
folder, and with the network blocked on three layers. The page is never opened as ``file://``:
a throw-away local HTTP server (:class:`PageServer`) serves only the extracted folder, so the
browser refuses every ``file:`` resource and a page cannot embed other files of the disk.
Network blocking:

* a dead proxy (``--proxy-server=127.0.0.1:9``; only loopback bypasses it) and a host resolver
  that resolves nothing, so any http(s) fetch fails at once;
* a Content-Security-Policy injected into the temporary copy of the page (no scripts unless the
  user asked for them, nothing but 'self'/data/blob sources);
* network-style references that a ``file:`` page would turn into UNC / SMB paths on Windows
  (``//host/x``, ``\\\\host\\x``, ``file://host/x``) are neutralised in the copy.

JavaScript is off by default (CSP ``script-src 'none'``); the user can allow it for pages that
build their content with scripts. ``--blink-settings=scriptEnabled=false`` would be the obvious
switch, but Edge then never finishes printing, so the CSP does that job.
"""

from __future__ import annotations

import contextlib
import http.server
import logging
import mimetypes
import os
import re
import secrets
import shutil
import stat
import threading
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from . import browser as browser_module
from . import engine, office, spool
from .errors import PdfToolError
from .spool import Blob

log = logging.getLogger("pavrelio.html")

MAX_HTML_FILES = 30
MAX_HTML_SIZE = 64 * 1024 * 1024  # a single page
MAX_ZIP_SIZE = 256 * 1024 * 1024  # the archive as uploaded
MAX_ZIP_FILES = 2000
MAX_ZIP_BYTES = 512 * 1024 * 1024  # everything it unpacks to
MAX_REWRITE_BYTES = 16 * 1024 * 1024  # markup/CSS larger than this is not scanned
MAX_CANDIDATES = 200

BASE_TIMEOUT = 90.0
SCRIPT_TIMEOUT = 150.0
VIRTUAL_TIME_BUDGET = 5000  # ms of page time a script-driven page may use before printing

HTML_EXTENSIONS = frozenset({".html", ".htm"})
ACCEPTED = HTML_EXTENSIONS | {".zip"}
ACCEPTED_LABEL = ".html, .htm, .zip"
ZIP_MAGIC = b"PK\x03\x04"
_BINARY_HEADS = (ZIP_MAGIC, b"%PDF", b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"\xd0\xcf\x11\xe0")
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
REWRITE_EXTENSIONS = frozenset({".html", ".htm", ".css", ".svg"})

PAPERS = {"a4": "A4", "letter": "letter", "a3": "A3", "legal": "legal"}
ORIENTATIONS = {"portrait", "landscape"}
MARGINS = {"none": "0", "narrow": "10mm", "normal": "20mm"}
MIN_SCALE, MAX_SCALE = 25, 200

INVALID_OPTIONS = "Geçersiz HTML dönüştürme ayarı."
NO_FILES = "En az bir HTML dosyası veya ZIP seçin."


class HtmlChoiceError(PdfToolError):
    """A ZIP holds several pages and none was chosen: ``candidates`` lists them."""

    def __init__(self, message: str, candidates: list[str]) -> None:
        super().__init__(message)
        self.candidates = candidates


@dataclass(frozen=True)
class HtmlOptions:
    paper: str = "a4"
    orientation: str = "portrait"
    margins: str = "normal"
    background: bool = True
    scale: float = 100.0
    javascript: bool = False


def parse_options(
    paper: str = "a4",
    orientation: str = "portrait",
    margins: str = "normal",
    background: bool = True,
    scale: float | str = 100,
    javascript: bool = False,
) -> HtmlOptions:
    paper, orientation, margins = paper.lower(), orientation.lower(), margins.lower()
    if paper not in PAPERS or orientation not in ORIENTATIONS or margins not in MARGINS:
        raise PdfToolError(INVALID_OPTIONS)
    try:
        value = float(scale)
    except (TypeError, ValueError):
        raise PdfToolError(INVALID_OPTIONS) from None
    if not MIN_SCALE <= value <= MAX_SCALE:  # also rejects NaN
        raise PdfToolError(INVALID_OPTIONS)
    return HtmlOptions(paper, orientation, margins, bool(background), value, bool(javascript))


# ───────────── The temporary copy of the page ─────────────

def print_css(options: HtmlOptions) -> str:
    """The print rules appended to the page copy: paper, orientation, margins, backgrounds and
    scale (the browser's command line has no switches for these)."""
    rules = [
        f"@page {{ size: {PAPERS[options.paper]} {options.orientation}; "
        f"margin: {MARGINS[options.margins]}; }}"
    ]
    if options.background:
        rules.append("*, *::before, *::after { -webkit-print-color-adjust: exact !important; "
                     "print-color-adjust: exact !important; }")
    else:  # headless Chromium prints backgrounds by default, so they have to be removed
        rules.append("*, *::before, *::after { background: none !important; "
                     "background-color: transparent !important; box-shadow: none !important; }")
    if abs(options.scale - 100) > 0.01:
        rules.append(f"html {{ zoom: {options.scale / 100:.4f}; }}")
    return "\n".join(rules)


def content_security_policy(options: HtmlOptions) -> str:
    # The page is served from a throw-away local server (see PageServer): "'self'" is that one
    # origin, so nothing else, local files included, can be loaded.
    sources = "'self' data: blob:"
    if options.javascript:
        script = "script-src 'self' 'unsafe-inline' 'unsafe-eval'"
    else:
        script = "script-src 'none'"
    return "; ".join([
        "default-src 'none'",
        f"img-src {sources}",
        f"style-src {sources} 'unsafe-inline'",
        f"font-src {sources}",
        f"media-src {sources}",
        f"frame-src {sources}",
        "object-src 'none'",
        script,
        f"connect-src {sources}" if options.javascript else "connect-src 'none'",
        "form-action 'none'",
    ])


_META_CHARSET = re.compile(rb"<meta\b[^>]*\bcharset\b[^>]*>", re.IGNORECASE)
_HEAD_OPEN = re.compile(rb"<head(?=[\s>/])[^>]*>", re.IGNORECASE)
_HTML_OPEN = re.compile(rb"<html(?=[\s>/])[^>]*>", re.IGNORECASE)
_DOCTYPE = re.compile(rb"<!doctype[^>]*>", re.IGNORECASE)
# A reference that a file: page would resolve to another machine (UNC path on Windows).
_NETWORK_REFERENCE = re.compile(
    rb"""(["'(=]|,\s)(?:\\\\|//|file://(?!/|localhost/))(?=[^\s/\\"')<>])"""
)


def neutralize_network_references(data: bytes) -> bytes:
    """``src="//cdn.x/a.png"`` -> ``src="blocked://cdn.x/a.png"`` (a scheme that goes nowhere)."""
    return _NETWORK_REFERENCE.sub(rb"\1blocked://", data)


def prepare_html(data: bytes, options: HtmlOptions) -> bytes:
    """The page with its network references neutralised, the Content-Security-Policy placed as
    early as possible (right after the charset declaration, so that it never pushes it out of
    the browser's encoding prescan) and the print rules at the end."""
    head = b""
    if data.startswith(_UTF16_BOMS):
        try:
            data = data.decode("utf-16").encode("utf-8")
        except UnicodeError:
            raise PdfToolError("HTML dosyası okunamadı.") from None
        head = b'<meta charset="utf-8">'
    data = neutralize_network_references(data)
    policy = content_security_policy(options)
    block = (
        head + f'<meta http-equiv="Content-Security-Policy" content="{policy}">'.encode("ascii")
    )
    window = data[:4096]
    at = 0
    for pattern in (_META_CHARSET, _HEAD_OPEN, _HTML_OPEN, _DOCTYPE):
        match = pattern.search(window)
        if match:
            at = match.end()
            break
    css = f"\n<style>\n{print_css(options)}\n</style>\n".encode("ascii")
    return data[:at] + block + data[at:] + css


# ───────────── Inputs ─────────────

def check_extension(name: str | None) -> str:
    label = office.display_name(name)
    extension = Path(label).suffix.lower()
    if extension not in ACCEPTED:
        raise PdfToolError(f"{label} desteklenen bir HTML girdisi değil (HTML veya ZIP olmalı).")
    return extension


def check_content(name: str | None, extension: str, path: Path) -> None:
    label = office.display_name(name)
    try:
        with open(path, "rb") as stream:
            head = stream.read(8192)
    except OSError as exc:
        raise PdfToolError(f"{label} okunamadı.") from exc
    if extension == ".zip":
        ok = head.startswith(ZIP_MAGIC)
    else:
        binary = head.startswith(_BINARY_HEADS) or (
            b"\x00" in head and not head.startswith(_UTF16_BOMS)
        )
        ok = bool(head) and not binary
    if not ok:
        raise PdfToolError(f"{label} dosya içeriği uzantısıyla uyuşmuyor.")


def _safe_parts(name: str) -> list[str] | None:
    """The path components of an archive member, or ``None`` when it is not a plain relative
    path (absolute, drive letter, ``..``, stream names, control characters)."""
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"[A-Za-z]:", name):
        return None
    parts = [part for part in name.split("/") if part not in ("", ".")]
    for part in parts:
        if part == ".." or ":" in part or any(ord(char) < 32 for char in part):
            return None
    return parts


def _skipped(parts: list[str]) -> bool:
    return parts[0] == "__MACOSX" or parts[-1] in {".DS_Store", "Thumbs.db"}


def extract_zip(archive_path: Path, target: Path, label: str) -> list[str]:
    """Unpack the archive into ``target`` and return the relative paths (``/``-separated) of
    the HTML files in it. Refuses unsafe paths, symlinks, encrypted members and anything over
    the file-count / size limits (also while copying, whatever the headers claim)."""
    unsafe = PdfToolError(f"{label}: ZIP arşivi güvenli olmayan dosya yolları içeriyor.")
    root = target.resolve()
    pages: list[str] = []
    try:
        with ZipFile(archive_path) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            if len(members) > MAX_ZIP_FILES:
                raise PdfToolError(
                    f"{label}: ZIP en fazla {MAX_ZIP_FILES} dosya içerebilir."
                )
            if sum(info.file_size for info in members) > MAX_ZIP_BYTES:
                raise PdfToolError(f"{label}: ZIP içeriği çok büyük.")
            written = 0
            for info in archive.infolist():
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise PdfToolError(f"{label}: ZIP sembolik bağlantı içeriyor.")
                if info.is_dir():
                    if _safe_parts(info.filename) is None:
                        raise unsafe
                    continue
                parts = _safe_parts(info.filename)
                if not parts:
                    raise unsafe
                if info.flag_bits & 0x1:
                    raise PdfToolError(f"{label}: parolalı ZIP dosyaları desteklenmiyor.")
                if _skipped(parts):
                    continue
                destination = root.joinpath(*parts)
                if not destination.resolve().is_relative_to(root):
                    raise unsafe
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, open(destination, "wb") as sink:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if written > MAX_ZIP_BYTES:
                            raise PdfToolError(f"{label}: ZIP içeriği çok büyük.")
                        sink.write(chunk)
                relative = PurePosixPath(*parts)
                if relative.suffix.lower() in HTML_EXTENSIONS:
                    pages.append(str(relative))
                if (
                    relative.suffix.lower() in REWRITE_EXTENSIONS
                    and destination.stat().st_size <= MAX_REWRITE_BYTES
                ):
                    data = destination.read_bytes()
                    cleaned = neutralize_network_references(data)
                    if cleaned != data:
                        destination.write_bytes(cleaned)
    except PdfToolError:
        raise
    except (BadZipFile, NotImplementedError, EOFError, ValueError) as exc:
        raise PdfToolError(f"{label}: ZIP dosyası okunamadı.") from exc
    except RuntimeError as exc:  # encrypted member opened without a password
        raise PdfToolError(f"{label}: parolalı ZIP dosyaları desteklenmiyor.") from exc
    except OSError as exc:
        log.warning("Could not unpack a ZIP: %s", exc)
        raise PdfToolError(f"{label}: ZIP içindeki dosyalar açılamadı.") from exc
    return sorted(pages)


def choose_entry(pages: list[str], wanted: str, label: str) -> str:
    """The page to convert: the one the user chose, the only page, or the single ``index.html``
    (the shallowest one); otherwise the user has to choose."""
    if not pages:
        raise PdfToolError(f"{label}: ZIP içinde HTML dosyası bulunamadı.")
    wanted = wanted.strip().replace("\\", "/").strip("/").lower()
    if wanted:
        exact = [page for page in pages if page.lower() == wanted]
        named = [page for page in pages if PurePosixPath(page).name.lower() == wanted]
        if len(exact) == 1:
            return exact[0]
        if len(named) == 1:
            return named[0]
    if len(pages) == 1:
        return pages[0]
    indexes = [page for page in pages if PurePosixPath(page).name.lower() in
               {"index.html", "index.htm"}]
    if indexes:
        shallowest = min(page.count("/") for page in indexes)
        top = [page for page in indexes if page.count("/") == shallowest]
        if len(top) == 1:
            return top[0]
    raise HtmlChoiceError(
        f"{label}: ZIP içinde birden fazla HTML dosyası var. Dönüştürülecek dosyayı seçin.",
        pages[:MAX_CANDIDATES],
    )


# ───────────── Serving the page ─────────────

_MIME = {
    ".html": "text/html", ".htm": "text/html", ".css": "text/css",
    ".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif", ".bmp": "image/bmp",
    ".ico": "image/x-icon", ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
    ".otf": "font/otf", ".txt": "text/plain", ".xml": "application/xml",
    ".mp4": "video/mp4", ".webm": "video/webm", ".mp3": "audio/mpeg", ".pdf": "application/pdf",
}


class _PageHandler(http.server.BaseHTTPRequestHandler):
    server_version = "Pavrelio"
    protocol_version = "HTTP/1.0"

    def log_message(self, *args: object) -> None:  # silence
        pass

    def _refuse(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _resolve(self) -> Path | None:
        server: PageServer = self.server.owner  # type: ignore[attr-defined]
        return server.resolve(self.path)

    def _serve(self, head: bool) -> None:
        target = self._resolve()
        if target is None:
            self._refuse(404)
            return
        try:
            data = b"" if head else target.read_bytes()
            size = target.stat().st_size
        except OSError:
            self._refuse(404)
            return
        self.send_response(200)
        mime = _MIME.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0]
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._serve(False)

    def do_HEAD(self) -> None:  # noqa: N802
        self._serve(True)

    def _not_allowed(self) -> None:
        self._refuse(405)

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed  # noqa: N815


class PageServer:
    """A throw-away HTTP server on 127.0.0.1 (random port) that serves ONLY the files inside
    ``root``, under a random secret path prefix, for the length of one conversion. Loaded from
    an http origin the browser refuses every ``file:`` resource, so a page cannot embed files
    from the rest of the disk. No directory listings, no symlinks, GET / HEAD only."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.token = secrets.token_urlsafe(18)
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PageHandler)
        self._httpd.daemon_threads = True
        self._httpd.owner = self  # type: ignore[attr-defined]
        self.port: int = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def resolve(self, request_path: str) -> Path | None:
        """The file for a request path, or ``None`` (wrong token, traversal, symlink, not a
        regular file inside the root)."""
        try:
            path = unquote(urlsplit(request_path).path)
        except ValueError:
            return None
        prefix = f"/{self.token}/"
        if not path.startswith(prefix) or "\x00" in path or "\\" in path:
            return None
        parts = [part for part in path[len(prefix):].split("/") if part not in ("", ".")]
        if not parts or ".." in parts:
            return None
        current = self.root
        for part in parts:
            current = current / part
            if current.is_symlink():
                return None
        try:
            resolved = current.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(self.root) or not resolved.is_file():
            return None
        return resolved

    def url(self, relative: str) -> str:
        return f"http://127.0.0.1:{self.port}/{self.token}/{quote(relative, safe='/')}"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(10)

    def __enter__(self) -> PageServer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ───────────── Running the browser ─────────────

BROWSER_FLAGS = [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-sync",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-breakpad",
    "--disable-domain-reliability",
    "--disable-client-side-phishing-detection",
    "--password-store=basic",
    "--use-mock-keychain",
    "--disable-features=Translate,MediaRouter,OptimizationHints",
    # No network: every http(s) request goes to a closed port on this machine and every host
    # name fails to resolve. build_argv adds the one exception: the page's own local server.
    "--proxy-server=127.0.0.1:9",
    "--no-pdf-header-footer",
]


def build_argv(
    program: str, profile: Path, output: Path, url: str, options: HtmlOptions
) -> list[str]:
    """``url`` is the page on the local PageServer; only that host:port bypasses the dead proxy
    (``<-loopback>`` removes the implicit loopback bypass, so every other local port is blocked)."""
    origin = urlsplit(url).netloc
    argv = [program, *BROWSER_FLAGS, f"--user-data-dir={profile}",
            f"--proxy-bypass-list=<-loopback>;{origin}",
            "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"]
    if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0:
        argv.append("--no-sandbox")  # Chromium refuses to start as root otherwise (containers)
    if options.javascript:
        argv.append(f"--virtual-time-budget={VIRTUAL_TIME_BUDGET}")
    argv += [f"--print-to-pdf={output}", url]
    return argv


_convert_lock = threading.Lock()  # one browser at a time


def _isolated_env(work: Path) -> dict[str, str]:
    """The browser environment with its config and cache folders inside the private work
    folder, so that nothing is written to (or read from) the user's own profile."""
    env = office._clean_env()
    home = work / "xdg"
    home.mkdir(exist_ok=True)
    env["XDG_CONFIG_HOME"] = str(home / "config")
    env["XDG_CACHE_HOME"] = str(home / "cache")
    return env


def _verify_pdf(path: Path, label: str) -> None:
    failed = PdfToolError(f"{label} dönüştürülemedi.")
    try:
        if not path.is_file() or path.stat().st_size == 0:
            raise failed
        engine.open_pdf(path).close()  # raises for a file with no pages
    except PdfToolError as exc:
        raise failed from exc
    except OSError as exc:
        raise failed from exc


def convert_to_pdf(
    documents: list[tuple[str, Blob]], options: HtmlOptions, entry: str = ""
) -> list[Blob]:
    """Convert uploaded HTML pages / ZIPs; one PDF blob per input, in order. The caller owns
    (and must close) the returned blobs. Raises :class:`PdfToolError` with a user-safe message;
    the browser's own output only goes to the log."""
    if not documents:
        raise PdfToolError(NO_FILES)
    if len(documents) > MAX_HTML_FILES:
        raise PdfToolError(
            f"Tek seferde en fazla {MAX_HTML_FILES} HTML girdisi dönüştürülebilir."
        )
    checked: list[tuple[str, str, Path]] = []
    for name, blob in documents:
        extension = check_extension(name)
        limit = MAX_ZIP_SIZE if extension == ".zip" else MAX_HTML_SIZE
        if blob.size > limit:
            megabytes, label = limit // (1024 * 1024), office.display_name(name)
            raise PdfToolError(f"{label}: bu dosya en fazla {megabytes} MB olabilir.")
        check_content(name, extension, blob.path)
        checked.append((office.display_name(name), extension, blob.path))
    found = browser_module.find_browser()
    if found is None:
        raise PdfToolError(browser_module.MISSING_MESSAGE)

    results: list[Blob] = []
    with _convert_lock, spool.workdir() as work:
        try:
            env = _isolated_env(work)
            for index, (label, extension, path) in enumerate(checked):
                site = work / f"site{index:03d}"
                site.mkdir()
                if extension == ".zip":
                    pages = extract_zip(path, site, label)
                    page = site / choose_entry(pages, entry, label)
                else:
                    page = site / "page.html"
                    shutil.copyfile(path, page)
                    if page.stat().st_size > MAX_HTML_SIZE:
                        raise PdfToolError(f"{label} çok büyük.")
                page.write_bytes(prepare_html(page.read_bytes(), options))
                relative = page.relative_to(site).as_posix()
                profile = work / f"profile{index:03d}"
                profile.mkdir()
                output = work / f"out{index:03d}.pdf"
                timeout = SCRIPT_TIMEOUT if options.javascript else BASE_TIMEOUT
                with PageServer(site) as server:  # closed again whatever happens next
                    argv = build_argv(
                        found.path, profile, output, server.url(relative), options
                    )
                    result = office._run(argv, timeout, work, env)
                if result.timed_out:
                    log.warning("The browser timed out converting an HTML page")
                    raise PdfToolError(
                        f"{label} dönüştürülürken süre aşıldı; işlem durduruldu."
                    )
                if result.returncode != 0:
                    log.warning(
                        "The browser exited with %s: %s",
                        result.returncode, office._excerpt(result.output),
                    )
                    raise PdfToolError(f"{label} dönüştürülemedi.")
                try:
                    _verify_pdf(output, label)
                except PdfToolError:
                    log.warning(
                        "The browser produced no usable PDF: %s", office._excerpt(result.output)
                    )
                    raise
                results.append(spool.copy_source(output))
                output.unlink(missing_ok=True)
                spool.remove_tree(site, attempts=3, delay=0.1)
                spool.remove_tree(profile, attempts=3, delay=0.1)
        except BaseException:
            for blob in results:
                blob.close()
            raise
    return results
