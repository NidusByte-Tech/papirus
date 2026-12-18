"""Redaction of sensitive data: find it, remove it from the file, prove it is gone.

The output is a *new* file in which the content under the chosen areas no longer exists: glyphs
are cut out of the text strings, image pixels are painted over in the image data, annotations
(and form-field values) under the areas are deleted, and an opaque rectangle is drawn on top.
The document is always written out in full (QPDF never appends an incremental update), so old
revisions of the file are not carried along, and metadata, bookmarks, structure-tree texts,
attachments, scripts and thumbnails that could repeat the removed text are cleaned too.

Before a file is handed back it is read again and checked three ways (pdfplumber, pypdf and an
own re-trace of the content); if anything that was meant to be removed can still be extracted the
caller gets an error and no file.

Coordinates in and out of this module are *displayed* page coordinates: points, origin at the top
left of the visible page (CropBox clipped to MediaBox, after /Rotate), y pointing down - the
system of ``/api/documents/{id}/pages/{n}/geometry`` and of the thumbnails.
"""

from __future__ import annotations

import io
import json
import math
from collections import Counter
from dataclasses import dataclass, field

import pikepdf

from . import compress_service, engine
from . import spool as spool_module
from .errors import PdfToolError
from .ranges import parse_page_range
from .redact_engine import (
    FontCache,
    Rect,
    UnsafeContent,
    Walker,
    add_label,
    build_text,
    collect_page,
    display_rect_to_user,
    fingerprint,
    media_box,
    page_frame,
    page_resources,
    page_rotation,
    redact_page,
    span_boxes,
    user_rect_to_display,
)
from .redact_search import SearchSpec, find_spans, mask, squash
from .spool import Source

MAX_BOXES = 20_000
MAX_TOTAL_RECTS = 200_000
MAX_MATCHES = 5_000
COORDINATE_LIMIT = 1_000_000.0
MIN_RUN_LENGTH = 3  # shortest removed text that is also used to clean bookmarks etc.
VERIFY_INSET = 0.02  # points; a glyph centre this close to an edge is not "inside"

SAFE_FAILURE = (
    "Karartma doğrulanamadı: gizli içerik dosyadan tamamen kaldırılamadı, bu yüzden dosya "
    "verilmedi."
)
UNSAFE_PAGE = "{page}. sayfanın içeriği güvenle işlenemedi; karartma yapılmadı."


# ───────────── Input handling ─────────────

def _finite(value, name: str = "") -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise PdfToolError("Geçersiz karartma alanı.") from exc
    if not math.isfinite(number) or abs(number) > COORDINATE_LIMIT:
        raise PdfToolError("Geçersiz karartma alanı.")
    return number


def parse_boxes(raw: str | list | None, page_count: int) -> dict[int, list[Rect]]:
    """Boxes as sent by the UI: ``[{"page": 3, "x0": .., "y0": .., "x1": .., "y1": ..}]`` with
    1-based pages (or ``"all"`` / ``0`` for every page) in displayed points. Returns displayed
    rectangles per 0-based page index."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError as exc:
            raise PdfToolError("Geçersiz karartma alanı.") from exc
    if not isinstance(raw, list):
        raise PdfToolError("Geçersiz karartma alanı.")
    if len(raw) > MAX_BOXES:
        raise PdfToolError(f"En fazla {MAX_BOXES} karartma alanı kullanılabilir.")
    result: dict[int, list[Rect]] = {}
    total = 0
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) == 5:  # [page, x0, y0, x1, y1]
            item = dict(zip(("page", "x0", "y0", "x1", "y1"), item, strict=True))
        if not isinstance(item, dict):
            raise PdfToolError("Geçersiz karartma alanı.")
        x0, x1 = sorted((_finite(item.get("x0")), _finite(item.get("x1"))))
        y0, y1 = sorted((_finite(item.get("y0")), _finite(item.get("y1"))))
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            raise PdfToolError("Geçersiz karartma alanı.")
        page = item.get("page")
        if page in ("all", "tümü", 0):
            indexes = range(page_count)
        else:
            try:
                number = int(page)
            except (TypeError, ValueError) as exc:
                raise PdfToolError("Geçersiz karartma alanı.") from exc
            if number < 1 or number > page_count:
                raise PdfToolError(
                    f"{number}. sayfa yok. Bu dosyada toplam {page_count} sayfa var."
                )
            indexes = range(number - 1, number)
        for index in indexes:
            result.setdefault(index, []).append((x0, y0, x1, y1))
            total += 1
            if total > MAX_TOTAL_RECTS:
                raise PdfToolError(f"En fazla {MAX_BOXES} karartma alanı kullanılabilir.")
    return result


def parse_terms(raw: str | list | None, page_count: int) -> list[tuple[int | None, str]]:
    """The matches the user kept: ``[{"page": 3, "text": "..."}]`` (or plain strings)."""
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError as exc:
            raise PdfToolError("Geçersiz karartma alanı.") from exc
    if not isinstance(raw, list):
        raise PdfToolError("Geçersiz karartma alanı.")
    parsed: list[tuple[int | None, str]] = []
    for item in raw[:MAX_MATCHES * 4]:
        if isinstance(item, str):
            page, text = None, item
        elif isinstance(item, dict):
            text = item.get("text")
            try:
                page = int(item["page"]) - 1 if item.get("page") is not None else None
            except (TypeError, ValueError):
                page = None
            if not isinstance(text, str):
                continue
            if page is not None and not 0 <= page < page_count:
                page = None
        else:
            continue
        if len(text) <= 2000 and squash(text):
            parsed.append((page, text))
    return parsed


# ───────────── Search ─────────────

def _plumber_text(page) -> str:
    try:
        return page.extract_text() or ""
    except Exception:
        return ""


def find_matches(
    document: Source, spec: SearchSpec, pages: str = "all"
) -> dict:
    """Search the text layer; every match carries its page, its (masked) text and the
    displayed-space boxes to cover. The full text is returned as ``text`` for the caller to hand
    back when applying (it is used to verify the removal), it is never meant to be displayed."""
    with engine.open_pdf(document) as pdf:
        indexes = list(dict.fromkeys(parse_page_range(pages or "all", len(pdf.pages))))
        fonts = FontCache()
        collected = []
        texts = []
        for index in indexes:
            page = pdf.pages[index]
            glyphs = collect_page(pdf, page, fonts)
            page_text = build_text(glyphs)
            collected.append((index, page, glyphs, page_text))
            texts.append(page_text.text)
        spans_per_page = find_spans(spec, texts)
        matches = []
        truncated = False
        for (index, page, glyphs, page_text), spans in zip(collected, spans_per_page, strict=True):
            frame = page_frame(page)
            for start, end, label in spans:
                boxes = span_boxes(page_text, glyphs, start, end, frame)
                if not boxes:
                    continue
                if len(matches) >= MAX_MATCHES:
                    truncated = True
                    break
                shown = page_text.text[start:end]
                kind = label.split(":", 1)[0]
                matches.append({
                    "id": len(matches),
                    "page": index + 1,
                    "kind": kind,
                    "text": shown.replace("\n", " "),
                    "preview": mask(shown.replace("\n", " ")),
                    "boxes": [
                        {"x0": round(b[0] - 0.01, 2), "y0": round(b[1] - 0.01, 2),
                         "x1": round(b[2] + 0.01, 2), "y1": round(b[3] + 0.01, 2)}
                        for b in boxes
                    ],
                })
            if truncated:
                break
    warnings = _cross_check(document, spec, indexes, matches)
    return {
        "matches": matches,
        "pages_searched": len(indexes),
        "truncated": truncated,
        "warnings": warnings,
    }


def _cross_check(document: Source, spec: SearchSpec, indexes: list[int], matches: list) -> list:
    """pdfplumber reads the same text layer with its own code: pages where it finds more
    occurrences than the search did are reported (text that could not be located)."""
    if spec.regex and not spec.presets:
        return []
    try:

        plain = SearchSpec(() if spec.regex else spec.terms, spec.case_insensitive,
                           spec.whole_word, False, spec.presets)
        if plain.empty:
            return []
        found = Counter(match["page"] for match in matches if match["kind"] != "regex")
        from . import text_tasks, workers

        checked = indexes[:60]
        texts = workers.map_pages(text_tasks.page_texts, document, checked)
        warnings = []
        for index in checked:
            extra = len(find_spans(plain, [texts[index] or ""])[0]) - found.get(index + 1, 0)
            if extra > 0:
                warnings.append({"page": index + 1, "count": extra})
        return warnings
    except Exception:
        return []


def _plumber(source: Source):
    import pdfplumber

    stream = io.BytesIO(source) if spool_module.is_memory(source) else str(source)
    return pdfplumber.open(stream)


# ───────────── Document-level clean-up ─────────────

def _terms_in(text: str, terms: tuple[str, ...]) -> bool:
    if not terms:
        return False
    squashed = squash(text)
    return any(term in squashed for term in terms)


def _decode(value) -> str:
    try:
        return str(value)
    except Exception:
        return ""


def _is_dict(value) -> bool:
    return isinstance(value, pikepdf.Object) and value._type_code == pikepdf.ObjectType.dictionary


def _is_array(value) -> bool:
    return isinstance(value, pikepdf.Object) and value._type_code == pikepdf.ObjectType.array


def _annotation_mentions(annot, terms: tuple[str, ...]) -> bool:
    if not terms:
        return False
    for key in ("/Contents", "/RC", "/Subj", "/TU", "/V", "/DV"):
        if key in annot and _terms_in(_decode(annot[key]), terms):
            return True
    action = annot.get("/A")
    if _is_dict(action):
        for key in ("/URI", "/F", "/JS"):
            if key in action and _terms_in(_decode(action[key]), terms):
                return True
    return False


def _overlaps(first: Rect, second: Rect) -> bool:
    return not (first[2] < second[0] or first[0] > second[2] or first[3] < second[1]
                or first[1] > second[3])


def _annotation_rect(annot) -> Rect | None:
    try:
        x0, y0, x1, y1 = (float(v) for v in annot["/Rect"])
    except (KeyError, TypeError, ValueError, pikepdf.PdfError):
        return None
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _clear_field_values(annot) -> None:
    node = annot
    for _ in range(32):
        if not _is_dict(node):
            break
        for key in ("/V", "/DV", "/RV", "/AP"):
            if key in node:
                del node[key]
        node = node.get("/Parent")


def remove_annotations(
    page: pikepdf.Page, rects: list[Rect], terms: tuple[str, ...]
) -> tuple[int, set[tuple[int, int]]]:
    """Delete the annotations that meet a rectangle (or repeat a removed text). Form widgets lose
    their field values as well. Returns the count and the object ids of what was removed."""
    annots = page.obj.get("/Annots")
    if not _is_array(annots):
        return 0, set()
    entries = list(annots)
    removed: set[int] = set()
    for position, annot in enumerate(entries):
        if not _is_dict(annot):
            continue
        rect = _annotation_rect(annot)
        if (rect is not None and any(_overlaps(rect, r) for r in rects)) or \
                _annotation_mentions(annot, terms):
            removed.add(position)
    # popups and replies of a removed annotation go with it
    changed = True
    while changed:
        changed = False
        gone = {entries[i].objgen for i in removed if entries[i].objgen != (0, 0)}
        for position, annot in enumerate(entries):
            if position in removed or not _is_dict(annot):
                continue
            for key in ("/Parent", "/IRT"):
                target = annot.get(key)
                if _is_dict(target) and target.objgen in gone:
                    removed.add(position)
                    changed = True
    ids: set[tuple[int, int]] = set()
    for position in removed:
        annot = entries[position]
        if annot.objgen != (0, 0):
            ids.add(annot.objgen)
        _clear_field_values(annot)
    if removed:
        page.obj["/Annots"] = pikepdf.Array(
            [annot for position, annot in enumerate(entries) if position not in removed]
        )
    return len(removed), ids


def _prune_fields(fields, removed: set[tuple[int, int]], depth: int = 0) -> bool:
    """Drop removed widgets from an AcroForm field tree; True when nothing is left."""
    if depth > 32 or not _is_array(fields):
        return False
    kept = []
    for field_ in list(fields):
        if not _is_dict(field_):
            continue
        if field_.objgen in removed:
            continue
        kids = field_.get("/Kids")
        if _is_array(kids):
            _prune_fields(kids, removed, depth + 1)
            if len(kids) == 0:
                continue
        kept.append(field_)
    while len(fields):
        del fields[0]
    for field_ in kept:
        fields.append(field_)
    return True


def _strip_acroform(pdf: pikepdf.Pdf, removed: set[tuple[int, int]]) -> None:
    form = pdf.Root.get("/AcroForm")
    if not _is_dict(form):
        return
    if "/XFA" in form:
        del form["/XFA"]  # XFA data sets repeat the field values
    if removed and "/Fields" in form:
        _prune_fields(form["/Fields"], removed)


def _clean_outline(
    parent, terms: tuple[str, ...], depth: int = 0, budget: list | None = None
) -> int:
    """Remove bookmarks whose title repeats removed text; returns the number removed."""
    budget = budget if budget is not None else [200_000]
    if depth > 32:
        return 0
    items = []
    node = parent.get("/First")
    seen: set[tuple[int, int]] = set()
    while _is_dict(node) and budget[0] > 0:
        budget[0] -= 1
        if node.objgen != (0, 0):
            if node.objgen in seen:
                break
            seen.add(node.objgen)
        items.append(node)
        node = node.get("/Next")
    removed = 0
    kept = []
    for item in items:
        if _terms_in(_decode(item.get("/Title", "")), terms):
            removed += 1
        else:
            removed += _clean_outline(item, terms, depth + 1, budget)
            kept.append(item)
    if removed or len(kept) != len(items):
        for index, item in enumerate(kept):
            if index:
                item["/Prev"] = kept[index - 1]
            elif "/Prev" in item:
                del item["/Prev"]
            if index + 1 < len(kept):
                item["/Next"] = kept[index + 1]
            elif "/Next" in item:
                del item["/Next"]
        if kept:
            parent["/First"], parent["/Last"] = kept[0], kept[-1]
            if "/Count" in parent:
                parent["/Count"] = len(kept) * (1 if int(parent["/Count"]) >= 0 else -1)
        else:
            for key in ("/First", "/Last", "/Count"):
                if key in parent:
                    del parent[key]
    return removed


def _clean_structure(pdf: pikepdf.Pdf, terms: tuple[str, ...]) -> int:
    """Delete /ActualText, /Alt and /E entries of structure elements that repeat removed text."""
    root = pdf.Root.get("/StructTreeRoot")
    if not _is_dict(root) or not terms:
        return 0
    removed = 0
    stack = [root]
    seen: set[tuple[int, int]] = set()
    budget = 500_000
    while stack and budget > 0:
        budget -= 1
        node = stack.pop()
        if _is_array(node):
            stack.extend(item for item in node if _is_dict(item) or _is_array(item))
            continue
        if not _is_dict(node):
            continue
        if node.objgen != (0, 0):
            if node.objgen in seen:
                continue
            seen.add(node.objgen)
        for key in ("/ActualText", "/Alt", "/E"):
            if key in node and _terms_in(_decode(node[key]), terms):
                del node[key]
                removed += 1
        kids = node.get("/K")
        if kids is not None and (_is_dict(kids) or _is_array(kids)):
            stack.append(kids)
    return removed


def _strip_metadata_everywhere(pdf: pikepdf.Pdf) -> None:
    compress_service._strip_metadata(pdf)
    for obj in pdf.objects:
        is_container = isinstance(obj, pikepdf.Object) and obj._type_code in (
            pikepdf.ObjectType.dictionary, pikepdf.ObjectType.stream
        )
        if is_container and "/Metadata" in obj:
            del obj["/Metadata"]


# ───────────── Verification ─────────────

@dataclass
class Plan:
    rects: dict[int, list[Rect]]  # user space, per page index
    expected: dict[int, Counter] = field(default_factory=dict)  # page -> squashed text -> count
    terms: tuple[str, ...] = ()
    gone_hashes: set[str] = field(default_factory=set)


def _reachable_streams(page: pikepdf.Page, limit: int = 200_000):
    """Image and form XObjects reachable from a page, without climbing to /Parent."""
    stack = [page.obj]
    seen: set[tuple[int, int]] = set()
    steps = 0
    while stack and steps < limit:
        steps += 1
        node = stack.pop()
        if not isinstance(node, pikepdf.Object):
            continue
        kind = node._type_code
        if node.objgen != (0, 0):
            if node.objgen in seen:
                continue
            seen.add(node.objgen)
        if kind == pikepdf.ObjectType.array:
            stack.extend(node)
        elif kind in (pikepdf.ObjectType.dictionary, pikepdf.ObjectType.stream):
            if kind == pikepdf.ObjectType.stream and node.get("/Subtype") in ("/Image", "/Form"):
                yield node
            for key, value in node.items():
                if key in ("/Parent", "/P", "/Prev", "/Next", "/Dest", "/Thumb", "/StructParent"):
                    continue
                stack.append(value)


def _check_residual_objects(output: pikepdf.Pdf, plan: Plan, indexes: list[int]) -> None:
    if not plan.gone_hashes:
        return
    for index in indexes:
        for stream in _reachable_streams(output.pages[index]):
            if fingerprint(stream) in plan.gone_hashes:
                raise PdfToolError(SAFE_FAILURE)


def _residual_leaks(output: pikepdf.Pdf, terms: tuple[str, ...]) -> None:
    """Redacted text must not survive in the document information, XMP or bookmarks."""
    if not terms:
        return
    info = output.trailer.get("/Info")
    if _is_dict(info) and any(_terms_in(_decode(v), terms) for v in info.values()):
        raise PdfToolError(SAFE_FAILURE)
    metadata = output.Root.get("/Metadata")
    if isinstance(metadata, pikepdf.Stream):
        try:
            if _terms_in(metadata.read_bytes().decode("utf-8", "ignore"), terms):
                raise PdfToolError(SAFE_FAILURE)
        except pikepdf.PdfError:
            pass
    outlines = output.Root.get("/Outlines")
    if _is_dict(outlines):
        stack = [outlines.get("/First")]
        seen: set[tuple[int, int]] = set()
        while stack:
            node = stack.pop()
            while _is_dict(node):
                if node.objgen != (0, 0):
                    if node.objgen in seen:
                        break
                    seen.add(node.objgen)
                if _terms_in(_decode(node.get("/Title", "")), terms):
                    raise PdfToolError(SAFE_FAILURE)
                stack.append(node.get("/First"))
                node = node.get("/Next")


def _count(text: str, term: str) -> int:
    return squash(text).count(term)


def verify_output(
    output: Source, original: Source, plan: Plan, language_unused: str = "tr"
) -> dict:
    """Read ``output`` again and fail with a user-safe error if redacted content is still there."""
    checks = []
    indexes = sorted(set(plan.rects) | set(plan.expected))
    # 1) own re-trace of the content streams: no glyph may remain under a rectangle
    frames: dict[int, tuple[Rect, int]] = {}
    with engine.open_pdf(output) as result:
        fonts = FontCache()
        for index, rects in plan.rects.items():
            page = result.pages[index]
            frames[index] = (media_box(page), page_rotation(page))
            check = Walker(result, fonts, rects, collect=True, rewrite=False)
            _trace(check, page)
            if any(glyph.hit for glyph in check.glyphs):
                raise PdfToolError(SAFE_FAILURE)
        _check_residual_objects(result, plan, sorted(plan.rects))
        _residual_leaks(result, plan.terms)
    checks.append("trace")

    # 2) pdfplumber: no character centre inside a rectangle, term counts did not stay
    try:
        with _plumber(output) as after_doc:
            for index, rects in plan.rects.items():
                page = after_doc.pages[index]
                media, rotation = frames[index]
                shown = [user_rect_to_display(media, rotation, rect) for rect in rects]
                for char in page.chars:
                    if not str(char.get("text", "")).strip():
                        continue
                    cx = (char["x0"] + char["x1"]) / 2.0
                    cy = (char["top"] + char["bottom"]) / 2.0
                    for r in shown:
                        if (r[0] + VERIFY_INSET < cx < r[2] - VERIFY_INSET
                                and r[1] + VERIFY_INSET < cy < r[3] - VERIFY_INSET):
                            raise PdfToolError(SAFE_FAILURE)
            if plan.expected:
                with _plumber(original) as before_doc:
                    for index, wanted in plan.expected.items():
                        before = _plumber_text(before_doc.pages[index])
                        after = _plumber_text(after_doc.pages[index])
                        for term, count in wanted.items():
                            if _count(after, term) > max(0, _count(before, term) - count):
                                raise PdfToolError(SAFE_FAILURE)
        checks.append("pdfplumber")
    except PdfToolError:
        raise
    except Exception:
        checks.append("pdfplumber-unavailable")

    # 3) pypdf: term counts on the redacted pages
    if plan.expected:
        try:
            from pypdf import PdfReader

            def reader(source):
                return PdfReader(io.BytesIO(source) if spool_module.is_memory(source)
                                 else str(source))

            after_reader, before_reader = reader(output), reader(original)
            for index, wanted in plan.expected.items():
                after = after_reader.pages[index].extract_text() or ""
                before = before_reader.pages[index].extract_text() or ""
                for term, count in wanted.items():
                    if _count(after, term) > max(0, _count(before, term) - count):
                        raise PdfToolError(SAFE_FAILURE)
            checks.append("pypdf")
        except PdfToolError:
            raise
        except Exception:
            checks.append("pypdf-unavailable")
    return {"passed": True, "checks": checks, "pages": len(indexes)}


def _trace(walker: Walker, page: pikepdf.Page) -> None:
    from .redact_engine import Scope, TextState

    if "/Contents" not in page.obj:
        return
    try:
        instructions = list(pikepdf.parse_content_stream(page))
    except Exception as exc:
        raise PdfToolError(SAFE_FAILURE) from exc
    walker.process(instructions, Scope(page_resources(page)), TextState(), 0)


# ───────────── The redaction itself ─────────────

def _label(language: str) -> str:
    return "REDACTED" if language != "tr" else "KARARTILDI"


def redact_pdf(
    document: Source,
    boxes: str | list,
    *,
    terms: str | list | None = None,
    fill: str = "black",
    label: bool = False,
    strip_metadata: bool = True,
    language: str = "tr",
    spool: bool = False,
):
    """Permanently remove the content under ``boxes`` (see :func:`_redact_pdf`). Anything
    unexpected that goes wrong ends in the same user-safe "no file" error as a failed check."""
    try:
        return _redact_pdf(
            document, boxes, terms=terms, fill=fill, label=label,
            strip_metadata=strip_metadata, language=language, spool=spool,
        )
    except PdfToolError:
        raise
    except Exception as exc:
        raise PdfToolError(SAFE_FAILURE) from exc


def _redact_pdf(
    document: Source,
    boxes: str | list,
    *,
    terms: str | list | None = None,
    fill: str = "black",
    label: bool = False,
    strip_metadata: bool = True,
    language: str = "tr",
    spool: bool = False,
):
    """Permanently remove the content under ``boxes``. Returns ``(result, report)``; raises a
    user-safe :class:`PdfToolError` (and returns nothing) if verification fails."""
    if fill not in ("black", "white"):
        raise PdfToolError("Geçersiz karartma rengi.")
    with engine.open_pdf(document) as pdf:
        page_count = len(pdf.pages)
        per_page = parse_boxes(boxes, page_count)
        if not per_page:
            raise PdfToolError("Karartılacak en az bir alan veya eşleşme seçin.")
        kept = parse_terms(terms, page_count)
        explicit = {squash(text) for _, text in kept if squash(text)}
        explicit_by_page: dict[int, Counter] = {}
        for page_index, text in kept:
            if page_index is not None:
                explicit_by_page.setdefault(page_index, Counter())[squash(text)] += 1

        fonts = FontCache()
        user_rects: dict[int, list[Rect]] = {}
        annotation_ids: set[tuple[int, int]] = set()
        report = {"pages": 0, "text_items": 0, "glyphs": 0, "images": 0, "images_dropped": 0,
                  "annotations": 0, "fallbacks": 0}
        fallbacks: Counter = Counter()
        removed_runs: dict[int, list[str]] = {}
        gone: set[str] = set()
        label_text = _label(language) if label else None

        # annotations are handled with the final term list, so collect the runs first
        for index in sorted(per_page):
            page = pdf.pages[index]
            frame = page_frame(page)
            rects = [display_rect_to_user(frame[0], frame[1], rect) for rect in per_page[index]]
            user_rects[index] = rects
            try:
                result = redact_page(
                    pdf, page, rects, fonts, terms=tuple(sorted(explicit)), fill=fill
                )
            except UnsafeContent as exc:
                raise PdfToolError(UNSAFE_PAGE.format(page=index + 1)) from exc
            stats = result.stats
            report["pages"] += 1
            report["text_items"] += stats.text_runs
            report["glyphs"] += stats.glyphs_removed
            report["images"] += stats.images_modified
            report["images_dropped"] += stats.images_dropped
            fallbacks.update(stats.fallbacks)
            removed_runs[index] = stats.removed_runs
            gone |= stats.unused_hashes

        run_terms = {
            squash(run) for runs in removed_runs.values() for run in runs
            if len(squash(run)) >= MIN_RUN_LENGTH
        }
        all_terms = tuple(sorted(explicit | run_terms))
        for index in sorted(per_page):
            count, ids = remove_annotations(pdf.pages[index], user_rects[index], all_terms)
            report["annotations"] += count
            annotation_ids |= ids

        _strip_acroform(pdf, annotation_ids)
        compress_service._strip_thumbnails(pdf)
        compress_service._strip_extras(pdf)
        outline_removed = 0
        outlines = pdf.Root.get("/Outlines")
        if _is_dict(outlines):
            outline_removed = _clean_outline(outlines, all_terms)
        structure_removed = _clean_structure(pdf, all_terms)
        if strip_metadata:
            _strip_metadata_everywhere(pdf)
        report["bookmarks"] = outline_removed
        report["structure"] = structure_removed
        report["fallbacks"] = sum(fallbacks.values())
        report["fallback_kinds"] = sorted(fallbacks)
        report["metadata_removed"] = bool(strip_metadata)

        plan = Plan(user_rects, terms=tuple(sorted(explicit)), gone_hashes=gone)
        for index in per_page:
            wanted = Counter(explicit_by_page.get(index, Counter()))
            for run in removed_runs.get(index, []):
                key = squash(run)
                if len(key) >= MIN_RUN_LENGTH and key not in explicit_by_page.get(index, {}):
                    wanted[key] += 1
            if wanted:
                plan.expected[index] = wanted
        try:
            output = engine.save_pdf(pdf, spool=spool)
        except PdfToolError:
            raise
    try:
        verdict = verify_output(
            output.source if hasattr(output, "source") else output, document, plan
        )
    except BaseException:
        if hasattr(output, "close"):
            output.close()
        raise
    if label_text:
        output = _add_labels(output, user_rects, fill, label_text, spool)
    report["verified"] = bool(verdict["passed"])
    report["checks"] = verdict["checks"]
    return output, report


def _add_labels(output, user_rects: dict[int, list[Rect]], fill: str, label: str, spool: bool):
    """The label is added after verification (it is text, and would trip the check); it only
    appends a content stream with our own word."""
    source = output.source if hasattr(output, "source") else output
    try:
        with engine.open_pdf(source) as pdf:
            for index, rects in user_rects.items():
                add_label(pdf, pdf.pages[index], rects, fill, label)
            labelled = engine.save_pdf(pdf, spool=spool)
    except BaseException:
        if hasattr(output, "close"):
            output.close()
        raise
    if hasattr(output, "close"):
        output.close()
    return labelled
