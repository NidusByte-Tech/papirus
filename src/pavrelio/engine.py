"""Structural PDF engine built on pikepdf (QPDF).

All page-level structural work (merge, reorder, rotate, split, encrypt, decrypt)
goes through this module. It is deliberately small:

* ``open_pdf``  - bytes or file path -> ``pikepdf.Pdf`` (password support, damaged-file
  recovery on). Paths are read lazily by QPDF, so large files never sit in memory as a whole.
* ``new_pdf``   - an empty document to assemble pages into
* ``save_pdf``  - ``pikepdf.Pdf`` -> bytes (or, with ``spool=True``, a ``spool.Blob`` that is
  streamed to disk once it grows large) with compact, deterministic defaults
* ``EngineError`` mapping - every pikepdf/QPDF failure becomes a user-safe
  :class:`PdfToolError` carrying one of the Turkish messages translated in ``i18n.py``.

pypdf stays in use where it is the better fit (stamp overlays, OCR text layers,
image resampling); those paths can still post-process their output with ``save_pdf``.
"""

from __future__ import annotations

import os
from io import BytesIO
from typing import Any

import pikepdf

from . import spool as spool_module
from .errors import PdfToolError
from .spool import Source

EMPTY_MESSAGE = "PDF dosyası boş."
ENCRYPTED_MESSAGE = "Bu PDF parola korumalı. Önce parolayı kaldırın."
WRONG_PASSWORD_MESSAGE = "Parola yanlış. Lütfen tekrar deneyin."
INVALID_MESSAGE = "Dosya geçerli veya okunabilir bir PDF değil."
NO_PAGES_MESSAGE = "PDF dosyasında sayfa bulunamadı."


def open_pdf(
    data: Source,
    password: str | None = None,
    *,
    allow_encrypted: bool = False,
    require_pages: bool = True,
) -> pikepdf.Pdf:
    """Open a PDF from memory (bytes) or from a file (path).

    Damaged files are repaired on the fly (QPDF rebuilds a broken cross-reference
    table). ``password`` is ``None`` when the caller has none; a password that does not
    match raises the "wrong password" error, while a missing one raises the "password
    protected" error. Encrypted files that open with an empty password are still treated
    as protected unless ``allow_encrypted`` is set (decryption does).
    """
    try:
        if not spool_module.source_size(data):
            raise PdfToolError(EMPTY_MESSAGE)
    except OSError as exc:
        raise PdfToolError(INVALID_MESSAGE) from exc
    try:
        stream = BytesIO(data) if spool_module.is_memory(data) else os.fspath(data)
        pdf = pikepdf.Pdf.open(
            stream, password=password or "", attempt_recovery=True, suppress_warnings=True
        )
    except pikepdf.PasswordError as exc:
        message = WRONG_PASSWORD_MESSAGE if password is not None else ENCRYPTED_MESSAGE
        raise PdfToolError(message) from exc
    except (pikepdf.PdfError, OSError, ValueError, RuntimeError) as exc:
        raise PdfToolError(INVALID_MESSAGE) from exc
    if pdf.is_encrypted and not allow_encrypted:
        pdf.close()
        raise PdfToolError(ENCRYPTED_MESSAGE)
    try:
        if require_pages and len(pdf.pages) == 0:
            raise PdfToolError(NO_PAGES_MESSAGE)
    except (pikepdf.PdfError, RuntimeError) as exc:
        pdf.close()
        raise PdfToolError(INVALID_MESSAGE) from exc
    return pdf


def new_pdf() -> pikepdf.Pdf:
    return pikepdf.Pdf.new()


def write_pdf(
    pdf: pikepdf.Pdf,
    output: Any,
    *,
    linearize: bool = False,
    encryption: pikepdf.Encryption | None = None,
    recompress_flate: bool = False,
) -> None:
    """Serialise into any writable binary file object (see :func:`save_pdf` for the defaults)."""
    try:
        pdf.save(
            output,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            compress_streams=True,
            recompress_flate=recompress_flate,
            deterministic_id=encryption is None,  # QPDF cannot do both
            linearize=linearize,
            encryption=encryption if encryption is not None else False,
        )
    except (pikepdf.PdfError, OSError, ValueError, RuntimeError) as exc:
        raise PdfToolError(INVALID_MESSAGE) from exc


def save_pdf(
    pdf: pikepdf.Pdf,
    *,
    linearize: bool = False,
    encryption: pikepdf.Encryption | None = None,
    recompress_flate: bool = False,
    spool: bool = False,
) -> Any:
    """Serialise with compact defaults: object streams, compressed streams, stable ID.

    ``deterministic_id`` derives the trailer ID from the content, so identical input
    always produces identical bytes (not possible for encrypted output).
    ``linearize`` writes a "fast web view" file. Returns bytes, or with ``spool=True`` a
    :class:`~pavrelio.spool.Blob` that is written straight to disk when it gets large.
    """
    output = spool_module.make_sink(spool)
    try:
        write_pdf(
            pdf, output, linearize=linearize, encryption=encryption,
            recompress_flate=recompress_flate,
        )
    except BaseException:
        spool_module.discard_sink(output)
        raise
    return spool_module.finish_sink(output)


class Assembler:
    """Builds a new document from pages of other documents (merge, reorder, rotate, split).

    QPDF imports a foreign page only once, so adding the same page twice would yield one
    shared object (rotating one copy would rotate both). The assembler gives every added
    page its own page dictionary; the heavy content and resources stay shared.
    """

    def __init__(self) -> None:
        self.pdf = new_pdf()
        self._pristine: dict[tuple[int, int], pikepdf.Dictionary] = {}

    def __len__(self) -> int:
        return len(self.pdf.pages)

    def add(self, source: pikepdf.Pdf, indexes: list[int], rotation: int = 0) -> None:
        """Append ``source`` pages (0-based ``indexes``); ``rotation`` is clockwise degrees."""
        pages = self.pdf.pages
        try:
            for index in indexes:
                key = (id(source), index)
                pristine = self._pristine.get(key)
                if pristine is None:
                    pages.append(source.pages[index])
                    self._pristine[key] = pikepdf.Dictionary(pages[-1].obj)
                else:
                    pages.append(pikepdf.Page(self.pdf.make_indirect(pikepdf.Dictionary(pristine))))
                if rotation:
                    pages[-1].rotate(rotation, relative=True)
        except (pikepdf.PdfError, RuntimeError) as exc:
            raise PdfToolError(INVALID_MESSAGE) from exc

    def save(self, **options) -> Any:
        return save_pdf(self.pdf, **options)


def page_count(data: Source) -> int:
    with open_pdf(data) as pdf:
        return len(pdf.pages)


def optimize(data: bytes) -> bytes:
    """Re-serialise a PDF compactly (object streams). Returns ``data`` unchanged on failure."""
    try:
        with open_pdf(data, require_pages=False) as pdf:
            smaller = save_pdf(pdf)
    except PdfToolError:
        return data
    return smaller if len(smaller) < len(data) else data
