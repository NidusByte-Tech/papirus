"""PDF -> PDF/A through an already installed Ghostscript.

Ghostscript is AGPL-licensed, so Pavrelio never bundles or downloads it: it is used only when
the user has it installed (or points Pavrelio at it in Settings). It is started as a separate
program, one run at a time, always with ``-dSAFER``, with a fixed argument list (no shell), in a
private per-run folder, and its whole process tree is killed when the time runs out. Nothing is
uploaded anywhere. The run mirrors :mod:`pavrelio.office`.

Finding it (first usable wins; a candidate must answer ``--version`` with 9.55 or newer):
settings (``ghostscript_path``) -> ``PAVRELIO_GHOSTSCRIPT`` -> platform defaults.

After the conversion a basic self-check with pikepdf confirms what Ghostscript promised (PDF/A
identification in the XMP metadata, an sRGB output intent, no encryption, no JavaScript). That is
**not** a full PDF/A validation; a validator such as veraPDF is needed for that.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from . import engine, office, settings, spool
from .errors import PdfToolError
from .spool import Blob

log = logging.getLogger("pavrelio.ghostscript")

SETTING_KEY = "ghostscript_path"
MIN_VERSION = (9, 55)  # older releases have known PDF/A and sandbox (-dSAFER) problems
MIN_VERSION_TEXT = "9.55"

PROBE_TIMEOUT = 20.0
BASE_TIMEOUT = 180.0  # seconds per file ...
PER_MB_TIMEOUT = 3.0  # ... plus this much per MB of input ...
MAX_TIMEOUT = 1800.0  # ... but never more than this

ICC_PROFILE = Path(__file__).parent / "data" / "sRGB2014.icc"
if getattr(sys, "frozen", False):  # PyInstaller one-folder layout
    ICC_PROFILE = Path(getattr(sys, "_MEIPASS", ".")) / "pavrelio" / "data" / "sRGB2014.icc"

# level id -> (-dPDFA value, conformance letter, label)
LEVELS = {"1b": (1, "B", "PDF/A-1b"), "2b": (2, "B", "PDF/A-2b"), "3b": (3, "B", "PDF/A-3b")}
DEFAULT_LEVEL = "2b"

# File names a user may point Pavrelio at (lower case). The GUI twin gswin64.exe is not allowed:
# it prints nothing to a pipe and may open windows.
ALLOWED_NAMES = {"gs", "gs.exe", "gswin64c.exe", "gswin32c.exe", "gsc.exe", "gs.bin"}
VERSION_RE = re.compile(r"^\s*(\d+)\.(\d+)(?:\.(\d+))?\s*$")

MISSING_MESSAGE = (
    "PDF/A'ya dönüştürmek için Ghostscript gerekir ve bu bilgisayarda bulunamadı."
)
BAD_PATH_MESSAGE = "Bu dosya Ghostscript programı (gs) gibi görünmüyor."
NOT_RUNNABLE_MESSAGE = "Bu dosya çalıştırılamadı veya Ghostscript sürümü doğrulanamadı."
INVALID_LEVEL = "Geçersiz PDF/A düzeyi seçildi."
FAILED_MESSAGE = "PDF/A dönüşümü başarısız oldu."
TIMEOUT_MESSAGE = "PDF/A dönüşümü süre aşımına uğradı; işlem durduruldu."
SELF_CHECK_MESSAGE = "PDF/A çıktısı doğrulanamadı; bu yüzden dosya verilmedi."


def too_old_message(version: str) -> str:
    return f"Ghostscript {version} çok eski; PDF/A için en az {MIN_VERSION_TEXT} gerekir."


@dataclass(frozen=True)
class Ghostscript:
    path: str
    version: str
    source: str  # "settings" | "env" | "auto"


# ───────────── Detection ─────────────

def parse_version(text: str) -> tuple[int, ...] | None:
    match = VERSION_RE.match(text or "")
    if not match:
        return None
    return tuple(int(part) for part in match.groups() if part is not None)


def _version_key(path: str) -> tuple[int, ...]:
    """Sort key from a folder such as ``gs10.04.0`` (unknown -> lowest)."""
    # Split on both separators: Windows paths are also sorted (and tested) on macOS/Linux,
    # where Path() would not split "C:\Program Files\gs\gs10.04.0\bin\gswin64c.exe".
    for part in reversed(re.split(r"[\\/]", path)):
        found = re.fullmatch(r"gs(\d+(?:\.\d+)*)", part, re.I)
        if found:
            return tuple(int(x) for x in found.group(1).split("."))
    return (0,)


def _windows_candidates() -> list[str]:
    found: list[str] = []
    for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        root = os.environ.get(variable)
        if not root:
            continue
        for name in ("gswin64c.exe", "gswin32c.exe"):
            try:
                found += [str(p) for p in Path(root).glob(f"gs/gs*/bin/{name}")]
            except OSError:
                continue
    try:  # read-only look at the registered installations
        import winreg

        for vendor in ("GPL Ghostscript", "Artifex Ghostscript"):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    root_key = winreg.OpenKey(
                        winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{vendor}", 0,
                        winreg.KEY_READ | view,
                    )
                except OSError:
                    continue
                with root_key:
                    index = 0
                    while True:
                        try:
                            version_name = winreg.EnumKey(root_key, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            with winreg.OpenKey(root_key, version_name) as sub:
                                value, _kind = winreg.QueryValueEx(sub, "")
                        except OSError:
                            continue
                        if not isinstance(value, str) or not value.strip():
                            continue
                        place = Path(value.strip().strip('"'))
                        folder = place.parent if place.suffix.lower() == ".dll" else place
                        for base in (folder, folder / "bin"):
                            for name in ("gswin64c.exe", "gswin32c.exe"):
                                found.append(str(base / name))
    except Exception:  # noqa: BLE001 - never let a registry quirk break detection
        pass
    found.sort(key=_version_key, reverse=True)  # highest version first
    return found


def _auto_candidates() -> list[str]:
    if sys.platform == "win32":
        return _windows_candidates()
    if sys.platform == "darwin":
        found = ["/opt/homebrew/bin/gs", "/usr/local/bin/gs", "/opt/local/bin/gs"]
        on_path = shutil.which("gs")
        return ([on_path] if on_path else []) + found
    on_path = shutil.which("gs")
    return ([on_path] if on_path else []) + ["/usr/bin/gs", "/usr/local/bin/gs", "/snap/bin/gs"]


def _candidates() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    try:
        configured = settings.get(SETTING_KEY)
    except OSError:
        configured = None
    if configured:
        found.append((configured, "settings"))
    override = os.environ.get("PAVRELIO_GHOSTSCRIPT", "").strip()
    if override:
        found.append((override, "env"))
    found += [(path, "auto") for path in _auto_candidates()]
    seen: set[str] = set()
    unique = []
    for path, source in found:
        key = os.path.normcase(path)
        if key not in seen:
            seen.add(key)
            unique.append((path, source))
    return unique


def _gs_env() -> dict[str, str]:
    """The environment for Ghostscript: no inherited option or library overrides."""
    env = office._clean_env()
    for key in ("GS_OPTIONS", "GS_DEVICE", "GS_LIB", "GS_FONTPATH", "GS_ADDPATH"):
        env.pop(key, None)
    return env


def _probe(path: str) -> str | None:
    """Run ``--version``: the version text (e.g. ``10.04.0``) or ``None``."""
    program = Path(path)
    if not program.is_file():
        return None
    try:
        with spool.workdir() as scratch:
            result = office._run([str(program), "--version"], PROBE_TIMEOUT, scratch, _gs_env())
    except OSError:
        return None
    if result.timed_out or result.returncode != 0:
        return None
    text = result.output.strip()
    return text if parse_version(text) is not None else None


def _too_old(version: str) -> bool:
    parsed = parse_version(version)
    return parsed is None or parsed[:2] < MIN_VERSION


_UNSET = object()
_found: object = _UNSET
_old_version: str | None = None  # the newest too-old Ghostscript seen (for a clear message)
_found_lock = threading.Lock()


def find_ghostscript(refresh: bool = False) -> Ghostscript | None:
    """The Ghostscript to use, cached until ``refresh`` (or a settings change)."""
    global _found, _old_version
    with _found_lock:
        if refresh or _found is _UNSET:
            _found, _old_version = None, None
            for path, source in _candidates():
                version = _probe(path)
                if version is None:
                    continue
                if _too_old(version):
                    previous = parse_version(_old_version or "") or ()
                    if (parse_version(version) or ()) > previous:
                        _old_version = version
                    continue
                _found = Ghostscript(path, version, source)
                break
        return _found  # type: ignore[return-value]


def too_old_version() -> str | None:
    """The version of an installed but too old Ghostscript (when nothing usable was found)."""
    find_ghostscript()
    return _old_version


def missing_error() -> PdfToolError:
    old = too_old_version()
    return PdfToolError(too_old_message(old) if old else MISSING_MESSAGE)


def ghostscript_status(refresh: bool = False) -> dict[str, object]:
    found = find_ghostscript(refresh)
    old = None if found else too_old_version()
    if found is None:
        return {
            "available": False, "version": None, "path": None, "source": None,
            "too_old": old, "min_version": MIN_VERSION_TEXT,
        }
    return {
        "available": True, "version": found.version, "path": found.path,
        "source": found.source, "too_old": None, "min_version": MIN_VERSION_TEXT,
    }


def configured_path() -> str | None:
    try:
        return settings.get(SETTING_KEY)
    except OSError:
        return None


def set_ghostscript_path(value: str) -> dict[str, object]:
    """Validate and save the user's Ghostscript path (empty clears it -> auto-detect); returns
    the new status. Nothing is saved when validation fails."""
    text = value.strip().strip('"').strip()
    if len(text) > settings.MAX_VALUE_LENGTH or "\x00" in text:
        raise PdfToolError(office.NOT_FOUND_MESSAGE)
    if text:
        path = Path(text)
        if not path.is_absolute() or not path.is_file():
            raise PdfToolError(office.NOT_FOUND_MESSAGE)
        if path.name.lower() not in ALLOWED_NAMES:
            raise PdfToolError(BAD_PATH_MESSAGE)
        version = _probe(str(path))
        if version is None:
            raise PdfToolError(NOT_RUNNABLE_MESSAGE)
        if _too_old(version):
            raise PdfToolError(too_old_message(version))
        text = str(path)
    try:
        settings.set_value(SETTING_KEY, text or None)
    except OSError as exc:
        raise PdfToolError(office.NOT_SAVED_MESSAGE) from exc
    return ghostscript_status(refresh=True)


# ───────────── PDFA_def.ps ─────────────

def ps_string(text: str) -> str:
    """A pure-ASCII PostScript string literal for ``text``: the path is forward-slashed (which
    Ghostscript accepts on Windows too), parentheses and backslashes are escaped, and every byte
    of the UTF-8 encoding outside printable ASCII becomes an octal escape. Ghostscript opens
    files by those UTF-8 bytes, so a folder such as "Çalışma" stays exactly that."""
    out = []
    for byte in text.replace("\\", "/").encode("utf-8"):
        if byte in b"()\\":
            out.append("\\" + chr(byte))
        elif byte < 0x20 or byte >= 0x7F:
            out.append(f"\\{byte:03o}")
        else:
            out.append(chr(byte))
    return "(" + "".join(out) + ")"


def pdfa_definition(icc_path: str) -> str:
    """The prologue that gives the output an sRGB OutputIntent (the standard PDFA_def.ps)."""
    return (
        "%!PS\n"
        "% Generated by Pavrelio: sRGB output intent for PDF/A.\n"
        f"/ICCProfile {ps_string(icc_path)} def\n"
        "[/_objdef {icc_PDFA} /type /stream /OBJ pdfmark\n"
        "[{icc_PDFA} <</N 3>> /PUT pdfmark\n"
        "[{icc_PDFA} ICCProfile (r) file /PUT pdfmark\n"
        "[/_objdef {OutputIntent_PDFA} /type /dict /OBJ pdfmark\n"
        "[{OutputIntent_PDFA} <<\n"
        "  /Type /OutputIntent\n"
        "  /S /GTS_PDFA1\n"
        "  /DestOutputProfile {icc_PDFA}\n"
        "  /OutputConditionIdentifier (sRGB)\n"
        "  /Info (sRGB IEC61966-2.1)\n"
        "  /RegistryName (http://www.color.org)\n"
        ">> /PUT pdfmark\n"
        "[{Catalog} <</OutputIntents [ {OutputIntent_PDFA} ]>> /PUT pdfmark\n"
    )


def build_argv(
    program: str, level: str, definition: Path, icc: Path, source: Path, output: Path
) -> list[str]:
    """The fixed argument list (always ``-dSAFER``; every path is an explicit argument)."""
    part = LEVELS[level][0]
    return [
        program, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dNOOUTERSAVE", "-dQUIET",
        "-sDEVICE=pdfwrite", f"-dPDFA={part}", "-dPDFACompatibilityPolicy=1",
        "-sColorConversionStrategy=RGB", "-sProcessColorModel=DeviceRGB",
        f"--permit-file-read={icc}",
        f"-sOutputFile={output}", str(definition), str(source),
    ]


# ───────────── Self-check ─────────────

def _xmp_text(pdf: pikepdf.Pdf) -> str:
    try:
        stream = pdf.Root.get("/Metadata")
        return bytes(stream.read_bytes()).decode("utf-8", "replace") if stream is not None else ""
    except (pikepdf.PdfError, AttributeError, ValueError, RuntimeError):
        return ""


def _scan_objects(pdf: pikepdf.Pdf) -> tuple[int, int]:
    """Walk everything reachable from the trailer (direct objects included) and count
    JavaScript actions and font descriptors without an embedded font file."""
    javascript = unembedded = 0
    seen: set[tuple[int, int]] = set()
    stack: list[object] = [pdf.trailer]
    while stack:
        obj = stack.pop()
        if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
            if obj.is_indirect:
                if obj.objgen in seen:
                    continue
                seen.add(obj.objgen)
            if obj.get("/S") == "/JavaScript" or "/JS" in obj:
                javascript += 1
            elif obj.get("/Type") == "/FontDescriptor" and not any(
                key in obj for key in ("/FontFile", "/FontFile2", "/FontFile3")
            ):
                unembedded += 1
            stack.extend(value for _key, value in obj.items())
        elif isinstance(obj, pikepdf.Array):
            if obj.is_indirect:
                if obj.objgen in seen:
                    continue
                seen.add(obj.objgen)
            stack.extend(obj)
    return javascript, unembedded


def self_check(path: Path, level: str) -> dict[str, object]:
    """What can be confirmed cheaply with pikepdf. Raises :class:`PdfToolError` on a failure."""
    part, conformance, label = LEVELS[level]
    try:
        pdf = engine.open_pdf(path)
    except PdfToolError as exc:
        raise PdfToolError(SELF_CHECK_MESSAGE) from exc
    with pdf:
        xmp = _xmp_text(pdf)
        # Both XMP forms: attribute (pdfaid:part="2", or with single quotes as Ghostscript
        # writes it) and element (<pdfaid:part ...>2</...>).
        found_part = re.search(r"""pdfaid:part(?:\s*=\s*["']|[^>]*>)\s*(\d)""", xmp)
        found_conf = re.search(r"""pdfaid:conformance(?:\s*=\s*["']|[^>]*>)\s*([A-Za-z])""", xmp)
        intents = pdf.Root.get("/OutputIntents")
        has_intent = False
        if intents is not None:
            try:
                has_intent = any("/DestOutputProfile" in item for item in intents)
            except (pikepdf.PdfError, TypeError):
                has_intent = False
        try:
            javascript, unembedded = _scan_objects(pdf)
        except (pikepdf.PdfError, RuntimeError):
            raise PdfToolError(SELF_CHECK_MESSAGE) from None
        names = pdf.Root.get("/Names")
        if names is not None and "/JavaScript" in names:
            javascript += 1
        report = {
            "level": level, "label": label,
            "part": int(found_part.group(1)) if found_part else None,
            "conformance": found_conf.group(1).upper() if found_conf else None,
            "output_intent": has_intent, "encrypted": bool(pdf.is_encrypted),
            "javascript": javascript, "unembedded_fonts": unembedded,
            "pages": len(pdf.pages),
        }
    ok = (
        report["part"] == part and report["conformance"] == conformance
        and has_intent and not report["encrypted"] and not javascript
    )
    if not ok:
        log.warning("PDF/A self-check failed: %s", report)
        raise PdfToolError(SELF_CHECK_MESSAGE)
    return report


# ───────────── Conversion ─────────────

_convert_lock = threading.Lock()  # one Ghostscript at a time


def timeout_for(size: int) -> float:
    return min(MAX_TIMEOUT, BASE_TIMEOUT + PER_MB_TIMEOUT * size / (1024 * 1024))


def check_level(level: str | None) -> str:
    value = (level or DEFAULT_LEVEL).strip().lower()
    if value not in LEVELS:
        raise PdfToolError(INVALID_LEVEL)
    return value


def convert_to_pdfa(blob: Blob, level: str = DEFAULT_LEVEL) -> tuple[Blob, dict[str, object]]:
    """Convert one PDF to PDF/A; returns ``(blob, report)``. The caller owns the returned blob.
    Raises :class:`PdfToolError` with a user-safe message; Ghostscript's own output only goes
    to the log."""
    level = check_level(level)
    gs = find_ghostscript()
    if gs is None:
        raise missing_error()
    if not ICC_PROFILE.is_file():
        log.error("sRGB profile missing: %s", ICC_PROFILE)
        raise PdfToolError(FAILED_MESSAGE)
    # Refuse encrypted / unreadable input with the usual messages before starting anything.
    engine.open_pdf(blob.path).close()

    with _convert_lock, spool.workdir() as work:
        source, icc = work / "in.pdf", work / "srgb.icc"
        output, definition = work / "out.pdf", work / "PDFA_def.ps"
        office._link_or_copy(blob.path, source)
        shutil.copyfile(ICC_PROFILE, icc)
        definition.write_text(pdfa_definition(str(icc)), encoding="ascii", errors="replace")
        argv = build_argv(gs.path, level, definition, icc, source, output)
        result = office._run(argv, timeout_for(source.stat().st_size), work, _gs_env())
        if result.timed_out:
            log.warning("Ghostscript timed out making %s", LEVELS[level][2])
            raise PdfToolError(TIMEOUT_MESSAGE)
        if result.returncode != 0 or not output.is_file() or output.stat().st_size == 0:
            log.warning(
                "Ghostscript exited with %s: %s", result.returncode, office._excerpt(result.output)
            )
            raise PdfToolError(FAILED_MESSAGE)
        report = self_check(output, level)
        report["gs_version"] = gs.version
        produced = spool.copy_source(output)
        output.unlink(missing_ok=True)
    for _attempt in range(5):
        if not work.exists():
            break
        shutil.rmtree(work, ignore_errors=True)
        if work.exists():
            time.sleep(0.3)
    return produced, report
