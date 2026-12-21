from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import (
    __version__,
    attachments_service,
    batch_service,
    bookmarks_detect,
    bookmarks_service,
    browser,
    dependencies,
    diagnostics,
    ghostscript,
    html_service,
    languages,
    native,
    ocr_languages,
    office,
    presets_service,
    sign_digital,
    sign_visual,
    signature_image,
    spool,
    trust_store,
    updates,
    verify_service,
    workers,
)
from .annotate_service import annotate_pdf, list_annotations, page_words
from .compare_service import build_report as build_compare_report
from .compare_service import compare_pdfs
from .compress_service import CompressOptions, compress_pdf_report, parse_dpi
from .conversion_service import pdf_to_docx, pdf_to_xlsx
from .crop_service import crop_pdf, detect_page_margins, page_geometry
from .edit_objects import list_objects as list_edit_objects
from .edit_service import MAX_IMAGE_BYTES, apply_edits
from .editor_core import page_image
from .errors import PdfToolError
from .extract_service import extract_content
from .forms_create import create_form, describe_fields
from .forms_service import fill_form, flatten_pdf, list_fields
from .i18n import language, suffix, translate
from .ocr import find_tesseract, ocr_pdf, ocr_status
from .pdf_service import compose_pdfs, merge_pdfs, page_count, split_pdf
from .pptx_service import pdf_to_pptx
from .preview import PDFIUM_LOCK, render_thumbnail
from .redact_search import parse_spec
from .redact_service import find_matches, redact_pdf
from .repair_service import repair_pdf
from .scan_service import ScanOptions, analyze_scan, clean_scan
from .scan_service import parse_dpi as parse_scan_dpi
from .security_service import decrypt_pdf, encrypt_pdf
from .spool import Blob
from .store import MemoryStore
from .third_party import load_inventory
from .tools_service import (
    StampOptions,
    images_to_pdf,
    pdf_to_images,
    read_metadata,
    stamp_pdf,
    write_metadata,
)

MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # per uploaded file; large ones are spooled to disk
MEMORY_BOUND_LIMIT = 256 * 1024 * 1024  # tools that still work on the whole file in RAM
MAX_REQUEST_FILES_FACTOR = 4  # total body of a multi-file request, in multiples of the limit
MAX_IMAGES = 100
STATIC_DIR = Path(__file__).parent / "static"

PDF_TYPE = "application/pdf"
ZIP_TYPE = "application/zip"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
TEXT_TYPE = "text/plain; charset=utf-8"
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "zip": ZIP_TYPE,
               "webp": "image/webp", "tiff": "image/tiff", "bmp": "image/bmp", "gif": "image/gif"}

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    workers.shutdown()  # stop the shared process pool (it is created lazily on first use)
    _release_everything()  # temp files are also removed at exit (atexit), e.g. in desktop mode


app = FastAPI(
    lifespan=lifespan,
    title="Papirus",
    description="Local, open-source PDF toolbox API",
    version=__version__,
    docs_url=None,
    redoc_url=None,
)
# Reject requests whose Host header is not local (blocks DNS-rebinding attacks).
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "testserver"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

spool.remove_stale()  # temp folders of crashed earlier runs (only ours, only if abandoned)
spool.install_upload_hooks()  # Starlette's multipart temp files go to our private folder too

app.state.desktop = False
app.state.startup_files = []  # PDFs passed on the command line ("Open with…")
# Byte budgets count RAM only (a blob above spool.SPOOL_THRESHOLD lives on disk); the disk
# budgets cap the spool folder. The newest item is always kept, however large.
documents = MemoryStore(
    max_bytes=256 * 1024 * 1024, max_items=40, max_disk_bytes=6 * 1024 * 1024 * 1024
)
results = MemoryStore(
    max_bytes=256 * 1024 * 1024, max_items=12, max_disk_bytes=6 * 1024 * 1024 * 1024
)
thumbnails = MemoryStore(max_bytes=64 * 1024 * 1024, max_items=4000)
_thumbnail_keys: dict[tuple[str, int, int], str] = {}


def _release_everything() -> None:
    batches.clear()  # batch jobs: stop the worker and delete their inputs and ZIPs
    documents.clear()
    results.clear()
    thumbnails.clear()
    _thumbnail_keys.clear()
    spool.cleanup()


def lang(request: Request) -> str:
    """UI language sent by the front end (``X-Lang: en``); Turkish by default."""
    return language(request.headers.get("x-lang"))


@app.exception_handler(html_service.HtmlChoiceError)
async def html_choice_handler(
    request: Request, exc: html_service.HtmlChoiceError
) -> JSONResponse:
    """A ZIP holds several pages: 409 with the list so the UI can ask which one to convert."""
    return JSONResponse(
        status_code=409,
        content={"detail": translate(str(exc), lang(request)), "candidates": exc.candidates},
    )


@app.exception_handler(PdfToolError)
async def pdf_error_handler(request: Request, exc: PdfToolError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": translate(str(exc), lang(request))})


def not_found(request: Request, message: str) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": translate(message, lang(request))})


CROSS_ORIGIN_MESSAGE = "Bu işlem yalnızca uygulamanın kendi penceresinden yapılabilir."
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _is_cross_origin(request: Request) -> bool:
    """True when a web page from another origin could have sent this request.

    Any website can make the browser POST a form (multipart, no CORS preflight) to 127.0.0.1;
    the response stays unreadable to it, but the request still runs. Browsers always send
    ``Sec-Fetch-Site`` (and usually ``Origin``) and the app's own window is same-origin; scripts
    and tests that send neither are local clients and pass."""
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    foreign = site is not None and site not in {"same-origin", "none"}
    if origin == "null":
        foreign = True
    elif origin is not None:
        foreign = foreign or urlsplit(origin).netloc != request.headers.get("host", "")
    return foreign


@app.middleware("http")
async def same_origin_writes(request: Request, call_next: Callable) -> Response:
    """No other website may change state or run tools through the local API (CSRF)."""
    if (
        request.method in _UNSAFE_METHODS
        and request.url.path.startswith("/api/")
        and _is_cross_origin(request)
    ):
        return JSONResponse(
            status_code=403, content={"detail": translate(CROSS_ORIGIN_MESSAGE, lang(request))}
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next: Callable) -> Response:
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Kept permissive for scripts: the desktop webviews inject their JS bridge.
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    if request.url.path.startswith("/static/"):
        # Revalidate every time (cheap 304 via ETag/Last-Modified): without this, webviews keep
        # heuristically cached CSS/JS and mix them with a newer index.html after an app update.
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


def _too_big(limit: int) -> Callable[[], PdfToolError]:
    def error() -> PdfToolError:
        if limit < MAX_FILE_SIZE:
            return PdfToolError(
                f"Bu araç en fazla {limit // (1024 * 1024)} MB boyutundaki dosyalarla çalışır."
            )
        return PdfToolError("Dosya boyutu 2 GB sınırını aşıyor.")

    return error


class Uploads:
    """The uploads of one request. Each is copied in chunks into a Blob (RAM below the spool
    threshold, a private temp file above it); whatever is still owned here when the request
    finishes is deleted, so no upload outlives its request unless a store keeps it."""

    def __init__(self) -> None:
        self._blobs: list[Blob] = []

    async def _store(
        self,
        file: UploadFile,
        limit: int | None,
        too_big: Callable[[], PdfToolError] | None = None,
    ) -> Blob:
        limit = min(limit or MAX_FILE_SIZE, MAX_FILE_SIZE)
        blob = await spool.store_upload(file, limit, too_big or _too_big(limit))
        self._blobs.append(blob)
        return blob

    async def pdf(
        self,
        file: UploadFile,
        limit: int | None = None,
        too_big: Callable[[], PdfToolError] | None = None,
    ) -> Blob:
        if file.content_type not in {PDF_TYPE, "application/octet-stream", "", None}:
            raise PdfToolError(f"{file.filename or 'Dosya'} bir PDF gibi görünmüyor.")
        return await self._store(file, limit, too_big)

    async def pdf_bytes(self, file: UploadFile) -> bytes:
        """For the tools that still need the whole file in memory (lower size limit)."""
        blob = await self.pdf(file, MEMORY_BOUND_LIMIT)
        data = blob.read()
        self.release(blob)
        return data

    async def office(self, file: UploadFile) -> Blob:
        """A Word/Excel/PowerPoint document: the extension is checked before the body is read,
        and LibreOffice loads whole documents, so the size limit is MEMORY_BOUND_LIMIT."""
        office.check_extension(file.filename)
        name = office.display_name(file.filename)
        limit = min(office.MAX_OFFICE_SIZE, MAX_FILE_SIZE)

        def too_big() -> PdfToolError:
            megabytes = limit // (1024 * 1024)
            return PdfToolError(f"{name}: Office belgeleri en fazla {megabytes} MB olabilir.")

        return await self._store(file, limit, too_big)

    async def html(self, file: UploadFile) -> Blob:
        """An HTML page or a ZIP with a page and its assets (extension checked before the body
        is read; the limit depends on which of the two it is)."""
        extension = html_service.check_extension(file.filename)
        limit = html_service.MAX_ZIP_SIZE if extension == ".zip" else html_service.MAX_HTML_SIZE
        name = office.display_name(file.filename)

        def too_big() -> PdfToolError:
            return PdfToolError(f"{name}: bu dosya en fazla {limit // (1024 * 1024)} MB olabilir.")

        return await self._store(file, limit, too_big)

    async def image(self, file: UploadFile) -> Blob:
        content_type = file.content_type or ""
        if not (
            content_type.startswith("image/") or content_type in {"application/octet-stream", ""}
        ):
            raise PdfToolError(f"{file.filename or 'Dosya'} bir görsel gibi görünmüyor.")
        return await self._store(file, None)

    def keep(self, blob: Blob) -> None:
        """Hand a blob over to a store: it is no longer deleted when the request ends."""
        self._blobs.remove(blob)

    def release(self, blob: Blob) -> None:
        self._blobs.remove(blob)
        blob.close()

    def close(self) -> None:
        for blob in self._blobs:
            blob.close()
        self._blobs.clear()


@asynccontextmanager
async def uploads() -> AsyncIterator[Uploads]:
    scope = Uploads()
    try:
        yield scope
    finally:
        scope.close()


MULTI_FILE_PATHS = {"/api/merge", "/api/organize", "/api/images-to-pdf", "/api/convert/office",
                    "/api/convert/html", "/api/compare", "/api/compare/report"}


@app.middleware("http")
async def limit_request_size(request: Request, call_next: Callable) -> Response:
    """Refuse oversized uploads from the Content-Length header, before anything is written to
    disk (the per-file limit is enforced again, chunk by chunk, while the upload is copied)."""
    if request.method == "POST" and request.url.path.startswith("/api/"):
        factor = MAX_REQUEST_FILES_FACTOR if request.url.path in MULTI_FILE_PATHS else 1
        if request.url.path == "/api/batch":  # up to 20 GB of inputs in one batch
            factor = batch_service.MAX_TOTAL_BYTES // MAX_FILE_SIZE
        allowed = MAX_FILE_SIZE * factor + 1024 * 1024  # form fields and multipart framing
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > allowed:
            message = "Dosya boyutu 2 GB sınırını aşıyor."
            return JSONResponse(
                status_code=422, content={"detail": translate(message, lang(request))}
            )
    return await call_next(request)


def output_name(source: str | None, tag: str, extension: str, language_code: str = "tr") -> str:
    """Build a friendly output filename such as ``rapor-birlestirilmis.pdf``."""
    fallback = "document" if language_code != "tr" else "belge"
    stem = Path(source or "").stem.strip() or fallback
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", stem)[:80].strip(" .-") or fallback
    tag = suffix(tag, language_code) if tag else ""
    return f"{stem}{'-' + tag if tag else ''}.{extension}"


def _ascii_fallback(filename: str) -> str:
    normalized = unicodedata.normalize("NFKD", filename.replace("ı", "i").replace("İ", "I"))
    ascii_name = normalized.encode("ascii", "ignore").decode()
    return re.sub(r'[^A-Za-z0-9._-]+', "-", ascii_name) or "sonuc"


def download(
    data: bytes | Blob,
    media_type: str,
    filename: str,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Send a result. Small ones go out from memory as before; spooled ones are streamed from
    their temp file, which is deleted once the response is done (or, in the desktop app, once
    the save dialog has handed the file over)."""
    blob = data if isinstance(data, Blob) else Blob.from_bytes(data)
    headers = {
        "Content-Disposition": (
            f'attachment; filename="{_ascii_fallback(filename)}"; '
            f"filename*=UTF-8''{quote(filename)}"
        ),
        "Cache-Control": "no-store",
    }
    headers.update(extra_headers or {})
    owned_by_store = False
    if app.state.desktop:
        # The desktop shell saves results through a native dialog; keep a copy for it.
        headers["X-Result-Id"] = results.put(blob, filename)
        owned_by_store = True
    if blob.in_memory:
        return Response(content=blob.read(), media_type=media_type, headers=headers)
    return FileResponse(
        blob.path,
        media_type=media_type,
        headers=headers,
        background=None if owned_by_store else BackgroundTask(blob.close),
    )


# ───────────── App & housekeeping ─────────────

@app.get("/", include_in_schema=False)
async def home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/licenses")
async def licenses() -> JSONResponse:
    """Third-party components used by the app (About -> Open source software).

    Only names, versions, license identifiers and project links are returned; the
    full license texts ship next to the release packages as THIRD_PARTY_NOTICES.
    """
    inventory = await run_in_threadpool(_cached_inventory)
    return JSONResponse(inventory, headers={"Cache-Control": "private, max-age=3600"})


_inventory_cache: dict[str, object] = {}


def _cached_inventory() -> dict[str, object]:
    if "value" not in _inventory_cache:
        inventory = load_inventory()
        components = [
            {
                "name": component.get("name", ""),
                "version": component.get("version", ""),
                "kind": component.get("kind", ""),
                "license": component.get("license", ""),
                "url": component.get("url", ""),
                "spdx": sorted(
                    {text["spdx"] for text in component.get("texts", []) if text.get("spdx")}
                ),
            }
            for component in inventory.get("components", [])
        ]
        components.sort(key=lambda component: component["name"].lower())
        result: dict[str, object] = {"app": inventory.get("app", {}), "components": components}
        here = Path(__file__)
        for candidate in (here.parent / "LICENSE", here.parents[2] / "LICENSE"):
            if candidate.is_file():  # Papirus's own license, shown in full under About
                result["app_license"] = candidate.read_text(encoding="utf-8")
                break
        _inventory_cache["value"] = result
    return _inventory_cache["value"]  # type: ignore[return-value]


@app.get("/api/health")
async def health() -> dict[str, object]:
    return {
        "status": "ok",
        "version": __version__,
        "desktop": bool(app.state.desktop),
        "parallel": workers.status(),
        "native": native.status(),
    }


@app.get("/api/update-check")
async def update_check(force: bool = False) -> dict[str, object]:
    return await run_in_threadpool(updates.check_for_update, force)


@app.post("/api/update/install", status_code=202)
async def update_install() -> Response:
    """Download, verify and start the update the user confirmed in About (desktop app only)."""
    if not app.state.desktop:
        raise PdfToolError("Güncelleme yalnızca masaüstü uygulamasından kurulabilir.")
    status = await run_in_threadpool(updates.start_install)
    return JSONResponse(status, status_code=202, headers={"Cache-Control": "no-store"})


@app.get("/api/update/status")
async def update_status() -> Response:
    return JSONResponse(updates.job_status(), headers={"Cache-Control": "no-store"})


@app.get("/api/ocr/status")
async def get_ocr_status(request: Request, refresh: bool = False) -> dict[str, object]:
    if refresh:  # the user may have installed Tesseract while the app was open
        find_tesseract.cache_clear()
    return await run_in_threadpool(ocr_status, lang(request))


@app.get("/api/office/status")
async def get_office_status(refresh: bool = False) -> dict[str, object]:
    return await run_in_threadpool(office.office_status, refresh)


# ───────────── External programs: automatic installation (see dependencies.py) ─────────────

@app.get("/api/dependencies")
async def get_dependencies() -> Response:
    status = await run_in_threadpool(dependencies.status)
    return JSONResponse(_dependency_status(status), headers={"Cache-Control": "no-store"})


def _dependency_status(status: dict[str, object]) -> dict[str, object]:
    # Programs are installed only from the desktop app, never by a page opened in a browser.
    return {**status, "can_install": bool(app.state.desktop) and status["installer"] is not None}


@app.post("/api/dependencies/install", status_code=202)
async def install_dependencies(ids: str = Form("")) -> Response:
    """Install the missing programs (all, or the comma-separated ``ids``) in the background."""
    if not app.state.desktop:
        raise PdfToolError("Programlar yalnızca masaüstü uygulamasından kurulabilir.")
    wanted = [item.strip() for item in ids.split(",") if item.strip()] or None
    status = await run_in_threadpool(dependencies.start, wanted)
    return JSONResponse(
        _dependency_status(status), status_code=202, headers={"Cache-Control": "no-store"}
    )


@app.get("/api/diagnostics")
async def get_diagnostics() -> Response:
    """Plain-text report for bug reports (About → Copy diagnostic info). Stays on this computer."""
    text = await run_in_threadpool(diagnostics.report, bool(app.state.desktop))
    return JSONResponse({"text": text}, headers={"Cache-Control": "no-store"})


# ───────────── OCR language packs (opt-in downloads, see ocr_languages.py) ─────────────

def _language_row(request: Request, row: dict[str, object]) -> dict[str, object]:
    if row.get("error"):
        row["error"] = translate(str(row["error"]), lang(request))
    return row


@app.get("/api/ocr/languages")
async def list_ocr_languages(request: Request) -> Response:
    """The downloadable languages with their install / download state, plus the bundled ones."""
    rows = await run_in_threadpool(ocr_languages.catalog_status, lang(request))
    return JSONResponse(
        {
            "bundled": list(ocr_languages.BUNDLED),
            "languages": [_language_row(request, row) for row in rows],
            "source": ocr_languages.REPOSITORY,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/ocr/languages/{code}", status_code=202)
async def download_ocr_language(request: Request, code: str) -> Response:
    """Start the background download of one language file (verified against a pinned hash)."""
    state = await run_in_threadpool(ocr_languages.start_download, code)
    return JSONResponse(_language_row(request, state), status_code=202,
                        headers={"Cache-Control": "no-store"})


@app.delete("/api/ocr/languages/{code}", status_code=204)
async def remove_ocr_language(code: str) -> Response:
    """Remove a downloaded language (or cancel its running download)."""
    await run_in_threadpool(ocr_languages.remove, code)
    return Response(status_code=204)


# ───────────── HTML -> PDF through the user's Chromium-based browser ─────────────

@app.get("/api/html/status")
async def get_html_status(refresh: bool = False) -> dict[str, object]:
    return await run_in_threadpool(browser.browser_status, refresh)


@app.post("/api/convert/html")
async def convert_html(
    request: Request,
    files: list[UploadFile] = File(...),
    entry: str = Form(""),
    paper: str = Form("a4"),
    orientation: str = Form("portrait"),
    margins: str = Form("normal"),
    background: bool = Form(True),
    scale: float = Form(100),
    javascript: bool = Form(False),
    merge: bool = Form(False),
) -> Response:
    """Local HTML pages (or ZIPs with a page and its assets) -> PDF with the user's own
    Chromium-based browser, network blocked. One input gives a PDF, several a ZIP of PDFs, or
    one PDF with ``merge``. A ZIP with several pages and no ``entry`` is answered with 409 and
    the list of candidates."""
    if not files:
        raise PdfToolError(html_service.NO_FILES)
    if len(files) > html_service.MAX_HTML_FILES:
        raise PdfToolError(
            f"Tek seferde en fazla {html_service.MAX_HTML_FILES} HTML girdisi dönüştürülebilir."
        )
    options = html_service.parse_options(paper, orientation, margins, background, scale, javascript)
    if await run_in_threadpool(browser.find_browser) is None:
        raise PdfToolError(browser.MISSING_MESSAGE)
    code = lang(request)
    async with uploads() as up:
        documents = [(file.filename or "", await up.html(file)) for file in files]
        parts = await run_in_threadpool(html_service.convert_to_pdf, documents, options, entry)
    try:
        names = [output_name(name, "", "pdf", code) for name, _blob in documents]
        if len(parts) == 1:
            return download(parts[0], PDF_TYPE, names[0])
        if merge:
            merged = await run_in_threadpool(office.merge_blobs, parts)
            stem = "pages" if code != "tr" else "sayfalar"
            return download(merged, PDF_TYPE, output_name(stem, "birlesik", "pdf", code))
        archive = await run_in_threadpool(
            office.zip_pdfs, list(zip(office.unique_names(names), parts, strict=True))
        )
        stem = "pages" if code != "tr" else "sayfalar"
        return download(archive, ZIP_TYPE, output_name(stem, "pdfler", "zip", code))
    finally:
        if len(parts) > 1:  # a single part is handed over to the download
            for blob in parts:
                blob.close()


# ───────────── PDF/A through the user's Ghostscript ─────────────

@app.get("/api/pdfa/status")
async def get_pdfa_status(refresh: bool = False) -> dict[str, object]:
    return await run_in_threadpool(ghostscript.ghostscript_status, refresh)


@app.post("/api/pdfa")
async def convert_pdfa(
    request: Request, file: UploadFile = File(...), level: str = Form(ghostscript.DEFAULT_LEVEL)
) -> Response:
    """Convert a PDF to PDF/A (``level``: ``1b``, ``2b`` or ``3b``) with the installed
    Ghostscript. The basic self-check result is reported in ``X-Papirus-Pdfa`` (ASCII JSON)."""
    level = ghostscript.check_level(level)
    if await run_in_threadpool(ghostscript.find_ghostscript) is None:
        raise ghostscript.missing_error()
    async with uploads() as up:
        document = await up.pdf(file)
        result, report = await run_in_threadpool(ghostscript.convert_to_pdfa, document, level)
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "pdfa", "pdf", lang(request)),
        {"X-Papirus-Pdfa": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
    )


@app.get("/api/startup-files")
async def startup_files() -> list[dict[str, object]]:
    return [
        {"index": index, "name": path.name}
        for index, path in enumerate(app.state.startup_files)
    ]


@app.get("/api/startup-files/{index}")
async def startup_file(request: Request, index: int) -> Response:
    files = app.state.startup_files
    if index < 0 or index >= len(files):
        return not_found(request, "Dosya bulunamadı.")
    path = files[index]
    try:
        size = path.stat().st_size
        if size > MAX_FILE_SIZE:
            raise PdfToolError(f"{path.name}: dosya boyutu 2 GB sınırını aşıyor.")
        if size > spool.threshold():  # the user's own file: stream it, no copy
            return FileResponse(
                path, media_type=PDF_TYPE, headers={"Cache-Control": "no-store"}
            )
        data = await run_in_threadpool(path.read_bytes)
    except OSError as exc:
        raise PdfToolError(f"{path.name} okunamadı.") from exc
    return Response(content=data, media_type=PDF_TYPE, headers={"Cache-Control": "no-store"})


# ───────────── Documents & previews ─────────────

@app.post("/api/page-count")
async def count_pages(file: UploadFile = File(...)) -> dict[str, int]:
    async with uploads() as up:
        blob = await up.pdf(file)
        return {"pages": await run_in_threadpool(page_count, blob.source)}


@app.post("/api/documents")
async def register_document(file: UploadFile = File(...)) -> dict[str, object]:
    """Keep a PDF for previews (in memory, or in a temp file when large); return its page
    count and metadata."""
    async with uploads() as up:
        blob = await up.pdf(file)
        metadata = await run_in_threadpool(read_metadata, blob.source)
        size = blob.size
        key = documents.put(blob, file.filename or "belge.pdf", pages=metadata["pages"])
        up.keep(blob)  # the store owns it now
    return {
        "id": key,
        "pages": metadata["pages"],
        "name": file.filename,
        "size": size,
        "metadata": metadata,
    }


@app.get("/api/documents/{document_id}/pages/{page_number}/thumbnail")
async def page_thumbnail(
    request: Request,
    document_id: str,
    page_number: int,
    width: int = Query(180, ge=48, le=640),
) -> Response:
    width = (width + 15) // 16 * 16  # bucket widths so the cache stays useful
    cache_key = (document_id, page_number, width)
    cached_key = _thumbnail_keys.get(cache_key)
    cached = thumbnails.get(cached_key) if cached_key else None
    if cached is None:
        document = documents.get(document_id)
        if document is None:
            return not_found(request, "Belge önizlemesi bulunamadı.")
        image = await run_in_threadpool(render_thumbnail, document.blob.source, page_number, width)
        _thumbnail_keys[cache_key] = thumbnails.put(image, "thumb.jpg")
    else:
        image = cached.data
    return Response(
        content=image,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},  # never persist page images
    )


@app.delete("/api/documents/{document_id}", status_code=204)
async def forget_document(document_id: str) -> Response:
    documents.pop(document_id)
    for key in [key for key in _thumbnail_keys if key[0] == document_id]:
        thumbnails.pop(_thumbnail_keys.pop(key))
    return Response(status_code=204)


# ───────────── Edit tools ─────────────

@app.post("/api/merge")
async def merge(request: Request, files: list[UploadFile] = File(...)) -> Response:
    if len(files) > 30:
        raise PdfToolError("Tek seferde en fazla 30 PDF birleştirilebilir.")
    async with uploads() as up:
        blobs = [await up.pdf(file) for file in files]
        result = await run_in_threadpool(
            lambda: merge_pdfs([blob.source for blob in blobs], spool=True)
        )
    name = output_name(files[0].filename, "birlestirilmis", "pdf", lang(request))
    return download(result, PDF_TYPE, name)


@app.post("/api/organize")
async def organize(
    request: Request, files: list[UploadFile] = File(...), pages: str = Form(...)
) -> Response:
    if len(files) > 10:
        raise PdfToolError("Sayfa düzenleyicide en fazla 10 PDF kullanılabilir.")
    async with uploads() as up:
        blobs = [await up.pdf(file) for file in files]
        result = await run_in_threadpool(
            lambda: compose_pdfs([blob.source for blob in blobs], pages, spool=True)
        )
    name = output_name(files[0].filename, "duzenlenmis", "pdf", lang(request))
    return download(result, PDF_TYPE, name)


@app.post("/api/split")
async def split(
    request: Request, file: UploadFile = File(...), groups: str = Form(...)
) -> Response:
    stem = Path(output_name(file.filename, "", "pdf", lang(request))).stem
    async with uploads() as up:
        blob = await up.pdf(file)
        result = await run_in_threadpool(
            lambda: split_pdf(blob.source, groups, stem, spool=True)
        )
    return download(result, ZIP_TYPE, output_name(file.filename, "bolumler", "zip", lang(request)))


@app.post("/api/compress")
async def compress(
    request: Request,
    file: UploadFile = File(...),
    level: str = Form("balanced"),
    quality: int | None = Form(None),
    dpi: str | None = Form(None),
    grayscale: bool | None = Form(None),
    lossless: bool | None = Form(None),
    strip_metadata: bool | None = Form(None),
    strip_extras: bool | None = Form(None),
) -> Response:
    """Recompress images and repack. ``level`` alone is the simple preset; the optional fields
    are the advanced view (``dpi``: 72/96/150/200/300 or ``original``). What happened is
    reported in ``X-Papirus-Compress`` (ASCII JSON)."""
    options = CompressOptions(
        quality=quality,
        dpi=parse_dpi(dpi),
        grayscale=grayscale,
        lossless=lossless,
        strip_metadata=strip_metadata,
        strip_extras=strip_extras,
    )
    async with uploads() as up:
        document = await up.pdf(file)
        original_size = document.size
        result, report = await run_in_threadpool(
            lambda: compress_pdf_report(document.source, level, options, spool=True)
        )
    saved_percent = (
        max(0, round((1 - result.size / original_size) * 100)) if original_size else 0
    )
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "sikistirilmis", "pdf", lang(request)),
        {
            "X-Original-Size": str(original_size),
            "X-Output-Size": str(result.size),
            "X-Saved-Percent": str(saved_percent),
            "X-Papirus-Compress": json.dumps(report, ensure_ascii=True, separators=(",", ":")),
        },
    )


@app.post("/api/crop")
async def crop(
    request: Request,
    file: UploadFile = File(...),
    mode: str = Form("margins"),
    top: float = Form(0.0),
    right: float = Form(0.0),
    bottom: float = Form(0.0),
    left: float = Form(0.0),
    padding: float = Form(5.0),
    pages: str = Form("all"),
    permanent: bool = Form(False),
) -> Response:
    """Set the crop box of the chosen pages: margins in millimetres as displayed, or the
    detected content area plus ``padding``. ``permanent`` also shrinks the media box. The
    outcome is in ``X-Papirus-Crop`` (ASCII JSON: pages, cropped, skipped)."""
    margins = {"top": top, "right": right, "bottom": bottom, "left": left}
    async with uploads() as up:
        blob = await up.pdf(file)
        result, report = await run_in_threadpool(
            lambda: crop_pdf(blob.source, mode, margins, padding, pages, permanent, spool=True)
        )
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "kirpildi", "pdf", lang(request)),
        {"X-Papirus-Crop": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
    )


@app.post("/api/crop/preview")
async def crop_preview(
    request: Request,
    document_id: str = Form(...),
    page: int = Form(1),
    padding: float = Form(5.0),
) -> Response:
    """Auto-trim preview for one page of a registered document: its displayed size and the
    margins (points) the detection would cut, or ``margins: null`` for a blank page."""
    document = documents.get(document_id)
    if document is None:
        return not_found(request, "Belge önizlemesi bulunamadı.")
    result = await run_in_threadpool(detect_page_margins, document.blob.source, page, padding)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


# ───────────── Clean up scans ─────────────

def _scan_options(
    remove_blank: bool, blank_sensitivity: str, blank_report_only: bool, auto_rotate: bool,
    deskew: bool, enhance: bool, mode: str, dpi: str, orient_confidence: float,
    despeckle: bool, sharpen: bool, keep_pages: str,
) -> ScanOptions:
    return ScanOptions(
        remove_blank=remove_blank, sensitivity=blank_sensitivity, report_only=blank_report_only,
        auto_rotate=auto_rotate, deskew=deskew, enhance=enhance, mode=mode,
        dpi=parse_scan_dpi(dpi), orient_confidence=orient_confidence, despeckle=despeckle,
        sharpen=sharpen, keep_pages=keep_pages,
    )


@app.post("/api/scan/analyze")
async def scan_analyze(
    request: Request,
    document_id: str | None = Form(None),
    file: UploadFile | None = File(None),
    blank_sensitivity: str = Form("medium"),
    auto_rotate: bool = Form(True),
    deskew: bool = Form(True),
    orient_confidence: float = Form(5.0),
) -> Response:
    """Detections per page for the preview of "Clean up scan": blank (yes/no and ink share),
    orientation (angle, confidence) and skew angle. Send a registered ``document_id`` or a
    ``file``."""
    options = _scan_options(
        True, blank_sensitivity, False, auto_rotate, deskew, False, "gray", "200",
        orient_confidence, True, False, "",
    )
    async with uploads() as up:
        if document_id:
            document = documents.get(document_id)
            if document is None:
                return not_found(request, "Belge önizlemesi bulunamadı.")
            source = document.blob.source
            result = await run_in_threadpool(analyze_scan, source, options)
        elif file is not None:
            blob = await up.pdf(file)
            result = await run_in_threadpool(analyze_scan, blob.source, options)
        else:
            raise PdfToolError("En az bir PDF seçin.")
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/scan/clean")
async def scan_clean(
    request: Request,
    file: UploadFile = File(...),
    remove_blank: bool = Form(False),
    blank_sensitivity: str = Form("medium"),
    blank_report_only: bool = Form(False),
    auto_rotate: bool = Form(False),
    deskew: bool = Form(False),
    enhance: bool = Form(False),
    mode: str = Form("gray"),
    dpi: str = Form("200"),
    orient_confidence: float = Form(5.0),
    despeckle: bool = Form(True),
    sharpen: bool = Form(False),
    keep_pages: str = Form(""),
) -> Response:
    """Remove blank pages, auto-rotate, deskew and enhance scans, page by page. Only image-only
    pages are ever re-rendered; text and drawing pages keep their content. ``mode`` is
    ``color``/``gray``/``bw``, ``dpi`` 150/200/300/``original``. What was done is in
    ``X-Papirus-Scan`` (ASCII JSON)."""
    options = _scan_options(
        remove_blank, blank_sensitivity, blank_report_only, auto_rotate, deskew, enhance, mode,
        dpi, orient_confidence, despeckle, sharpen, keep_pages,
    )
    async with uploads() as up:
        blob = await up.pdf(file)
        result, report = await run_in_threadpool(
            lambda: clean_scan(blob.source, options, spool=True)
        )
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "iyilestirilmis", "pdf", lang(request)),
        {"X-Papirus-Scan": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
    )


@app.get("/api/documents/{document_id}/pages/{page_number}/geometry")
async def page_geometry_info(request: Request, document_id: str, page_number: int) -> Response:
    """Displayed size (points) and rotation of a page's visible area, for the crop overlay."""
    document = documents.get(document_id)
    if document is None:
        return not_found(request, "Belge önizlemesi bulunamadı.")
    result = await run_in_threadpool(page_geometry, document.blob.source, page_number)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/stamp")
async def stamp(
    request: Request,
    file: UploadFile = File(...),
    page_numbers: bool = Form(False),
    position: str = Form("bottom-center"),
    number_format: str = Form("n"),
    start_number: int = Form(1),
    font_size: float = Form(11),
    skip_first: bool = Form(False),
    watermark: str = Form(""),
    watermark_opacity: float = Form(0.15),
    watermark_size: float = Form(56),
    watermark_angle: float = Form(45),
    watermark_color: str = Form("#d93a28"),
    pages: str = Form("all"),
) -> Response:
    async with uploads() as up:
        data = await up.pdf_bytes(file)
    options = StampOptions(
        page_numbers=page_numbers,
        position=position,
        number_format=number_format,
        start_number=max(0, min(start_number, 99999)),
        font_size=font_size,
        skip_first=skip_first,
        watermark=watermark,
        watermark_opacity=watermark_opacity,
        watermark_size=watermark_size,
        watermark_angle=max(-90, min(watermark_angle, 90)),
        watermark_color=watermark_color,
        pages=pages,
        page_word="Page" if lang(request) != "tr" else "Sayfa",
    )
    result = await run_in_threadpool(stamp_pdf, data, options)
    return download(result, PDF_TYPE, output_name(file.filename, "numarali", "pdf", lang(request)))


@app.post("/api/metadata")
async def update_metadata(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(""),
    author: str = Form(""),
    subject: str = Form(""),
    keywords: str = Form(""),
    creator: str = Form(""),
) -> Response:
    values = {
        "title": title, "author": author, "subject": subject,
        "keywords": keywords, "creator": creator,
    }
    async with uploads() as up:
        blob = await up.pdf(file)
        result = await run_in_threadpool(
            lambda: write_metadata(blob.source, values, spool=True)
        )
    return download(result, PDF_TYPE, output_name(file.filename, "", "pdf", lang(request)))


@app.post("/api/ocr")
async def ocr(
    request: Request,
    file: UploadFile = File(...),
    languages: str = Form("tur+eng"),
    mode: str = Form("skip-text"),
) -> Response:
    async with uploads() as up:
        data = await up.pdf_bytes(file)
    codes = [
        code for code in re.split(r"[+,\s]+", languages) if re.fullmatch(r"[a-z_]{3,10}", code)
    ]
    result, recognised, skipped = await run_in_threadpool(
        ocr_pdf, data, codes, mode != "all"
    )
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "ocr", "pdf", lang(request)),
        {"X-Pages-Recognised": str(recognised), "X-Pages-Skipped": str(skipped)},
    )


@app.post("/api/repair")
async def repair(request: Request, file: UploadFile = File(...)) -> Response:
    """Rebuild a damaged PDF. What QPDF had to fix is reported in ``X-Papirus-Repair``
    (ASCII-only JSON: pages, recovered, warning_count, warnings)."""
    async with uploads() as up:
        blob = await up.pdf(file)
        result, report = await run_in_threadpool(lambda: repair_pdf(blob.source, spool=True))
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "onarildi", "pdf", lang(request)),
        {"X-Papirus-Repair": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
    )


# ───────────── Redaction ─────────────

def _redact_too_big() -> PdfToolError:
    limit = MEMORY_BOUND_LIMIT // (1024 * 1024)
    message = (
        f"Karartma, dosyanın tamamını bellekte işlediği için en fazla {limit} MB "
        "boyutundaki dosyalarla çalışır."
    )
    return PdfToolError(message)


@app.post("/api/redact/preview")
async def redact_preview(
    request: Request,
    file: UploadFile | None = File(None),
    document_id: str = Form(""),
    terms: str = Form(""),
    case_insensitive: bool = Form(True),
    whole_word: bool = Form(False),
    regex: bool = Form(False),
    presets: str = Form(""),
    pages: str = Form("all"),
) -> Response:
    """Find sensitive text (terms, regular expressions, presets) on the text layer. Nothing is
    changed: the answer lists matches with their page, a masked text and the boxes (displayed
    points, origin top left of the visible page) to hand back to ``/api/redact``."""
    spec = parse_spec(
        terms, case_insensitive=case_insensitive, whole_word=whole_word, regex=regex,
        presets=presets,
    )
    async with uploads() as up:
        if document_id:
            document = documents.get(document_id)
            if document is None:
                return not_found(request, "Belge önizlemesi bulunamadı.")
            if document.blob.size > MEMORY_BOUND_LIMIT:
                raise _redact_too_big()
            source = document.blob.source
        elif file is not None:
            source = (await up.pdf(file, MEMORY_BOUND_LIMIT, _redact_too_big)).source
        else:
            raise PdfToolError("En az bir PDF seçin.")
        result = await run_in_threadpool(find_matches, source, spec, pages)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/redact")
async def redact(
    request: Request,
    file: UploadFile = File(...),
    boxes: str = Form("[]"),
    terms: str = Form("[]"),
    fill: str = Form("black"),
    label: bool = Form(False),
    strip_metadata: bool = Form(True),
) -> Response:
    """Permanently remove the content under ``boxes`` (JSON ``[{page, x0, y0, x1, y1}]`` in
    displayed points: origin top left of the visible page after /Rotate, CropBox honoured;
    ``page`` may be ``"all"``). ``terms`` (``[{page, text}]``, the kept search matches) is only
    used to clean bookmarks and the like and to verify. The result is checked after writing; the
    outcome is in ``X-Papirus-Redact`` (ASCII JSON)."""
    code = lang(request)
    async with uploads() as up:
        blob = await up.pdf(file, MEMORY_BOUND_LIMIT, _redact_too_big)
        result, report = await run_in_threadpool(
            lambda: redact_pdf(
                blob.source, boxes, terms=terms, fill=fill, label=label,
                strip_metadata=strip_metadata, language=code, spool=True,
            )
        )
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "karartildi", "pdf", code),
        {"X-Papirus-Redact": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
    )


# ───────────── Protection ─────────────
# Passwords travel only in POST form fields (never the URL) and are never logged or echoed.

@app.post("/api/protect")
async def protect(
    request: Request,
    file: UploadFile = File(...),
    user_password: str = Form(""),
    owner_password: str = Form(""),
    allow_print: bool = Form(True),
    allow_copy: bool = Form(True),
    allow_modify: bool = Form(True),
) -> Response:
    async with uploads() as up:
        blob = await up.pdf(file)
        result = await run_in_threadpool(
            lambda: encrypt_pdf(
                blob.source, user_password, owner_password, allow_print, allow_copy,
                allow_modify, spool=True,
            )
        )
    return download(result, PDF_TYPE, output_name(file.filename, "korumali", "pdf", lang(request)))


@app.post("/api/unlock")
async def unlock(
    request: Request, file: UploadFile = File(...), password: str = Form("")
) -> Response:
    async with uploads() as up:
        blob = await up.pdf(file)
        result = await run_in_threadpool(lambda: decrypt_pdf(blob.source, password, spool=True))
    return download(result, PDF_TYPE, output_name(file.filename, "parolasiz", "pdf", lang(request)))


# ───────────── Signatures ─────────────
# Visual signature (an image stamp, not cryptographic), certified digital signature (pyHanko,
# incremental update) and verification (offline). The PKCS#12 password and file travel only in the
# POST form, are used in memory and never logged, stored or echoed. Every form field is optional
# at the framework level and checked by the services, so a malformed request never gets a
# validation error that repeats the submitted values.

SIGN_IMAGE_TOO_BIG = "İmza görseli en fazla 12 MB olabilir."


async def _small_upload(up: Uploads, file: UploadFile | None, limit: int, message: str) -> bytes:
    """A small helper upload (signature image, certificate), read fully and released at once."""
    if file is None:
        return b""
    blob = await up._store(file, limit, lambda: PdfToolError(message))
    data = blob.read()
    up.release(blob)
    return data


def _flag(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _same_origin_only(request: Request) -> None:
    """Refuse a request that a web page from another origin could have triggered. A form on any
    website can POST multipart data to 127.0.0.1 without a preflight, so endpoints that change
    what verification trusts must come from this app's own page: browsers always send
    ``Sec-Fetch-Site`` (and usually ``Origin``) and the UI is same-origin; scripts and tests
    that send neither are local clients and pass."""
    if _is_cross_origin(request):  # also enforced for every /api write by same_origin_writes
        raise PdfToolError(CROSS_ORIGIN_MESSAGE)


def _json_value(raw: str, message: str):
    try:
        return json.loads(raw or "null")
    except ValueError:
        raise PdfToolError(message) from None


def _sign_report(report: dict[str, object]) -> dict[str, str]:
    text = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    return {"X-Papirus-Sign": text}


@app.post("/api/sign/image")
async def sign_image(
    mode: str = Form("upload"),
    file: UploadFile | None = File(None),
    name: str = Form(""),
    color: str = Form(""),
) -> Response:
    """The signature picture as a transparent, trimmed PNG: ``mode`` ``text`` renders ``name`` in
    ``color``; ``upload`` (a photo/scan; the light background becomes transparent) and ``draw``
    (the canvas PNG) clean up ``file``."""
    async with uploads() as up:
        data = await _small_upload(up, file, signature_image.MAX_IMAGE_BYTES, SIGN_IMAGE_TOO_BIG)
    png = await run_in_threadpool(signature_image.prepare, mode, data, name, color)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/sign/visual")
async def sign_visual_endpoint(
    request: Request,
    file: UploadFile | None = File(None),
    image: UploadFile | None = File(None),
    placements: str = Form("[]"),
    name: str = Form(""),
    show_date: str = Form("false"),
) -> Response:
    """Stamp a signature picture (``image``, PNG) at ``placements`` (JSON ``[{page, x, y, w, h}]``
    in displayed points, origin top left of the visible page, ``page`` may be ``"all"``), with an
    optional name and date caption. This is only a picture: it is not a cryptographic signature."""
    if file is None:
        raise PdfToolError("En az bir PDF seçin.")
    code = lang(request)
    async with uploads() as up:
        picture = await _small_upload(
            up, image, signature_image.MAX_IMAGE_BYTES, SIGN_IMAGE_TOO_BIG
        )
        blob = await up.pdf(file)
        result, report = await run_in_threadpool(
            lambda: sign_visual.apply_visual_signature(
                blob.source, picture, placements, name=name, show_date=_flag(show_date),
                language=code, spool=True,
            )
        )
    return download(
        result, PDF_TYPE, output_name(file.filename, "imzali", "pdf", code), _sign_report(report)
    )


@app.post("/api/sign/digital")
async def sign_digital_endpoint(
    request: Request,
    file: UploadFile | None = File(None),
    certificate: UploadFile | None = File(None),
    password: str = Form(""),
    reason: str = Form(""),
    location: str = Form(""),
    contact: str = Form(""),
    certify: str = Form("false"),
    permission: str = Form("form_filling"),
    timestamp_url: str = Form(""),
    image: UploadFile | None = File(None),
    placement: str = Form(""),
    show_name: str = Form("true"),
    show_date: str = Form("true"),
) -> Response:
    """Sign with a PKCS#12 certificate (``certificate`` + ``password``) as an incremental PAdES
    update (existing signatures stay valid). ``certify`` makes it a certification signature with
    DocMDP ``permission`` (``no_changes`` | ``form_filling`` | ``form_filling_and_annotations``).
    A ``placement`` (JSON ``{page, x, y, w, h}``, displayed points) makes the signature visible,
    optionally with an ``image``. ``timestamp_url`` adds an RFC 3161 timestamp: the only network
    request of this tool, made only when the URL is given."""
    if file is None:
        raise PdfToolError("En az bir PDF seçin.")
    code = lang(request)
    options = sign_digital.DigitalSignOptions(
        reason=reason, location=location, contact=contact, certify=_flag(certify),
        permission=permission, timestamp_url=timestamp_url, language=code,
    )
    async with uploads() as up:
        p12 = await _small_upload(
            up, certificate, sign_digital.MAX_P12_BYTES, sign_digital.P12_TOO_BIG
        )
        picture = await _small_upload(
            up, image, signature_image.MAX_IMAGE_BYTES, SIGN_IMAGE_TOO_BIG
        )
        data = await up.pdf_bytes(file)
    appearance = None
    if placement.strip():
        if picture:
            signature_image.load_png(picture)
        spot = _json_value(placement, sign_visual.INVALID_PLACEMENT)
        if isinstance(spot, list) and len(spot) == 1:
            spot = spot[0]
        appearance = {
            "placement": spot,
            "image": picture or None,
            "show_name": _flag(show_name),
            "show_date": _flag(show_date),
        }
    # The result is already the final, incrementally signed file: it must not be re-saved.
    result, report = await run_in_threadpool(
        sign_digital.sign_pdf, data, p12, password, options, appearance
    )
    return download(
        result, PDF_TYPE, output_name(file.filename, "dijital-imzali", "pdf", code),
        _sign_report(report),
    )


def _verify_too_big() -> PdfToolError:
    limit = MEMORY_BOUND_LIMIT // (1024 * 1024)
    return PdfToolError(f"Bu araç en fazla {limit} MB boyutundaki dosyalarla çalışır.")


@app.get("/api/verify")
async def verify_registered(request: Request, document_id: str = Query("")) -> Response:
    """Verify the signatures of a document registered with ``/api/documents``."""
    document = documents.get(document_id)
    if document is None:
        return not_found(request, "Belge önizlemesi bulunamadı.")
    if document.blob.size > MEMORY_BOUND_LIMIT:
        raise _verify_too_big()
    report = await run_in_threadpool(verify_service.verify_pdf, document.blob.read())
    report["message"] = translate(report["message"], lang(request))
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


@app.post("/api/verify")
async def verify_upload(request: Request, file: UploadFile | None = File(None)) -> Response:
    """Verify the digital signatures of an uploaded PDF (offline; see ``verify_service.py``)."""
    if file is None:
        raise PdfToolError("En az bir PDF seçin.")
    async with uploads() as up:
        data = await up.pdf_bytes(file)
    report = await run_in_threadpool(verify_service.verify_pdf, data)
    report["message"] = translate(report["message"], lang(request))
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


@app.get("/api/settings/trust")
async def trust_list() -> Response:
    """The certificates the user added as trust anchors, plus the size of the built-in store."""
    mozilla = await run_in_threadpool(lambda: len(trust_store.mozilla_roots()))
    certificates = await run_in_threadpool(trust_store.list_user)
    return JSONResponse(
        {"certificates": certificates, "mozilla_roots": mozilla},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/settings/trust")
async def trust_add(request: Request, file: UploadFile | None = File(None)) -> Response:
    """Add the certificates of a .cer / .crt / .pem / .der file as trust anchors."""
    _same_origin_only(request)
    if file is None:
        raise PdfToolError(trust_store.NOT_A_CERTIFICATE)
    async with uploads() as up:
        data = await _small_upload(up, file, trust_store.MAX_FILE_BYTES, trust_store.TOO_BIG)
    added = await run_in_threadpool(trust_store.add, data)
    certificates = await run_in_threadpool(trust_store.list_user)
    return JSONResponse(
        {"added": added, "certificates": certificates}, headers={"Cache-Control": "no-store"}
    )


@app.delete("/api/settings/trust/{identifier}")
async def trust_remove(request: Request, identifier: str) -> Response:
    _same_origin_only(request)
    await run_in_threadpool(trust_store.remove, identifier)
    return Response(status_code=204)


# ───────────── Conversions ─────────────

def _locked_docx(data: bytes, mode: str) -> bytes:
    with PDFIUM_LOCK:
        return pdf_to_docx(data, mode=mode)


@app.post("/api/convert/word")
async def convert_word(
    request: Request, file: UploadFile = File(...), mode: str = Form("editable")
) -> Response:
    async with uploads() as up:
        data = await up.pdf_bytes(file)
    result = await run_in_threadpool(_locked_docx, data, mode)
    return download(result, DOCX_TYPE, output_name(file.filename, "", "docx", lang(request)))


@app.post("/api/convert/excel")
async def convert_excel(request: Request, file: UploadFile = File(...)) -> Response:
    async with uploads() as up:
        data = await up.pdf_bytes(file)
    result = await run_in_threadpool(pdf_to_xlsx, data)
    return download(result, XLSX_TYPE, output_name(file.filename, "", "xlsx", lang(request)))


@app.post("/api/convert/images")
async def convert_images(
    request: Request,
    file: UploadFile = File(...),
    format: str = Form("png"),  # noqa: A002 - form field name
    dpi: int = Form(150),
    pages: str = Form("all"),
    quality: int = Form(0),  # JPG / WebP / TIFF-JPEG quality, 0 = the format's default
    lossless: bool = Form(False),  # WebP
    compression: str = Form("lzw"),  # TIFF: lzw, deflate, jpeg, none (1-bit pages use CCITT G4)
    multipage: bool = Form(False),  # TIFF: one multi-page file instead of one file per page
    color_mode: str = Form("color"),  # color, gray, bw
    threshold: int = Form(128),  # bw: pixels at or above this value become white
) -> Response:
    """PDF pages as PNG, JPG, WebP, TIFF, BMP or GIF: one image, or a ZIP (one multi-page TIFF
    with ``multipage``)."""
    async with uploads() as up:
        blob = await up.pdf(file)
        result, extension = await run_in_threadpool(
            lambda: pdf_to_images(
                blob.source, format, dpi, pages, spool=True, quality=quality, lossless=lossless,
                compression=compression, multipage=multipage, color_mode=color_mode,
                threshold=threshold,
            )
        )
    tag = "gorseller" if extension == "zip" else "gorsel"
    return download(
        result, IMAGE_TYPES[extension], output_name(file.filename, tag, extension, lang(request))
    )


def _extract_too_big() -> PdfToolError:
    limit = MEMORY_BOUND_LIMIT // (1024 * 1024)
    message = f"Metin ve tablo çıkarma en fazla {limit} MB dosyalarla çalışır; "
    return PdfToolError(message + "görsel çıkarma 2 GB'a kadar çalışır.")


@app.post("/api/extract")
async def extract(
    request: Request,
    file: UploadFile = File(...),
    mode: str = Form("text"),
    layout: bool = Form(False),
    pages: str = Form("all"),
) -> Response:
    """Text (TXT), embedded images (ZIP) or tables (ZIP of CSV). Images stream from a file;
    text and tables read the whole document, so they are bounded by MEMORY_BOUND_LIMIT."""
    if mode not in {"text", "images", "tables"}:
        raise PdfToolError("Geçersiz çıkarma modu seçildi.")
    code = lang(request)
    async with uploads() as up:
        if mode == "images":
            blob = await up.pdf(file)
            source = blob.source
        else:
            blob = await up.pdf(file, MEMORY_BOUND_LIMIT, _extract_too_big)
            source = blob.read()
            up.release(blob)
        result, extension = await run_in_threadpool(
            lambda: extract_content(
                source, mode, pages=pages, layout=layout, language=code, spool=True
            )
        )
    tag = {"text": "metin", "images": "gorseller", "tables": "tablolar"}[mode]
    media_type = TEXT_TYPE if extension == "txt" else ZIP_TYPE
    return download(result, media_type, output_name(file.filename, tag, extension, code))


@app.post("/api/convert/office")
async def convert_office(
    request: Request, files: list[UploadFile] = File(...), merge: bool = Form(False)
) -> Response:
    """Word / Excel / PowerPoint documents -> PDF with the user's own LibreOffice. One input is
    answered with a PDF, several with a ZIP of PDFs, or one PDF with ``merge``."""
    if not files:
        raise PdfToolError("En az bir Office dosyası seçin.")
    if len(files) > office.MAX_OFFICE_FILES:
        raise PdfToolError(
            f"Tek seferde en fazla {office.MAX_OFFICE_FILES} Office dosyası dönüştürülebilir."
        )
    if await run_in_threadpool(office.find_soffice) is None:
        raise PdfToolError(office.MISSING_MESSAGE)
    code = lang(request)
    async with uploads() as up:
        documents = [(file.filename or "", await up.office(file)) for file in files]
        parts = await run_in_threadpool(office.convert_to_pdf, documents)
    try:
        names = [output_name(name, "", "pdf", code) for name, _blob in documents]
        if len(parts) == 1:
            return download(parts[0], PDF_TYPE, names[0])
        if merge:
            merged = await run_in_threadpool(office.merge_blobs, parts)
            stem = "documents" if code != "tr" else "belgeler"
            return download(merged, PDF_TYPE, output_name(stem, "birlesik", "pdf", code))
        archive = await run_in_threadpool(
            office.zip_pdfs, list(zip(office.unique_names(names), parts, strict=True))
        )
        stem = "documents" if code != "tr" else "belgeler"
        return download(archive, ZIP_TYPE, output_name(stem, "pdfler", "zip", code))
    finally:
        if len(parts) > 1:  # a single part is handed over to the download
            for blob in parts:
                blob.close()


@app.post("/api/images-to-pdf")
async def convert_images_to_pdf(
    request: Request,
    files: list[UploadFile] = File(...),
    page_size: str = Form("fit"),
    orientation: str = Form("auto"),
    margin: str = Form("small"),
) -> Response:
    if len(files) > MAX_IMAGES:
        raise PdfToolError(f"Tek seferde en fazla {MAX_IMAGES} görsel kullanılabilir.")
    async with uploads() as up:
        images = [(file.filename or "görsel", await up.image(file)) for file in files]
        result = await run_in_threadpool(
            lambda: images_to_pdf(
                [(name, blob.source) for name, blob in images],
                page_size, orientation, margin, spool=True,
            )
        )
    name = output_name(files[0].filename, "gorsellerden", "pdf", lang(request))
    return download(result, PDF_TYPE, name)


# ───────────── PDF -> PowerPoint ─────────────

def _locked_pptx(data: bytes, mode: str, dpi: str, pages: str, notes: bool) -> bytes:
    with PDFIUM_LOCK:
        return pdf_to_pptx(data, mode=mode, dpi=dpi, pages=pages, notes=notes)


@app.post("/api/convert/powerpoint")
async def convert_powerpoint(
    request: Request,
    file: UploadFile = File(...),
    mode: str = Form("fidelity"),
    dpi: str = Form("150"),
    pages: str = Form("all"),
    notes: bool = Form(False),
) -> Response:
    """PDF -> .pptx, a slide per page: ``mode`` ``fidelity`` (page pictures) or ``editable``
    (text boxes, pictures, simple shapes; see ``pptx_service``); ``notes`` puts the page text
    into the speaker notes."""
    async with uploads() as up:
        data = await up.pdf_bytes(file)
    result = await run_in_threadpool(_locked_pptx, data, mode, dpi, pages or "all", notes)
    return download(result, PPTX_TYPE, output_name(file.filename, "", "pptx", lang(request)))


# ───────────── Forms (fill, flatten) and comparison ─────────────

async def _pdf_source(up: Uploads, file: UploadFile | None, document_id: str = ""):
    """A PDF from an upload or, when the page already registered it, from the document store."""
    if document_id:
        document = documents.get(document_id)
        if document is None:
            raise PdfToolError("Belge önizlemesi bulunamadı.")
        if document.blob.size > MEMORY_BOUND_LIMIT:
            raise _too_big(MEMORY_BOUND_LIMIT)()
        return document.blob.source
    if file is None:
        raise PdfToolError("En az bir PDF seçin.")
    return (await up.pdf(file, MEMORY_BOUND_LIMIT)).source


def _forms_report(report: dict[str, object]) -> dict[str, str]:
    return {"X-Papirus-Forms": json.dumps(report, ensure_ascii=True, separators=(",", ":"))}


@app.post("/api/forms/fields")
async def forms_fields(
    file: UploadFile | None = File(None), document_id: str = Form("")
) -> Response:
    """The AcroForm fields of a PDF (type, value, options, flags, widgets with page and displayed
    rectangles in points). ``xfa`` is ``none``, ``hybrid`` or ``only`` (not supported)."""
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        result = await run_in_threadpool(list_fields, source)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/forms/fill")
async def forms_fill(
    request: Request,
    file: UploadFile = File(...),
    values: str = Form("{}"),
    flatten: bool = Form(False),
    flatten_all: bool = Form(False),
    allow_breaking_signatures: bool = Form(False),
    check_required: bool = Form(False),
) -> Response:
    """Set field ``values`` (JSON ``{name: value}``: text, true/false for a checkbox, the export
    value for a radio group / choice) and optionally flatten. Flatten without values merges the
    form into the page content. A file with digital signatures needs ``allow_breaking_signatures``.
    The outcome is in ``X-Papirus-Forms`` (ASCII JSON)."""
    code = lang(request)
    parsed = _json_value(values, "Geçersiz form değerleri.") or {}
    if not parsed and not flatten:
        raise PdfToolError("Geçersiz form değerleri.")
    async with uploads() as up:
        blob = await up.pdf(file, MEMORY_BOUND_LIMIT)
        if parsed:
            result, report = await run_in_threadpool(
                lambda: fill_form(
                    blob.source, parsed, flatten=flatten, flatten_all=flatten_all,
                    allow_breaking_signatures=allow_breaking_signatures,
                    check_required=check_required, spool=True,
                )
            )
        else:
            result, report = await run_in_threadpool(
                lambda: flatten_pdf(
                    blob.source, flatten_all=flatten_all,
                    allow_breaking_signatures=allow_breaking_signatures, spool=True,
                )
            )
    tag = ("dolduruldu-duzlestirildi" if parsed else "duzlestirildi") if flatten or not parsed \
        else "dolduruldu"
    return download(
        result, PDF_TYPE, output_name(file.filename, tag, "pdf", code), _forms_report(report)
    )


async def _compare_sources(
    up: Uploads, old: UploadFile | None, new: UploadFile | None, old_id: str, new_id: str
):
    return await _pdf_source(up, old, old_id), await _pdf_source(up, new, new_id)


@app.post("/api/compare")
async def compare(
    old: UploadFile | None = File(None),
    new: UploadFile | None = File(None),
    old_id: str = Form(""),
    new_id: str = Form(""),
    mode: str = Form("both"),
    pages: str = Form("all"),
    dpi: int = Form(100),
    tolerance: int = Form(40),
) -> Response:
    """Compare two PDFs (uploads or registered ``old_id`` / ``new_id``): ``mode`` ``text``,
    ``visual`` or ``both``. Boxes are displayed points (origin top left of the page)."""
    async with uploads() as up:
        old_source, new_source = await _compare_sources(up, old, new, old_id, new_id)
        result = await run_in_threadpool(
            lambda: compare_pdfs(
                old_source, new_source, mode, pages or "all", dpi=dpi, tolerance=tolerance
            )
        )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/compare/report")
async def compare_report(
    request: Request,
    old: UploadFile | None = File(None),
    new: UploadFile | None = File(None),
    old_id: str = Form(""),
    new_id: str = Form(""),
    mode: str = Form("both"),
    pages: str = Form("all"),
    dpi: int = Form(100),
    tolerance: int = Form(40),
) -> Response:
    """The new document with highlights (green inserted / changed text, yellow visual change)
    after a summary page that also lists deletions."""
    code = lang(request)
    async with uploads() as up:
        old_source, new_source = await _compare_sources(up, old, new, old_id, new_id)

        def work():
            report = compare_pdfs(
                old_source, new_source, mode, pages or "all", dpi=dpi, tolerance=tolerance
            )
            return build_compare_report(new_source, report, code, spool=True)

        result = await run_in_threadpool(work)
    name = new.filename if new is not None else (
        documents.get(new_id).name if documents.get(new_id) is not None else None
    )
    return download(result, PDF_TYPE, output_name(name, "karsilastirma", "pdf", code))


# ───────────── Page editor tools: Annotate (#34) and Create form (#32) ─────────────
# Coordinates are displayed points (see editor_core); the editor surface is static/editor.js.

@app.get("/api/documents/{document_id}/pages/{page_number}/image")
async def editor_page_image(
    request: Request,
    document_id: str,
    page_number: int,
    width: int = Query(900, ge=160, le=2400),
) -> Response:
    """A page as JPEG for the editor, up to 2400 px wide so zooming stays sharp (never cached)."""
    document = documents.get(document_id)
    if document is None:
        return not_found(request, "Belge önizlemesi bulunamadı.")
    image = await run_in_threadpool(page_image, document.blob.source, page_number, width)
    return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/annotate/words")
async def annotate_words(
    file: UploadFile | None = File(None), document_id: str = Form(""), page: int = Form(1)
) -> Response:
    """The words of one page with displayed-point boxes and a line number, for the highlight /
    underline / strikeout tools."""
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        result = await run_in_threadpool(page_words, source, page)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.get("/api/annotations")
async def annotations_get(document_id: str = Query(...)) -> Response:
    """The annotations of a registered document (id, page, type, author, contents, date, rect)."""
    async with uploads() as up:
        source = await _pdf_source(up, None, document_id)
        result = await run_in_threadpool(list_annotations, source)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/annotations")
async def annotations_list(
    file: UploadFile | None = File(None), document_id: str = Form("")
) -> Response:
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        result = await run_in_threadpool(list_annotations, source)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/annotate")
async def annotate(
    request: Request,
    file: UploadFile | None = File(None),
    document_id: str = Form(""),
    items: str = Form("[]"),
    delete: str = Form("[]"),
    edits: str = Form("{}"),
    author: str = Form(""),
    flatten: bool = Form(False),
    flatten_all: bool = Form(False),
    allow_breaking_signatures: bool = Form(False),
) -> Response:
    """Add annotations (``items``: JSON list, displayed points), delete existing ones (``delete``:
    ids from ``/api/annotations``), change the contents of existing ones (``edits``:
    ``{id: {"contents": text}}``) and optionally burn them into the page. The outcome is in
    ``X-Papirus-Annotate``."""
    code = lang(request)
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        result, report = await run_in_threadpool(
            lambda: annotate_pdf(
                source, items, delete, edits, author=author, flatten=flatten,
                flatten_all=flatten_all, allow_breaking_signatures=allow_breaking_signatures,
                spool=True,
            )
        )
    name = file.filename if file is not None else (
        documents.get(document_id).name if documents.get(document_id) is not None else None
    )
    return download(
        result, PDF_TYPE, output_name(name, "aciklamali", "pdf", code),
        {"X-Papirus-Annotate": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
    )


@app.post("/api/forms/describe")
async def forms_describe(
    file: UploadFile | None = File(None), document_id: str = Form("")
) -> Response:
    """``/api/forms/fields`` plus tooltip, font size, alignment, colours and date format."""
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        result = await run_in_threadpool(describe_fields, source)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/forms/create")
async def forms_create(
    request: Request,
    file: UploadFile | None = File(None),
    document_id: str = Form(""),
    fields: str = Form("[]"),
    delete: str = Form("[]"),
    allow_breaking_signatures: bool = Form(False),
) -> Response:
    """Create, edit (``replace`` / ``geometry_only``) and delete (``delete``: names) AcroForm fields
    drawn on the page editor; see ``forms_create``. The outcome is in ``X-Papirus-Forms``."""
    code = lang(request)
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        result, report = await run_in_threadpool(
            lambda: create_form(
                source, fields, delete,
                allow_breaking_signatures=allow_breaking_signatures, spool=True,
            )
        )
    name = file.filename if file is not None else (
        documents.get(document_id).name if documents.get(document_id) is not None else None
    )
    return download(
        result, PDF_TYPE, output_name(name, "form", "pdf", code), _forms_report(report)
    )


# ───────────── Batch processing ─────────────
# One tool applied to many files in a background job; see batch_service.py.

batches = batch_service.BatchManager(output_name)


def _batch_job(request: Request, job_id: str) -> batch_service.Job | None:
    return batches.get(job_id)


@app.post("/api/batch")
async def batch_start(
    request: Request,
    files: list[UploadFile] = File(...),
    operation: str = Form(...),
    options: str = Form("{}"),
) -> JSONResponse:
    """Queue ``operation`` (see ``batch_service.OPERATIONS``) for every uploaded file. Returns at
    once with ``{job_id}``; poll ``GET /api/batch/{job_id}``. ``options`` is a JSON object with
    the same fields as the single-file endpoint."""
    code = lang(request)
    try:
        parsed = json.loads(options or "{}")
    except ValueError:
        raise PdfToolError(batch_service.INVALID_OPTIONS) from None
    op, params = batch_service.prepare(operation, parsed)
    batches.check_capacity()  # before the (possibly huge) upload is copied
    job = batches.new_job(op, params, code)
    try:
        await batch_service.receive(job, files)
        batches.submit(job)
    except BaseException:
        batches.discard(job)
        raise
    return JSONResponse({"job_id": job.id}, headers={"Cache-Control": "no-store"})


@app.get("/api/batch/{job_id}")
async def batch_status(request: Request, job_id: str) -> Response:
    job = _batch_job(request, job_id)
    if job is None:
        return not_found(request, batch_service.NOT_FOUND)
    return JSONResponse(batches.status(job), headers={"Cache-Control": "no-store"})


@app.post("/api/batch/{job_id}/cancel")
async def batch_cancel(request: Request, job_id: str) -> Response:
    job = _batch_job(request, job_id)
    if job is None:
        return not_found(request, batch_service.NOT_FOUND)
    batches.cancel(job)
    return JSONResponse(batches.status(job), headers={"Cache-Control": "no-store"})


@app.get("/api/batch/{job_id}/result")
async def batch_result(request: Request, job_id: str) -> Response:
    """The ZIP of all outputs plus ``rapor.txt`` / ``report.txt``, streamed from the job's
    spooled ZIP (the desktop shell gets it through its save dialog like any other result)."""
    job = _batch_job(request, job_id)
    if job is None:
        return not_found(request, batch_service.NOT_FOUND)
    path = batches.result_path(job)
    blob = await run_in_threadpool(spool.copy_source, path)  # a link: the job keeps its own copy
    return download(blob, ZIP_TYPE, batch_service.zip_name(job.operation, lang(request)))


@app.delete("/api/batch/{job_id}", status_code=204)
async def batch_delete(job_id: str) -> Response:
    job = batches.get(job_id)
    if job is not None:
        batches.delete(job)
    return Response(status_code=204)


# ───────────── Language packs (#40) ─────────────
# Languages other than Turkish and English; see languages.py.

@app.get("/api/languages")
async def languages_list() -> JSONResponse:
    body = await run_in_threadpool(languages.listing)
    return JSONResponse({"languages": body}, headers={"Cache-Control": "no-store"})


@app.get("/api/languages/template")
async def languages_template(code: str = Query("")) -> JSONResponse:
    """Server texts for translators (English, or ``code``'s where the pack has them)."""
    body = await run_in_threadpool(languages.template, code or None)
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.get("/api/languages/{code}")
async def languages_get(request: Request, code: str) -> Response:
    pack = await run_in_threadpool(languages.get, code)
    if pack is None:
        return not_found(request, languages.NOT_FOUND)
    return JSONResponse(
        {"code": pack.code, "name": pack.name, "ui": pack.ui},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/languages")
async def languages_install(request: Request, file: UploadFile | None = File(None)) -> Response:
    """Import a language pack (.json); it replaces an installed pack with the same code."""
    _same_origin_only(request)
    if file is None:
        raise PdfToolError(languages.INVALID_PACK)
    async with uploads() as up:
        data = await _small_upload(up, file, languages.MAX_PACK_BYTES, languages.TOO_BIG)
    pack = await run_in_threadpool(languages.install, data)
    body = await run_in_threadpool(languages.listing)
    return JSONResponse(
        {"installed": pack.code, "languages": body}, headers={"Cache-Control": "no-store"}
    )


@app.delete("/api/languages/{code}")
async def languages_remove(request: Request, code: str) -> Response:
    _same_origin_only(request)
    await run_in_threadpool(languages.remove, code)
    return Response(status_code=204)


# ───────────── Ready-made presets (#39) ─────────────
# Workflows that ship with the app (data/presets.json); see presets_service.py.

@app.get("/api/presets")
async def presets_list(request: Request) -> JSONResponse:
    """``{presets: [{id, name, description, steps, needs_password, kind, available, missing}]}``
    in the request's language; ``missing`` lists engines that are not installed."""
    body = await run_in_threadpool(presets_service.describe, lang(request))
    return JSONResponse({"presets": body}, headers={"Cache-Control": "no-store"})


# ───────────── Bookmarks (#35) and attachments (#36) ─────────────

MULTI_FILE_PATHS.add("/api/attachments/save")  # several uploads in one request
NO_ATTACHMENT_CHOSEN = "En az bir ekli dosya seçin."


async def _pdf_any_size(up: Uploads, file: UploadFile | None, document_id: str = "",
                        limit: int | None = None):
    """A PDF from an upload or the document store, for tools that QPDF reads from a file (no
    ``limit``) or that need the whole file in memory (``limit``)."""
    if document_id:
        document = documents.get(document_id)
        if document is None:
            raise PdfToolError("Belge önizlemesi bulunamadı.")
        if limit is not None and document.blob.size > limit:
            raise _too_big(limit)()
        return document.blob.source
    if file is None:
        raise PdfToolError("En az bir PDF seçin.")
    return (await up.pdf(file, limit)).source


def _report_header(name: str, report: dict[str, object]) -> dict[str, str]:
    return {name: json.dumps(report, ensure_ascii=True, separators=(",", ":"))}


@app.post("/api/bookmarks/list")
async def bookmarks_list(
    file: UploadFile | None = File(None), document_id: str = Form("")
) -> Response:
    """The bookmark tree of a PDF (an upload or a registered ``document_id``): nested nodes with
    title, 1-based ``page``, view, open state, style and ``external`` (URI) actions."""
    async with uploads() as up:
        source = await _pdf_any_size(up, file, document_id)
        result = await run_in_threadpool(bookmarks_service.read_bookmarks, source)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/bookmarks/save")
async def bookmarks_save(
    request: Request,
    file: UploadFile = File(...),
    tree: str = Form("[]"),
    show_on_open: bool = Form(False),
    allow_breaking_signatures: bool = Form(False),
) -> Response:
    """Replace the bookmarks with ``tree`` (JSON, the shape ``/api/bookmarks/list`` returns); an
    empty list removes them. ``show_on_open`` sets ``/PageMode /UseOutlines``. A file with digital
    signatures needs ``allow_breaking_signatures``."""
    parsed = _json_value(tree, bookmarks_service.INVALID_TREE)
    async with uploads() as up:
        blob = await up.pdf(file)
        result, report = await run_in_threadpool(
            lambda: bookmarks_service.save_bookmarks(
                blob.source, parsed, show_on_open=show_on_open,
                allow_breaking_signatures=allow_breaking_signatures, spool=True,
            )
        )
    tag = "yer-imli" if report["bookmarks"] else "yer-imsiz"
    return download(
        result, PDF_TYPE, output_name(file.filename, tag, "pdf", lang(request)),
        _report_header("X-Papirus-Bookmarks", report),
    )


@app.post("/api/bookmarks/detect")
async def bookmarks_detect_endpoint(
    request: Request,
    file: UploadFile | None = File(None),
    document_id: str = Form(""),
    mode: str = Form("headings"),
    pages: str = Form("all"),
    max_levels: int = Form(3),
    every: int = Form(1),
) -> Response:
    """Proposed bookmarks, nothing is written: ``mode`` ``headings`` (by font size / bold, 1 to 6
    levels) or ``pages`` (one per page, or per ``every`` pages)."""
    if mode not in {"headings", "pages"}:
        raise PdfToolError(bookmarks_service.INVALID_TREE)
    code = lang(request)
    async with uploads() as up:
        source = await _pdf_any_size(up, file, document_id, MEMORY_BOUND_LIMIT)
        if mode == "headings":
            result = await run_in_threadpool(
                bookmarks_detect.propose_tree, source, pages or "all", max_levels
            )
        else:
            total = await run_in_threadpool(page_count, source)
            label = "Page {n}" if code != "tr" else "Sayfa {n}"
            tree = bookmarks_service.page_bookmarks(total, every, label)
            result = {"bookmarks": tree, "count": len(tree), "pages_scanned": total}
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/attachments/list")
async def attachments_list(
    file: UploadFile | None = File(None), document_id: str = Form("")
) -> Response:
    """The files embedded in a PDF (name tree and FileAttachment annotations): name, safe name,
    description, size, MIME type, dates, ``/AFRelationship``, checksum and a ``dangerous`` flag."""
    async with uploads() as up:
        source = await _pdf_any_size(up, file, document_id)
        result = await run_in_threadpool(attachments_service.list_attachments, source)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


async def _attachment_upload(up: Uploads, file: UploadFile) -> tuple[str, bytes]:
    name = file.filename or "attachment"

    def too_big() -> PdfToolError:
        safe = attachments_service.safe_filename(name)
        return PdfToolError(attachments_service.too_big_file(safe))

    blob = await up._store(file, attachments_service.MAX_FILE_BYTES, too_big)
    data = blob.read()
    up.release(blob)
    return name, data


@app.post("/api/attachments/save")
async def attachments_save(
    request: Request,
    file: UploadFile = File(...),
    files: list[UploadFile] | None = File(None),
    metadata: str = Form("[]"),
    delete: str = Form("[]"),
    renames: str = Form("{}"),
    allow_breaking_signatures: bool = Form(False),
) -> Response:
    """Add ``files`` (at most 50, each up to 100 MB; ``metadata`` is a JSON list in the same
    order: ``description``, ``relationship`` Source / Data / Alternative / Supplement /
    Unspecified which also lists the file in ``/AF``, optional ``name``), delete the attachments
    in ``delete`` (JSON list of ids from ``/api/attachments/list``) and rename ``renames`` (JSON
    ``{id: new name}``). A file with digital signatures needs ``allow_breaking_signatures``.
    The outcome is in ``X-Papirus-Attachments``."""
    uploaded = files or []
    if len(uploaded) > attachments_service.MAX_FILES:
        raise PdfToolError(attachments_service.TOO_MANY_FILES)
    meta = _json_value(metadata, attachments_service.INVALID_DATA) or []
    drop = _json_value(delete, attachments_service.INVALID_DATA) or []
    rename = _json_value(renames, attachments_service.INVALID_DATA) or {}
    if not isinstance(drop, list) or not isinstance(rename, dict):
        raise PdfToolError(attachments_service.INVALID_DATA)
    async with uploads() as up:
        blob = await up.pdf(file)
        added, total = [], 0
        for item in uploaded:
            name, data = await _attachment_upload(up, item)
            total += len(data)
            if total > attachments_service.MAX_TOTAL_BYTES:
                raise PdfToolError(attachments_service.TOO_BIG_TOTAL)
            added.append((name, data))
        result, report = await run_in_threadpool(
            lambda: attachments_service.save_attachments(
                blob.source, added, meta, drop, rename,
                allow_breaking_signatures=allow_breaking_signatures, spool=True,
            )
        )
    tag = "ekli" if report["added"] else "duzenlenmis"
    return download(
        result, PDF_TYPE, output_name(file.filename, tag, "pdf", lang(request)),
        _report_header("X-Papirus-Attachments", report),
    )


@app.post("/api/attachments/extract")
async def attachments_extract(
    request: Request,
    file: UploadFile | None = File(None),
    document_id: str = Form(""),
    names: str = Form("[]"),
    all: bool = Form(False),  # noqa: A002 - form field name
) -> Response:
    """One attachment (``names``: one id) as a download, or several / ``all`` as a ZIP. The file
    names are sanitised (no folders, no reserved Windows names) and the content is only ever sent
    as ``application/octet-stream``: nothing is opened or run."""
    chosen = _json_value(names, attachments_service.INVALID_DATA) or []
    if not isinstance(chosen, list):
        raise PdfToolError(attachments_service.INVALID_DATA)
    if not all and not chosen:
        raise PdfToolError(NO_ATTACHMENT_CHOSEN)
    async with uploads() as up:
        source = await _pdf_any_size(up, file, document_id)
        data, name, kind = await run_in_threadpool(
            lambda: attachments_service.extract_attachments(
                source, None if all else chosen, spool=True
            )
        )
    if kind == "zip":
        return download(
            data, ZIP_TYPE,
            output_name(file.filename if file else "", "ekler", "zip", lang(request)),
        )
    return download(data, "application/octet-stream", name)


# ───────────── Edit PDF content (#33) ─────────────
# Text lines, images and vector paths of a page, and the edits on them; see edit_service.py.

MULTI_FILE_PATHS.add("/api/edit/apply")  # the PDF plus the images that are added to it


@app.post("/api/edit/objects")
async def edit_objects_list(
    file: UploadFile | None = File(None), document_id: str = Form(""), page: int = Form(1)
) -> Response:
    """The editable objects of one page in displayed points: text lines (text, box, baseline, font,
    size, colour, and whether the font can encode new text: ``encoding`` full / subset (+
    ``charset``) / none), images and path groups (box only, for deletion). Annotations are not
    listed; they belong to Annotate."""
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        result = await run_in_threadpool(list_edit_objects, source, page)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/edit/apply")
async def edit_apply(
    request: Request,
    file: UploadFile | None = File(None),
    document_id: str = Form(""),
    items: str = Form("[]"),
    images: list[UploadFile] | None = File(None),
    allow_breaking_signatures: bool = Form(False),
) -> Response:
    """Add text / images / shapes, delete or replace existing text, delete images and paths.
    ``items`` is a JSON list (see ``edit_service``); ``images`` are the PNG / JPEG uploads that
    ``add_image`` items refer to by index. The result is verified (deleted text must be gone)
    and the outcome, per item, is in ``X-Papirus-Edit``."""
    code = lang(request)
    uploaded = images or []
    if len(uploaded) > 50:
        raise PdfToolError("En fazla 50 görsel eklenebilir.")
    async with uploads() as up:
        source = await _pdf_source(up, file, document_id)
        pictures: list[bytes] = []
        for picture in uploaded:
            def too_big() -> PdfToolError:
                return PdfToolError("Eklenen görsel boyut sınırını aşıyor.")

            blob = await up._store(picture, MAX_IMAGE_BYTES, too_big)
            pictures.append(blob.read())
            up.release(blob)
        result, report = await run_in_threadpool(
            lambda: apply_edits(
                source, items, pictures,
                allow_breaking_signatures=allow_breaking_signatures, spool=True,
            )
        )
    name = file.filename if file is not None else (
        documents.get(document_id).name if documents.get(document_id) is not None else None
    )
    return download(
        result, PDF_TYPE, output_name(name, "duzenlendi", "pdf", code),
        _report_header("X-Papirus-Edit", report),
    )
