"""Heading detection for "create bookmarks from headings".

pdfplumber gives every text line with the size and font of its characters. The body size is the
size most characters are set in; a line is a heading candidate when it is clearly larger than the
body text (or, as the lowest level, a short bold line at body size). The distinct heading styles,
biggest first, become levels 1..``max_levels``; a style that is only used for page headers and
footers (the same text on many pages near the top or bottom edge) is ignored. The result is a
nested tree of proposals that the user reviews before it is applied.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from io import BytesIO
from typing import Any

from .errors import PdfToolError
from .ranges import parse_page_range
from .spool import Source

MAX_PAGES = 1500  # pages scanned in one run
MAX_TITLE = 200
SIZE_STEP = 0.5  # sizes are grouped to the nearest half point
LARGER_THAN_BODY = 1.12  # a heading is at least this much bigger than the body text
NO_HEADINGS = "Bu PDF'te başlık bulunamadı."
TOO_LONG = f"Başlık taramak için sayfa aralığını {MAX_PAGES} sayfayla sınırlayın."
_BOLD_FONT = re.compile(r"bold|black|heavy|semibold|demi", re.IGNORECASE)
_PAGE_NUMBER = re.compile(r"^(?:page|sayfa|p\.?)?\s*\d{1,5}(?:\s*(?:/|of|/\s*)\s*\d{1,5})?$", re.I)
_ENDS_LIKE_SENTENCE = re.compile(r"[.,;:!?]$")


def _line_style(chars: list[dict]) -> tuple[float, bool]:
    sizes = [round(float(c["size"]) / SIZE_STEP) * SIZE_STEP for c in chars if c.get("size")]
    size = statistics.median(sizes) if sizes else 0.0
    bold_chars = sum(1 for c in chars if _BOLD_FONT.search(str(c.get("fontname", ""))))
    bold = bold_chars >= 0.6 * len(chars)
    return float(size), bold


def _page_lines(page) -> list[dict[str, Any]]:
    try:
        raw = page.extract_text_lines(return_chars=True, strip=True)
    except Exception:  # noqa: BLE001 - a broken page contributes nothing
        return []
    lines = []
    for line in raw:
        text = re.sub(r"\s+", " ", str(line.get("text", ""))).strip()
        chars = [c for c in line.get("chars", []) if str(c.get("text", "")).strip()]
        if not text or not chars:
            continue
        size, bold = _line_style(chars)
        lines.append({
            "text": text, "size": size, "bold": bold, "top": float(line["top"]),
            "bottom": float(line["bottom"]), "x0": float(line["x0"]), "chars": len(chars),
            "y": max(float(c["y1"]) for c in chars),
        })
    return lines


def _open(source: Source):
    import pdfplumber

    return pdfplumber.open(BytesIO(source) if isinstance(source, (bytes, bytearray))
                           else str(source))


def _normalise(text: str) -> str:
    return re.sub(r"\d+", "#", text.lower()).strip()


def detect_headings(
    source: Source,
    pages: str = "all",
    max_levels: int = 3,
    include_bold: bool = True,
) -> dict[str, Any]:
    """Heading proposals as a flat list ``[{title, page, level, top}]`` plus ``body_size``.

    ``top`` is the heading's baseline in PDF points (origin bottom left), used for the bookmark
    destination. Raises :class:`PdfToolError` when no heading is found."""
    max_levels = min(max(int(max_levels), 1), 6)
    plumber = _open(source)
    try:
        total = len(plumber.pages)
        indexes = list(dict.fromkeys(parse_page_range(pages or "all", total)))
        if len(indexes) > MAX_PAGES:
            raise PdfToolError(TOO_LONG)
        per_page: dict[int, list[dict]] = {}
        heights: dict[int, float] = {}
        for index in indexes:
            page = plumber.pages[index]
            heights[index] = float(page.height)
            per_page[index] = _page_lines(page)
            page.flush_cache()
    finally:
        plumber.close()

    sizes: Counter = Counter()
    for lines in per_page.values():
        for line in lines:
            sizes[line["size"]] += line["chars"]
    if not sizes:
        raise PdfToolError(NO_HEADINGS)
    body = max(sizes.items(), key=lambda item: (item[1], -item[0]))[0]

    # The same text near the top or bottom edge of several pages is a running header or footer.
    # Identical text is always a header/footer; text that only differs in its digits ("Page 3")
    # is one too, unless it is set much larger than the body text (chapter titles at the top).
    exact: Counter = Counter()
    numbered: Counter = Counter()
    for index, lines in per_page.items():
        for line in lines:
            if line["top"] < 0.08 * heights[index] or line["bottom"] > 0.92 * heights[index]:
                exact[line["text"]] += 1
                if line["size"] < body * 1.3:
                    numbered[_normalise(line["text"])] += 1
    repeated_exact = {text for text, count in exact.items() if count >= 3}
    repeated_numbered = {text for text, count in numbered.items() if count >= 3}

    candidates: list[dict[str, Any]] = []
    for index in sorted(per_page):
        merged: dict[str, Any] | None = None
        for line in per_page[index]:
            text = line["text"]
            big = line["size"] >= body * LARGER_THAN_BODY
            bold_body = (
                include_bold and line["bold"] and line["size"] >= body - 0.1
                and len(text) <= 70 and not _ENDS_LIKE_SENTENCE.search(text)
            )
            heading = (big or bold_body) and 2 <= len(text) <= MAX_TITLE
            if heading and (
                _PAGE_NUMBER.match(text) or text in repeated_exact
                or (line["size"] < body * 1.3 and _normalise(text) in repeated_numbered)
                or not re.search(r"[^\W\d_]", text)
            ):
                heading = False
            if big and _ENDS_LIKE_SENTENCE.search(text) and len(text) > 90:
                heading = False  # a large-print paragraph, not a title
            if not heading:
                merged = None
                continue
            style = (line["size"], line["bold"] and not big)
            if (
                merged is not None and merged["style"] == style
                and line["top"] - merged["bottom"] < 0.9 * line["size"]
                and abs(line["x0"] - merged["x0"]) < 2 * line["size"]
            ):
                merged["title"] = f"{merged['title']} {text}"[:MAX_TITLE]
                merged["bottom"] = line["bottom"]
                continue
            merged = {
                "title": text, "page": index + 1, "style": style, "top": line["top"],
                "bottom": line["bottom"], "x0": line["x0"],
                "pdf_y": line["y"] + 2.0, "height": heights[index],
            }
            candidates.append(merged)

    if not candidates:
        raise PdfToolError(NO_HEADINGS)
    styles = sorted({c["style"] for c in candidates}, key=lambda s: (-s[0], not s[1]))
    # Styles within one point of each other are the same level.
    levels: list[tuple[float, bool]] = []
    for style in styles:
        if levels and abs(levels[-1][0] - style[0]) < 1.0 and levels[-1][1] == style[1]:
            continue
        levels.append(style)
    level_of = {}
    for style in styles:
        level_of[style] = next(
            (i for i, ref in enumerate(levels)
             if abs(ref[0] - style[0]) < 1.0 and ref[1] == style[1]),
            len(levels),
        ) + 1
    headings = [
        {"title": c["title"], "page": c["page"], "level": level_of[c["style"]],
         "top": round(c["pdf_y"], 1)}
        for c in candidates if level_of[c["style"]] <= max_levels
    ]
    if not headings:
        raise PdfToolError(NO_HEADINGS)
    return {"headings": headings, "body_size": body, "pages_scanned": len(indexes)}


def headings_to_tree(headings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Nest the flat ``level`` list. A level that skips (H1 then H3) becomes a child of the H1."""
    root: list[dict[str, Any]] = []
    stack: list[tuple[int, list[dict[str, Any]]]] = [(0, root)]
    for heading in headings:
        level = int(heading["level"])
        while len(stack) > 1 and stack[-1][0] >= level:
            stack.pop()
        node = {
            "title": heading["title"], "page": heading["page"], "view": "xyz",
            "top": heading.get("top"), "left": None, "zoom": None,
            "open": level == 1, "bold": False, "italic": False, "color": None,
            "external": None, "action_ref": None, "children": [],
        }
        stack[-1][1].append(node)
        stack.append((level, node["children"]))
    return root


def propose_tree(source: Source, pages: str = "all", max_levels: int = 3) -> dict[str, Any]:
    found = detect_headings(source, pages, max_levels)
    tree = headings_to_tree(found["headings"])
    return {
        "bookmarks": tree, "count": len(found["headings"]), "body_size": found["body_size"],
        "pages_scanned": found["pages_scanned"],
    }


EXISTING = "Bu PDF'te zaten yer imi var; üzerine yazmak için seçeneği işaretleyin."


def auto_bookmarks(
    source: Source,
    max_levels: int = 3,
    *,
    replace: bool = False,
    show_on_open: bool | None = True,
    allow_breaking_signatures: bool = False,
    spool: bool = False,
):
    """Detect the headings and write them as the bookmarks (batch "bookmarks-auto"). A file that
    already has bookmarks is refused unless ``replace``. Returns ``(pdf, report)``."""
    from . import bookmarks_service, engine

    if not replace:
        with engine.open_pdf(source) as pdf:
            if bookmarks_service.read_tree(pdf):
                raise PdfToolError(EXISTING)
    proposal = propose_tree(source, "all", max_levels)
    return bookmarks_service.save_bookmarks(
        source, proposal["bookmarks"], show_on_open=show_on_open,
        allow_breaking_signatures=allow_breaking_signatures, spool=spool,
    )
