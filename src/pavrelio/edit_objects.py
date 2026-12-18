"""What a page is made of, for the content editor (roadmap #33): text lines, images and vector
paths with displayed-point boxes, and the surgery that removes images and paths.

* **Text lines** come from the redaction engine's glyphs (``redact_engine.Walker`` in collect mode),
  grouped into lines by font, size, baseline and gap. A line is identified by the sequence numbers
  of its first and last glyph (``t<first>-<last>``): the same walk numbers glyphs the same way when
  the page is rewritten, so the id of the listing selects exactly those glyphs later.
* **Fonts**: whether a font can encode *new* text is decided in ``Coverage``: a font that is not
  embedded and has a one-byte encoding (Standard-14 fonts, ``/Differences``) maps every character of
  its encoding ("full"); an embedded font, or any composite font, only offers the characters that
  already appear in it on the page ("subset": those codes are known to have glyphs); the rest
  cannot encode new text at all ("none").
* **Images** (``i<n>``, the n-th placement in drawing order, forms and inline images included) and
  **path groups** (``p<first>-<last>``, runs of painted paths that touch each other and are not
  interrupted by text, images or a far-away path) are found and removed by ``ObjectWalker``.
  Removal never edits a shared object: a form that holds the placement is copied first and the page
  gets a private resource table (like the redaction engine), so other pages keep what they had.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

import pikepdf

from . import engine
from .redact_engine import (
    FontCache,
    FontInfo,
    Glyph,
    Matrix,
    Scope,
    TextState,
    UnsafeContent,
    Walker,
    _clone,
    _do_instruction,
    apply,
    build_text,
    collect_page,
    mul,
    page_frame,
    page_resources,
    user_to_display,
)
from .sign_visual import count_signatures
from .spool import Source

IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MAX_FORM_DEPTH = 12
MAX_PATH_GROUPS = 400
MAX_LINES_LISTED = 4000
PATH_BUILD = {"m", "l", "c", "v", "y", "h", "re"}
PATH_PAINT = {"f", "F", "f*", "S", "s", "B", "B*", "b", "b*"}
PATH_STROKE = {"S", "s", "B", "B*", "b", "b*"}
GROUP_GAP = 14.0  # points: a path farther than this from the current group starts a new group
BACKGROUND_FRACTION = 0.6  # a painted box covering this much of the page is a group of its own
MAX_CHARSET = 400
_SUBSET = re.compile(r"^[A-Z]{6}\+")
SIMPLE_SUBTYPES = {"/Type1", "/TrueType", "/MMType1"}


# ───────────── Fonts ─────────────

@dataclass
class FontFacts:
    name: str
    embedded: bool
    subset: bool
    family: str
    bold: bool
    italic: bool
    composite: bool
    simple: bool


def font_facts(fontref, info: FontInfo | None) -> FontFacts:
    base = ""
    embedded = False
    composite = False
    flags = 0
    weight = 0
    angle = 0.0
    simple = False
    try:
        if isinstance(fontref, pikepdf.Object):
            subtype = str(fontref.get("/Subtype", ""))
            composite = subtype == "/Type0"
            simple = subtype in SIMPLE_SUBTYPES
            base = str(fontref.get("/BaseFont", ""))[1:]
            holder = fontref
            if composite:
                descendants = fontref.get("/DescendantFonts")
                if descendants is not None and len(descendants):
                    holder = descendants[0]
                    base = base or str(holder.get("/BaseFont", ""))[1:]
            descriptor = holder.get("/FontDescriptor")
            if descriptor is not None:
                embedded = any(
                    key in descriptor for key in ("/FontFile", "/FontFile2", "/FontFile3")
                )
                flags = int(descriptor.get("/Flags", 0) or 0)
                weight = int(float(descriptor.get("/FontWeight", 0) or 0))
                angle = float(descriptor.get("/ItalicAngle", 0) or 0)
    except (TypeError, ValueError, pikepdf.PdfError, KeyError):
        pass
    plain = _SUBSET.sub("", base)
    low = plain.lower()
    bold = any(word in low for word in ("bold", "black", "heavy", "demi")) or weight >= 600 \
        or bool(flags & 0x40000)
    italic = any(word in low for word in ("italic", "oblique")) or bool(flags & 0x40) or angle != 0
    if flags & 1 or any(word in low for word in ("courier", "mono", "consolas", "typewriter")):
        family = "mono"
    elif flags & 2 or any(word in low for word in ("times", "georgia", "garamond", "palatino",
                                                     "minion", "cambria", "bookman", "century")) \
            or ("serif" in low and "sans" not in low):
        family = "serif"
    else:
        family = "sans"
    return FontFacts(
        name=plain or "?", embedded=embedded, subset=bool(_SUBSET.match(base)), family=family,
        bold=bold, italic=italic, composite=composite, simple=simple,
    )


@dataclass
class Coverage:
    """The characters one font can encode: ``kind`` is full | subset | none."""

    kind: str
    chars: dict[str, tuple[bytes, int]] = field(default_factory=dict)


def _printable(char: str) -> bool:
    return len(char) == 1 and char != "�" and unicodedata.category(char)[0] != "C"


def build_coverage(glyphs: list[Glyph], facts: FontFacts, info: FontInfo | None) -> Coverage:
    if info is None or info.vertical:
        return Coverage("none")
    if (not facts.composite and not facts.simple) or (facts.simple and facts.name == "?"):
        # Type 3 and anything unreadable: the glyph procedures are the font; nothing to add to
        return Coverage("none")
    used: dict[str, tuple[bytes, int]] = {}
    for glyph in glyphs:
        if glyph.code and _printable(glyph.text) and glyph.text not in used:
            used[glyph.text] = (glyph.code, glyph.cid)
    if facts.simple and not facts.embedded and not info.multibyte:
        chars: dict[str, tuple[bytes, int]] = {}
        for code in range(32, 256):
            try:
                char = info.font.to_unichr(code)
            except Exception:
                continue
            if _printable(char) and char not in chars:
                chars[char] = (bytes([code]), code)
        for char, entry in used.items():
            chars.setdefault(char, entry)
        return Coverage("full", chars)
    return Coverage("subset", used)


def font_key(glyph: Glyph):
    ref = glyph.fontref
    if isinstance(ref, pikepdf.Object) and ref.objgen != (0, 0):
        return ref.objgen
    return ("anon", id(glyph.font))


# ───────────── Text lines ─────────────

@dataclass
class Line:
    start: int
    end: int
    glyphs: list[Glyph]
    text: str
    box: tuple[float, float, float, float]  # displayed
    origin: tuple[float, float]  # displayed baseline start
    angle: float  # degrees, counter-clockwise as displayed
    size: float  # displayed
    key: object
    width: float  # displayed length along the baseline

    @property
    def id(self) -> str:
        return f"t{self.start}-{self.end}"


def _display(frame, point) -> tuple[float, float]:
    return user_to_display(frame[0], frame[1], point[0], point[1])


def group_lines(glyphs: list[Glyph], frame) -> list[Line]:
    lines: list[Line] = []
    current: list[Glyph] = []
    prev = None  # (origin_d, end_d, unit, size)

    def close() -> None:
        nonlocal current
        if current:
            lines.append(_make_line(current, frame))
        current = []

    for glyph in glyphs:
        if glyph.tr == 3 or glyph.seq < 0:  # invisible (OCR) text is not editable
            close()
            prev = None
            continue
        quad = [_display(frame, p) for p in glyph.quad]
        origin, end = _display(frame, glyph.origin), _display(frame, glyph.end)
        size = math.hypot(quad[3][0] - quad[0][0], quad[3][1] - quad[0][1]) or 1.0
        ux, uy = quad[1][0] - quad[0][0], quad[1][1] - quad[0][1]
        length = math.hypot(ux, uy)
        unit = (ux / length, uy / length) if length > 1e-9 else (1.0, 0.0)
        joined = False
        if current and prev is not None:
            p_origin, p_end, p_unit, p_size, p_key = prev
            dx, dy = origin[0] - p_end[0], origin[1] - p_end[1]
            along = dx * p_unit[0] + dy * p_unit[1]
            ox, oy = origin[0] - p_origin[0], origin[1] - p_origin[1]
            across = -ox * p_unit[1] + oy * p_unit[0]
            joined = (
                font_key(glyph) == p_key
                and abs(size - p_size) <= 0.05 * p_size
                and unit[0] * p_unit[0] + unit[1] * p_unit[1] > 0.99
                and abs(across) <= 0.3 * p_size
                and -0.5 * p_size <= along <= 1.0 * p_size
            )
        if not joined:
            close()
        current.append(glyph)
        prev = (origin, end, unit, size, font_key(glyph))
    close()
    return [line for line in lines if line.text]


def _make_line(glyphs: list[Glyph], frame) -> Line:
    xs: list[float] = []
    ys: list[float] = []
    for glyph in glyphs:
        for point in glyph.quad:
            x, y = _display(frame, point)
            xs.append(x)
            ys.append(y)
    first, last = glyphs[0], glyphs[-1]
    origin = _display(frame, first.origin)
    end = _display(frame, last.end)
    q0, q1, _q2, q3 = (_display(frame, p) for p in first.quad)
    size = math.hypot(q3[0] - q0[0], q3[1] - q0[1])
    angle = math.degrees(math.atan2(-(q1[1] - q0[1]), q1[0] - q0[0]))
    text = build_text(glyphs).text.replace("\n", " ").strip()
    if not text.strip("� "):
        text = ""
    return Line(
        start=first.seq, end=last.seq, glyphs=glyphs, text=text,
        box=(min(xs), min(ys), max(xs), max(ys)), origin=origin, angle=angle, size=size,
        key=font_key(first), width=math.hypot(end[0] - origin[0], end[1] - origin[1]),
    )


def hex_color(rgb) -> str:
    if not rgb:
        return "#000000"
    return "#" + "".join(f"{round(min(max(float(v), 0.0), 1.0) * 255):02x}" for v in rgb)


# ───────────── Images and paths ─────────────

class GState:
    __slots__ = ("ctm", "lw")

    def __init__(self, ctm: Matrix = IDENTITY, lw: float = 1.0) -> None:
        self.ctm = ctm
        self.lw = lw

    def copy(self) -> GState:
        return GState(self.ctm, self.lw)


def _float(value) -> float:
    return float(value)


class ObjectWalker:
    """Finds images and path groups (``scan``) or removes them (``delete_images``: set of image
    placement numbers, ``delete_paths``: list of ``(first, last)`` painted-path numbers)."""

    def __init__(
        self, pdf: pikepdf.Pdf, frame, size: tuple[float, float], *,
        delete_images: set[int] | None = None, delete_paths: list[tuple[int, int]] | None = None,
    ) -> None:
        self.pdf = pdf
        self.frame = frame
        self.page_area = max(size[0] * size[1], 1.0)
        self.delete_images = delete_images or set()
        self.delete_paths = delete_paths or []
        self.deleting = bool(self.delete_images or self.delete_paths)
        self.image_count = 0
        self.path_count = 0
        self.images: list[dict] = []
        self.paths: list[dict] = []
        self.removed_images = 0
        self.removed_paths = 0
        self._group: list | None = None  # [first, last, box]
        self._active: set[tuple[int, int]] = set()

    # --- geometry ---

    def _bbox(self, points: list[tuple[float, float]], pad: float = 0.0):
        shown = [user_to_display(self.frame[0], self.frame[1], x, y) for x, y in points]
        xs, ys = [p[0] for p in shown], [p[1] for p in shown]
        return [min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad]

    def _path_deleted(self, index: int) -> bool:
        return any(first <= index <= last for first, last in self.delete_paths)

    # --- path groups ---

    def _break(self) -> None:
        if self._group is not None:
            first, last, box = self._group
            self.paths.append({"first": first, "last": last, "box": box})
            self._group = None

    def _note_path(self, index: int, box: list[float]) -> None:
        area = max(box[2] - box[0], 0.0) * max(box[3] - box[1], 0.0)
        if area >= BACKGROUND_FRACTION * self.page_area:
            self._break()
            self.paths.append({"first": index, "last": index, "box": box})
            return
        group = self._group
        if group is not None:
            gb = group[2]
            near = not (box[2] < gb[0] - GROUP_GAP or box[0] > gb[2] + GROUP_GAP
                        or box[3] < gb[1] - GROUP_GAP or box[1] > gb[3] + GROUP_GAP)
            if not near:
                self._break()
                group = None
        if group is None:
            self._group = [index, index, list(box)]
        else:
            group[1] = index
            group[2] = [min(group[2][0], box[0]), min(group[2][1], box[1]),
                        max(group[2][2], box[2]), max(group[2][3], box[3])]

    # --- main loop ---

    def process(self, instructions: list, scope: Scope, state: GState, depth: int):
        out: list = []
        changed = False
        stack: list[GState] = []
        buffer: list = []
        points: list[tuple[float, float]] = []
        clip = False

        def flush() -> None:
            nonlocal clip
            out.extend(buffer)
            buffer.clear()
            points.clear()
            clip = False

        for instruction in instructions:
            operator = str(instruction.operator)
            operands = list(instruction.operands)
            try:
                if operator in PATH_BUILD:
                    buffer.append(instruction)
                    self._points(operator, operands, state, points)
                    continue
                if operator in ("W", "W*"):
                    buffer.append(instruction)
                    clip = True
                    continue
                if operator in PATH_PAINT:
                    index = self.path_count
                    self.path_count += 1
                    if not self.deleting and points:
                        pad = 0.0
                        if operator in PATH_STROKE:
                            pad = state.lw * self._scale(state) / 2.0
                        self._note_path(index, self._bbox(points, max(pad, 0.0)))
                    if self.deleting and self._path_deleted(index):
                        changed = True
                        self.removed_paths += 1
                        if clip:
                            out.extend(buffer)
                            out.append(pikepdf.ContentStreamInstruction([], pikepdf.Operator("n")))
                        buffer.clear()
                        points.clear()
                        clip = False
                    else:
                        out.extend(buffer)
                        out.append(instruction)
                        buffer.clear()
                        points.clear()
                        clip = False
                    continue
                if operator == "n":
                    flush()
                    out.append(instruction)
                    continue
                if buffer:
                    flush()
                if operator == "q":
                    stack.append(state.copy())
                elif operator == "Q":
                    if stack:
                        state = stack.pop()
                elif operator == "cm" and len(operands) == 6:
                    state.ctm = mul(tuple(_float(v) for v in operands), state.ctm)  # type: ignore[arg-type]
                elif operator == "w" and operands:
                    state.lw = _float(operands[0])
                elif operator in ("Tj", "TJ", "'", '"', "sh"):
                    self._break()
                elif operator == "INLINE IMAGE":
                    self._break()
                    index = self.image_count
                    self.image_count += 1
                    if self.deleting:
                        if index in self.delete_images:
                            changed = True
                            self.removed_images += 1
                            continue
                    else:
                        self._note_image(index, state, "", None, inline=True)
                elif operator == "Do" and operands:
                    self._break()
                    handled = self._do(str(operands[0]), instruction, state, scope, depth, out)
                    if handled is not None:
                        changed = changed or handled
                        continue
            except UnsafeContent:
                raise
            except Exception as exc:
                if self.deleting and operator in ("Do", "INLINE IMAGE"):
                    raise UnsafeContent from exc
            out.append(instruction)
        flush()
        if not self.deleting:
            self._break()
        return out, changed, len(stack)

    @staticmethod
    def _scale(state: GState) -> float:
        a, b, c, d = state.ctm[:4]
        return math.sqrt(abs(a * d - b * c)) or 1.0

    def _points(self, operator: str, operands: list, state: GState, points: list) -> None:
        values = [_float(v) for v in operands if not isinstance(v, (str, bytes))]
        if operator in ("m", "l") and len(values) == 2:
            points.append(apply(state.ctm, values[0], values[1]))
        elif operator == "c" and len(values) == 6:
            points.extend(apply(state.ctm, values[i], values[i + 1]) for i in (0, 2, 4))
        elif operator in ("v", "y") and len(values) == 4:
            points.extend(apply(state.ctm, values[i], values[i + 1]) for i in (0, 2))
        elif operator == "re" and len(values) == 4:
            x, y, w, h = values
            points.extend(apply(state.ctm, px, py) for px, py in
                          ((x, y), (x + w, y), (x + w, y + h), (x, y + h)))

    # --- images and forms ---

    def _note_image(self, index: int, state: GState, name: str, image, inline: bool) -> None:
        corners = [apply(state.ctm, x, y) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
        entry = {"index": index, "name": name, "box": self._bbox(corners), "inline": inline,
                 "width": 0, "height": 0, "mask": False}
        if image is not None:
            try:
                entry["width"] = int(image.get("/Width", 0))
                entry["height"] = int(image.get("/Height", 0))
                entry["mask"] = "/SMask" in image or "/Mask" in image
            except (TypeError, ValueError, pikepdf.PdfError):
                pass
        self.images.append(entry)

    def _do(self, name, instruction, state, scope, depth, out):
        xobject = scope.xobject(name)
        if xobject is None or not isinstance(xobject, pikepdf.Stream):
            return None
        subtype = xobject.get("/Subtype")
        if subtype == "/Image":
            index = self.image_count
            self.image_count += 1
            if self.deleting:
                if index in self.delete_images:
                    scope.replaced.setdefault(name, xobject)
                    self.removed_images += 1
                    return True
                return None
            self._note_image(index, state, name, xobject, inline=False)
            return None
        if subtype == "/Form":
            return self._do_form(name, xobject, state, scope, depth, out)
        return None

    def _do_form(self, name, form, state, scope, depth, out):
        key = form.objgen
        if depth >= MAX_FORM_DEPTH or (key != (0, 0) and key in self._active):
            return None
        try:
            sub = list(pikepdf.parse_content_stream(form))
        except Exception as exc:
            if self.deleting:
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
        if not (self.deleting and changed):
            return None
        used = {str(i.operands[0]) for i in new_instructions
                if str(i.operator) == "Do" and i.operands}
        if child_scope is not scope:
            child_scope.prune(used)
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


# ───────────── Page rewriting ─────────────

def rewrite_page(pdf: pikepdf.Pdf, page: pikepdf.Page, processor) -> bool:
    """Run ``processor(instructions, scope) -> (instructions, changed, unbalanced q)`` over the page
    content and store the result as one new content stream (with a private resource table)."""
    if "/Contents" not in page.obj:
        return False
    try:
        instructions = list(pikepdf.parse_content_stream(page))
    except Exception as exc:
        raise UnsafeContent from exc
    scope = Scope(page_resources(page))
    new, changed, left = processor(instructions, scope)
    used = {str(i.operands[0]) for i in new if str(i.operator) == "Do" and i.operands}
    scope.prune(used)
    if not (changed or left):
        return False
    data = pikepdf.unparse_content_stream(new) + b"\nQ" * left + b"\n"
    page.obj["/Contents"] = pdf.make_stream(data)
    if scope.private is not None:
        page.obj["/Resources"] = scope.private
    return True


def remove_text(pdf, page, fonts: FontCache, only: set[int], replacements) -> Walker:
    walker = Walker(pdf, fonts, [], only=only, replacements=replacements)

    def run(instructions, scope):
        out, changed, left = walker.process(instructions, scope, TextState(), 0)
        used = {str(i.operands[0]) for i in out if str(i.operator) == "Do" and i.operands}
        walker._retire(scope, used)
        return out, changed, left

    rewrite_page(pdf, page, run)
    return walker


def remove_objects(pdf, page, images: set[int], paths: list[tuple[int, int]]) -> ObjectWalker:
    frame = page_frame(page)
    walker = ObjectWalker(pdf, frame, (1.0, 1.0), delete_images=images, delete_paths=paths)
    rewrite_page(pdf, page, lambda instructions, scope: walker.process(
        instructions, scope, GState(), 0))
    return walker


# ───────────── Scanning ─────────────

@dataclass
class PageScan:
    frame: tuple
    size: tuple[float, float]
    glyphs: list[Glyph]
    lines: list[Line]
    images: list[dict]
    paths: list[dict]
    coverage: dict
    facts: dict
    fonts: FontCache


def scan_page(pdf: pikepdf.Pdf, page: pikepdf.Page, fonts: FontCache | None = None) -> PageScan:
    fonts = fonts or FontCache()
    frame = page_frame(page)
    box, rotation = frame
    width, height = (box[3] - box[1], box[2] - box[0]) if rotation in (90, 270) else (
        box[2] - box[0], box[3] - box[1])
    glyphs = collect_page(pdf, page, fonts)
    lines = group_lines(glyphs, frame)
    by_font: dict = {}
    for glyph in glyphs:
        by_font.setdefault(font_key(glyph), []).append(glyph)
    coverage: dict = {}
    facts: dict = {}
    for key, group in by_font.items():
        fact = font_facts(group[0].fontref, group[0].font)
        facts[key] = fact
        coverage[key] = build_coverage(group, fact, group[0].font)
    walker = ObjectWalker(pdf, frame, (width, height))
    if "/Contents" in page.obj:
        try:
            instructions = list(pikepdf.parse_content_stream(page))
            walker.process(instructions, Scope(page_resources(page)), GState(), 0)
        except Exception:
            pass
    return PageScan(frame, (width, height), glyphs, lines, walker.images, walker.paths, coverage,
                    facts, fonts)


def line_info(scan: PageScan, line: Line) -> dict:
    fact: FontFacts = scan.facts[line.key]
    cover: Coverage = scan.coverage[line.key]
    first = line.glyphs[0]
    info = {
        "id": line.id, "kind": "text", "text": line.text,
        "box": [round(v, 2) for v in line.box], "baseline": [round(v, 2) for v in line.origin],
        "size": round(line.size, 2), "angle": round(line.angle, 1) + 0.0, "font": fact.name,
        "family": fact.family, "bold": fact.bold, "italic": fact.italic,
        "embedded": fact.embedded, "subset": fact.subset, "color": hex_color(first.fill),
        "encoding": cover.kind,
    }
    if cover.kind == "subset":
        info["charset"] = "".join(sorted(cover.chars))[:MAX_CHARSET]
    return info


def list_objects(source: Source, page_number: int) -> dict:
    """The editable objects of one page in displayed points."""
    from .editor_core import frame_of

    with engine.open_pdf(source) as pdf:
        page, _box, _rotation, size = frame_of(pdf, page_number)
        signatures = count_signatures(pdf)
        scan = scan_page(pdf, page)
        texts = [line_info(scan, line) for line in scan.lines[:MAX_LINES_LISTED]]
        images = [
            {"id": f"i{entry['index']}", "kind": "image", "name": entry["name"].lstrip("/"),
             "box": [round(v, 2) for v in entry["box"]],
             "pixels": [entry["width"], entry["height"]],
             "inline": entry["inline"], "transparent": entry["mask"]}
            for entry in scan.images
        ]
        paths = [
            {"id": f"p{entry['first']}-{entry['last']}", "kind": "path",
             "box": [round(v, 2) for v in entry["box"]],
             "count": entry["last"] - entry["first"] + 1}
            for entry in scan.paths[:MAX_PATH_GROUPS]
        ]
    return {"page": page_number, "width": round(size[0], 2), "height": round(size[1], 2),
            "signatures": signatures, "texts": texts, "images": images, "paths": paths}
