"""Bookmarks (the document outline): read it as a tree, write a tree back, remove it.

* ``read_bookmarks`` walks ``/Outlines`` (``/First`` / ``/Next`` chains, loop-safe) and returns
  nested nodes ``{title, page, view, top, left, zoom, open, bold, italic, color, external,
  action_ref, children}``. A destination is an explicit ``/Dest`` array, a named destination
  (``/Dests`` dictionary or the ``/Names`` ``/Dests`` tree) or a ``/GoTo`` action; ``page`` is
  1-based. A URI action is shown as ``external`` (read only here, but written back); other
  actions (``/GoToR``, ``/Launch`` ...) are kept as they are through ``action_ref``.
* ``save_bookmarks`` replaces the outline with a validated tree. ``/First /Last /Next /Prev
  /Parent /Count`` are written properly (``/Count`` positive for an open item, negative for a
  closed one) and nothing else in the document is touched except the optional ``/PageMode``.
  Titles go through pikepdf's text strings: PDFDocEncoding when possible, UTF-16BE with a BOM
  otherwise (Turkish ``ş ğ ı İ`` ...).
* Views: ``top`` (page top, current zoom), ``xyz`` (explicit left/top/zoom), ``fit`` (whole page),
  ``fit-width`` (``/FitH``) and ``fit-height`` (``/FitV``). The rarer ``/FitR`` ``/FitB*`` read as
  the nearest of these.
"""

from __future__ import annotations

import contextlib
import re
from typing import Any

import pikepdf

from . import engine
from .edit_guard import guard_signatures
from .errors import PdfToolError
from .spool import Source

MAX_NODES = 20_000
MAX_DEPTH = 30
MAX_TITLE = 500
VIEWS = {"top", "xyz", "fit", "fit-width", "fit-height"}

INVALID_TREE = "Geçersiz yer imi listesi."
TOO_MANY = f"En fazla {MAX_NODES} yer imi kullanılabilir."
TOO_DEEP = f"Yer imleri en fazla {MAX_DEPTH} düzey iç içe olabilir."
EMPTY_TITLE = "Yer imi başlığı boş olamaz."
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
PAGE_MARGIN = 1.0


def invalid_page(page: Any) -> str:
    return f"Geçersiz yer imi sayfası: {page}"


# ───────────── Reading ─────────────

def _number(value: Any) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _page_top_left(page: pikepdf.Page) -> tuple[float, float]:
    box = [float(value) for value in page.cropbox]
    return box[0], box[3]


def _named_destination(pdf: pikepdf.Pdf, name: Any) -> Any:
    """The destination a name stands for (an array, or a dictionary holding ``/D``)."""
    try:
        text = str(name)
        if isinstance(name, pikepdf.Name):
            dests = pdf.Root.get("/Dests")
            if dests is not None and name in dests:
                return dests[name]
            text = text.lstrip("/")
        names = pdf.Root.get("/Names")
        tree_root = names.get("/Dests") if names is not None else None
        if tree_root is not None:
            tree = pikepdf.NameTree(tree_root)
            if text in tree:
                return tree[text]
        dests = pdf.Root.get("/Dests")
        if dests is not None and ("/" + text) in dests:
            return dests["/" + text]
    except (pikepdf.PdfError, KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


def _destination_array(pdf: pikepdf.Pdf, dest: Any) -> Any:
    for _ in range(4):  # a name may lead to a dictionary that holds the array
        if isinstance(dest, (pikepdf.Name, pikepdf.String)):
            dest = _named_destination(pdf, dest)
        elif isinstance(dest, pikepdf.Dictionary) and "/D" in dest:
            dest = dest["/D"]
        else:
            break
    return dest if isinstance(dest, pikepdf.Array) and len(dest) >= 2 else None


def _view_of(array: pikepdf.Array, page: pikepdf.Page) -> dict[str, Any]:
    kind = str(array[1]) if len(array) > 1 else "/Fit"
    values = [_number(array[i]) if len(array) > i else None for i in range(2, 5)]
    if kind == "/XYZ":
        left, top, zoom = values
        page_left, page_top = _page_top_left(page)
        if zoom is None and left is not None and top is not None and (
            abs(left - page_left) <= PAGE_MARGIN and abs(top - page_top) <= PAGE_MARGIN
        ):
            return {"view": "top", "top": None, "left": None, "zoom": None}
        return {"view": "xyz", "top": top, "left": left, "zoom": zoom if zoom else None}
    if kind in {"/FitH", "/FitBH"}:
        return {"view": "fit-width", "top": values[0], "left": None, "zoom": None}
    if kind in {"/FitV", "/FitBV"}:
        return {"view": "fit-height", "top": None, "left": values[0], "zoom": None}
    return {"view": "fit", "top": None, "left": None, "zoom": None}


def _style_of(node: pikepdf.Dictionary) -> dict[str, Any]:
    flags = 0
    with contextlib.suppress(TypeError, ValueError):
        flags = int(node.get("/F", 0))
    color = None
    try:
        parts = [float(value) for value in node.get("/C", [])]
        if len(parts) == 3 and any(parts):
            color = "#" + "".join(f"{round(min(max(p, 0.0), 1.0) * 255):02x}" for p in parts)
    except (TypeError, ValueError):
        pass
    return {"italic": bool(flags & 1), "bold": bool(flags & 2), "color": color}


def _read_node(pdf: pikepdf.Pdf, node: pikepdf.Dictionary, pages: dict, depth: int, seen: set):
    title = ""
    with contextlib.suppress(pikepdf.PdfError, UnicodeError, ValueError):
        title = str(node.get("/Title", "")).strip()
    result: dict[str, Any] = {
        "title": title, "page": None, "view": "top", "top": None, "left": None, "zoom": None,
        "external": None, "action_ref": None, "open": False,
    }
    result.update(_style_of(node))

    dest = node.get("/Dest")
    action = node.get("/A")
    if dest is None and isinstance(action, pikepdf.Dictionary):
        subtype = str(action.get("/S", ""))
        if subtype == "/GoTo":
            dest = action.get("/D")
        elif subtype == "/URI":
            try:
                result["external"] = {"type": "uri", "uri": str(action.get("/URI", ""))}
            except (pikepdf.PdfError, UnicodeError):
                result["external"] = {"type": "uri", "uri": ""}
        else:
            result["external"] = {"type": "other", "subtype": subtype.lstrip("/")}
            if node.is_indirect:
                result["action_ref"] = f"{node.objgen[0]}.{node.objgen[1]}"
    array = _destination_array(pdf, dest) if dest is not None else None
    if array is not None:
        target = array[0]
        try:
            index = pages.get(target.objgen) if target.is_indirect else None
            if index is None and isinstance(target, int):
                index = None  # a remote destination (page number in another file)
        except (pikepdf.PdfError, AttributeError):
            index = None
        if index is not None:
            result["page"] = index + 1
            result.update(_view_of(array, pdf.pages[index]))

    with contextlib.suppress(TypeError, ValueError):
        result["open"] = int(node.get("/Count", 0)) > 0
    result["children"] = _read_children(pdf, node, pages, depth + 1, seen)
    if not result["children"]:
        result["open"] = False
    return result


def _read_children(
    pdf: pikepdf.Pdf, parent: pikepdf.Dictionary, pages: dict, depth: int, seen: set
):
    children = []
    try:
        node = parent.get("/First")
    except pikepdf.PdfError:
        return children
    while node is not None and isinstance(node, pikepdf.Dictionary):
        key = node.objgen if node.is_indirect else id(node)
        if key in seen or len(seen) >= MAX_NODES or depth > MAX_DEPTH:
            break
        seen.add(key)
        try:
            children.append(_read_node(pdf, node, pages, depth, seen))
            node = node.get("/Next")
        except (pikepdf.PdfError, RecursionError):
            break
    return children


def read_tree(pdf: pikepdf.Pdf) -> list[dict[str, Any]]:
    outlines = pdf.Root.get("/Outlines")
    if not isinstance(outlines, pikepdf.Dictionary):
        return []
    pages = {page.objgen: index for index, page in enumerate(pdf.pages)}
    return _read_children(pdf, outlines, pages, 0, set())


def count_nodes(tree: list[dict[str, Any]]) -> int:
    return sum(1 + count_nodes(node.get("children", [])) for node in tree)


def read_bookmarks(source: Source) -> dict[str, Any]:
    with engine.open_pdf(source) as pdf:
        tree = read_tree(pdf)
        page_mode = str(pdf.Root.get("/PageMode", ""))
        return {
            "bookmarks": tree, "count": count_nodes(tree), "pages": len(pdf.pages),
            "show_on_open": page_mode == "/UseOutlines",
            "signatures": _signature_count(pdf),
        }


def _signature_count(pdf: pikepdf.Pdf) -> int:
    from .sign_visual import count_signatures

    return count_signatures(pdf)


# ───────────── Writing ─────────────

def _clean_tree(raw: Any, page_count: int, depth: int, counter: list[int]) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise PdfToolError(INVALID_TREE)
    if depth > MAX_DEPTH:
        raise PdfToolError(TOO_DEEP)
    result = []
    for item in raw:
        if not isinstance(item, dict):
            raise PdfToolError(INVALID_TREE)
        counter[0] += 1
        if counter[0] > MAX_NODES:
            raise PdfToolError(TOO_MANY)
        title = _CONTROL.sub("", str(item.get("title") or "")).strip()[:MAX_TITLE]
        if not title:
            raise PdfToolError(EMPTY_TITLE)
        page = item.get("page")
        if page in ("", None):
            page = None
        else:
            try:
                page = int(page)
            except (TypeError, ValueError):
                raise PdfToolError(invalid_page(page)) from None
            if not 1 <= page <= page_count:
                raise PdfToolError(invalid_page(page))
        view = item.get("view") or "top"
        if view not in VIEWS:
            raise PdfToolError(INVALID_TREE)
        color = item.get("color")
        if color and not _COLOR.fullmatch(str(color)):
            raise PdfToolError(INVALID_TREE)
        external = item.get("external")
        if external is not None and not isinstance(external, dict):
            raise PdfToolError(INVALID_TREE)
        result.append({
            "title": title, "page": page, "view": view,
            "top": _number(item.get("top")), "left": _number(item.get("left")),
            "zoom": _number(item.get("zoom")),
            "open": bool(item.get("open")), "bold": bool(item.get("bold")),
            "italic": bool(item.get("italic")), "color": str(color).lower() if color else None,
            "external": external, "action_ref": item.get("action_ref"),
            "children": _clean_tree(item.get("children") or [], page_count, depth + 1, counter),
        })
    return result


def _old_actions(pdf: pikepdf.Pdf) -> dict[str, Any]:
    """The ``/A`` of existing items with a non-URI action, by ``action_ref``: kept on save."""
    kept: dict[str, Any] = {}
    outlines = pdf.Root.get("/Outlines")
    if not isinstance(outlines, pikepdf.Dictionary):
        return kept
    seen: set = set()
    stack = [outlines.get("/First")]
    while stack:
        node = stack.pop()
        if not isinstance(node, pikepdf.Dictionary) or len(seen) > MAX_NODES:
            continue
        key = node.objgen if node.is_indirect else id(node)
        if key in seen:
            continue
        seen.add(key)
        action = node.get("/A")
        if (
            node.is_indirect and isinstance(action, pikepdf.Dictionary)
            and str(action.get("/S", "")) not in {"/GoTo", "/URI"}
        ):
            kept[f"{node.objgen[0]}.{node.objgen[1]}"] = action
        stack.extend([node.get("/Next"), node.get("/First")])
    return kept


def _destination(pdf: pikepdf.Pdf, node: dict[str, Any]) -> pikepdf.Array:
    page = pdf.pages[node["page"] - 1]
    left, top = _page_top_left(page)
    view = node["view"]
    page_obj = page.obj
    if view == "top":
        return pikepdf.Array([page_obj, pikepdf.Name.XYZ, left, top, None])
    if view == "xyz":
        zoom = node["zoom"] if node["zoom"] else None
        return pikepdf.Array([
            page_obj, pikepdf.Name.XYZ, node["left"], node["top"], zoom,
        ])
    if view == "fit-width":
        return pikepdf.Array([
            page_obj, pikepdf.Name.FitH, node["top"] if node["top"] is not None else top,
        ])
    if view == "fit-height":
        return pikepdf.Array([
            page_obj, pikepdf.Name.FitV, node["left"] if node["left"] is not None else left,
        ])
    return pikepdf.Array([page_obj, pikepdf.Name.Fit])


def _build_level(pdf: pikepdf.Pdf, nodes: list[dict[str, Any]], parent, kept: dict) -> int:
    """Create the items of one level under ``parent`` (an indirect dictionary); returns how many
    items are visible below ``parent`` when it is open."""
    previous = None
    visible = 0
    for node in nodes:
        item = pdf.make_indirect(pikepdf.Dictionary())
        item.Title = pikepdf.String(node["title"])
        item.Parent = parent
        if node["page"] is not None:
            item.Dest = _destination(pdf, node)
        elif node["external"] and node["external"].get("type") == "uri":
            uri = str(node["external"].get("uri") or "")
            item.A = pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String(uri))
        elif node["external"] and node["action_ref"] in kept:
            item.A = kept[node["action_ref"]]
        flags = (1 if node["italic"] else 0) | (2 if node["bold"] else 0)
        if flags:
            item.F = flags
        if node["color"]:
            item.C = pikepdf.Array([int(node["color"][i:i + 2], 16) / 255 for i in (1, 3, 5)])
        if previous is None:
            parent.First = item
        else:
            previous.Next = item
            item.Prev = previous
        parent.Last = item
        previous = item
        below = _build_level(pdf, node["children"], item, kept) if node["children"] else 0
        if node["children"]:
            item.Count = below if node["open"] else -below
        visible += 1 + (below if node["open"] else 0)
    return visible


def apply_tree(pdf: pikepdf.Pdf, tree: list[dict[str, Any]], show_on_open: bool | None) -> int:
    """Replace the outline of an open document. Returns the number of bookmarks written."""
    cleaned = _clean_tree(tree, len(pdf.pages), 1, [0])
    kept = _old_actions(pdf)
    if cleaned:
        outlines = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Outlines))
        total = _build_level(pdf, cleaned, outlines, kept)
        outlines.Count = total
        pdf.Root.Outlines = outlines
    elif "/Outlines" in pdf.Root:
        del pdf.Root["/Outlines"]
    mode = str(pdf.Root.get("/PageMode", ""))
    if show_on_open and cleaned:
        pdf.Root.PageMode = pikepdf.Name.UseOutlines
    elif show_on_open is not None and mode == "/UseOutlines":
        pdf.Root.PageMode = pikepdf.Name.UseNone
    return count_nodes(cleaned)


def save_bookmarks(
    source: Source,
    tree: Any,
    *,
    show_on_open: bool | None = False,
    allow_breaking_signatures: bool = False,
    spool: bool = False,
):
    """Write ``tree`` as the document's bookmarks. Returns ``(pdf bytes or Blob, report)``."""
    with engine.open_pdf(source) as pdf:
        signed = guard_signatures(pdf, allow_breaking_signatures)
        count = apply_tree(pdf, tree, show_on_open)
        result = engine.save_pdf(pdf, spool=spool)
    return result, {"bookmarks": count, "signatures": signed}


def remove_bookmarks(
    source: Source, *, allow_breaking_signatures: bool = False, spool: bool = False
):
    """Delete every bookmark (and the "show bookmarks on open" page mode)."""
    return save_bookmarks(
        source, [], show_on_open=False,
        allow_breaking_signatures=allow_breaking_signatures, spool=spool,
    )


# ───────────── Proposals that do not need the text ─────────────

def page_bookmarks(
    page_count: int, every: int = 1, label: str = "Sayfa {n}"
) -> list[dict[str, Any]]:
    """One bookmark per page (``every`` 1) or per ``every`` pages, titled ``label`` with the
    page number as ``{n}`` (a range ``{n}–{last}`` for a group)."""
    every = max(1, min(int(every), max(page_count, 1)))
    if "{n}" not in label:
        label += " {n}"
    result = []
    for start in range(1, page_count + 1, every):
        title = label.replace("{n}", str(start)).replace("{last}", str(min(start + every - 1,
                                                                          page_count)))
        if every > 1 and "{last}" not in label:
            title += f"–{min(start + every - 1, page_count)}"
        result.append({
            "title": title, "page": start, "view": "top", "top": None, "left": None,
            "zoom": None, "open": False, "bold": False, "italic": False, "color": None,
            "external": None, "action_ref": None, "children": [],
        })
    return result
