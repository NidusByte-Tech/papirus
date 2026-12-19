"""The signature guard shared by the tools that rewrite a document (bookmarks, attachments):
changing a signed PDF invalidates its digital signatures, so it needs the user's explicit
consent (``allow_breaking_signatures``), exactly like flattening a form."""

from __future__ import annotations

import pikepdf

from .errors import PdfToolError
from .sign_visual import count_signatures

SIGNED = (
    "Bu PDF dijital imza içeriyor; değiştirmek imzaları geçersiz kılar. "
    "Devam etmek için onay verin."
)


def guard_signatures(pdf: pikepdf.Pdf, allow: bool) -> int:
    """Number of filled signature fields; raises unless ``allow`` when there are any."""
    signed = count_signatures(pdf)
    if signed and not allow:
        raise PdfToolError(SIGNED)
    return signed
