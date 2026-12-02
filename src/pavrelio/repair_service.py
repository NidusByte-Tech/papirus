"""PDF repair: let QPDF rebuild a damaged file and report what it had to fix."""

from __future__ import annotations

import os
import re
from io import BytesIO

import pikepdf

from . import engine
from . import spool as spool_module
from .errors import PdfToolError
from .spool import Source

MAX_REPORT_LINES = 20
MAX_LINE_LENGTH = 160


def _clean(message: str, source: Source) -> str:
    """One report line: no temp-file paths or object reprs, a single line, bounded length."""
    if not spool_module.is_memory(source):
        message = message.replace(os.fspath(source), "document")
    message = re.sub(r"<_io\.\w+ object at 0x[0-9A-Fa-f]+>", "document", message)
    message = re.sub(r"\s+", " ", message).strip()
    return message[: MAX_LINE_LENGTH - 1] + "…" if len(message) > MAX_LINE_LENGTH else message


def _warnings(pdf: pikepdf.Pdf, source: Source) -> list[str]:
    try:
        return [_clean(str(line), source) for line in pdf.get_warnings() if str(line).strip()]
    except Exception:
        return []


def _verify(result, pages: int) -> None:
    source = result.source if hasattr(result, "source") else result
    try:
        with pikepdf.Pdf.open(
            BytesIO(source) if spool_module.is_memory(source) else os.fspath(source),
            attempt_recovery=False,
        ) as repaired:
            ok = len(repaired.pages) == pages
    except (pikepdf.PdfError, OSError, RuntimeError, ValueError):
        ok = False
    if not ok:
        if hasattr(result, "close"):
            result.close()
        raise PdfToolError(engine.INVALID_MESSAGE)


def repair_pdf(document: Source, *, spool: bool = False):
    """Rebuild a PDF from whatever QPDF can recover.

    ``engine.open_pdf`` already turns QPDF's damaged-file recovery on (broken or missing
    cross-reference table, bad ``startxref``, truncated trailer, stray bytes). Saving writes
    the whole file again: a fresh xref, object streams, and no unreachable objects.

    Returns ``(result, report)``. ``report`` has ``pages``, ``recovered`` (QPDF reported
    problems while reading or writing), ``warning_count`` and ``warnings`` (at most
    ``MAX_REPORT_LINES`` short lines, de-duplicated).
    """
    with engine.open_pdf(document) as pdf:
        try:
            pages = len(pdf.pages)  # walking the page tree can reveal more damage
            if "/Size" not in pdf.trailer:
                # A file without a trailer is rebuilt without /Size, and QPDF then writes an
                # object-stream file that no reader can open again.
                pdf.trailer.Size = len(pdf.objects) + 1
            result = engine.save_pdf(pdf, spool=spool)
        except PdfToolError:
            raise
        except (pikepdf.PdfError, RuntimeError, OSError) as exc:
            raise PdfToolError(engine.INVALID_MESSAGE) from exc
        found = list(dict.fromkeys(_warnings(pdf, document)))
    if found:  # a rebuilt file is worth one check: it must open again without recovery
        _verify(result, pages)
    report = {
        "pages": pages,
        "recovered": bool(found),
        "warning_count": len(found),
        "warnings": found[:MAX_REPORT_LINES],
    }
    return result, report
