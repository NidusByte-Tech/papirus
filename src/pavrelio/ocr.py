"""Make scanned PDFs searchable with Tesseract OCR.

Each page is rendered with PDFium, Tesseract produces an invisible text layer
(``textonly_pdf``), and that layer is laid over the *original* page, so the
visual quality and file structure of the PDF are preserved.
"""

from __future__ import annotations

import dataclasses
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter, Transformation

from . import ocr_languages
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
    data_dir: str | None = None  # the folder Tesseract reads its language files from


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
        shown = re.search(r'"(.+)"', lines[0]) if lines else None
        base = tessdata or (shown.group(1) if shown else None)
        return Tesseract(
            executable, tessdata, first_line[0] if first_line else "tesseract", languages,
            base,
        )
    return None


def user_languages(engine: Tesseract) -> tuple[str, ...]:
    """Languages the user installed in Settings that the engine's own folder does not have."""
    return tuple(sorted(ocr_languages.installed_codes() - set(engine.languages) - {"osd"}))


def available_languages(engine: Tesseract) -> tuple[str, ...]:
    """Bundled / system languages plus the user-installed ones."""
    return tuple(sorted(set(engine.languages) | set(user_languages(engine))))


def ocr_status(lang: str = "tr") -> dict[str, object]:
    engine = find_tesseract()
    if engine is None:
        return {"available": False, "languages": [], "version": None}
    own = set(engine.languages)
    entries = []
    for code in available_languages(engine):
        entry = ocr_languages.CATALOG.get(code)
        fallback = (entry.en if lang == "en" else entry.tr) if entry else code
        entries.append({
            "code": code, "name": LANGUAGE_NAMES.get(code, fallback),
            "source": "bundled" if code in own else "user",
        })
    return {"available": True, "version": engine.version, "languages": entries}


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _merged_engine(engine: Tesseract, wanted: list[str], folder: Path) -> Tesseract:
    """Tesseract reads language data from one folder only. When a user-installed language is
    needed, build a private folder for this run: the engine's small support files (``pdf.ttf``,
    ``configs``, ``tessconfigs``), plus hard links (copies when linking is impossible, e.g. across
    drives) of just the language files that are needed, taken from the engine's own folder or
    from the user's folder. The engine's folder is never modified and nothing is installed into
    it, which works the same for a frozen app (read-only bundle) and a system Tesseract."""
    if not any(code not in engine.languages for code in wanted):
        return engine
    base = Path(engine.data_dir) if engine.data_dir else None
    if base is None or not base.is_dir():
        raise PdfToolError("Tesseract için yüklü dil paketi bulunamadı.")
    merged = folder / "tessdata"
    merged.mkdir()
    for name in ("configs", "tessconfigs"):
        if (base / name).is_dir():
            shutil.copytree(base / name, merged / name)
    if (base / "pdf.ttf").is_file():
        _link_or_copy(base / "pdf.ttf", merged / "pdf.ttf")
    for code in wanted:
        own = base / f"{code}.traineddata"
        source = own if code in engine.languages and own.is_file() else (
            ocr_languages.user_file(code)
        )
        _link_or_copy(source, merged / f"{code}.traineddata")
    return dataclasses.replace(engine, tessdata=str(merged))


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
    available = available_languages(engine)
    wanted = [code for code in (languages or ["tur", "eng"]) if code in available]
    if not wanted:
        wanted = ["eng"] if "eng" in available else list(available[:1])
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
        engine = _merged_engine(engine, wanted[:4], Path(workdir))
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


# ───────────── Page orientation (used by the scan clean-up tool) ─────────────



def detect_orientation(
    image_path: str | Path, engine: Tesseract | None = None, timeout: float = 90
) -> tuple[int, float] | None:
    """Tesseract orientation detection (``--psm 0``) of one page image.

    Returns ``(degrees, confidence)``: the clockwise rotation (0/90/180/270) that makes the
    page upright, and Tesseract's orientation confidence. ``None`` when Tesseract or its
    ``osd`` data is missing, or when the page has too little text to decide.
    """
    import re

    engine = engine or find_tesseract()
    if engine is None:
        return None
    try:
        result = _run(
            [engine.executable, str(image_path), "stdout", "--psm", "0"],
            engine.tessdata, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    text = (result.stdout or b"").decode("utf-8", "replace")
    rotate = re.search(r"^Rotate:\s*(\d+)", text, re.M)
    confidence = re.search(r"^Orientation confidence:\s*([\d.]+)", text, re.M)
    if not rotate or not confidence:
        return None
    return int(rotate.group(1)) % 360, float(confidence.group(1))
