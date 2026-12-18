"""Compare two PDFs (roadmap #23): words, pages and pixels.

Text: the words of every selected page are read with pdfplumber (content-stream order) and the
two documents are compared as ONE word sequence with ``difflib`` - so text that was only
re-wrapped or moved to another page produces no change. Each difference is mapped back to its
pages and to line boxes (displayed points, origin top left of the page). Pages are paired from
the words both versions share (a monotone majority match; leftovers between two anchors are paired
by position); pages with no partner are reported as added / removed instead of as hundreds of words.

Visual: matched page pairs are rendered with PDFium (default 100 dpi) and compared with NumPy; the
differing pixels are grouped into boxes morphologically (``compare_tasks.changed_regions``). In
``both`` mode, boxes that only repeat a text change are dropped so yellow means "looks different
but the words are the same" (a moved or replaced picture, colours, lines).

Page work (word extraction, rendering and diffing) goes through the worker pool from 8 pages.
"""

from __future__ import annotations

import difflib
import io
import unicodedata
from contextlib import ExitStack
from dataclasses import dataclass

import pikepdf

from . import compare_tasks, engine, fonts, workers
from . import spool as spool_module
from .errors import PdfToolError
from .preview import PDFIUM_LOCK
from .ranges import parse_page_range
from .sign_visual import displayed_to_user_rect
from .spool import Source

MODES = {"text", "visual", "both"}
INVALID_MODE = "Geçersiz karşılaştırma modu seçildi."
TOO_LARGE = "Belgeler karşılaştırmak için çok büyük; sayfa aralığını daraltın."
NOTHING_TO_COMPARE = "Karşılaştırılacak sayfa bulunamadı."
MAX_WORDS = 600_000
REFLOW_SHARE = 0.8  # share of a page's words found in the other version
MAX_CHANGES = 3000
MAX_BOXES = 150
SNIPPET = 240


@dataclass
class _Page:
    index: int  # 0-based page of the document
    width: float
    height: float
    words: list[tuple[str, float, float, float, float]]


def _select(expression: str, count: int, other: int) -> list[int]:
    """The pages of a document the range selects; a range beyond its end is clipped."""
    text = (expression or "all").strip()
    chosen = parse_page_range(text, max(count, other))
    return sorted({index for index in chosen if index < count})


def _page_count(source: Source) -> int:
    with engine.open_pdf(source) as pdf:
        return len(pdf.pages)


def _fan_out(func, items: list, sources: list[Source], *extra, lock=None) -> list:
    parallel = workers.should_parallelize(len(items))
    chunks = workers.split_chunks(items, workers.worker_count() if parallel else 1)
    with ExitStack() as stack:
        args = []
        for source in sources:
            if parallel:
                args.append(str(stack.enter_context(spool_module.as_path(source))))
            else:
                args.append(source if spool_module.is_memory(source) else str(source))
        batches = workers.run_chunks(
            func, chunks, *args, *extra, parallel=parallel, serial_lock=lock
        )
    return [entry for batch in batches for entry in batch]


def _read_pages(source: Source, indexes: list[int]) -> list[_Page]:
    if not indexes:
        return []
    found = _fan_out(compare_tasks.extract_words, indexes, [source])
    found.sort(key=lambda entry: entry[0])
    return [_Page(index, width, height, words) for index, width, height, words in found]


# ───────────── Page pairing ─────────────

def _pair_pages(
    old_pages: list[_Page], new_pages: list[_Page], page_of_a: list[int], page_of_b: list[int],
    equal_blocks: list[tuple[int, int, int]],
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """``(pairs, removed, added)`` as positions in ``old_pages`` / ``new_pages``."""
    counts: dict[tuple[int, int], int] = {}
    for i1, j1, size in equal_blocks:
        for step in range(size):
            key = (page_of_b[j1 + step], page_of_a[i1 + step])
            counts[key] = counts.get(key, 0) + 1
    best: dict[int, tuple[int, int]] = {}  # new position -> (count, old position)
    for (new_pos, old_pos), count in counts.items():
        if count > best.get(new_pos, (0, 0))[0]:
            best[new_pos] = (count, old_pos)
    anchors: list[tuple[int, int]] = []
    last_old = -1
    for new_pos in sorted(best):
        count, old_pos = best[new_pos]
        words = len(new_pages[new_pos].words)
        if old_pos > last_old and count >= max(1, 0.3 * words):
            anchors.append((old_pos, new_pos))
            last_old = old_pos
    pairs = list(anchors)
    removed: list[int] = []
    added: list[int] = []
    boundaries = [(-1, -1), *anchors, (len(old_pages), len(new_pages))]
    for (o1, n1), (o2, n2) in zip(boundaries, boundaries[1:], strict=False):
        old_gap, new_gap = list(range(o1 + 1, o2)), list(range(n1 + 1, n2))
        shared = min(len(old_gap), len(new_gap))
        pairs.extend(zip(old_gap[:shared], new_gap[:shared], strict=True))
        removed.extend(old_gap[shared:])
        added.extend(new_gap[shared:])
    # A page without a partner whose words all appear elsewhere was only re-flowed (the text moved
    # to other pages): it is neither added nor removed.
    shared_new: dict[int, int] = {}
    shared_old: dict[int, int] = {}
    for (new_pos, old_pos), count in counts.items():
        shared_new[new_pos] = shared_new.get(new_pos, 0) + count
        shared_old[old_pos] = shared_old.get(old_pos, 0) + count
    for new_pos in list(added):
        words = len(new_pages[new_pos].words)
        if words and shared_new.get(new_pos, 0) >= REFLOW_SHARE * words and new_pos in best:
            added.remove(new_pos)
            pairs.append((best[new_pos][1], new_pos))
    for old_pos in list(removed):
        words = len(old_pages[old_pos].words)
        if words and shared_old.get(old_pos, 0) >= REFLOW_SHARE * words:
            removed.remove(old_pos)
    pairs.sort(key=lambda pair: pair[1])
    return pairs, removed, added


# ───────────── Text changes ─────────────

def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _line_boxes(words: list[tuple]) -> list[list[float]]:
    boxes: list[list[float]] = []
    for _text, x0, top, x1, bottom in words:
        if boxes:
            last = boxes[-1]
            height = max(bottom - top, 1.0)
            near = 0.4 * height + 1
            if abs(top - last[1]) <= near and abs(bottom - last[3]) <= near \
                    and x0 - last[2] < height * 2 and x1 >= last[0]:
                last[0], last[1] = min(last[0], x0), min(last[1], top)
                last[2], last[3] = max(last[2], x1), max(last[3], bottom)
                continue
        boxes.append([x0, top, x1, bottom])
    return [[round(value, 2) for value in box] for box in boxes[:MAX_BOXES]]


def _parts(flat: list[tuple[int, tuple]], lo: int, hi: int, skip: set[int], pages: list[_Page]):
    """Changed words ``flat[lo:hi]`` grouped by page: [{page, boxes, text}]."""
    parts: list[dict] = []
    current: list[tuple] = []
    current_page = None
    groups: list[tuple[int, list[tuple]]] = []
    for position, word in flat[lo:hi]:
        if position in skip:
            continue
        if position != current_page:
            current, current_page = [], position
            groups.append((position, current))
        current.append(word)
    for position, words in groups:
        parts.append({
            "page": pages[position].index + 1,
            "boxes": _line_boxes(words),
            "text": " ".join(word[0] for word in words)[:SNIPPET],
        })
    return parts


def _text_changes(old_pages, new_pages, skip_old: set[int], skip_new: set[int]):
    flat_old = [(pos, word) for pos, page in enumerate(old_pages) for word in page.words]
    flat_new = [(pos, word) for pos, page in enumerate(new_pages) for word in page.words]
    if len(flat_old) + len(flat_new) > MAX_WORDS:
        raise PdfToolError(TOO_LARGE)
    table: dict[str, int] = {}
    a = [table.setdefault(_norm(word[0]), len(table)) for _pos, word in flat_old]
    b = [table.setdefault(_norm(word[0]), len(table)) for _pos, word in flat_new]
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=len(a) + len(b) > 60_000)
    equal = [(i1, j1, i2 - i1) for tag, i1, i2, j1, _j2 in matcher.get_opcodes() if tag == "equal"]
    return flat_old, flat_new, matcher.get_opcodes(), equal


# ───────────── Main entry ─────────────

def compare_pdfs(
    old: Source,
    new: Source,
    mode: str = "both",
    pages: str = "all",
    *,
    dpi: int = 100,
    tolerance: int = 40,
) -> dict:
    """Compare ``old`` with ``new``; the result is the JSON report of ``/api/compare``."""
    if mode not in MODES:
        raise PdfToolError(INVALID_MODE)
    dpi = max(50, min(int(dpi), 200))
    tolerance = max(0, min(int(tolerance), 255))
    old_count, new_count = _page_count(old), _page_count(new)
    old_selected = _select(pages, old_count, new_count)
    new_selected = _select(pages, new_count, old_count)
    if not old_selected and not new_selected:
        raise PdfToolError(NOTHING_TO_COMPARE)
    old_pages = _read_pages(old, old_selected)
    new_pages = _read_pages(new, new_selected)
    flat_old, flat_new, opcodes, equal = _text_changes(old_pages, new_pages, set(), set())
    page_of_a = [pos for pos, _word in flat_old]
    page_of_b = [pos for pos, _word in flat_new]
    pairs, removed, added = _pair_pages(old_pages, new_pages, page_of_a, page_of_b, equal)

    changes: list[dict] = []

    def add(kind: str, old_parts: list, new_parts: list, **extra) -> None:
        changes.append({"kind": kind, "old": old_parts, "new": new_parts, **extra})

    if mode in ("text", "both"):
        skip_old, skip_new = set(removed), set(added)
        for tag, i1, i2, j1, j2 in opcodes:
            if tag == "equal":
                continue
            old_parts = _parts(flat_old, i1, i2, skip_old, old_pages)
            new_parts = _parts(flat_new, j1, j2, skip_new, new_pages)
            if not old_parts and not new_parts:
                continue
            kind = "changed" if old_parts and new_parts else (
                "deleted" if old_parts else "inserted"
            )
            add(kind, old_parts, new_parts)
            if len(changes) >= MAX_CHANGES:
                break
    for position in removed:
        add("page_removed", [{"page": old_pages[position].index + 1, "boxes": [], "text": ""}], [])
    for position in added:
        add("page_added", [], [{"page": new_pages[position].index + 1, "boxes": [], "text": ""}])

    size_changed = []
    for old_pos, new_pos in pairs:
        a, b = old_pages[old_pos], new_pages[new_pos]
        if abs(a.width - b.width) > 1 or abs(a.height - b.height) > 1:
            size_changed.append((a.index + 1, b.index + 1))
            old_size, new_size = f"{a.width:.0f}×{a.height:.0f}", f"{b.width:.0f}×{b.height:.0f}"
            add(
                "size", [{"page": a.index + 1, "boxes": [], "text": old_size}],
                [{"page": b.index + 1, "boxes": [], "text": new_size}],
            )

    if mode in ("visual", "both") and pairs:
        text_boxes: dict[tuple[str, int], list[list[float]]] = {}
        if mode == "both":  # text changes are not reported a second time as pixels
            for change in changes:
                for side in ("old", "new"):
                    for part in change[side]:  # the whole text line: later words shift sideways
                        text_boxes.setdefault((side, part["page"]), []).extend(
                            [0.0, box[1], 100000.0, box[3]] for box in part["boxes"]
                        )
        jobs = [
            (
                old_pages[o].index, new_pages[n].index,
                text_boxes.get(("old", old_pages[o].index + 1), [])
                + text_boxes.get(("new", new_pages[n].index + 1), []),
            )
            for o, n in pairs
        ]
        results = _fan_out(
            compare_tasks.visual_diff, jobs, [old, new], dpi, tolerance, lock=PDFIUM_LOCK
        )
        for old_index, new_index, boxes, _old_size, _new_size in results:
            for box in boxes:
                add(
                    "visual", [{"page": old_index + 1, "boxes": [list(box)], "text": ""}],
                    [{"page": new_index + 1, "boxes": [list(box)], "text": ""}],
                )

    def sort_key(change: dict):
        part = (change["new"] or change["old"])[0]
        top = part["boxes"][0][1] if part["boxes"] else -1.0
        return part["page"], top

    changes.sort(key=sort_key)
    for number, change in enumerate(changes, start=1):
        change["id"] = number
        change["page_old"] = change["old"][0]["page"] if change["old"] else None
        change["page_new"] = change["new"][0]["page"] if change["new"] else None

    touched_new = {c["page_new"] for c in changes if c["page_new"]}
    touched_old = {c["page_old"] for c in changes if c["page_old"]}
    page_pairs = []
    for old_pos, new_pos in pairs:
        a, b = old_pages[old_pos].index + 1, new_pages[new_pos].index + 1
        status = "changed" if a in touched_old or b in touched_new else "same"
        page_pairs.append({"old": a, "new": b, "status": status})
    page_pairs += [{"old": old_pages[p].index + 1, "new": None, "status": "removed"}
                   for p in removed]
    page_pairs += [{"old": None, "new": new_pages[p].index + 1, "status": "added"}
                   for p in added]
    page_pairs.sort(key=lambda item: (item["new"] or 10**9, item["old"] or 10**9))

    def count(*kinds: str) -> int:
        return sum(1 for change in changes if change["kind"] in kinds)

    summary = {
        "inserted": count("inserted"), "deleted": count("deleted"), "changed": count("changed"),
        "visual": count("visual"), "pages_added": len(added), "pages_removed": len(removed),
        "pages_resized": len(size_changed),
        "pages_changed": sum(1 for item in page_pairs if item["status"] != "same"),
        "words_old": len(flat_old), "words_new": len(flat_new),
        "truncated": len(changes) >= MAX_CHANGES,
    }
    summary["total"] = len(changes)
    return {
        "mode": mode, "dpi": dpi, "tolerance": tolerance,
        "old": {"pages": old_count, "compared": len(old_selected)},
        "new": {"pages": new_count, "compared": len(new_selected)},
        "identical": not changes, "summary": summary, "pairs": page_pairs, "changes": changes,
    }


# ───────────── Report PDF ─────────────

_TEXT = {
    "tr": {
        "title": "PDF karşılaştırma raporu",
        "summary": "Özet", "inserted": "Eklenen", "deleted": "Silinen", "changed": "Değişen",
        "visual": "Görsel fark", "page_added": "Eklenen sayfa", "page_removed": "Silinen sayfa",
        "size": "Sayfa boyutu değişti", "identical": "Belgeler arasında fark bulunamadı.",
        "legend": "Gösterim: yeşil = eklenen / değişen metin, sarı = görsel fark. "
                  "Silinen metin ve sayfalar yalnızca bu listede yer alır.",
        "list": "Değişiklikler", "old_page": "eski s.", "new_page": "yeni s.",
        "more": "… ve {n} değişiklik daha", "mode": "Mod", "when": "Tarih",
        "contents": "{kind} (s. {page})",
    },
    "en": {
        "title": "PDF comparison report",
        "summary": "Summary", "inserted": "Inserted", "deleted": "Deleted", "changed": "Changed",
        "visual": "Visual difference", "page_added": "Page added", "page_removed": "Page removed",
        "size": "Page size changed", "identical": "No differences were found.",
        "legend": "Highlights: green = inserted / changed text, yellow = visual difference. "
                  "Deleted text and pages are only listed here.",
        "list": "Changes", "old_page": "old p.", "new_page": "new p.",
        "more": "… and {n} more changes", "mode": "Mode", "when": "Date",
        "contents": "{kind} (p. {page})",
    },
}
MAX_LISTED = 400


def _summary_pages(report: dict, language: str) -> bytes:
    from datetime import datetime

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfgen import canvas

    text = _TEXT["en" if language != "tr" else "tr"]
    font = fonts.unicode_font()
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=A4, pageCompression=1)
    width, height = A4
    margin = 48.0
    state = {"y": height - margin}

    def clean(value: str) -> str:
        return fonts.drawable_text(value, font)

    def line(value: str, size: float = 10.0, color=(0.1, 0.1, 0.12), gap: float = 1.4) -> None:
        if state["y"] < margin + size:
            sheet.showPage()
            state["y"] = height - margin
        sheet.setFont(font, size)
        sheet.setFillColorRGB(*color)
        limit = width - 2 * margin
        value = clean(value)
        words, current = value.split(" "), ""
        rows = []
        for word in words:
            trial = f"{current} {word}".strip()
            if pdfmetrics.stringWidth(trial, font, size) > limit and current:
                rows.append(current)
                current = word
            else:
                current = trial
        rows.append(current)
        for row in rows:
            if state["y"] < margin + size:
                sheet.showPage()
                state["y"] = height - margin
                sheet.setFont(font, size)
                sheet.setFillColorRGB(*color)
            sheet.drawString(margin, state["y"] - size, row)
            state["y"] -= size * gap

    line(text["title"], 20, gap=1.6)
    state["y"] -= 6
    summary = report["summary"]
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    line(f"{text['when']}: {stamp}   {text['mode']}: {report['mode']}", 9, (0.4, 0.4, 0.45))
    state["y"] -= 8
    line(text["summary"], 13)
    if report["identical"]:
        line(text["identical"], 11)
    else:
        for key in ("inserted", "deleted", "changed", "visual", "pages_added", "pages_removed"):
            label = text["page_added" if key == "pages_added" else
                         "page_removed" if key == "pages_removed" else key]
            if summary[key]:
                line(f"{label}: {summary[key]}", 11)
    state["y"] -= 6
    line(text["legend"], 9, (0.4, 0.4, 0.45))
    state["y"] -= 10
    if report["changes"]:
        line(text["list"], 13)
        for change in report["changes"][:MAX_LISTED]:
            kind = text[change["kind"]]
            where = []
            if change["page_old"]:
                where.append(f"{text['old_page']} {change['page_old']}")
            if change["page_new"]:
                where.append(f"{text['new_page']} {change['page_new']}")
            snippet = ""
            old_text = " ".join(part["text"] for part in change["old"])[:110]
            new_text = " ".join(part["text"] for part in change["new"])[:110]
            if change["kind"] in ("inserted",):
                snippet = f"+ {new_text}"
            elif change["kind"] == "deleted":
                snippet = f"- {old_text}"
            elif change["kind"] == "changed":
                snippet = f"- {old_text}  ->  + {new_text}"
            elif change["kind"] == "size":
                snippet = f"{old_text} -> {new_text}"
            line(f"{change['id']}. {kind} ({', '.join(where)}) {snippet}", 9)
        extra = len(report["changes"]) - MAX_LISTED
        if extra > 0:
            line(text["more"].format(n=extra), 9, (0.4, 0.4, 0.45))
    sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def _highlight(pdf: pikepdf.Pdf, page: pikepdf.Page, rect, color, note: str) -> None:
    user, _rotation, _box = displayed_to_user_rect(page, rect)
    x0, y0, x1, y1 = user
    state = pikepdf.Dictionary(Type=pikepdf.Name.ExtGState, CA=0.35, ca=0.35)
    content = f"/G gs {color[0]:g} {color[1]:g} {color[2]:g} rg 0 0 {x1 - x0:g} {y1 - y0:g} re f"
    appearance = pikepdf.Stream(pdf, content.encode())
    appearance["/Type"] = pikepdf.Name.XObject
    appearance["/Subtype"] = pikepdf.Name.Form
    appearance["/BBox"] = pikepdf.Array([0, 0, x1 - x0, y1 - y0])
    appearance["/Matrix"] = pikepdf.Array([1, 0, 0, 1, 0, 0])
    appearance["/Resources"] = pikepdf.Dictionary(ExtGState=pikepdf.Dictionary(G=state))
    # the appearance is positioned by /Rect; keep its origin at the rectangle's corner
    annotation = pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Highlight,
        Rect=pikepdf.Array([x0, y0, x1, y1]),
        QuadPoints=pikepdf.Array([x0, y1, x1, y1, x0, y0, x1, y0]),
        C=pikepdf.Array(list(color)), CA=0.35, F=4, Contents=pikepdf.String(note),
        T=pikepdf.String("Pavrelio"), AP=pikepdf.Dictionary(N=appearance),
    )
    annots = page.obj.get("/Annots")
    if annots is None:
        page.obj["/Annots"] = pikepdf.Array()
    page.obj["/Annots"].append(pdf.make_indirect(annotation))


def build_report(new: Source, report: dict, language: str = "tr", *, spool: bool = False):
    """The new document with highlights, preceded by the summary page(s)."""
    text = _TEXT["en" if language != "tr" else "tr"]
    green, yellow = (0.1, 0.75, 0.25), (1.0, 0.85, 0.0)
    with engine.open_pdf(new) as pdf, pikepdf.open(io.BytesIO(_summary_pages(report, language))) \
            as summary:
        pages = list(pdf.pages)
        for change in report["changes"]:
            kind = change["kind"]
            if kind not in ("inserted", "changed", "visual"):
                continue
            color = yellow if kind == "visual" else green
            for part in change["new"]:
                if not 1 <= part["page"] <= len(pages):
                    continue
                for box in part["boxes"][:MAX_BOXES]:
                    label = f"{text[kind]} #{change['id']}"
                    _highlight(pdf, pages[part["page"] - 1], box, color, label)
        for position, page in enumerate(summary.pages):
            pdf.pages.insert(position, page)
        return engine.save_pdf(pdf, spool=spool)
