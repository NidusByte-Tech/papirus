"""PDF password protection (AES-256) and password removal."""

from __future__ import annotations

import secrets
from io import BytesIO

from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as Access
from pypdf.errors import PdfReadError

from .errors import PdfToolError
from .pdf_service import _reader, _write

MAX_PASSWORD_LENGTH = 128

_PRINT = Access.PRINT | Access.PRINT_TO_REPRESENTATION
_COPY = Access.EXTRACT | Access.EXTRACT_TEXT_AND_GRAPHICS
_MODIFY = Access.MODIFY | Access.ADD_OR_MODIFY | Access.FILL_FORM_FIELDS | Access.ASSEMBLE_DOC


def _check_length(password: str) -> None:
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PdfToolError("Parola en fazla 128 karakter olabilir.")


def encrypt_pdf(
    document: bytes,
    user_password: str,
    owner_password: str = "",
    allow_print: bool = True,
    allow_copy: bool = True,
    allow_modify: bool = True,
) -> bytes:
    """Encrypt with AES-256. ``user_password`` opens the file; the owner password
    controls the permissions and defaults to a random one nobody needs to remember."""
    if not user_password:
        raise PdfToolError("Açma parolası boş olamaz.")
    _check_length(user_password)
    _check_length(owner_password)
    reader = _reader(document)  # rejects empty, unreadable and already encrypted files
    permissions = Access.all()
    for allowed, flags in ((allow_print, _PRINT), (allow_copy, _COPY), (allow_modify, _MODIFY)):
        if not allowed:
            permissions &= ~flags
    try:
        writer = PdfWriter(clone_from=reader)
        writer.encrypt(
            user_password,
            owner_password or secrets.token_urlsafe(24),
            permissions_flag=permissions,
            algorithm="AES-256",
        )
        return _write(writer)
    except Exception as exc:
        raise PdfToolError("PDF parola ile korunamadı.") from exc


def decrypt_pdf(document: bytes, password: str = "") -> bytes:
    """Return an unprotected copy of a password-protected PDF."""
    if not document:
        raise PdfToolError("PDF dosyası boş.")
    _check_length(password)
    try:
        reader = PdfReader(BytesIO(document))
        if not reader.is_encrypted:
            raise PdfToolError("Bu PDF parola korumalı değil.")
        if not reader.decrypt(password):
            raise PdfToolError("Parola yanlış. Lütfen tekrar deneyin.")
        if not reader.pages:
            raise PdfToolError("PDF dosyasında sayfa bulunamadı.")
        writer = PdfWriter(clone_from=reader)
        return _write(writer)
    except PdfToolError:
        raise
    except (PdfReadError, OSError, ValueError) as exc:
        raise PdfToolError("Dosya geçerli veya okunabilir bir PDF değil.") from exc
    except Exception as exc:
        raise PdfToolError("PDF parolası kaldırılamadı.") from exc
