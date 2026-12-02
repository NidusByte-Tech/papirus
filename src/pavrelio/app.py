from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import __version__, batch_service, office, spool, workers
from .compress_service import CompressOptions, compress_pdf_report, parse_dpi
from .conversion_service import pdf_to_docx, pdf_to_xlsx
from .crop_service import crop_pdf, detect_page_margins, page_geometry
from .errors import PdfToolError
from .extract_service import extract_content
from .i18n import language, suffix, translate
from .ocr import find_tesseract, ocr_pdf, ocr_status
from .pdf_service import compose_pdfs, merge_pdfs, page_count, split_pdf
from .preview import PDFIUM_LOCK, render_thumbnail
from .redact_search import parse_spec
from .redact_service import find_matches, redact_pdf
from .repair_service import repair_pdf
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
from .updates import check_for_update

MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # per uploaded file; large ones are spooled to disk
MEMORY_BOUND_LIMIT = 256 * 1024 * 1024  # tools that still work on the whole file in RAM
MAX_REQUEST_FILES_FACTOR = 4  # total body of a multi-file request, in multiples of the limit
MAX_IMAGES = 100
STATIC_DIR = Path(__file__).parent / "static"

PDF_TYPE = "application/pdf"
ZIP_TYPE = "application/zip"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TEXT_TYPE = "text/plain; charset=utf-8"
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "zip": ZIP_TYPE}

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    workers.shutdown()  # stop the shared process pool (it is created lazily on first use)
    _release_everything()  # temp files are also removed at exit (atexit), e.g. in desktop mode


app = FastAPI(
    lifespan=lifespan,
    title="Pavrelio",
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


@app.exception_handler(PdfToolError)
async def pdf_error_handler(request: Request, exc: PdfToolError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": translate(str(exc), lang(request))})


def not_found(request: Request, message: str) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": translate(message, lang(request))})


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


MULTI_FILE_PATHS = {"/api/merge", "/api/organize", "/api/images-to-pdf", "/api/convert/office"}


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
    fallback = "document" if language_code == "en" else "belge"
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
            if candidate.is_file():  # Pavrelio's own license, shown in full under About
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
    }


@app.get("/api/update-check")
async def update_check(force: bool = False) -> dict[str, object]:
    return await run_in_threadpool(check_for_update, force)


@app.get("/api/ocr/status")
async def get_ocr_status(refresh: bool = False) -> dict[str, object]:
    if refresh:  # the user may have installed Tesseract while the app was open
        find_tesseract.cache_clear()
    return await run_in_threadpool(ocr_status)


@app.get("/api/office/status")
async def get_office_status(refresh: bool = False) -> dict[str, object]:
    return await run_in_threadpool(office.office_status, refresh)


@app.get("/api/settings/office")
async def get_office_settings() -> dict[str, object]:
    status = await run_in_threadpool(office.office_status)
    return {**status, "configured_path": office.configured_path()}


@app.post("/api/settings/office")
async def set_office_settings(path: str = Form("")) -> dict[str, object]:
    """Save the user's soffice path (empty = clear, auto-detect). Nothing is saved unless the
    file is a working LibreOffice."""
    status = await run_in_threadpool(office.set_office_path, path)
    return {**status, "configured_path": office.configured_path()}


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
    reported in ``X-Pavrelio-Compress`` (ASCII JSON)."""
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
            "X-Pavrelio-Compress": json.dumps(report, ensure_ascii=True, separators=(",", ":")),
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
    outcome is in ``X-Pavrelio-Crop`` (ASCII JSON: pages, cropped, skipped)."""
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
        {"X-Pavrelio-Crop": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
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
        page_word="Page" if lang(request) == "en" else "Sayfa",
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
    """Rebuild a damaged PDF. What QPDF had to fix is reported in ``X-Pavrelio-Repair``
    (ASCII-only JSON: pages, recovered, warning_count, warnings)."""
    async with uploads() as up:
        blob = await up.pdf(file)
        result, report = await run_in_threadpool(lambda: repair_pdf(blob.source, spool=True))
    return download(
        result,
        PDF_TYPE,
        output_name(file.filename, "onarildi", "pdf", lang(request)),
        {"X-Pavrelio-Repair": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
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
    outcome is in ``X-Pavrelio-Redact`` (ASCII JSON)."""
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
        {"X-Pavrelio-Redact": json.dumps(report, ensure_ascii=True, separators=(",", ":"))},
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
) -> Response:
    async with uploads() as up:
        blob = await up.pdf(file)
        result, extension = await run_in_threadpool(
            lambda: pdf_to_images(blob.source, format, dpi, pages, spool=True)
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
            stem = "documents" if code == "en" else "belgeler"
            return download(merged, PDF_TYPE, output_name(stem, "birlesik", "pdf", code))
        archive = await run_in_threadpool(
            office.zip_pdfs, list(zip(office.unique_names(names), parts, strict=True))
        )
        stem = "documents" if code == "en" else "belgeler"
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
