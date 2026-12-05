"""Word / Excel / PowerPoint -> PDF through an already installed LibreOffice.

LibreOffice is never bundled or downloaded: it is used only when the user has it installed
(or points Pavrelio at it in Settings). It runs headless, one process at a time, with a
private per-run profile inside Pavrelio's spool folder, so it never collides with the user's
own LibreOffice window and never touches their profile. Document macros stay off (headless
LibreOffice does not run them and no macro-related option is passed); macro-enabled formats
are refused up front anyway.

Finding it (first usable wins; a candidate must answer ``--version``):
settings (``libreoffice_path``) -> ``PAVRELIO_SOFFICE`` -> platform defaults.
"""

from __future__ import annotations

import contextlib
import csv
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import engine, settings, spool
from .errors import PdfToolError
from .pdf_service import merge_pdfs
from .spool import Blob

log = logging.getLogger("pavrelio.office")

SETTING_KEY = "libreoffice_path"
MAX_OFFICE_FILES = 30
MAX_OFFICE_SIZE = 256 * 1024 * 1024  # LibreOffice loads whole documents into memory

PROBE_TIMEOUT = 20.0  # seconds; the very first start of LibreOffice can be slow
BASE_TIMEOUT = 180.0  # seconds per file ...
PER_MB_TIMEOUT = 2.0  # ... plus this much per MB of input ...
MAX_TIMEOUT = 600.0  # ... but never more than this

WORD = frozenset({".doc", ".docx", ".odt", ".rtf"})
EXCEL = frozenset({".xls", ".xlsx", ".ods", ".csv"})
POWERPOINT = frozenset({".ppt", ".pptx", ".odp"})
ACCEPTED = WORD | EXCEL | POWERPOINT
MACRO_FORMATS = frozenset(
    {".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppsm"}
)
ACCEPTED_LABEL = ", ".join(sorted(ACCEPTED))

OLE2 = b"\xd0\xcf\x11\xe0"
ZIP = b"PK\x03\x04"
RTF = b"{\\rtf"
_MAGIC = {
    ".doc": (OLE2, RTF), ".xls": (OLE2,), ".ppt": (OLE2,), ".rtf": (RTF,),
    ".docx": (ZIP,), ".xlsx": (ZIP,), ".pptx": (ZIP,),
    ".odt": (ZIP,), ".ods": (ZIP,), ".odp": (ZIP,),
}
_BINARY_HEADS = (OLE2, ZIP, b"%PDF", b"\x89PNG", b"\xff\xd8\xff", b"GIF8")
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")

# File names a user may point Pavrelio at (compared in lower case).
ALLOWED_NAMES = {
    "soffice", "soffice.exe", "soffice.com", "soffice.bin", "libreoffice",
    "org.libreoffice.libreoffice",
}
_VERSIONED_NAME = re.compile(r"libreoffice\d+(\.\d+)*")
VERSION_RE = re.compile(r"LibreOffice\s+(\d+(?:\.\d+)+)")

MISSING_MESSAGE = (
    "Office dosyalarını PDF'e çevirmek için LibreOffice gerekir ve bu bilgisayarda bulunamadı."
)
BAD_PATH_MESSAGE = "Bu dosya LibreOffice programı (soffice) gibi görünmüyor."
NOT_FOUND_MESSAGE = "Belirtilen dosya bulunamadı. Tam dosya yolunu yazın."
NOT_RUNNABLE_MESSAGE = "Bu dosya çalıştırılamadı veya LibreOffice sürümü doğrulanamadı."
NOT_SAVED_MESSAGE = "Ayar kaydedilemedi."


@dataclass(frozen=True)
class Soffice:
    path: str
    version: str  # empty when the program works but does not print its version (Windows GUI exe)
    source: str  # "settings" | "env" | "auto"


# ───────────── Running LibreOffice ─────────────

@dataclass
class RunResult:
    returncode: int | None
    output: str
    timed_out: bool


def _clean_env() -> dict[str, str]:
    """The environment for LibreOffice. A frozen app must not leak its own bundled libraries
    (LD_LIBRARY_PATH of PyInstaller, Qt and Python variables) into the system LibreOffice."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
        for key in [k for k in env if k.startswith("QT_") or k in {"PYTHONHOME", "PYTHONPATH"}]:
            env.pop(key)
    return env


def _kill_tree(process: subprocess.Popen) -> None:
    """Kill the process and everything it started (soffice.exe -> soffice.bin ...)."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True, timeout=20, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)  # it leads its own session / process group
    except (OSError, subprocess.SubprocessError):
        pass
    with contextlib.suppress(OSError):
        process.kill()
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        process.wait(timeout=10)


def _run(
    argv: list[str], timeout: float, scratch: Path, env: dict[str, str] | None = None
) -> RunResult:
    """Run a fixed argv (no shell) with output going to a file (never a pipe a lingering child
    could keep open), killing the whole process tree when ``timeout`` runs out."""
    log_path = scratch / f"run-{time.monotonic_ns()}.log"
    options: dict[str, object] = {}
    if sys.platform == "win32":
        options["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        options["start_new_session"] = True
    timed_out = False
    with open(log_path, "wb") as sink:
        process = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
            cwd=scratch, env=_clean_env() if env is None else env, close_fds=True, **options,
        )
        try:
            returncode: int | None = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            returncode, timed_out = None, True
        except BaseException:
            _kill_tree(process)
            raise
    if sys.platform != "win32" and not timed_out:
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)  # stragglers of a finished run
    try:
        output = log_path.read_bytes()[-20000:].decode("utf-8", "replace")
    except OSError:
        output = ""
    return RunResult(returncode, output, timed_out)


# ───────────── Detection ─────────────

def _program_files_candidates() -> list[str]:
    found: list[str] = []
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        root = os.environ.get(variable)
        if root:
            found.append(str(Path(root) / "LibreOffice" / "program" / "soffice.exe"))
    try:  # read-only look at the registered application path
        import winreg

        subkey = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\soffice.exe"
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as key:
                        value, _kind = winreg.QueryValueEx(key, "")
                except OSError:
                    continue
                if isinstance(value, str) and value.strip():
                    found.append(value.strip().strip('"'))
    except Exception:  # noqa: BLE001 - never let a registry quirk break detection
        pass
    return found


def _auto_candidates() -> list[str]:
    home = Path.home()
    if sys.platform == "win32":
        return _program_files_candidates()
    if sys.platform == "darwin":
        suffix = "LibreOffice.app/Contents/MacOS/soffice"
        return [f"/Applications/{suffix}", str(home / "Applications" / suffix)]
    found = [path for name in ("soffice", "libreoffice") if (path := shutil.which(name))]
    found += ["/usr/lib/libreoffice/program/soffice"]
    with contextlib.suppress(OSError):
        found += sorted(str(p) for p in Path("/opt").glob("libreoffice*/program/soffice"))
    found += [
        "/snap/bin/libreoffice",
        "/var/lib/flatpak/exports/bin/org.libreoffice.LibreOffice",
        str(home / ".local/share/flatpak/exports/bin/org.libreoffice.LibreOffice"),
    ]
    return found


def _candidates() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    try:
        configured = settings.get(SETTING_KEY)
    except OSError:
        configured = None
    if configured:
        found.append((configured, "settings"))
    override = os.environ.get("PAVRELIO_SOFFICE", "").strip()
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


def _probe(path: str) -> str | None:
    """Run ``--version``: the version string (possibly empty on Windows) or ``None``."""
    program = Path(path)
    if not program.is_file():
        return None
    if sys.platform == "win32" and program.name.lower() == "soffice.exe":
        console = program.with_name("soffice.com")  # the console twin prints to a pipe/file
        if console.is_file():
            program = console
    try:
        with spool.workdir() as scratch:
            result = _run([str(program), "--version"], PROBE_TIMEOUT, scratch)
    except OSError:
        return None
    if result.timed_out or result.returncode != 0:
        return None
    match = VERSION_RE.search(result.output)
    if match:
        return match.group(1)
    if sys.platform == "win32" and not result.output.strip():
        return ""  # the GUI-subsystem soffice.exe prints nothing; it still ran and exited 0
    return None


_UNSET = object()
_found: object = _UNSET
_found_lock = threading.Lock()


def find_soffice(refresh: bool = False) -> Soffice | None:
    """The LibreOffice to use, cached until ``refresh`` (or a settings change)."""
    global _found
    with _found_lock:
        if refresh or _found is _UNSET:
            _found = None
            for path, source in _candidates():
                version = _probe(path)
                if version is not None:
                    _found = Soffice(path, version, source)
                    break
        return _found  # type: ignore[return-value]


def office_status(refresh: bool = False) -> dict[str, object]:
    found = find_soffice(refresh)
    if found is None:
        return {"available": False, "version": None, "path": None, "source": None}
    return {
        "available": True,
        "version": found.version or None,
        "path": found.path,
        "source": found.source,
    }


def configured_path() -> str | None:
    try:
        return settings.get(SETTING_KEY)
    except OSError:
        return None


def _allowed_name(path: Path) -> bool:
    name = path.name.lower()
    return name in ALLOWED_NAMES or bool(_VERSIONED_NAME.fullmatch(name))


def set_office_path(value: str) -> dict[str, object]:
    """Validate and save the user's soffice path (empty clears it -> auto-detect); returns the
    new status. Nothing is saved when validation fails."""
    text = value.strip().strip('"').strip()
    if len(text) > settings.MAX_VALUE_LENGTH or "\x00" in text:
        raise PdfToolError(NOT_FOUND_MESSAGE)
    if text:
        path = Path(text)
        if sys.platform == "darwin" and path.suffix == ".app" and path.is_dir():
            path = path / "Contents" / "MacOS" / "soffice"
        if not path.is_absolute() or not path.is_file():
            raise PdfToolError(NOT_FOUND_MESSAGE)
        if not _allowed_name(path):
            raise PdfToolError(BAD_PATH_MESSAGE)
        if _probe(str(path)) is None:
            raise PdfToolError(NOT_RUNNABLE_MESSAGE)
        text = str(path)
    try:
        settings.set_value(SETTING_KEY, text or None)
    except OSError as exc:
        raise PdfToolError(NOT_SAVED_MESSAGE) from exc
    return office_status(refresh=True)


# ───────────── Input checks ─────────────

def display_name(name: str | None) -> str:
    """A file name that is safe to show in a message (no path, no control characters)."""
    base = re.sub(r"[\x00-\x1f\x7f]+", " ", (name or "").replace("\\", "/").rsplit("/", 1)[-1])
    base = base.strip() or "Dosya"
    return base[:77] + "…" if len(base) > 80 else base


def check_extension(name: str | None) -> str:
    """The lower-case extension of an acceptable Office file, or a user-safe error."""
    label = display_name(name)
    extension = Path(label).suffix.lower()
    if extension in MACRO_FORMATS:
        raise PdfToolError(
            f"{label}: makro içeren biçimler desteklenmiyor. Makrosuz kaydedip tekrar deneyin."
        )
    if extension not in ACCEPTED:
        raise PdfToolError(f"{label} desteklenen bir Office biçimi değil.")
    return extension


def check_content(name: str | None, extension: str, path: Path) -> None:
    """The file must really be what its extension says (magic bytes; CSV must be text)."""
    label = display_name(name)
    try:
        with open(path, "rb") as stream:
            head = stream.read(8192)
    except OSError as exc:
        raise PdfToolError(f"{label} okunamadı.") from exc
    if extension == ".csv":
        binary = head.startswith(_BINARY_HEADS) or (
            b"\x00" in head and not head.startswith(_UTF16_BOMS)
        )
        ok = bool(head) and not binary
    else:
        ok = head.startswith(_MAGIC[extension])
    if not ok:
        raise PdfToolError(f"{label} dosya içeriği uzantısıyla uyuşmuyor.")


def _excerpt(output: str, limit: int = 1500) -> str:
    """Head and tail of LibreOffice's output for the log: a crash prints its cause first and a
    long backtrace after it, so the tail alone hides why it failed."""
    output = output.strip()
    if len(output) <= 2 * limit:
        return output
    return f"{output[:limit]}\n[...]\n{output[-limit:]}"


def _csv_filter(path: Path) -> str:
    """LibreOffice import options for CSV: sniffed separator, quote ", UTF-8, from row 1."""
    try:
        sample = path.read_bytes()[:4096].decode("utf-8", "replace")
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except (OSError, csv.Error):
        delimiter = ","
    return f"--infilter=CSV:{ord(delimiter)},34,76,1"


# ───────────── Conversion ─────────────

_convert_lock = threading.Lock()  # one soffice at a time


def timeout_for(size: int) -> float:
    return min(MAX_TIMEOUT, BASE_TIMEOUT + PER_MB_TIMEOUT * size / (1024 * 1024))


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _verify_pdf(path: Path, label: str) -> None:
    try:
        if not path.is_file() or path.stat().st_size == 0:
            raise PdfToolError(f"{label} dönüştürülemedi.")
        engine.open_pdf(path).close()
    except PdfToolError as exc:
        raise PdfToolError(f"{label} dönüştürülemedi.") from exc
    except OSError as exc:
        raise PdfToolError(f"{label} dönüştürülemedi.") from exc


def convert_to_pdf(documents: list[tuple[str, Blob]]) -> list[Blob]:
    """Convert uploaded Office documents; one PDF blob per input, in order. The caller owns
    (and must close) the returned blobs. Raises :class:`PdfToolError` with a user-safe message;
    LibreOffice's own output only goes to the log."""
    if not documents:
        raise PdfToolError("En az bir Office dosyası seçin.")
    if len(documents) > MAX_OFFICE_FILES:
        raise PdfToolError(
            f"Tek seferde en fazla {MAX_OFFICE_FILES} Office dosyası dönüştürülebilir."
        )
    checked: list[tuple[str, str, Path]] = []
    for name, blob in documents:
        extension = check_extension(name)
        if blob.size > MAX_OFFICE_SIZE:
            limit = MAX_OFFICE_SIZE // (1024 * 1024)
            raise PdfToolError(
                f"{display_name(name)}: Office belgeleri en fazla {limit} MB olabilir."
            )
        path = blob.path
        check_content(name, extension, path)
        checked.append((display_name(name), extension, path))
    soffice = find_soffice()
    if soffice is None:
        raise PdfToolError(MISSING_MESSAGE)

    results: list[Blob] = []
    with _convert_lock, spool.workdir() as work:
        try:
            source_dir, output_dir, profile = work / "in", work / "out", work / "profile"
            for folder in (source_dir, output_dir):
                folder.mkdir()
            for index, (label, extension, path) in enumerate(checked):
                stem = f"doc{index:03d}"
                source = source_dir / f"{stem}{extension}"
                _link_or_copy(path, source)
                argv = [
                    soffice.path, f"-env:UserInstallation={profile.as_uri()}",
                    "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo",
                ]
                if extension == ".csv":
                    argv.append(_csv_filter(source))
                argv += ["--convert-to", "pdf", "--outdir", str(output_dir), str(source)]
                result = _run(argv, timeout_for(source.stat().st_size), work)
                if result.timed_out:
                    log.warning("LibreOffice timed out converting a %s file", extension)
                    raise PdfToolError(
                        f"{label} dönüştürülürken süre aşıldı; işlem durduruldu."
                    )
                if result.returncode != 0:
                    log.warning(
                        "LibreOffice exited with %s for a %s file: %s",
                        result.returncode, extension, _excerpt(result.output),
                    )
                    raise PdfToolError(f"{label} dönüştürülemedi.")
                produced = output_dir / f"{stem}.pdf"
                try:
                    _verify_pdf(produced, label)
                except PdfToolError:
                    log.warning(
                        "LibreOffice produced no usable PDF for a %s file: %s",
                        extension, _excerpt(result.output),
                    )
                    raise
                results.append(spool.copy_source(produced))
                produced.unlink(missing_ok=True)
        except BaseException:
            for blob in results:
                blob.close()
            raise
    for _attempt in range(5):  # a just-exited soffice may still hold files for a moment
        if not work.exists():
            break
        shutil.rmtree(work, ignore_errors=True)
        if work.exists():
            time.sleep(0.3)
    return results


# ───────────── Packaging the results ─────────────

def unique_names(names: list[str]) -> list[str]:
    """Make file names unique inside one archive (``a.pdf``, ``a-2.pdf``, ...)."""
    taken: set[str] = set()
    result = []
    for name in names:
        candidate, counter = name, 1
        stem, dot, extension = name.rpartition(".")
        while candidate.lower() in taken:
            counter += 1
            candidate = f"{stem}-{counter}{dot}{extension}" if dot else f"{name}-{counter}"
        taken.add(candidate.lower())
        result.append(candidate)
    return result


def zip_pdfs(entries: list[tuple[str, Blob]]) -> Blob:
    """A ZIP of the PDFs (each streamed from its file into the archive)."""
    archive = spool.make_sink(True)
    try:
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
            for name, blob in entries:
                if blob.in_memory:
                    zip_file.writestr(name, blob.read())
                else:
                    zip_file.write(blob.path, name)
    except BaseException:
        spool.discard_sink(archive)
        raise
    return spool.finish_sink(archive)


def merge_blobs(blobs: list[Blob]) -> Blob:
    """One PDF with all pages in order (a single input is returned as it is)."""
    if len(blobs) == 1:
        return blobs[0]
    return merge_pdfs([blob.source for blob in blobs], spool=True)
