"""Make scanned PDFs searchable with Tesseract OCR.

Each page is rendered with PDFium, Tesseract produces an invisible text layer
(``textonly_pdf``), and that layer is laid over the *original* page, so the
visual quality and file structure of the PDF are preserved.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter, Transformation

from .errors import PdfToolError
from .pdf_service import _reader, _write
from .preview import PDFIUM_LOCK
from .spool import workdir as spool_workdir

OCR_DPI = 300
PAGE_TIMEOUT = 180
LANGUAGE_NAMES = {
    "tur": "Türkçe", "eng": "English", "deu": "Deutsch", "fra": "Français",
    "spa": "Español", "ita": "Italiano", "por": "Português", "nld": "Nederlands",
    "rus": "Русский", "ara": "العربية", "aze": "Azərbaycan",
}


@dataclass(frozen=True)
class Tesseract:
    executable: str
    tessdata: str | None
    version: str
    languages: tuple[str, ...]


def _bundled_dir() -> Path | None:
    base = getattr(sys, "_MEIPASS", None)
    if base and (Path(base) / "tesseract").is_dir():
        return Path(base) / "tesseract"
    return None


def _candidates() -> list[tuple[str, str | None]]:
    found: list[tuple[str, str | None]] = []
    override = os.environ.get("PAVRELIO_TESSERACT")
    if override:
        found.append((override, None))
    bundled = _bundled_dir()
    if bundled:
        exe = bundled / ("tesseract.exe" if sys.platform == "win32" else "tesseract")
        found.append((str(exe), str(bundled / "tessdata")))
    on_path = shutil.which("tesseract")
    if on_path:
        found.append((on_path, None))
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        roots = (
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMFILES(X86)"),
            str(Path(local) / "Programs") if local else None,
        )
        for root in roots:
            if root:
                found.append((str(Path(root) / "Tesseract-OCR" / "tesseract.exe"), None))
    elif sys.platform == "darwin":
        found += [("/opt/homebrew/bin/tesseract", None), ("/usr/local/bin/tesseract", None)]
    else:
        found += [("/usr/bin/tesseract", None), ("/usr/local/bin/tesseract", None)]
    return found


def _run(args: list[str], tessdata: str | None, timeout: float = 30):
    env = dict(os.environ)
    env["OMP_THREAD_LIMIT"] = "1"  # we parallelise across pages instead
    # Embedded engine (Linux): load the shared libraries shipped next to it.
    lib_dir = Path(args[0]).parent / "lib"
    if sys.platform.startswith("linux") and _bundled_dir() and lib_dir.is_dir():
        env["LD_LIBRARY_PATH"] = os.pathsep.join(
            filter(None, [str(lib_dir), env.get("LD_LIBRARY_PATH")])
        )
    if tessdata:
        # Embedded engine: use its own language data.
        env["TESSDATA_PREFIX"] = tessdata
        args = [args[0], "--tessdata-dir", tessdata, *args[1:]]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.run(
        args, capture_output=True, timeout=timeout, env=env, creationflags=flags, check=False
    )


@lru_cache(maxsize=1)
def find_tesseract() -> Tesseract | None:
    for executable, tessdata in _candidates():
        if not Path(executable).is_file():
            continue
        try:
            version = _run([executable, "--version"], None)
            listed = _run([executable, "--list-langs"], tessdata)
        except (OSError, subprocess.SubprocessError):
            continue
        if version.returncode != 0:
            continue
        lines = (listed.stdout or b"").decode("utf-8", "replace").splitlines()
        languages = tuple(
            sorted(line.strip() for line in lines[1:] if line.strip() and line.strip() != "osd")
        )
        first_line = (version.stdout or version.stderr).decode("utf-8", "replace").splitlines()
        return Tesseract(
            executable, tessdata, first_line[0] if first_line else "tesseract", languages
        )
    return None


def ocr_status() -> dict[str, object]:
    engine = find_tesseract()
    if engine is None:
        return {"available": False, "languages": [], "version": None}
    return {
        "available": True,
        "version": engine.version,
        "languages": [
            {"code": code, "name": LANGUAGE_NAMES.get(code, code)} for code in engine.languages
        ],
    }


def _page_has_text(page) -> bool:
    try:
        return len((page.extract_text() or "").strip()) >= 20
    except Exception:  # unreadable content stream: treat as image-only
        return False


def _ocr_image(engine: Tesseract, image_path: Path, languages: str) -> bytes:
    output_base = image_path.with_suffix("")
    result = _run(
        [
            engine.executable, str(image_path), str(output_base),
            "-l", languages, "--dpi", str(OCR_DPI),
            "-c", "textonly_pdf=1", "pdf",
        ],
        engine.tessdata,
        timeout=PAGE_TIMEOUT,
    )
    pdf_path = output_base.with_suffix(".pdf")
    if result.returncode != 0 or not pdf_path.is_file():
        message = (result.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise PdfToolError(
            "Metin tanıma başarısız oldu: " + (message[-1] if message else "bilinmeyen hata")
        )
    return pdf_path.read_bytes()


def ocr_pdf(
    document: bytes, languages: list[str] | None = None, skip_text_pages: bool = True
) -> tuple[bytes, int, int]:
    """Return (searchable PDF, pages recognised, pages skipped)."""
    import pypdfium2 as pdfium

    engine = find_tesseract()
    if engine is None:
        raise PdfToolError("Metin tanıma için Tesseract OCR bulunamadı.")
    wanted = [code for code in (languages or ["tur", "eng"]) if code in engine.languages]
    if not wanted:
        wanted = ["eng"] if "eng" in engine.languages else list(engine.languages[:1])
    if not wanted:
        raise PdfToolError("Tesseract için yüklü dil paketi bulunamadı.")
    language_arg = "+".join(wanted[:4])

    reader = _reader(document)
    writer = PdfWriter(clone_from=reader)
    targets = [
        index for index, page in enumerate(reader.pages)
        if not (skip_text_pages and _page_has_text(page))
    ]
    if not targets:
        return document, 0, len(reader.pages)

    with spool_workdir() as workdir:  # page images live in the private temp folder
        images: dict[int, Path] = {}
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(document)
            try:
                for index in targets:
                    page = pdf[index]
                    try:
                        bitmap = page.render(scale=OCR_DPI / 72, grayscale=True)
                        try:
                            image = bitmap.to_pil()
                        finally:
                            bitmap.close()
                    finally:
                        page.close()
                    path = Path(workdir) / f"page-{index:05d}.png"
                    image.save(path, format="PNG", dpi=(OCR_DPI, OCR_DPI))
                    images[index] = path
            finally:
                pdf.close()

        workers = max(1, min(len(targets), (os.cpu_count() or 2) - 1, 6))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            layers = dict(
                zip(
                    targets,
                    pool.map(lambda index: _ocr_image(engine, images[index], language_arg),
                             targets),
                    strict=True,
                )
            )

    for index, layer_pdf in layers.items():
        page = writer.pages[index]
        page.transfer_rotation_to_content()  # rendered image is in visual orientation
        box = page.cropbox
        text_page = PdfReader(BytesIO(layer_pdf)).pages[0]
        scale_x = float(box.width) / float(text_page.mediabox.width)
        scale_y = float(box.height) / float(text_page.mediabox.height)
        page.merge_transformed_page(
            text_page,
            Transformation().scale(scale_x, scale_y).translate(float(box.left), float(box.bottom)),
        )
    return _write(writer), len(targets), len(reader.pages) - len(targets)
