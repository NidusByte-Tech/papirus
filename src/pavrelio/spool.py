"""Disk spooling for large files: a blob is either bytes in RAM or a file in a private folder.

* Anything up to ``SPOOL_THRESHOLD`` stays in memory, exactly as before. Larger uploads and
  results are written to a temporary folder that is created per app run (``mkdtemp``: owner-only
  on POSIX; on Windows it lives under the user's profile), uses random file names, and is removed
  when the app exits. Files are deleted as soon as they are no longer needed.
* Folders left behind by a crashed run (``pavrelio-<pid>-xxxxxxxx``) are removed at the next
  start, but only when they carry our marker file and their process is gone (or they have been
  idle for more than a day). Nothing else in the temp folder is ever touched.
* :class:`SpoolWriter` is a seekable file object that rolls over from memory to disk by itself,
  so engines can stream into it; :func:`store_upload` copies an upload in chunks and enforces
  the size limit while doing so.
"""

from __future__ import annotations

import atexit
import contextlib
import io
import os
import re
import secrets
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SPOOL_THRESHOLD = 64 * 1024 * 1024  # larger blobs go to disk (tests patch this)
CHUNK_SIZE = 4 * 1024 * 1024
STALE_AFTER = 24 * 3600  # seconds a folder must be idle before it can be reclaimed
MARKER = ".pavrelio-spool"
_NAME = re.compile(r"^pavrelio-(\d+)-[A-Za-z0-9_]{8}$")

Source = bytes | os.PathLike | str  # a PDF (or image) held in memory or stored in a file

_lock = threading.RLock()
_dir: Path | None = None
_atexit_registered = False
_pending: set[str] = set()  # files that could not be deleted yet (still open on Windows)


# ───────────── The private folder ─────────────

def threshold() -> int:
    return SPOOL_THRESHOLD


def spool_dir() -> Path:
    """The private spool folder of this run (created on first use, re-created if removed)."""
    global _dir, _atexit_registered
    with _lock:
        if _dir is None:
            remove_stale()
            _dir = Path(tempfile.mkdtemp(prefix=f"pavrelio-{os.getpid()}-"))
            if not _atexit_registered:
                atexit.register(cleanup)
                _atexit_registered = True
        if not _dir.is_dir():
            _dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = _dir / MARKER
        if not marker.exists():
            marker.write_bytes(b"Temporary Pavrelio files; safe to delete once closed.\n")
        return _dir


def new_path(suffix: str = ".bin") -> Path:
    """A fresh, randomly named, empty file in the spool folder (owner-only on POSIX)."""
    folder = spool_dir()
    sweep_pending()
    for _attempt in range(20):
        path = folder / f"{secrets.token_hex(16)}{suffix}"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            continue
        return path
    raise OSError("could not create a temporary file")


def remove_file(path: str | os.PathLike) -> None:
    """Delete a spool file now, or at the next sweep / exit if the OS still has it open."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        _pending.add(os.fspath(path))


def sweep_pending() -> None:
    for name in list(_pending):
        try:
            os.unlink(name)
        except FileNotFoundError:
            _pending.discard(name)
        except OSError:
            continue
        else:
            _pending.discard(name)


def cleanup() -> None:
    """Remove this run's folder and everything in it (app exit)."""
    global _dir
    with _lock:
        folder, _dir = _dir, None
        _pending.clear()
    if folder is not None:
        shutil.rmtree(folder, ignore_errors=True)


def spool_files() -> list[Path]:
    """Files currently in the spool folder (diagnostics and tests)."""
    if _dir is None or not _dir.is_dir():
        return []
    return sorted(path for path in _dir.rglob("*") if path.is_file() and path.name != MARKER)


@contextmanager
def workdir() -> Iterator[Path]:
    """A private scratch sub-folder, deleted (with its content) when the block ends."""
    path = Path(tempfile.mkdtemp(prefix="work-", dir=spool_dir()))
    try:
        yield path
    finally:
        remove_tree(path)


def remove_tree(path: Path, attempts: int = 10, delay: float = 0.2) -> None:
    """Delete a folder, retrying briefly: on Windows a process that was just killed (or has just
    exited) can keep a file such as its log open for a moment, and a single rmtree would then
    silently leave it behind. Whatever still remains is removed at app exit with the spool."""
    for attempt in range(attempts):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        if attempt + 1 < attempts:
            time.sleep(delay)


@contextmanager
def as_path(source: Source) -> Iterator[Path]:
    """A file path for ``source``: itself if it already is a file, else a temporary copy."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        path = new_path(".pdf")
        try:
            path.write_bytes(source)
            yield path
        finally:
            remove_file(path)
    else:
        yield Path(os.fspath(source))


def source_size(source: Source) -> int:
    if isinstance(source, (bytes, bytearray, memoryview)):
        return len(source)
    return os.path.getsize(source)


def is_memory(source: Source) -> bool:
    return isinstance(source, (bytes, bytearray, memoryview))


# ───────────── Stale folders from crashed runs ─────────────

def _pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it exists
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _newest_mtime(folder: Path) -> float:
    newest = folder.stat().st_mtime
    for path in folder.rglob("*"):
        try:
            newest = max(newest, path.lstat().st_mtime)
        except OSError:
            continue
    return newest


def remove_stale(
    base: str | os.PathLike | None = None,
    *,
    max_age: float = STALE_AFTER,
    now: float | None = None,
    alive: Callable[[int], bool] = _pid_alive,
) -> list[Path]:
    """Delete spool folders of earlier runs; returns the folders removed.

    A folder qualifies only if its name is exactly ``pavrelio-<pid>-<8 chars>``, it is a real
    directory (not a link) owned by this user that contains our marker file, and either its
    process is gone or nothing in it has changed for ``max_age`` seconds. Our own folder and
    everything else in the temp directory is left alone.
    """
    root = Path(base) if base is not None else Path(tempfile.gettempdir())
    now = time.time() if now is None else now
    removed: list[Path] = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return removed
    for entry in entries:
        match = _NAME.match(entry.name)
        if not match:
            continue
        try:
            info = entry.stat(follow_symlinks=False)
            folder = Path(entry.path)
            if not stat.S_ISDIR(info.st_mode) or entry.is_symlink():
                continue
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                continue
            if _dir is not None and folder == _dir:
                continue
            marker = folder / MARKER
            if not marker.is_file() or marker.is_symlink():
                continue
            pid = int(match.group(1))
            if alive(pid) and now - _newest_mtime(folder) < max_age:
                continue
            shutil.rmtree(folder)
            removed.append(folder)
        except (OSError, ValueError):
            continue
    return removed


# ───────────── Blob: bytes in RAM or a file on disk ─────────────

class Blob:
    """Immutable content that lives either in memory or in a spool file that we own."""

    def __init__(self, data: bytes | None = None, path: Path | None = None, size: int = 0) -> None:
        self._data = data
        self._path = path
        self.size = len(data) if data is not None else size
        self._lock = threading.Lock()

    @classmethod
    def from_bytes(cls, data: bytes) -> Blob:
        return cls(data=bytes(data))

    @classmethod
    def from_path(cls, path: Path) -> Blob:
        """Take ownership of an existing spool file."""
        return cls(path=path, size=path.stat().st_size)

    @property
    def in_memory(self) -> bool:
        return self._data is not None

    @property
    def ram_size(self) -> int:
        return len(self._data) if self._data is not None else 0

    @property
    def disk_size(self) -> int:
        return self.size if self._data is None and self._path is not None else 0

    @property
    def source(self) -> bytes | Path:
        """What the PDF libraries take: the bytes, or the path of the spool file."""
        if self._data is not None:
            return self._data
        assert self._path is not None
        return self._path

    @property
    def path(self) -> Path:
        """A file holding the content (memory blobs are written out on first use)."""
        with self._lock:
            if self._path is None:
                path = new_path()
                try:
                    path.write_bytes(self._data or b"")
                except BaseException:
                    remove_file(path)
                    raise
                self._path = path
            return self._path

    def read(self) -> bytes:
        if self._data is not None:
            return self._data
        assert self._path is not None
        return self._path.read_bytes()

    def copy_to(self, target: str | os.PathLike) -> None:
        """Write the content to ``target`` (desktop save): streamed, never loaded whole."""
        if self._data is not None:
            Path(target).write_bytes(self._data)
        else:
            shutil.copyfile(self.path, target)

    def close(self) -> None:
        """Delete the spool file, if any. In-memory bytes simply go with the object."""
        with self._lock:
            path, self._path = self._path, None
            if self._data is None:
                self._data, self.size = b"", 0
        if path is not None:
            remove_file(path)

    def __enter__(self) -> Blob:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def copy_source(source: Source) -> Blob:
    """A new blob with the same content as ``source`` (a hard link when possible)."""
    if is_memory(source):
        return Blob.from_bytes(bytes(source))
    target = new_path()
    remove_file(target)
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)
    return Blob.from_path(target)


# ───────────── SpoolWriter: a file object that rolls over to disk ─────────────

class SpoolWriter:
    """Seekable binary sink: BytesIO until ``threshold`` bytes, then a spool file.

    ``close()`` is a no-op (pikepdf, ZipFile and ReportLab expect to leave the stream open);
    call :meth:`finish` for the result or :meth:`abort` to discard everything.
    """

    def __init__(self, limit: int | None = None) -> None:
        self._limit = threshold() if limit is None else limit
        self._file: Any = io.BytesIO()
        self._path: Path | None = None
        self.closed = False

    @property
    def on_disk(self) -> bool:
        return self._path is not None

    def _roll_over(self) -> None:
        path = new_path()
        try:
            handle = open(path, "r+b")  # noqa: SIM115 - kept open until finish()/abort()
            position = self._file.tell()
            handle.write(self._file.getvalue())
            handle.seek(position)
        except BaseException:
            remove_file(path)
            raise
        self._file, self._path = handle, path

    def write(self, data: Any) -> int:
        if self._path is None and self._file.tell() + len(data) > self._limit:
            self._roll_over()
        return self._file.write(data)

    def tell(self) -> int:
        return self._file.tell()

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._file.seek(offset, whence)

    def flush(self) -> None:
        self._file.flush()

    def truncate(self, size: int | None = None) -> int:
        return self._file.truncate(size)

    def readable(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def close(self) -> None:  # intentionally a no-op, see class docstring
        pass

    def finish(self) -> Blob:
        """Hand the content over as a :class:`Blob` (the writer must not be used afterwards)."""
        if self._path is None:
            return Blob.from_bytes(self._file.getvalue())
        self._file.close()
        path, self._path = self._path, None
        return Blob.from_path(path)

    def abort(self) -> None:
        path, self._path = self._path, None
        try:
            self._file.close()
        finally:
            if path is not None:
                remove_file(path)

    def __enter__(self) -> SpoolWriter:
        return self

    def __exit__(self, exc_type: object, *_exc: object) -> None:
        if exc_type is not None:
            self.abort()


def make_sink(spool: bool) -> Any:
    """``SpoolWriter`` when the caller wants a blob, plain ``BytesIO`` when it wants bytes."""
    return SpoolWriter() if spool else io.BytesIO()


def finish_sink(sink: Any) -> bytes | Blob:
    return sink.finish() if isinstance(sink, SpoolWriter) else sink.getvalue()


def discard_sink(sink: Any) -> None:
    if isinstance(sink, SpoolWriter):
        sink.abort()


# ───────────── Uploads ─────────────

async def store_upload(file: Any, limit: int, too_big: Callable[[], Exception]) -> Blob:
    """Copy an uploaded file into a :class:`Blob` in chunks, enforcing ``limit`` on the way.

    Nothing larger than one chunk is ever held besides the blob itself; as soon as the data
    passes the spool threshold it is written to disk. On any failure the partial file is deleted.
    """
    from fastapi.concurrency import run_in_threadpool

    writer = SpoolWriter()
    total = 0
    try:
        while chunk := await file.read(CHUNK_SIZE):
            total += len(chunk)
            if total > limit:
                raise too_big()
            if writer.on_disk or total > threshold():
                await run_in_threadpool(writer.write, chunk)
            else:
                writer.write(chunk)
        return writer.finish()
    except BaseException:
        writer.abort()
        raise
    finally:
        with contextlib.suppress(Exception):
            await file.close()  # frees Starlette's own copy right away


# ───────────── Starlette's multipart temp files ─────────────

def _upload_tempfile(max_size: int = 0) -> tempfile.SpooledTemporaryFile:
    return tempfile.SpooledTemporaryFile(max_size=threshold(), dir=str(spool_dir()))


def install_upload_hooks() -> bool:
    """Make Starlette's multipart parser keep uploads below the threshold in RAM and put the
    rest into our private folder (by default it spools above 1 MB into the system temp folder).
    Returns False if the installed Starlette is not the expected one (nothing is changed then)."""
    try:
        from starlette import formparsers
    except ImportError:  # pragma: no cover
        return False
    if not hasattr(formparsers, "SpooledTemporaryFile"):
        return False
    formparsers.SpooledTemporaryFile = _upload_tempfile  # type: ignore[assignment]
    return True
