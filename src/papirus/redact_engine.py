"""Content-stream surgery for redaction.

The page content is parsed with pikepdf, the text state and the current transformation matrix are
tracked (``Tf Tc Tw Tz TL Ts Td TD Tm T* cm q Q``), and every glyph of ``Tj TJ ' "`` gets a box in
page user space. Fonts (widths, encodings, ToUnicode, CID maps) come from pdfminer, the same code
pdfplumber uses, so the glyph boxes agree with what text extraction reports.

Removal is *by deletion*: glyphs whose box meets a redaction rectangle are cut out of the string
and replaced by a ``TJ`` number that has the same advance, so the text around them keeps its
place. Images that meet a rectangle are decoded, painted black inside the rectangle and written
back as a new object; form XObjects are copied before they are changed, and the page gets a
private copy of its resource dictionary, so other pages that share them are not touched.

Glyph rule: a glyph is removed when the centre of its box is inside a rectangle or at least 20 %
of its box is. That is a superset of the verification rule (centre inside), so the verifier can
never object to something the remover left on purpose.

What this does not reach (see the README): Type 3 glyph procedures, tiling patterns, shadings,
and text that was converted to outlines (it is vector art, not text).
"""

from __future__ import annotations

import hashlib
import io
import math
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

import pikepdf
from pdfminer.pdffont import PDFFont, PDFUnicodeNotDefined
from pdfminer.pdfinterp import PDFResourceManager
from pdfminer.pdftypes import PDFStream
from pdfminer.psparser import LIT
from PIL import Image, ImageDraw

from .crop_service import page_rotation, visible_box

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

MAX_FORM_DEPTH = 12
MAX_IMAGE_PIXELS = 400_000_000
HIT_FRACTION = 0.2
SAMPLES_X, SAMPLES_Y = 6, 4
BAND = 16.0  # points; height of the buckets used to find the rectangles near a glyph
APPROX_WIDTH = 0.6  # em per unit when a font cannot be read
SENSITIVE_MARKED_KEYS = ("/ActualText", "/Alt", "/E")


class UnsafeContent(Exception):
    """A content stream could not be parsed, so nothing can be said about what it shows."""


class CannotRedactImage(Exception):
    """An image could not be decoded or re-encoded; the caller drops its placement instead."""


# ───────────── Matrices and page frames ─────────────

def mul(first: Matrix, second: Matrix) -> Matrix:
    """``first`` x ``second`` for PDF row-vector matrices (first is applied first)."""
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2,
    )


def apply(matrix: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def invert(matrix: Matrix) -> Matrix | None:
    a, b, c, d, e, f = matrix
    det = a * d - b * c
    if abs(det) < 1e-12:
        return None
    ia, ib, ic, id_ = d / det, -b / det, -c / det, a / det
    return (ia, ib, ic, id_, -(e * ia + f * ic), -(e * ib + f * id_))


Rect = tuple[float, float, float, float]


def user_to_display(box: Rect, rotation: int, x: float, y: float) -> tuple[float, float]:
    """Page user space -> displayed space (origin top left of ``box`` after /Rotate, y down)."""
    x0, y0, x1, y1 = box
    if rotation == 90:
        return y - y0, x - x0
    if rotation == 180:
        return x1 - x, y - y0
    if rotation == 270:
        return y1 - y, x1 - x
    return x - x0, y1 - y


def display_to_user(box: Rect, rotation: int, dx: float, dy: float) -> tuple[float, float]:
    x0, y0, x1, y1 = box
    if rotation == 90:
        return x0 + dy, y0 + dx
    if rotation == 180:
        return x1 - dx, y0 + dy
    if rotation == 270:
        return x1 - dy, y1 - dx
    return x0 + dx, y1 - dy


def display_rect_to_user(box: Rect, rotation: int, rect: Rect) -> Rect:
    first = display_to_user(box, rotation, rect[0], rect[1])
    second = display_to_user(box, rotation, rect[2], rect[3])
    return (
        min(first[0], second[0]), min(first[1], second[1]),
        max(first[0], second[0]), max(first[1], second[1]),
    )


def user_rect_to_display(box: Rect, rotation: int, rect: Rect) -> Rect:
    first = user_to_display(box, rotation, rect[0], rect[1])
    second = user_to_display(box, rotation, rect[2], rect[3])
    return (
        min(first[0], second[0]), min(first[1], second[1]),
        max(first[0], second[0]), max(first[1], second[1]),
    )


def media_box(page: pikepdf.Page) -> Rect:
    from .crop_service import _inherited, _rectangle

    return _rectangle(_inherited(page, "/MediaBox") or []) or (0.0, 0.0, 612.0, 792.0)


def page_frame(page: pikepdf.Page) -> tuple[Rect, int]:
    return visible_box(page), page_rotation(page)


# ───────────── Fonts (pdfminer, fed from pikepdf objects) ─────────────

_SKIPPED_KEYS = {
    "FontFile", "FontFile2", "FontFile3", "CIDToGIDMap", "CIDSet", "CharSet", "Metadata", "Parent",
}


def _to_miner(value, depth: int = 0):
    """pikepdf object -> the plain Python / pdfminer objects pdfminer's font classes expect."""
    if depth > 8:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, (float, Decimal)):
        number = float(value)
        return int(number) if number.is_integer() else number
    if not isinstance(value, pikepdf.Object):
        return value
    kind = value._type_code
    types = pikepdf.ObjectType
    if kind == types.name_:
        return LIT(str(value)[1:])
    if kind == types.string:
        return bytes(value)
    if kind == types.array:
        return [_to_miner(item, depth + 1) for item in value]
    if kind == types.dictionary:
        return {
            key[1:]: _to_miner(item, depth + 1)
            for key, item in value.items()
            if key[1:] not in _SKIPPED_KEYS
        }
    if kind == types.stream:
        attrs = {
            key[1:]: _to_miner(item, depth + 1)
            for key, item in value.items()
            if key[1:] not in _SKIPPED_KEYS | {"Filter", "DecodeParms", "Length"}
        }
        try:
            data = value.read_bytes()
        except Exception:
            data = b""
        return PDFStream(attrs, data)
    return None


class FontInfo:
    """What the walker needs from a font: split a string into codes, advances, ascent/descent."""

    def __init__(self, font: PDFFont) -> None:
        self.font = font
        self.vertical = bool(font.is_vertical())
        self.multibyte = bool(font.is_multibyte())
        descent = float(font.get_descent())
        self.descent = max(-1.0, min(0.0, descent))

    def split(self, data: bytes) -> list[tuple[bytes, int]] | None:
        try:
            cids = list(self.font.decode(data))
        except Exception:
            return None
        if not self.multibyte:
            if len(cids) != len(data):
                return None
            return [(data[i:i + 1], int(cid)) for i, cid in enumerate(cids)]
        if len(cids) == len(data):
            unit = 1
        elif len(cids) * 2 == len(data):
            unit = 2
        else:
            return None
        return [(data[i * unit:(i + 1) * unit], int(cid)) for i, cid in enumerate(cids)]

    def width(self, cid: int) -> float:
        try:
            return float(self.font.char_width(cid))
        except Exception:
            return APPROX_WIDTH

    def text(self, cid: int) -> str:
        try:
            return self.font.to_unichr(cid)
        except (PDFUnicodeNotDefined, KeyError, Exception):
            return "�"


class FontCache:
    def __init__(self) -> None:
        self._manager = PDFResourceManager(caching=False)
        self._cache: dict[tuple[int, int], FontInfo | None] = {}

    def get(self, font: pikepdf.Object | None) -> FontInfo | None:
        if font is None or not isinstance(font, pikepdf.Object):
            return None
        key = font.objgen
        if key != (0, 0) and key in self._cache:
            return self._cache[key]
        info: FontInfo | None
        try:
            spec = _to_miner(font)
            if not isinstance(spec, dict):
                raise ValueError("font is not a dictionary")
            info = FontInfo(self._manager.get_font(None, spec))
        except Exception:
            info = None
        if key != (0, 0):
            self._cache[key] = info
        return info


# ───────────── Resource scopes (copy on write) ─────────────

class Scope:
    """The resources a content stream draws with. The base dictionary is never modified: the
    first change makes a private copy (a new /XObject sub-dictionary), which the caller attaches
    to the page or to the new form copy."""

    def __init__(self, base) -> None:
        self.base = base if isinstance(base, pikepdf.Object) else None
        self.private: pikepdf.Dictionary | None = None
        self._counter = 0
        self.replaced: dict[str, pikepdf.Object] = {}

    def _sub(self, group: str, name: str):
        for holder in (self.private, self.base):
            if holder is None:
                continue
            table = holder.get(group)
            if table is not None and name in table:
                return table[name]
        return None

    def xobject(self, name: str):
        return self._sub("/XObject", name)

    def font(self, name: str):
        return self._sub("/Font", name)

    def properties(self, name: str):
        return self._sub("/Properties", name)

    def extgstate(self, name: str):
        return self._sub("/ExtGState", name)

    def _ensure_private(self) -> pikepdf.Dictionary:
        if self.private is None:
            self.private = pikepdf.Dictionary()
            if self.base is not None:
                for key, value in self.base.items():
                    self.private[key] = value
            table = pikepdf.Dictionary()
            existing = self.base.get("/XObject") if self.base is not None else None
            if existing is not None:
                for key, value in existing.items():
                    table[key] = value
            self.private["/XObject"] = table
        return self.private

    def add_xobject(self, obj: pikepdf.Object) -> str:
        private = self._ensure_private()
        table = private["/XObject"]
        while True:
            self._counter += 1
            name = f"/PvR{self._counter}"
            if name not in table:
                break
        table[name] = obj
        return name

    def add_font(self, obj: pikepdf.Object) -> str:
        private = self._ensure_private()
        fonts = pikepdf.Dictionary()
        existing = private.get("/Font")
        if existing is not None:
            for key, value in existing.items():
                fonts[key] = value
        name = "/PvRF"
        fonts[name] = obj
        private["/Font"] = fonts
        return name

    def unused_originals(self, used: set[str]) -> list[pikepdf.Object]:
        """The original objects whose placements were all replaced (so they must not stay)."""
        return [original for name, original in self.replaced.items() if name not in used]

    def prune(self, used: set[str]) -> None:
        """Delete those originals from the private resources."""
        if not self.replaced:
            return
        table = self._ensure_private()["/XObject"]
        for name in list(self.replaced):
            if name not in used and name in table:
                del table[name]


# ───────────── Glyphs ─────────────

@dataclass
class Glyph:
    text: str
    quad: tuple[tuple[float, float], ...]
    origin: tuple[float, float]
    end: tuple[float, float]
    em: float
    hit: bool = False
    # Filled in collect mode only (content editor): identity, font and text state of the glyph.
    seq: int = -1
    code: bytes = b""
    cid: int = -1
    font: FontInfo | None = None
    fontref: pikepdf.Object | None = None
    fill: tuple[float, float, float] | None = None
    trm: Matrix = IDENTITY
    size: float = 0.0
    tc: float = 0.0
    tw: float = 0.0
    tz: float = 100.0
    ts: float = 0.0
    tr: int = 0


@dataclass
class Replacement:
    """New text for the glyph with a given sequence number: ``pieces`` is a list of
    ``("s", bytes)`` / ``("n", TJ number)``; ``advance`` is how far the pieces move the text
    position (text space, before the CTM). The advance is cancelled again so that everything after
    the replaced glyphs keeps its position."""

    pieces: list
    advance: float


class TextState:
    __slots__ = (
        "ctm", "font", "size", "tc", "tw", "tz", "tl", "ts", "tr", "font_set", "fontref", "fill",
    )

    def __init__(self, ctm: Matrix = IDENTITY) -> None:
        self.ctm = ctm
        self.font: FontInfo | None = None
        self.font_set = False
        self.size = 0.0
        self.tc = 0.0
        self.tw = 0.0
        self.tz = 100.0
        self.tl = 0.0
        self.ts = 0.0
        self.tr = 0
        self.fontref = None
        self.fill = (0.0, 0.0, 0.0)

    def copy(self) -> TextState:
        clone = TextState(self.ctm)
        for slot in self.__slots__:
            setattr(clone, slot, getattr(self, slot))
        return clone


class TextObject:
    __slots__ = ("tm", "tlm")

    def __init__(self) -> None:
        self.tm: Matrix = IDENTITY
        self.tlm: Matrix = IDENTITY


def _number(value) -> float:
    return float(value)


def _fill_color(operator: str, operands: list, current):
    """The non-stroking colour after a colour operator (DeviceGray / RGB / CMYK numbers; a named
    colour space or pattern leaves ``None``, meaning "unknown")."""
    try:
        values = [float(v) for v in operands if _is_number(v)]
    except (TypeError, ValueError, pikepdf.PdfError):
        return None
    if operator == "g" and len(values) == 1:
        return (values[0],) * 3
    if operator == "rg" and len(values) == 3:
        return (values[0], values[1], values[2])
    if operator == "k" and len(values) == 4:
        c, m, y, k = values
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    if operator in ("sc", "scn") and len(operands) == len(values):
        if len(values) == 1:
            return (values[0],) * 3
        if len(values) == 3:
            return (values[0], values[1], values[2])
        if len(values) == 4:
            c, m, y, k = values
            return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def _is_number(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float, Decimal)):
        return True
    return isinstance(value, pikepdf.Object) and value._type_code in (
        pikepdf.ObjectType.integer, pikepdf.ObjectType.real,
    )


@dataclass
class WalkStats:
    text_runs: int = 0
    glyphs_removed: int = 0
    images_modified: int = 0
    images_dropped: int = 0
    fallbacks: list[str] = field(default_factory=list)
    removed_runs: list[str] = field(default_factory=list)
    unused_hashes: set[str] = field(default_factory=set)  # sha1 of originals that must be gone


def rect_overlaps(rect: Rect, minx: float, miny: float, maxx: float, maxy: float) -> bool:
    return not (rect[2] <= minx or rect[0] >= maxx or rect[3] <= miny or rect[1] >= maxy)


class Walker:
    """Follows one page's content (and the forms it draws). With ``rects`` it rewrites the
    content; without, it only collects glyphs (search preview, verification)."""

    def __init__(
        self,
        pdf: pikepdf.Pdf,
        fonts: FontCache,
        rects: list[Rect] | None = None,
        terms: tuple[str, ...] = (),
        collect: bool = False,
        rewrite: bool = True,
        only: set[int] | None = None,
        replacements: dict[int, Replacement] | None = None,
    ) -> None:
        self.pdf = pdf
        # content editor: remove exactly the glyphs with these sequence numbers (no geometry) and
        # put new text in at the first removed glyph of a replacement
        self.only = only
        self.replacements = replacements or {}
        self._seq = 0
        self.fonts = fonts
        self.rects = rects
        self.redacting = rects is not None and rewrite
        self.terms = terms
        self.collect = collect
        self.glyphs: list[Glyph] = []
        self.stats = WalkStats()
        self._active: set[tuple[int, int]] = set()
        self._stray_q = False
        # rectangles bucketed by horizontal band, so a page with thousands of boxes stays fast
        self._bands: dict[int, list[Rect]] = {}
        self._tall: list[Rect] = []
        for rect in rects or []:
            low, high = math.floor(rect[1] / BAND), math.floor(rect[3] / BAND)
            if high - low > 400:
                self._tall.append(rect)
                continue
            for band in range(low, high + 1):
                self._bands.setdefault(band, []).append(rect)

    # --- geometry ---

    def _hit(self, quad) -> bool:
        if not self.rects:
            return False
        xs = [point[0] for point in quad]
        ys = [point[1] for point in quad]
        minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
        centre = (sum(xs) / 4.0, sum(ys) / 4.0)
        (p0x, p0y), (p1x, p1y), _p2, (p3x, p3y) = quad
        low, high = math.floor(miny / BAND), math.floor(maxy / BAND)
        if high - low > 400:
            nearby = list(self.rects)
        else:
            nearby = list(self._tall)
            for band in range(low, high + 1):
                nearby.extend(self._bands.get(band, ()))
        for rect in nearby:
            if not rect_overlaps(rect, minx, miny, maxx, maxy):
                continue
            if rect[0] <= centre[0] <= rect[2] and rect[1] <= centre[1] <= rect[3]:
                return True
            inside = 0
            for i in range(SAMPLES_X):
                u = (i + 0.5) / SAMPLES_X
                for j in range(SAMPLES_Y):
                    v = (j + 0.5) / SAMPLES_Y
                    x = p0x + u * (p1x - p0x) + v * (p3x - p0x)
                    y = p0y + u * (p1y - p0y) + v * (p3y - p0y)
                    if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]:
                        inside += 1
            if inside / (SAMPLES_X * SAMPLES_Y) >= HIT_FRACTION:
                return True
        return False

    # --- main loop ---

    def process(
        self, instructions: list, scope: Scope, state: TextState, depth: int
    ) -> tuple[list, bool, int]:
        """Returns ``(new instructions, changed, unbalanced q depth)``."""
        out: list = []
        changed = False
        stack: list[TextState] = []
        text = TextObject()
        marked: list[dict] = []
        for instruction in instructions:
            operator = str(instruction.operator)
            operands = list(instruction.operands)
            try:
                if operator == "q":
                    stack.append(state.copy())
                elif operator == "Q":
                    if stack:
                        state = stack.pop()
                    else:
                        self._stray_q = True
                        if self.redacting:
                            changed = True
                            continue
                elif operator == "cm" and len(operands) == 6:
                    state.ctm = mul(tuple(_number(v) for v in operands), state.ctm)  # type: ignore[arg-type]
                elif operator == "BT":
                    text = TextObject()
                elif operator == "Tf" and len(operands) == 2:
                    state.fontref = scope.font(str(operands[0]))
                    state.font = self.fonts.get(state.fontref)
                    state.font_set = True
                    state.size = _number(operands[1])
                elif operator in ("g", "rg", "k", "sc", "scn"):
                    state.fill = _fill_color(operator, operands, state.fill)
                elif operator == "Tc" and operands:
                    state.tc = _number(operands[0])
                elif operator == "Tw" and operands:
                    state.tw = _number(operands[0])
                elif operator == "Tz" and operands:
                    state.tz = _number(operands[0])
                elif operator == "TL" and operands:
                    state.tl = _number(operands[0])
                elif operator == "Ts" and operands:
                    state.ts = _number(operands[0])
                elif operator == "Tr" and operands:
                    state.tr = int(_number(operands[0]))
                elif operator in ("Td", "TD") and len(operands) == 2:
                    tx, ty = _number(operands[0]), _number(operands[1])
                    if operator == "TD":
                        state.tl = -ty
                    text.tlm = mul((1.0, 0.0, 0.0, 1.0, tx, ty), text.tlm)
                    text.tm = text.tlm
                elif operator == "Tm" and len(operands) == 6:
                    text.tlm = tuple(_number(v) for v in operands)  # type: ignore[assignment]
                    text.tm = text.tlm
                elif operator == "T*":
                    text.tlm = mul((1.0, 0.0, 0.0, 1.0, 0.0, -state.tl), text.tlm)
                    text.tm = text.tlm
                elif operator == "gs" and operands:
                    self._extgstate(scope, str(operands[0]), state)
                elif operator in ("Tj", "TJ", "'", '"') and operands:
                    replacement = self._show(operator, operands, state, text, marked)
                    if replacement is not None:
                        out.extend(replacement)
                        changed = True
                        continue
                elif operator == "Do" and operands:
                    handled = self._do(str(operands[0]), instruction, state, scope, depth, out)
                    if handled is not None:
                        changed = changed or handled
                        continue
                elif operator == "INLINE IMAGE" and self.redacting:
                    if self._inline_image_hit(state):
                        self.stats.images_dropped += 1
                        self.stats.fallbacks.append("inline-image-dropped")
                        changed = True
                        continue
                elif operator in ("BDC", "BMC"):
                    marked.append(self._open_marked(operator, operands, scope, len(out)))
                elif operator == "EMC" and marked:
                    entry = marked.pop()
                    if self._patch_marked(out, entry):
                        changed = True
            except UnsafeContent:
                raise
            except Exception as exc:
                if self.redacting and operator in ("Tj", "TJ", "'", '"', "Do"):
                    # text or an image we could not read must not be left behind unnoticed
                    raise UnsafeContent from exc
                # other malformed operands: keep the operator, just stop being exact
            out.append(instruction)
        while marked:
            if self._patch_marked(out, marked.pop()):
                changed = True
        return out, changed, len(stack)

    # --- ExtGState /Font ---

    def _extgstate(self, scope: Scope, name: str, state: TextState) -> None:
        gstate = scope.extgstate(name)
        if gstate is None:
            return
        font = gstate.get("/Font")
        if font is not None and len(font) == 2:
            state.fontref = font[0]
            state.font = self.fonts.get(font[0])
            state.font_set = True
            state.size = _number(font[1])

    # --- marked content (/ActualText, /Alt) ---

    def _open_marked(self, operator: str, operands: list, scope: Scope, index: int) -> dict:
        entry: dict = {"index": index, "props": None, "dirty": False}
        if operator != "BDC" or len(operands) < 2:
            return entry
        props = operands[1]
        if isinstance(props, pikepdf.Object) and props._type_code == pikepdf.ObjectType.name_:
            props = scope.properties(str(props))
        is_dict = isinstance(props, pikepdf.Object) and props._type_code == (
            pikepdf.ObjectType.dictionary
        )
        if is_dict and any(key in props for key in SENSITIVE_MARKED_KEYS):
            entry["props"] = props
            if self._mentions_term(props):
                entry["dirty"] = True
        return entry

    def _mentions_term(self, props) -> bool:
        if not self.terms:
            return False
        from .redact_search import squash

        for key in SENSITIVE_MARKED_KEYS:
            if key in props:
                try:
                    text = squash(str(props[key]))
                except Exception:
                    continue
                if any(term and term in text for term in self.terms):
                    return True
        return False

    def _patch_marked(self, out: list, entry: dict) -> bool:
        if not self.redacting or not entry["dirty"] or entry["props"] is None:
            return False
        props = entry["props"]
        clean = pikepdf.Dictionary()
        for key, value in props.items():
            if key not in SENSITIVE_MARKED_KEYS:
                clean[key] = value
        old = out[entry["index"]]
        out[entry["index"]] = pikepdf.ContentStreamInstruction(
            [old.operands[0], clean], pikepdf.Operator("BDC")
        )
        return True

    # --- text ---

    def _quad(self, state: TextState, tm: Matrix, width: float, descent: float):
        size = state.size
        y0 = state.ts + descent * size
        y1 = y0 + size
        full = mul(tm, state.ctm)
        corners = ((0.0, y0), (width, y0), (width, y1), (0.0, y1))
        return tuple(apply(full, x, y) for x, y in corners), apply(full, 0.0, state.ts), apply(
            full, width, state.ts
        )

    def _show(
        self, operator: str, operands: list, state: TextState, text: TextObject, marked: list
    ) -> list | None:
        size, scale = state.size, state.tz / 100.0
        if operator == '"' and len(operands) >= 3:
            state.tw, state.tc = _number(operands[0]), _number(operands[1])
        prelude = operator in ("'", '"')
        if prelude:
            text.tlm = mul((1.0, 0.0, 0.0, 1.0, 0.0, -state.tl), text.tlm)
            text.tm = text.tlm
        if operator == "TJ":
            array = operands[0]
            items = []
            for element in array:
                if _is_number(element):
                    items.append(("n", _number(element)))
                else:
                    items.append(("s", bytes(element)))
        else:
            items = [("s", bytes(operands[-1]))]

        font = state.font
        parts: list = []  # ("n", float) or ("s", bytearray)
        pending = 0.0
        removed_here: list[str] = []
        removed_any = False
        tm = text.tm
        em_scale = size * scale

        def flush() -> None:
            nonlocal pending
            if pending:
                parts.append(("n", pending))
                pending = 0.0

        for kind, value in items:
            if kind == "n":
                tm = mul((1.0, 0.0, 0.0, 1.0, -value / 1000.0 * em_scale, 0.0), tm)
                pending += value
                continue
            pieces = font.split(value) if font is not None and not font.vertical else None
            if pieces is None:
                units = len(value) // 2 if (font is not None and font.multibyte) else len(value)
                units = max(units, 1) if value else 0
                advance = (units * APPROX_WIDTH * size + units * state.tc) * scale
                guess = units * APPROX_WIDTH * size * scale
                quad, origin, end = self._quad(state, tm, guess, -0.25)
                seq = self._seq
                self._seq += 1
                if self.only is not None:
                    hit = seq in self.only
                else:
                    hit = bool(self.rects) and self._hit(quad)
                if self.collect:
                    self.glyphs.append(
                        Glyph("�" * units, quad, origin, end, abs(size) or 1.0, hit, seq=seq,
                              font=font, fontref=state.fontref, fill=state.fill,
                              trm=mul(tm, state.ctm), size=size, tc=state.tc, tw=state.tw,
                              tz=state.tz, ts=state.ts, tr=state.tr)
                    )
                if hit and self.redacting:
                    removed_any = True
                    if em_scale:
                        pending += -advance / em_scale * 1000.0
                    self.stats.fallbacks.append("text-approximate")
                    removed_here.append("�" * units)
                else:
                    flush()
                    parts.append(("s", bytearray(value)))
                tm = mul((1.0, 0.0, 0.0, 1.0, advance, 0.0), tm)
                continue
            for code, cid in pieces:
                width = font.width(cid)
                space = state.tw if (len(code) == 1 and code[0] == 32) else 0.0
                advance = (width * size + state.tc + space) * scale
                box_width = width * em_scale
                minimum = 0.05 * abs(em_scale)
                if abs(box_width) < minimum:
                    box_width = math.copysign(minimum, em_scale or 1.0)
                quad, origin, end = self._quad(state, tm, box_width, font.descent)
                seq = self._seq
                self._seq += 1
                if self.only is not None:
                    hit = seq in self.only
                else:
                    hit = bool(self.rects) and self._hit(quad)
                if self.collect or hit:
                    glyph_text = font.text(cid)
                    if self.collect:
                        self.glyphs.append(
                            Glyph(glyph_text, quad, origin, end, abs(size) or 1.0, hit, seq=seq,
                                  code=code, cid=cid, font=font, fontref=state.fontref,
                                  fill=state.fill, trm=mul(tm, state.ctm), size=size,
                                  tc=state.tc, tw=state.tw, tz=state.tz, ts=state.ts,
                                  tr=state.tr)
                        )
                if hit and self.redacting:
                    removed_any = True
                    removed_here.append(glyph_text)
                    replacement = self.replacements.get(seq)
                    if replacement is not None:
                        flush()
                        for kind, piece in replacement.pieces:
                            if kind == "s":
                                if parts and parts[-1][0] == "s":
                                    parts[-1][1].extend(piece)
                                else:
                                    parts.append(("s", bytearray(piece)))
                            else:
                                parts.append(("n", piece))
                        if em_scale:
                            pending += replacement.advance / em_scale * 1000.0
                    if em_scale:
                        pending += -advance / em_scale * 1000.0
                else:
                    flush()
                    if parts and parts[-1][0] == "s":
                        parts[-1][1].extend(code)
                    else:
                        parts.append(("s", bytearray(code)))
                tm = mul((1.0, 0.0, 0.0, 1.0, advance, 0.0), tm)
        flush()
        text.tm = tm
        if not removed_any:
            return None

        self.stats.text_runs += 1
        self.stats.glyphs_removed += len(removed_here)
        run = "".join(removed_here)
        if run.strip("� "):
            self.stats.removed_runs.append(run)
        for entry in marked:
            entry["dirty"] = entry["dirty"] or entry["props"] is not None
        array = pikepdf.Array()
        for kind, value in parts:
            if kind == "s":
                if value:
                    array.append(pikepdf.String(bytes(value)))
            else:
                array.append(round(value, 4))
        result = []
        if operator == '"':
            result.append(pikepdf.ContentStreamInstruction([state.tw], pikepdf.Operator("Tw")))
            result.append(pikepdf.ContentStreamInstruction([state.tc], pikepdf.Operator("Tc")))
        if prelude:
            result.append(pikepdf.ContentStreamInstruction([], pikepdf.Operator("T*")))
        result.append(pikepdf.ContentStreamInstruction([array], pikepdf.Operator("TJ")))
        return result

    # --- XObjects ---

    def _do(
        self, name: str, instruction, state: TextState, scope: Scope, depth: int, out: list
    ) -> bool | None:
        """Handle ``Do``. Returns ``None`` when the instruction should simply be kept, else
        whether anything changed (the instruction was handled and possibly replaced)."""
        xobject = scope.xobject(name)
        if xobject is None or not isinstance(xobject, pikepdf.Stream):
            return None
        subtype = xobject.get("/Subtype")
        if subtype == "/Form":
            return self._do_form(name, xobject, state, scope, depth, out)
        if subtype == "/Image" and self.redacting:
            return self._do_image(name, xobject, state, scope, out)
        return None

    def _do_form(
        self, name: str, form: pikepdf.Stream, state: TextState, scope: Scope, depth: int, out: list
    ) -> bool | None:
        key = form.objgen
        if depth >= MAX_FORM_DEPTH or (key != (0, 0) and key in self._active):
            return None
        try:
            sub = list(pikepdf.parse_content_stream(form))
        except Exception as exc:
            if self.redacting:
                raise UnsafeContent from exc
            return None
        try:
            matrix = tuple(float(v) for v in form.get("/Matrix", IDENTITY))
            if len(matrix) != 6:
                matrix = IDENTITY
        except (TypeError, ValueError):
            matrix = IDENTITY
        own = form.get("/Resources")
        child_scope = Scope(own) if own is not None else scope
        child = state.copy()
        child.ctm = mul(matrix, state.ctm)  # type: ignore[arg-type]
        self._active.add(key)
        try:
            new_instructions, changed, left = self.process(sub, child_scope, child, depth + 1)
        finally:
            self._active.discard(key)
        if not (self.redacting and changed):
            return None
        used = {
            str(item.operands[0]) for item in new_instructions
            if str(item.operator) == "Do" and item.operands
        }
        if child_scope is not scope:
            self._retire(child_scope, used)
        data = pikepdf.unparse_content_stream(new_instructions) + b"\nQ" * left
        copy = self.pdf.make_stream(data)
        for dict_key, value in form.items():
            if dict_key in ("/Length", "/Filter", "/DecodeParms", "/DL", "/Resources"):
                continue
            copy[dict_key] = _clone(value)
        if child_scope is not scope:
            if child_scope.private is not None:
                copy["/Resources"] = child_scope.private
            elif own is not None:
                copy["/Resources"] = own
        new_name = scope.add_xobject(copy)
        scope.replaced[name] = form
        out.append(_do_instruction(new_name))
        return True

    def _retire(self, scope: Scope, used: set[str]) -> None:
        """Note what must be gone (the verifier looks for it), then delete it."""
        for original in scope.unused_originals(used):
            self._remember(original)
        scope.prune(used)

    def _remember(self, original: pikepdf.Object) -> None:
        digest = fingerprint(original)
        if digest:
            self.stats.unused_hashes.add(digest)

    def _unit_polygons(self, state: TextState) -> list[list[tuple[float, float]]] | None:
        """Redaction rectangles in image space (the unit square), for those near the image."""
        inverse = invert(state.ctm)
        if inverse is None:
            return None
        corners = [apply(state.ctm, x, y) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
        minx, maxx = min(c[0] for c in corners), max(c[0] for c in corners)
        miny, maxy = min(c[1] for c in corners), max(c[1] for c in corners)
        polygons = []
        for rect in self.rects or []:
            if not rect_overlaps(rect, minx, miny, maxx, maxy):
                continue
            polygons.append([
                apply(inverse, rect[0], rect[1]), apply(inverse, rect[2], rect[1]),
                apply(inverse, rect[2], rect[3]), apply(inverse, rect[0], rect[3]),
            ])
        return polygons

    def _inline_image_hit(self, state: TextState) -> bool:
        polygons = self._unit_polygons(state)
        if not polygons:
            return False
        for polygon in polygons:
            xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
            if max(xs) > 0 and min(xs) < 1 and max(ys) > 0 and min(ys) < 1:
                return True
        return False

    def _do_image(
        self, name: str, image: pikepdf.Stream, state: TextState, scope: Scope, out: list
    ) -> bool | None:
        polygons = self._unit_polygons(state)
        if not polygons:
            return None
        try:
            replacement = redact_image(self.pdf, image, polygons)
        except CannotRedactImage:
            self.stats.images_dropped += 1
            self.stats.fallbacks.append("image-dropped")
            scope.replaced.setdefault(name, image)
            return True
        if replacement is None:
            return None
        new_name = scope.add_xobject(replacement)
        scope.replaced[name] = image
        self.stats.images_modified += 1
        out.append(_do_instruction(new_name))
        return True


def fingerprint(stream: pikepdf.Stream) -> str | None:
    """SHA-1 of a stream's decoded data (raw when it cannot be decoded); QPDF may re-compress
    a stream when writing, so the decoded form is what stays comparable."""
    try:
        data = stream.read_bytes()
    except Exception:
        try:
            data = stream.read_raw_bytes()
        except Exception:
            return None
    return hashlib.sha1(data).hexdigest()


def _do_instruction(name: str) -> pikepdf.ContentStreamInstruction:
    return pikepdf.ContentStreamInstruction([pikepdf.Name(name)], pikepdf.Operator("Do"))


def _clone(value):
    """A detached copy of small direct objects (arrays, dictionaries) so no container is shared."""
    if isinstance(value, pikepdf.Object) and value.objgen == (0, 0):
        kind = value._type_code
        if kind == pikepdf.ObjectType.array:
            return pikepdf.Array([_clone(item) for item in value])
        if kind == pikepdf.ObjectType.dictionary:
            clone = pikepdf.Dictionary()
            for key, item in value.items():
                clone[key] = _clone(item)
            return clone
    return value


# ───────────── Images ─────────────

def _axis_aligned(points: list[tuple[float, float]], tolerance: float = 1e-6):
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
    if abs(y0 - y1) < tolerance and abs(x1 - x2) < tolerance and abs(y2 - y3) < tolerance \
            and abs(x3 - x0) < tolerance:
        return min(x0, x2), min(y0, y2), max(x0, x2), max(y0, y2)
    if abs(x0 - x1) < tolerance and abs(y1 - y2) < tolerance and abs(x2 - x3) < tolerance \
            and abs(y3 - y0) < tolerance:
        return min(x0, x2), min(y0, y2), max(x0, x2), max(y0, y2)
    return None


def _mask_for(size: tuple[int, int], polygons: list[list[tuple[float, float]]]):
    """A mask (``None`` when nothing is covered) of the pixels the polygons touch.
    Axis-aligned rectangles are exact (every pixel the rectangle overlaps); rotated ones are
    drawn with an outline so the border pixels are included too."""
    width, height = size
    mask = None
    eps = 1e-6
    for polygon in polygons:
        pixels = [(u * width, (1.0 - v) * height) for u, v in polygon]
        box = _axis_aligned(pixels)
        if box is not None:
            x0 = max(0, math.floor(box[0] + eps))
            y0 = max(0, math.floor(box[1] + eps))
            x1 = min(width, math.ceil(box[2] - eps))
            y1 = min(height, math.ceil(box[3] - eps))
            if x1 <= x0 or y1 <= y0:
                continue
            if mask is None:
                mask = Image.new("L", size, 0)
            mask.paste(255, (x0, y0, x1, y1))
        else:
            if (
                max(p[0] for p in pixels) < 0 or min(p[0] for p in pixels) > width
                or max(p[1] for p in pixels) < 0 or min(p[1] for p in pixels) > height
            ):
                continue
            if mask is None:
                mask = Image.new("L", size, 0)
            ImageDraw.Draw(mask).polygon(pixels, fill=255, outline=255)
    if mask is not None and mask.getbbox() is None:
        return None
    return mask


def _filters(stream: pikepdf.Stream) -> list[str]:
    value = stream.get("/Filter")
    if value is None:
        return []
    if isinstance(value, pikepdf.Array):
        return [str(item) for item in value]
    return [str(value)]


def redact_image(
    pdf: pikepdf.Pdf,
    image: pikepdf.Stream,
    polygons: list[list[tuple[float, float]]],
    *,
    paint: int = 0,
    _nested: bool = False,
) -> pikepdf.Stream | None:
    """A copy of ``image`` with every pixel under ``polygons`` (unit-square coordinates, y up)
    painted ``paint`` (black). ``None`` when no pixel is affected. Raises
    ``CannotRedactImage`` when the image cannot be decoded or written back."""
    try:
        width, height = int(image["/Width"]), int(image["/Height"])
    except (KeyError, TypeError, ValueError, pikepdf.PdfError) as exc:
        raise CannotRedactImage from exc
    if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
        raise CannotRedactImage
    mask = _mask_for((width, height), polygons)
    if mask is None:
        return None
    stencil = bool(image.get("/ImageMask", False))
    try:
        pil = pikepdf.PdfImage(image).as_pil_image()
        pil.load()
    except Exception as exc:
        raise CannotRedactImage from exc
    if pil.size != (width, height):
        raise CannotRedactImage
    if image.get("/Decode") is not None and not stencil:
        decode = [float(v) for v in image["/Decode"]]
        if decode != [0.0, 1.0] * (len(decode) // 2):
            raise CannotRedactImage  # inverted samples: refusing is safer than guessing

    keys: dict = {"/Type": pikepdf.Name.XObject, "/Subtype": pikepdf.Name.Image,
                  "/Width": width, "/Height": height}
    if stencil:
        # pikepdf returns stencils with /Decode applied: 0 = painted, 255 = not painted. Redacting
        # means "paint nothing" there (the cover is drawn on top); the copy uses the default Decode.
        bits = pil.convert("1")
        bits.paste(255, mask=mask)
        keys.update({"/ImageMask": True, "/BitsPerComponent": 1})
        return pdf.make_stream(bits.tobytes(), **{k[1:]: v for k, v in keys.items()})

    was_jpeg = "/DCTDecode" in _filters(image)
    if pil.mode not in ("1", "L", "RGB"):
        pil = pil.convert("RGB")
    if pil.mode == "1":
        pil.paste(255 if paint else 0, mask=mask)
        keys.update({"/ColorSpace": pikepdf.Name.DeviceGray, "/BitsPerComponent": 1})
        payload = pil.tobytes()
    else:
        pil.paste(paint if pil.mode == "L" else (paint, paint, paint), mask=mask)
        space = pikepdf.Name.DeviceGray if pil.mode == "L" else pikepdf.Name.DeviceRGB
        keys.update({"/ColorSpace": space, "/BitsPerComponent": 8})
        if was_jpeg:
            buffer = io.BytesIO()
            pil.save(buffer, format="JPEG", quality=95, subsampling=0)
            payload = buffer.getvalue()
            keys["/Filter"] = pikepdf.Name.DCTDecode
        else:
            payload = pil.tobytes()

    soft = image.get("/SMask")
    if isinstance(soft, pikepdf.Stream) and not _nested:
        # Opaque inside the area: the alpha channel must not keep the shape of what was there.
        replacement = redact_image(pdf, soft, polygons, paint=255, _nested=True)
        keys["/SMask"] = replacement if replacement is not None else soft
    mask_value = image.get("/Mask")
    if mask_value is not None:
        keys["/Mask"] = mask_value
    if image.get("/Interpolate") is not None:
        keys["/Interpolate"] = image["/Interpolate"]
    return pdf.make_stream(payload, **{k[1:]: v for k, v in keys.items()})


# ───────────── Page level ─────────────

def page_resources(page: pikepdf.Page):
    from .crop_service import _inherited

    return _inherited(page, "/Resources")


@dataclass
class PageResult:
    changed: bool
    stats: WalkStats


def cover_stream(rects: list[Rect], fill: str) -> bytes:
    colour = "1 g" if fill == "white" else "0 g"
    lines = ["q", colour]
    for x0, y0, x1, y1 in rects:
        lines.append(f"{x0:.3f} {y0:.3f} {x1 - x0:.3f} {y1 - y0:.3f} re f")
    lines.append("Q")
    return "\n".join([*lines, ""]).encode("ascii")


def label_stream(rects: list[Rect], fill: str, label: str, rotation: int, font_name: str) -> bytes:
    """A short word (our own constant, never document text) centred in every rectangle, upright
    as displayed."""
    text_colour = "0 g" if fill == "white" else "1 g"
    a, b, c, d = {0: (1, 0, 0, 1), 90: (0, 1, -1, 0), 180: (-1, 0, 0, -1), 270: (0, -1, 1, 0)}[
        rotation
    ]
    lines = ["q"]
    for x0, y0, x1, y1 in rects:
        width_u, height_u = x1 - x0, y1 - y0
        shown_w, shown_h = (height_u, width_u) if rotation in (90, 270) else (width_u, height_u)
        size = min(14.0, shown_h * 0.7, (shown_w - 4.0) / (0.72 * max(len(label), 1)))
        if size < 4.0:
            continue
        text_width = 0.72 * size * len(label)
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        tx = cx - a * text_width / 2.0 - c * size * 0.35
        ty = cy - b * text_width / 2.0 - d * size * 0.35
        lines.append(
            f"BT {text_colour} {font_name} {size:.2f} Tf {a} {b} {c} {d} {tx:.3f} {ty:.3f} Tm "
            f"({label}) Tj ET"
        )
    lines.append("Q")
    return "\n".join([*lines, ""]).encode("ascii")


def add_label(
    pdf: pikepdf.Pdf, page: pikepdf.Page, rects: list[Rect], fill: str, label: str
) -> None:
    """Append the label stream (after the content has been verified)."""
    scope = Scope(page_resources(page))
    font = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica,
        Encoding=pikepdf.Name.WinAnsiEncoding,
    ))
    name = scope.add_font(font)
    stream = pdf.make_stream(label_stream(rects, fill, label, page_rotation(page), name))
    contents = page.obj.get("/Contents")
    existing = list(contents) if isinstance(contents, pikepdf.Array) else (
        [contents] if contents is not None else []
    )
    page.obj["/Contents"] = pikepdf.Array([*existing, stream])
    page.obj["/Resources"] = scope.private


def redact_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    rects: list[Rect],
    fonts: FontCache,
    *,
    terms: tuple[str, ...] = (),
    fill: str = "black",
) -> PageResult:
    """Remove what lies under ``rects`` (user space) from one page and draw the cover."""
    walker = Walker(pdf, fonts, rects, terms)
    has_contents = "/Contents" in page.obj
    scope = Scope(page_resources(page))
    new_instructions: list = []
    changed = False
    left = 0
    if has_contents:
        try:
            instructions = list(pikepdf.parse_content_stream(page))
        except Exception as exc:
            raise UnsafeContent from exc
        new_instructions, changed, left = walker.process(instructions, scope, TextState(), 0)
    used = {
        str(item.operands[0]) for item in new_instructions
        if str(item.operator) == "Do" and item.operands
    }
    walker._retire(scope, used)

    cover = pdf.make_stream(cover_stream(rects, fill))
    streams = []
    if has_contents and (changed or left or walker._stray_q):
        data = pikepdf.unparse_content_stream(new_instructions) + b"\nQ" * left + b"\n"
        streams.append(pdf.make_stream(data))
    elif has_contents:
        contents = page.obj["/Contents"]
        streams.extend(list(contents) if isinstance(contents, pikepdf.Array) else [contents])
    streams.append(cover)
    page.obj["/Contents"] = pikepdf.Array(streams)
    if scope.private is not None:
        page.obj["/Resources"] = scope.private
    return PageResult(changed, walker.stats)


# ───────────── Text layer (search) ─────────────

@dataclass
class PageText:
    text: str
    owners: list[tuple[int, ...]]
    glyph_line: list[int]


def build_text(glyphs: list[Glyph]) -> PageText:
    """The page's text as one string (``\\n`` between lines) with, for every character, the
    glyphs it came from. Lines follow the drawing order; a new line starts when the baseline
    moves or the text jumps back, a space is inserted for a visible gap."""
    chars: list[str] = []
    owners: list[tuple[int, ...]] = []
    glyph_line: list[int] = []
    line = 0
    previous: Glyph | None = None
    for index, glyph in enumerate(glyphs):
        if previous is not None and chars:
            ux, uy = previous.end[0] - previous.origin[0], previous.end[1] - previous.origin[1]
            length = math.hypot(ux, uy)
            ux, uy = (ux / length, uy / length) if length > 1e-9 else (1.0, 0.0)
            dx, dy = glyph.origin[0] - previous.end[0], glyph.origin[1] - previous.end[1]
            along, across = dx * ux + dy * uy, -dx * uy + dy * ux
            em = max(math.hypot(
                previous.quad[3][0] - previous.quad[0][0], previous.quad[3][1] - previous.quad[0][1]
            ), 1e-6)
            if abs(across) > 0.4 * em or along < -0.6 * em:
                if chars[-1] == " ":
                    chars[-1] = "\n"  # a trailing space before the break is not text
                    line += 1
                elif chars[-1] != "\n":
                    chars.append("\n")
                    owners.append(())
                    line += 1
            elif along > 0.18 * em and chars[-1] not in " \n":
                chars.append(" ")
                owners.append(())
        glyph_line.append(line)
        previous = glyph
        piece = unicodedata.normalize("NFKC", glyph.text)
        for char in piece:
            if char in "\t\r\n\xa0  " or char.isspace():
                char = " "
            elif unicodedata.category(char) in ("Cc", "Cf"):
                continue
            if char == " ":
                if chars and chars[-1] in " \n":
                    continue
                chars.append(" ")
                owners.append((index,))
                continue
            if unicodedata.category(char) == "Mn" and chars and chars[-1] not in " \n":
                composed = unicodedata.normalize("NFC", chars[-1] + char)
                if len(composed) == 1:
                    chars[-1] = composed
                    owners[-1] = (*owners[-1], index)
                    continue
            chars.append(char)
            owners.append((index,))
    return PageText("".join(chars), owners, glyph_line)


def collect_page(
    pdf: pikepdf.Pdf, page: pikepdf.Page, fonts: FontCache
) -> list[Glyph]:
    """All glyphs of a page (forms included), in drawing order."""
    walker = Walker(pdf, fonts, None, collect=True)
    if "/Contents" not in page.obj:
        return []
    try:
        instructions = list(pikepdf.parse_content_stream(page))
    except Exception:
        return []
    walker.process(instructions, Scope(page_resources(page)), TextState(), 0)
    return walker.glyphs


def span_boxes(
    page_text: PageText, glyphs: list[Glyph], start: int, end: int, frame: tuple[Rect, int]
) -> list[Rect]:
    """Displayed-space boxes covering the glyphs of text span ``[start, end)``: one per line."""
    indexes = sorted({g for owner in page_text.owners[start:end] for g in owner})
    boxes: list[Rect] = []
    current_line = None
    current: list[float] | None = None
    box, rotation = frame
    for index in indexes:
        glyph = glyphs[index]
        points = [user_to_display(box, rotation, x, y) for x, y in glyph.quad]
        minx, maxx = min(p[0] for p in points), max(p[0] for p in points)
        miny, maxy = min(p[1] for p in points), max(p[1] for p in points)
        if current is not None and page_text.glyph_line[index] == current_line:
            current[0], current[1] = min(current[0], minx), min(current[1], miny)
            current[2], current[3] = max(current[2], maxx), max(current[3], maxy)
        else:
            if current is not None:
                boxes.append(tuple(current))  # type: ignore[arg-type]
            current = [minx, miny, maxx, maxy]
            current_line = page_text.glyph_line[index]
    if current is not None:
        boxes.append(tuple(current))  # type: ignore[arg-type]
    return boxes
