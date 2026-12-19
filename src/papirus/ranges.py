from __future__ import annotations

import re

from .errors import PdfToolError

_PART_RE = re.compile(r"^(\d+)(?:-(\d+))?$")


def parse_page_range(expression: str, page_count: int) -> list[int]:
    """Convert a human page range such as ``1-3,5`` to zero-based indexes."""
    expression = expression.strip().lower()
    if expression in {"all", "tümü", "tumu", "*"}:
        return list(range(page_count))
    if not expression:
        raise PdfToolError("Sayfa aralığı boş olamaz.")

    pages: list[int] = []
    for raw_part in expression.split(","):
        part = raw_part.strip()
        match = _PART_RE.fullmatch(part)
        if not match:
            raise PdfToolError(f"Geçersiz sayfa aralığı: {part!r}")
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start < 1 or end < 1 or start > end:
            raise PdfToolError(f"Geçersiz sayfa aralığı: {part!r}")
        if end > page_count:
            raise PdfToolError(
                f"{end}. sayfa yok. Bu dosyada toplam {page_count} sayfa var."
            )
        pages.extend(range(start - 1, end))
    return pages


def parse_split_groups(expression: str, page_count: int) -> list[list[int]]:
    """Parse semicolon-separated page groups: ``1-3;4,6;5``."""
    groups = [part.strip() for part in expression.split(";") if part.strip()]
    if not groups:
        raise PdfToolError("En az bir sayfa grubu yazın.")
    return [parse_page_range(group, page_count) for group in groups]
