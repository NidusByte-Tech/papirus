"""PDF password protection (AES-256) and password removal."""

from __future__ import annotations

import secrets

import pikepdf

from . import engine
from .errors import PdfToolError
from .spool import Source

MAX_PASSWORD_LENGTH = 128


def _check_length(password: str) -> None:
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PdfToolError("Parola en fazla 128 karakter olabilir.")


def encrypt_pdf(
    document: Source,
    user_password: str,
    owner_password: str = "",
    allow_print: bool = True,
    allow_copy: bool = True,
    allow_modify: bool = True,
    *,
    spool: bool = False,
):
    """Encrypt with AES-256. ``user_password`` opens the file; the owner password
    controls the permissions and defaults to a random one nobody needs to remember."""
    if not user_password:
        raise PdfToolError("Açma parolası boş olamaz.")
    _check_length(user_password)
    _check_length(owner_password)
    # Rejects empty, unreadable and already encrypted files.
    with engine.open_pdf(document) as pdf:
        # Permission semantics (kept from the original pypdf bit masks):
        #   print  -> low-quality (bit 3) and high-quality (bit 12) printing
        #   copy   -> text/graphics extraction (bit 5) and accessibility extraction (bit 10)
        #   modify -> modify contents (4), annotations (6), forms (9) and assembly (11)
        permissions = pikepdf.Permissions(
            print_lowres=allow_print,
            print_highres=allow_print,
            extract=allow_copy,
            accessibility=allow_copy,
            modify_other=allow_modify,
            modify_annotation=allow_modify,
            modify_form=allow_modify,
            modify_assembly=allow_modify,
        )
        try:
            encryption = pikepdf.Encryption(
                user=user_password,
                owner=owner_password or secrets.token_urlsafe(24),
                R=6,  # AES-256
                allow=permissions,
            )
            return engine.save_pdf(pdf, encryption=encryption, spool=spool)
        except PdfToolError:
            raise
        except Exception as exc:
            raise PdfToolError("PDF parola ile korunamadı.") from exc


def decrypt_pdf(document: Source, password: str = "", *, spool: bool = False):
    """Return an unprotected copy of a password-protected PDF."""
    _check_length(password)
    try:
        with engine.open_pdf(document, password, allow_encrypted=True) as pdf:
            if not pdf.is_encrypted:
                raise PdfToolError("Bu PDF parola korumalı değil.")
            return engine.save_pdf(pdf, spool=spool)
    except PdfToolError:
        raise
    except Exception as exc:
        raise PdfToolError("PDF parolası kaldırılamadı.") from exc
