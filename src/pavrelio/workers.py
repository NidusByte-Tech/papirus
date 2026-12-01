"""Shared worker pool for CPU-bound work that splits cleanly per page or per image.

* One lazily created ``ProcessPoolExecutor`` for the whole app (``spawn`` start method on
  every platform: safe next to the GUI/server threads and identical in frozen builds).
* Sized to ``cpu_count - 1`` (at least 1, at most ``MAX_WORKERS``); override with the
  ``PAVRELIO_WORKERS`` environment variable (``0`` or ``1`` disables parallelism).
* Small jobs stay serial: starting a process costs far more than a few pages of work.
* If processes cannot be started (or the pool breaks), the job silently runs in-process,
  so a restricted environment never turns into a user-visible error.
* Task functions live in ``parallel_tasks`` (top-level, picklable, no GUI imports).
"""

from __future__ import annotations

import atexit
import multiprocessing
import os
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from typing import Any

MAX_WORKERS = 8
MIN_PARALLEL_ITEMS = 8  # fewer pages/images than this are always processed serially

_lock = threading.Lock()
_executor: ProcessPoolExecutor | None = None
_broken = False
_parallel_jobs = 0  # jobs that actually ran in worker processes (diagnostics / smoke tests)


def worker_count() -> int:
    """Number of worker processes to use (1 means: do not parallelise)."""
    override = os.environ.get("PAVRELIO_WORKERS", "").strip()
    if override.isdigit():
        return min(int(override), MAX_WORKERS)
    return max(1, min(MAX_WORKERS, (os.cpu_count() or 2) - 1))


def status() -> dict[str, object]:
    """Pool state for /api/health: lets packaged-app smoke tests prove processes really ran."""
    return {"workers": worker_count(), "broken": _broken, "parallel_jobs": _parallel_jobs}


def should_parallelize(items: int) -> bool:
    return not _broken and worker_count() >= 2 and items >= MIN_PARALLEL_ITEMS


def _get_executor() -> ProcessPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ProcessPoolExecutor(
                max_workers=worker_count(), mp_context=multiprocessing.get_context("spawn")
            )
        return _executor


def shutdown(wait: bool = False) -> None:
    """Stop the pool (app exit). Safe to call repeatedly; a new job recreates it."""
    global _executor
    with _lock:
        executor, _executor = _executor, None
    if executor is not None:
        executor.shutdown(wait=wait, cancel_futures=True)


atexit.register(shutdown)


def split_chunks(items: Sequence, parts: int) -> list[list]:
    """Deal ``items`` round-robin into at most ``parts`` non-empty chunks (balances load)."""
    parts = max(1, min(parts, len(items)))
    return [list(items[start::parts]) for start in range(parts)]


def run_chunks(
    func: Callable[..., list],
    chunks: list[list],
    *args: Any,
    parallel: bool = True,
    serial_lock: Any = None,
) -> list[list]:
    """Run ``func(chunk, *args)`` for every chunk; results come back in chunk order.

    ``parallel`` False, a single chunk, or any failure to use processes runs everything
    in this process instead (under ``serial_lock`` when given, e.g. for PDFium).
    Errors raised by ``func`` itself propagate unchanged.
    """
    global _broken, _parallel_jobs
    if parallel and len(chunks) > 1 and not _broken and worker_count() >= 2:
        try:
            executor = _get_executor()
            futures = [executor.submit(func, chunk, *args) for chunk in chunks]
            results = [future.result() for future in futures]
            _parallel_jobs += 1
            return results
        except (BrokenProcessPool, OSError, RuntimeError, NotImplementedError, ImportError):
            _broken = True
            shutdown()
    results = []
    for chunk in chunks:
        if serial_lock is not None:
            with serial_lock:
                results.append(func(chunk, *args))
        else:
            results.append(func(chunk, *args))
    return results
